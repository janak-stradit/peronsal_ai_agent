"""Live listening for the spoken conversation: the browser sends what the microphone hears, this server finds the words.

It is what makes talking feel like talking. The microphone stays on, so the person can interrupt. The words are worked out
during the first short pause, so they are ready when the turn ends, and a pause in the middle of a sentence gets more time.
Sound is only held in memory until its turn is over, and it doesn't leave this server.

Optional, like the voice (voice.py): pip install -r requirements-voice.txt && python -m personal_ai.cli voice-setup
Everything runs on an ordinary processor: Silero VAD (MIT) notices talking, Moonshine Base (MIT, English) writes it down through
sherpa-onnx (Apache-2.0), and AI4Bharat's IndicConformer (MIT) does so for Hindi and Gujarati. In other languages, or without the
files, the browser's own listening is used.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import logging
import re
import tarfile
import tempfile
import threading
import time
import urllib.request
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from . import ears, talk
from .languages import LANGUAGES
from .runtime import tx
from .voice import FOLDER

log = logging.getLogger("personal_ai.web")
RATE = 16000
SOURCE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models"
VAD, VAD_DIGEST = "silero_vad.onnx", "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"
WORDS = "sherpa-onnx-moonshine-base-en-quantized-2026-02-27"
WORDS_DIGEST = "43232c1d13013d37317163baec3135bd771a186a4356f28c889bab453bb0e891"
FILES = ("encoder_model.ort", "decoder_model_merged.ort", "tokens.txt")
# IndicConformer, one file set for each language, about 140 MB: https://huggingface.co/nmukthap/vertexvoice-indic (Apache-2.0)
INDIC = "https://huggingface.co/nmukthap/vertexvoice-indic/resolve/10c4d4be11a187fc515840f290b6a11d9d66412f"
MODEL = "model.int8.opt.onnx"
SHARED = {"mel_filters.json": "a48de194763e82cd45915888d9b56c2f6f9f9fc219a7983847c00a21440e0c93",
          "hanning_window.json": "1feb80a8f0196c78af4513f5fe7ca7bf9b0a9764e53d078c6a7af960d8efda5b"}
OTHERS = {"hi": {MODEL: "e89805df29cae7d85e471ef6ed3e03a86a01e86803e016609fb55820cecbc1ab",
                 MODEL + ".data": "9d38db03fd5eee4f9c78d86ffa00a62c6355719fe48775da1f485dd340369e76",
                 "vocab.txt": "152e58dc9469feb8f74fb006245616ad7cd91b3f7a5ace72ec53f970db10c981", **SHARED},
          "gu": {MODEL: "6b5ff9bfb2a20b033ac195d52bedc4154f56d152f28fe6be0d068581a265c204",
                 MODEL + ".data": "b8c3c3eea97742c298d18eb7ad488334765a37e15766669f7c3b91b7ad8c3f9b",
                 "vocab.txt": "9cee681162ec8fad9a5c359f2fb62e8f48b8a59917c3630b007cc84e2d9f5d0d", **SHARED}}

# Seconds of silence that end a turn. "Yes" or a question is answered after TURN. Somebody who is telling something stops to
# think, so they get THINK, and a sentence that breaks off ("remind me to…") gets LONGER.
PAUSE, TURN, THINK, LONGER, BEFORE = .25, .8, 2, 3, .6
# A long talk is written down in parts of PART or more, cut where they paused, or at LONGEST when they don't. MOST is the end.
PART, LONGEST, MOST, AGAIN = 12, 30, 300, .3
QUIET = 1.2           # still working out the words after this much silence: say so
SURE = .5             # talking for this long over the assistant is an interruption, not a cough
SLOW, TIMES = 4, 2    # taking this much longer than the talk itself, this often in a row: the browser listens better than a busy computer
MAX_CALLS, MAX_MINUTES, MAX_FRAME = 3, 60, 16000   # open at once per person; per connection; bytes in one message
UNFINISHED = re.compile(r"(?:[,:;]|\b(?:and|or|but|so|because|if|when|the|a|an|to|of|for|with|about|at|in|on|my|your|is|are|that|um|uh|er|like|said|says|then|we|I|he|she|they|we're|I'm|can|could|should|would|will|this|these|our|their|his|her|from|as|than))[\s.…]*$", re.I)

# The same for languages that are written down without full stops: a last word after which more must come.
OPEN = {"hi": "और या कि लेकिन मगर क्योंकि तो अगर जो के का की में से को पर मुझे मेरा मेरे मेरी मतलब वो वह यह",
        "gu": "અને કે પણ તો જો માટે ની નો ના ને માં થી પર મને મારે મારો મારી એટલે કારણ આ તે"}


def patience(words: str, lang: str = "en") -> float:
    """How much silence means that they are done, given what they said so far."""
    if lang != "en":
        said = words.split()
        return LONGER if said and said[-1] in OPEN.get(lang, "").split() else TURN if len(said) <= 3 else THINK
    if UNFINISHED.search(words):
        return LONGER
    if words.rstrip().endswith("?") or len(words.split()) <= 4:
        return TURN
    return THINK if words.rstrip().endswith((".", "!")) else LONGER


def whose(parts: list[str]) -> str:
    """One answer for a talk that was checked in parts. A short part that can't be told apart follows the others."""
    if "both" in parts or ("other" in parts and "me" in parts):
        return "both"
    return next((w for w in ("other", "me") if w in parts), parts[-1] if parts else "me")


class Listener:
    """The two models. Shared by everybody; each conversation has its own Turns."""

    def __init__(self, folder: Path = FOLDER):
        self.vad, self.folder = folder / VAD, folder / WORDS
        self._model, self._other, self._lock = None, None, threading.Lock()

    def languages(self) -> list[str]:
        """The languages that are listened to here, not in the browser."""
        if not self.ready:
            return []
        return ["en"] + [lang for lang, files in OTHERS.items() if importlib.util.find_spec("onnxruntime")
                         and all((self.folder.parent / ("listen-" + lang) / f).exists() for f in files)]

    @property
    def ready(self) -> bool:
        return self.vad.exists() and all((self.folder / f).exists() for f in FILES) and \
            bool(importlib.util.find_spec("sherpa_onnx")) and bool(importlib.util.find_spec("websockets"))

    def warm_up(self) -> None:
        if self.ready and self._model is None:
            threading.Thread(target=self._try_warm, name="listen", daemon=True).start()

    def _try_warm(self) -> None:
        try:
            import numpy as np
            self.words(np.zeros(RATE, "float32"))
        except Exception:
            log.exception("listening could not be loaded")

    def words(self, sound, lang: str = "en") -> str:
        if lang != "en":
            with self._lock:
                if self._other is None or self._other.lang != lang:      # one of them at a time: each takes a few hundred MB
                    self._other = None
                    self._other = Indic(self.folder.parent / ("listen-" + lang), lang)
                return self._other.words(sound)
        import sherpa_onnx
        with self._lock:
            if self._model is None:
                self._model = sherpa_onnx.OfflineRecognizer.from_moonshine_v2(
                    encoder=str(self.folder / FILES[0]), decoder=str(self.folder / FILES[1]), tokens=str(self.folder / FILES[2]), num_threads=2)
            stream = self._model.create_stream()
            stream.accept_waveform(RATE, sound)
            self._model.decode_stream(stream)
            return " ".join(stream.result.text.split())

    def talking(self):
        """A function that takes sound and says whether somebody is talking."""
        import sherpa_onnx
        c = sherpa_onnx.VadModelConfig()
        c.silero_vad.model, c.silero_vad.threshold = str(self.vad), .5
        c.silero_vad.min_speech_duration, c.silero_vad.min_silence_duration = .1, .1
        c.sample_rate, c.num_threads = RATE, 1
        detector = sherpa_onnx.VoiceActivityDetector(c, buffer_size_in_seconds=LONGEST + 5)

        def now(sound) -> bool:
            detector.accept_waveform(sound)
            while not detector.empty():
                detector.pop()
            return detector.is_speech_detected()
        return now


class Indic:
    """Writes down one Indian language. The model gives, for each moment, how likely each piece of a word is."""

    def __init__(self, folder: Path, lang: str):
        import numpy as np
        import onnxruntime
        o = onnxruntime.SessionOptions()
        o.intra_op_num_threads = 2
        self.lang = lang
        self.model = onnxruntime.InferenceSession(str(folder / MODEL), o, providers=["CPUExecutionProvider"])
        self.pieces = [line.rsplit(" ", 1)[0] for line in (folder / "vocab.txt").read_text(encoding="utf-8").splitlines()]
        self.mel = np.array(json.loads((folder / "mel_filters.json").read_text()), "float32").T
        self.window = np.pad(np.array(json.loads((folder / "hanning_window.json").read_text()), "float32"), 56)

    def words(self, sound) -> str:
        import numpy as np
        if len(sound) < RATE // 5:
            return ""
        x = np.pad(np.append(sound[:1], sound[1:] - .97 * sound[:-1]), 256)
        frames = np.lib.stride_tricks.sliding_window_view(x, 512)[::160] * self.window
        mel = np.log(self.mel @ (np.abs(np.fft.rfft(frames, axis=1)) ** 2).astype("float32").T + 2 ** -24)
        mel = (mel - mel.mean(1, keepdims=True)) / (mel.std(1, ddof=1, keepdims=True) + 1e-5)
        a, b = self.model.get_inputs()
        best = self.model.run(None, {a.name: mel[None].astype("float32"), b.name: np.array([mel.shape[1]], "int64")})[0][0].argmax(1)
        blank = len(self.pieces) - 1
        said = "".join(self.pieces[i] for i, last in zip(best, [-1, *best[:-1]]) if i != last and i != blank)
        return " ".join(said.replace("<unk>", "").replace("▁", " ").split())


class Turns:
    """Decides when somebody started talking, paused, and is done. No models here, only counting.

    feed() returns what happened: "start", "sure" (talking for a while), "pause" (work out the words now) and "end".
    In a long talk also "keep" (they went on, and the words of that pause stand) and "cut" (write down `piece`, they go on). "quiet": they have been
    silent for a while and the words aren't known yet.
    After "pause" the words are awaited: the turn doesn't end before decided() was called."""

    def __init__(self, talking):
        self.talking, self.before, self.parts = talking, [], []
        self.on, self.size, self.silence, self.need, self.known, self.sure, self.full, self.number = False, 0, 0.0, TURN, False, False, False, 0
        self.total, self.piece = 0, None

    def feed(self, sound) -> list[str]:
        seconds, out = len(sound) / RATE, []
        now = self.talking(sound)
        if not self.on:
            self.before.append(sound)
            while sum(map(len, self.before)) > BEFORE * RATE + len(sound):
                self.before.pop(0)
            if not now:
                return out
            self.on, self.parts, self.before = True, self.before, []
            self.size, self.silence, self.known, self.sure, self.full = sum(map(len, self.parts)), 0.0, False, False, False
            self.number += 1
            self.began, self.total = self.size - len(sound), 0
            return ["start"]
        if self.full:                        # they have talked for very long: answer what we have
            return ["end"] if self.known else []
        self.parts.append(sound)
        self.size += len(sound)
        self.total += len(sound)
        if self.total >= MOST * RATE:
            self.full, self.known = True, False
            self.number += 1
            return ["pause"]
        if self.size >= LONGEST * RATE:
            self.piece = self.sound()
            self._from_here(0)
            return ["cut"]
        if now:
            if self.silence >= PAUSE:        # they went on: the words worked out for the pause are only the first half
                if self.known and self.size >= PART * RATE:
                    out.append("keep")
                    self._from_here(AGAIN)
                self.known = False
                self.number += 1
            self.silence = 0.0
            if not self.sure and self.size - self.began >= SURE * RATE:
                self.sure = True
                out.append("sure")
        else:
            was, self.silence = self.silence, self.silence + seconds
            if was < PAUSE <= self.silence:
                out.append("pause")
            if was < QUIET <= self.silence and not self.known:
                out.append("quiet")
        if self.known and self.silence >= self.need:
            out.append("end")
        return out

    def _from_here(self, seconds: float) -> None:
        """What came before is written down: hold on to the last moment only, so that no word loses its beginning."""
        kept, size = [], 0
        while self.parts and size < seconds * RATE:
            kept.insert(0, self.parts.pop())
            size += len(kept[0])
        self.parts, self.size, self.began = kept, size, -SURE * RATE
        self.known = False
        self.number += 1

    def decided(self, number: int, need: float) -> bool:
        """The words of that pause are known. False when the person has gone on talking since."""
        if number != self.number or not self.on:
            return False
        self.known, self.need = True, need
        return True

    def sound(self):
        import numpy as np
        return np.concatenate(self.parts) if self.parts else np.zeros(0, "float32")

    def clear(self) -> None:
        self.on, self.parts, self.before, self.known, self.silence = False, [], [], False, 0.0
        self.number += 1


def _unpack(file: Path, folder: Path) -> None:
    """Only the three files we know, whatever else is in there."""
    folder.mkdir(parents=True, exist_ok=True)
    with tarfile.open(file) as t:
        for m in t:
            name = Path(m.name).name
            if m.isfile() and name in FILES:
                (folder / name).write_bytes(t.extractfile(m).read())


def _fetch(name: str, digest: str, target: Path, source: str = SOURCE) -> Path:
    seen = hashlib.sha256()
    with urllib.request.urlopen(f"{source}/{name}", timeout=60) as r, target.open("wb") as f:
        while block := r.read(1 << 20):
            f.write(block)
            seen.update(block)
    if seen.hexdigest() != digest:
        target.unlink()
        raise RuntimeError("The listening file isn't the one expected, so it was thrown away.")
    return target


def download(folder: Path = FOLDER) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        _fetch(VAD, VAD_DIGEST, Path(tmp) / VAD).replace(folder / VAD)
        _unpack(_fetch(WORDS + ".tar.bz2", WORDS_DIGEST, Path(tmp) / "words"), folder / WORDS)
        for lang, files in OTHERS.items():
            to = folder / ("listen-" + lang)
            to.mkdir(exist_ok=True)
            for name, digest in files.items():
                if not (to / name).exists():
                    _fetch(name, digest, Path(tmp) / name, f"{INDIC}/{lang}").replace(to / name)
    return folder / WORDS


def register(app: FastAPI, templates, h: SimpleNamespace) -> None:
    listener = app.state.listener = Listener()
    templates.env.globals["live_ears"] = lambda: " ".join(app.state.listener.languages())
    def names(last=" and "):
        said = [LANGUAGES[c][0] for c in app.state.listener.languages()]
        return last.join([", ".join(said[:-1]), said[-1]] if len(said) > 1 else said)
    templates.env.globals["live_names"] = names
    open_now: dict = defaultdict(int)

    def person(ws: WebSocket, lang: str):
        """(user, their voice or None), or None when this isn't a signed-in person on our own page."""
        origin = urlsplit(ws.headers.get("origin") or "").netloc
        if not origin or origin != ws.headers.get("host"):
            return None                      # a WebSocket is not covered by the same-origin rule, so other sites are kept out here
        with tx(ws) as conn:
            auth = h.current(ws, conn)
            if auth is None:
                return None
            return auth[1], ears.known(conn, auth[1]["id"], lang) if app.state.ears.ready else None

    @app.websocket("/api/talk/listen")
    async def listen(ws: WebSocket):
        lang = ws.query_params.get("lang", "en")
        who = await run_in_threadpool(person, ws, lang)
        if who is None or lang not in app.state.listener.languages():
            await ws.close(4401 if who is None else 4404)
            return
        user, voice = who
        if open_now[user["id"]] >= MAX_CALLS:
            await ws.close(4429)
            return
        open_now[user["id"]] += 1
        jobs: set[asyncio.Task] = set()
        try:
            await ws.accept()
            talk.wake(app)
            await converse(ws, voice, jobs, user, lang)
        except WebSocketDisconnect:
            pass
        finally:
            for j in jobs:
                j.cancel()
            open_now[user["id"]] -= 1
            if not open_now[user["id"]]:
                del open_now[user["id"]]

    async def converse(ws: WebSocket, voice: list | None, jobs: set, user: dict, lang: str) -> None:
        import numpy as np
        turns = Turns(await run_in_threadpool(app.state.listener.talking))
        until, on, found = time.monotonic() + MAX_MINUTES * 60, True, {}
        kept: list[dict] = []                # the parts of a long talk that are written down already
        await ws.send_json({"t": "ready"})
        if lang != "en":                     # loading takes a few seconds: begin while they are still saying their first words
            jobs.add(job := asyncio.create_task(run_in_threadpool(app.state.listener.words, np.zeros(RATE, "float32"), lang)))
            job.add_done_callback(lambda j: (jobs.discard(j), j.cancelled() or j.exception()))

        def work_out(sound) -> dict:
            words = app.state.listener.words(sound, lang)
            if not re.search(r"\w", words):
                return {"text": "", "who": "me"}
            return {"text": words, "who": ears.notice(app, user, voice, sound, RATE, lang) if voice else "me"}

        one, late = asyncio.Lock(), [0]

        async def pause(number: int, sound) -> None:
            began = time.monotonic()
            async with one:                  # on a busy computer several can be waiting: only the newest is worth the work
                if number != turns.number:
                    return
                try:
                    out = await run_in_threadpool(work_out, sound)
                except Exception:
                    log.exception("the words could not be worked out")
                    out = {"text": "", "who": "me", "failed": True}
            took = time.monotonic() - began - len(sound) / RATE
            late[0] = late[0] + 1 if took > SLOW else 0
            if took > SLOW:
                log.warning("writing down %.1f s of talk took %.1f s: this computer is busy", len(sound) / RATE, time.monotonic() - began)
            if turns.decided(number, patience(out["text"], lang)):
                found.clear()
                found.update(out)

        def start_pause():
            job = asyncio.create_task(pause(turns.number, turns.sound()))
            jobs.add(job)
            job.add_done_callback(jobs.discard)
            return job

        async def finish() -> None:
            parts = [p for p in (*kept, found) if p.get("text")]
            out = {**found, "text": " ".join(p["text"] for p in parts), "who": whose([p["who"] for p in parts])}
            turns.clear()
            kept.clear()
            found.clear()
            if late[0] >= TIMES:
                out["slow"] = True           # the page lets the browser listen from now on
            await ws.send_json({"t": "heard", **out} if out.get("text") else {"t": "nothing", **({k: True for k in ("failed", "slow") if out.get(k)})})

        while time.monotonic() < until:
            m = await ws.receive()
            if m["type"] == "websocket.disconnect":
                return
            if m.get("bytes") is not None:
                data = m["bytes"]
                if len(data) > MAX_FRAME or len(data) % 2:
                    await ws.close(1009)
                    return
                if not on or not data:
                    continue
                for event in turns.feed(np.frombuffer(data, "<i2").astype("float32") / 32768):
                    if event == "pause":
                        start_pause()
                    elif event == "quiet":
                        await ws.send_json({"t": "writing"})
                    elif event == "keep":
                        kept.append(dict(found))
                    elif event == "cut":     # what they say meanwhile waits in the connection
                        try:
                            kept.append(await run_in_threadpool(work_out, turns.piece))
                        except Exception:
                            log.exception("a part could not be written down")
                    elif event == "end":
                        await finish()
                    else:
                        await ws.send_json({"t": event})
                continue
            try:
                told = json.loads(m.get("text") or "{}")
            except ValueError:
                continue
            if not isinstance(told, dict):
                continue
            if "on" in told and bool(told["on"]) != on:
                on = bool(told["on"])
                turns.clear()
                kept.clear()
            if told.get("done"):             # the person pressed "I'm done"
                if turns.on:
                    turns.number += 1        # what is being worked out for an earlier pause doesn't count any more
                    await start_pause()
                    await finish()
                else:
                    await ws.send_json({"t": "nothing"})
        await ws.close(1000)

    if app.state.settings.voice_warm_up:
        listener.warm_up()
