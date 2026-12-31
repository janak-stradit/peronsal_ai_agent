"""Only listen to me: compares what the microphone heard with the person's own voice, on this server.

It keeps other people and the television from being taken for the person. It is a convenience, not a lock: a recording or
a similar voice can pass, so never use it to decide who may see or do something.

Optional, like the spoken voice (see voice.py): pip install -r requirements-voice.txt && python -m personal_ai.cli voice-setup
The model is WeSpeaker's CAM++ trained on VoxCeleb (toolkit Apache-2.0, weights CC BY 4.0), run by sherpa-onnx (Apache-2.0).
Recordings are only held in memory while they are compared. What is stored is a list of numbers, in core.voice_prints.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import logging
import threading
import time
import urllib.request
import wave
from collections import defaultdict, deque
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool

from ..db import execute, query, query_one
from . import accounts as acc, languages
from .runtime import client, tx
from .services import ServiceError
from .voice import FOLDER

log = logging.getLogger("personal_ai.web")
MODEL = "wespeaker-campplus-voxceleb"
SOURCE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_CAM++.onnx"
DIGEST = "00eddc01af58afef93d870df1138e41711619b4b7c1c505b48106ee003daa833"
FILE = "only-my-voice.onnx"
SENTENCES = ("Good morning, this is my voice, so you can tell me apart from other people.",
             "I usually ask about the weather, my news and the promises I made.",
             "Please listen to me, and not to the television or the people around me.")
# 30 seconds as ears.js sends them. Uploads over 1 MB would be written to a temporary file, and these must never be.
MAX_BYTES, MAX_CALLS, WINDOW = 1_000_000, 300, 600   # per recording; per person in 10 minutes


# How alike two voices must be, from 0 to 1. Measured on 7 people (4 to 14 seconds each), with and without a fan: with 1.5 seconds
# or more, .42 refused the right person in 0 to 5 of 100 tries and let somebody else in in about 5 of 100. Below .7 seconds
# nobody can be told apart reliably, so there the answer is me or unsure, never other. Another language or microphone than the one
# the voice was learned with lowers the numbers, so other is only said when it is clear; in between it is unsure.
LONG, SHORT, TINY, ALIKE, STRANGER = .42, .38, .33, .5, .25
# Learning while they talk, for each language apart. What the three sentences gave stays as it was: every voice that is added must be
# this much like it, LONG when it was only heard and TOLD when they said "that was me". So another voice can't creep in. What was
# learned has to match by LESS more: measured on 5 people over a poor microphone, that took the right person twice as often (31 to
# 62 of 100) and let somebody else in in 1 of 200 tries; without it in 14 of 200.
TOLD, ENOUGH, ENOUGH_TOLD, MOST, REMEMBER, LESS = .25, 2.0, 1.2, 30, 180, .08


def verdict(seconds: float, alike) -> str:
    """alike(from, to) says how much that part sounds like the person."""
    if seconds < .35:
        return "unsure"
    whole = alike(0, seconds)
    if seconds < .7:
        return "me" if whole >= TINY else "unsure"
    if seconds < 3:
        return "me" if whole >= (LONG if seconds >= 1.5 else SHORT) else "other" if whole < STRANGER else "unsure"
    n = int((seconds - 1.5) / .75) + 1
    parts = [alike(i * .75, i * .75 + 1.5) for i in range(n)]
    if max(parts) >= LONG and sum(p < STRANGER for p in parts) >= 2:   # one odd moment is a cough, not a person
        return "both"
    return "me" if whole >= LONG else "other" if whole < STRANGER else "unsure"


def read_wav(data: bytes):
    """Sound as numbers from -1 to 1, and how many there are in a second."""
    import numpy as np
    try:
        with wave.open(io.BytesIO(data)) as w:
            if w.getnchannels() != 1 or w.getsampwidth() != 2 or not 8000 <= w.getframerate() <= 48000:
                raise ValueError
            return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("float32") / 32768, w.getframerate()
    except (ValueError, wave.Error, EOFError):
        raise ServiceError(400, "I couldn't read that recording.") from None


def speech(sound, rate: int):
    """The parts where somebody talks, without the pauses."""
    import numpy as np
    step = rate // 50
    n = len(sound) // step
    if not n:
        return sound[:0]
    parts = sound[:n * step].reshape(n, step)
    loud = np.sqrt((parts ** 2).mean(axis=1))
    return parts[loud > max(float(np.quantile(loud, .95)) * .1, .002)].ravel()


class Ears:
    def __init__(self, folder: Path = FOLDER):
        self.path = folder / FILE
        self._model, self._lock = None, threading.Lock()

    @property
    def ready(self) -> bool:
        return self.path.exists() and bool(importlib.util.find_spec("sherpa_onnx"))

    def numbers(self, sound, rate: int):
        import numpy as np
        import sherpa_onnx
        with self._lock:
            if self._model is None:
                self._model = sherpa_onnx.SpeakerEmbeddingExtractor(
                    sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(self.path), num_threads=1))
            stream = self._model.create_stream()
            stream.accept_waveform(rate, sound)
            stream.input_finished()
            v = np.array(self._model.compute(stream), dtype="float32")
        return v / (float(np.linalg.norm(v)) or 1.0)

    def learn(self, recordings: list[bytes]) -> bytes:
        """Several recordings of one person, as numbers. Refused when they are too short or don't match each other."""
        import numpy as np
        all_ = []
        for data in recordings:
            sound, rate = read_wav(data)
            sound = speech(sound, rate)
            if len(sound) < 1.5 * rate:
                raise ServiceError(400, "I didn't hear enough of your voice. Please read the sentences again, a little louder.")
            all_.append(self.numbers(sound, rate))
        if min(float(a @ b) for i, a in enumerate(all_) for b in all_[i + 1:]) < ALIKE:
            raise ServiceError(400, "Those recordings don't sound like one person. Please read them again somewhere quiet.")
        v = np.sum(all_, axis=0)
        return (v / np.linalg.norm(v)).astype("<f4").tobytes()

    def who_said(self, known: list[bytes], sound, rate: int, keep=None) -> str:
        """me, other, both (somebody else talked as well) or unsure (too short to tell). known: the voice as it was taught, and as it
        was learned since. keep(what was decided, the numbers of this voice, seconds) is called when there was enough to compare."""
        import numpy as np
        mine = np.stack([np.frombuffer(k, "<f4") for k in known])
        less = np.array([0] + [LESS] * (len(known) - 1))
        sound = speech(sound, rate)
        seen: dict = {}

        def alike(a, b):
            if (a, b) not in seen:
                seen[a, b] = self.numbers(sound[int(a * rate):int(b * rate)], rate)
            return float((mine @ seen[a, b] - less).max())
        seconds = len(sound) / rate
        out = verdict(seconds, alike)
        if keep and (0, seconds) in seen:
            keep(out, seen[0, seconds], seconds)
        if out != "me":                      # to see why somebody is ignored; never what was said
            log.warning("whose voice: %s, %.1f s of speech, alike %.2f", out, seconds, alike(0, seconds) if seconds >= .35 else 0)
        return out


def download(folder: Path = FOLDER) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    part, seen = folder / (FILE + ".part"), hashlib.sha256()
    with urllib.request.urlopen(SOURCE, timeout=60) as r, part.open("wb") as f:
        while block := r.read(1 << 20):
            f.write(block)
            seen.update(block)
    if seen.hexdigest() != DIGEST:
        part.unlink()
        raise RuntimeError("The voice check file isn't the one expected, so it was thrown away.")
    return part.replace(folder / FILE)


def known(conn, user_id, lang: str = "") -> list[bytes]:
    """The voice as it was taught and, for a language, as it was learned since. Empty when it isn't known."""
    row = query_one(conn, """SELECT p.numbers, l.numbers AS learned FROM core.voice_prints p LEFT JOIN core.voice_learned l ON l.user_id = p.user_id AND l.lang = %s
                             WHERE p.user_id = %s AND p.model = %s""", (lang, user_id, MODEL))
    return [bytes(n) for n in (row["numbers"], row["learned"]) if n] if row else []


def grow(conn, user_id, lang: str, numbers, seconds: float, told: bool) -> bool:
    """Add one more hearing of the voice to what is known of it in this language. Refused when it isn't clearly theirs."""
    import numpy as np
    row = query_one(conn, """SELECT p.numbers, l.numbers AS learned, coalesce(l.times, 0) AS times FROM core.voice_prints p
                             LEFT JOIN core.voice_learned l ON l.user_id = p.user_id AND l.lang = %s WHERE p.user_id = %s AND p.model = %s""",
                    (languages.known(lang), user_id, MODEL))
    if not row or seconds < (ENOUGH_TOLD if told else ENOUGH) or float(np.frombuffer(bytes(row["numbers"]), "<f4") @ numbers) < (TOLD if told else LONG):
        return False
    v = numbers + (np.frombuffer(bytes(row["learned"]), "<f4") * min(row["times"], MOST) if row["learned"] else 0)
    execute(conn, """INSERT INTO core.voice_learned (user_id, lang, numbers) VALUES (%s, %s, %s)
                     ON CONFLICT (user_id, lang) DO UPDATE SET numbers = EXCLUDED.numbers, times = core.voice_learned.times + 1, updated_at = now()""",
            (user_id, languages.known(lang), (v / np.linalg.norm(v)).astype("<f4").tobytes()))
    return True


def notice(app: FastAPI, user: dict, mine: list[bytes], sound, rate: int, lang: str) -> str:
    """Whose voice it was. A voice that was surely theirs is learned from; one that wasn't is kept for a moment, as numbers and in
    memory only, in case they say that it was them."""
    def keep(out, numbers, seconds):
        try:
            if out == "me" and seconds >= ENOUGH:
                with tx(SimpleNamespace(app=app)) as conn:
                    grow(conn, user["id"], lang, numbers, seconds, told=False)
            elif out in ("other", "unsure"):
                app.state.last_voice[str(user["id"])] = (time.monotonic(), lang, numbers, seconds)
        except Exception:                    # never a reason not to listen
            log.exception("the voice could not be learned from")
    return app.state.ears.who_said(mine, sound, rate, keep)


def register(app: FastAPI, templates, h: SimpleNamespace) -> None:
    app.state.ears, app.state.last_voice = Ears(), {}
    templates.env.globals["own_ears"] = lambda: app.state.ears.ready
    calls: dict = defaultdict(deque)

    def signed_in(request: Request, conn) -> dict:
        _, user = h.require_user(request, conn)
        if not app.state.ears.ready:
            raise ServiceError(404, "The voice check isn't set up on this server.")
        return user

    def limit(user) -> None:
        seen, now = calls[str(user["id"])], time.monotonic()
        while seen and now - seen[0] > WINDOW:
            seen.popleft()
        if len(seen) >= MAX_CALLS:
            raise ServiceError(429, "That's a lot of talking. Give me a short break.")
        seen.append(now)

    async def sounds(form: dict, n: int) -> list[bytes]:
        out = []
        for i in range(1, n + 1):
            file = form.get(f"sound{i}")
            data = b""
            if hasattr(file, "read"):
                data = await file.read(MAX_BYTES + 1)
                await file.close()
            if not data or len(data) > MAX_BYTES:
                raise ServiceError(400, "I didn't get the recording, or it was too long.")
            out.append(data)
        return out

    @app.get("/my-voice", response_class=HTMLResponse, include_in_schema=False)
    def page(request: Request):
        with tx(request) as conn:
            user = signed_in(request, conn)
            mine = known(conn, user["id"])
            since = query(conn, "SELECT lang, times FROM core.voice_learned WHERE user_id = %s ORDER BY times DESC", (user["id"],))
        return h.render(request, "my_voice.html", user=user, known=bool(mine), sentences=SENTENCES,
                        since=[(languages.LANGUAGES[r["lang"]][0], r["times"]) for r in since if r["lang"] in languages.LANGUAGES])

    @app.post("/my-voice/forget-learned", include_in_schema=False)
    async def forget_learned(request: Request):
        await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)
            execute(conn, "DELETE FROM core.voice_learned WHERE user_id = %s", (user["id"],))
        return h.redirect("/my-voice")

    @app.post("/api/talk/mine", include_in_schema=False)
    async def that_was_me(request: Request):
        """They say that the voice I just left aside was theirs."""
        await h.read_form(request)
        with tx(request) as conn:
            user = signed_in(request, conn)
            at, lang, numbers, seconds = app.state.last_voice.pop(str(user["id"]), (0, "", None, 0))
            return {"learned": numbers is not None and time.monotonic() - at < REMEMBER and grow(conn, user["id"], lang, numbers, seconds, told=True)}

    @app.post("/my-voice/learn", include_in_schema=False)
    async def learn(request: Request):
        form = await h.read_form(request)
        with tx(request) as conn:
            limit(signed_in(request, conn))
        numbers = await run_in_threadpool(app.state.ears.learn, await sounds(form, len(SENTENCES)))
        with tx(request) as conn:
            user = signed_in(request, conn)
            execute(conn, """INSERT INTO core.voice_prints (user_id, model, numbers) VALUES (%s, %s, %s)
                             ON CONFLICT (user_id) DO UPDATE SET model = EXCLUDED.model, numbers = EXCLUDED.numbers, created_at = now()""",
                    (user["id"], MODEL, numbers))
            execute(conn, "DELETE FROM core.voice_learned WHERE user_id = %s", (user["id"],))
            acc.log_activity(conn, "voice_learned", user=user, client=client(request))
        return {"known": True}

    @app.post("/my-voice/forget", include_in_schema=False)
    async def forget(request: Request):
        await h.read_form(request)
        with tx(request) as conn:
            _, user = h.require_user(request, conn)   # always possible, also when the check is no longer set up
            execute(conn, "DELETE FROM core.voice_prints WHERE user_id = %s", (user["id"],))
            acc.log_activity(conn, "voice_forgotten", user=user, client=client(request))
        return h.redirect("/my-voice" if app.state.ears.ready else "/dashboard")

    @app.post("/api/talk/who", include_in_schema=False)
    async def who(request: Request):
        form = await h.read_form(request)
        with tx(request) as conn:
            user = signed_in(request, conn)
            limit(user)
            lang = languages.known(form.get("lang"))
            mine = known(conn, user["id"], lang)
        if not mine:
            raise ServiceError(404, "I don't know your voice yet.")
        data = (await sounds(form, 1))[0]
        return {"who": await run_in_threadpool(lambda: notice(app, user, mine, *read_wav(data), lang))}
