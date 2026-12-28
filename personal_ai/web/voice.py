"""The assistant's spoken voice: a neural voice (Piper) that runs on this server, so nothing said goes to a voice company.

Optional. Without the package or a voice file the browser's own voice is used. To set it up:
    pip install -r requirements-voice.txt && python -m personal_ai.cli voice-setup
Voices live in models/voice/. VOICE_NAME picks one. Piper is GPL-3.0: fine to run, but check its terms before handing a
copy of this app with Piper inside to somebody else.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import logging
import re
import threading
import time
import urllib.request
import wave
from collections import OrderedDict, defaultdict, deque
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from .runtime import tx
from .services import ServiceError

log = logging.getLogger("personal_ai.web")
FOLDER = Path(__file__).resolve().parents[2] / "models" / "voice"
SOURCE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
# Only voices whose recordings are in the public domain, so they can be used commercially: name -> (folder, sha256 of the model)
VOICES = {
    "en_US-kristin-medium": ("en/en_US/kristin/medium", "5849957f929cbf720c258f8458692d6103fff2f0e3d3b19c8259474bb06a18d4"),
    "en_US-ljspeech-high": ("en/en_US/ljspeech/high", "5d4f08ba6a2a48c44592eed3ce56bf85e9de3dd4e20df90541ae68a8310c029a"),
    "en_GB-cori-high": ("en/en_GB/cori/high", "470b4dd634c98f8a4850d7626ffc3dfc90774628eeef6605a6dd8f88f30a5903"),
}
MAX_CHARS, MAX_CALLS, WINDOW = 600, 300, 600   # per request; per person in 10 minutes


def for_ears(text: str) -> str:
    """Small changes that make a sentence sound the way people say it."""
    text = re.sub(r"\s*[—–]\s*", ", ", text)
    text = re.sub(r"(-?\d+)\s*°\s*C\b", r"\1 degrees", text)
    text = re.sub(r"(-?\d+)\s*°\s*F?", r"\1 degrees", text)
    text = re.sub(r"\bkm/h\b", "kilometres an hour", text)
    text = re.sub(r"\b0?(\d{1,2}):00\b", r"\1 o'clock", text) if not re.search(r":00\s*[ap]\.?m", text, re.I) else re.sub(r":00(\s*[ap])", r"\1", text)
    return " ".join(text.split())


class Speaker:
    def __init__(self, name: str, folder: Path = FOLDER):
        self.path = folder / f"{name}.onnx" if name in VOICES else None
        self._voice, self._lock, self._said = None, threading.Lock(), OrderedDict()

    @property
    def ready(self) -> bool:
        return bool(self.path and self.path.exists() and self.path.with_suffix(".onnx.json").exists()
                    and importlib.util.find_spec("piper_tts"))

    def warm_up(self) -> None:
        """Load the voice in the background, so the first answer isn't late."""
        if self.ready and self._voice is None:
            threading.Thread(target=self._try_warm, name="voice", daemon=True).start()

    def _try_warm(self) -> None:
        try:
            self.say("Hello.")
        except Exception:
            log.exception("the voice could not be loaded")

    def say(self, text: str) -> bytes:
        """A WAV file. One at a time: two together would both be late."""
        text = for_ears(text)
        key = hashlib.sha256(text.encode()).digest()
        with self._lock:
            if key in self._said:
                self._said.move_to_end(key)
                return self._said[key]
            from piper_tts import PiperVoice, SynthesisConfig
            if self._voice is None:
                self._voice = PiperVoice.load(str(self.path))
            out = io.BytesIO()
            with wave.open(out, "wb") as w:  # a little slower and livelier than the default
                self._voice.synthesize_wav(text, w, syn_config=SynthesisConfig(length_scale=1.04, noise_scale=0.7, noise_w_scale=0.9))
            self._said[key] = out.getvalue()
            while len(self._said) > 24:      # short-lived, in memory only
                self._said.popitem(last=False)
            return self._said[key]


def download(name: str, folder: Path = FOLDER) -> Path:
    where, digest = VOICES[name]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{name}.onnx"
    for file in (f"{name}.onnx.json", f"{name}.onnx"):
        part = folder / (file + ".part")
        seen = hashlib.sha256()
        with urllib.request.urlopen(f"{SOURCE}/{where}/{file}", timeout=60) as r, part.open("wb") as f:
            while block := r.read(1 << 20):
                f.write(block)
                seen.update(block)
        if file.endswith(".onnx") and seen.hexdigest() != digest:
            part.unlink()
            raise RuntimeError("The voice file isn't the one expected, so it was thrown away.")
        part.replace(folder / file)
    return target


def register(app: FastAPI, templates, h: SimpleNamespace) -> None:
    speaker = app.state.speaker = Speaker(app.state.settings.voice_name)
    templates.env.globals["own_voice"] = lambda: app.state.speaker.ready
    calls: dict = defaultdict(deque)

    @app.post("/api/talk/voice", include_in_schema=False)
    async def voice(request: Request):
        form = await h.read_form(request)

        def make() -> bytes:
            with tx(request) as conn:
                _, user = h.require_user(request, conn)
            seen, now = calls[str(user["id"])], time.monotonic()
            while seen and now - seen[0] > WINDOW:
                seen.popleft()
            if len(seen) >= MAX_CALLS:
                raise ServiceError(429, "That's a lot of talking. Give me a short break.")
            seen.append(now)
            text = " ".join(str(form.get("text") or "").split())
            if not text or len(text) > MAX_CHARS:
                raise ServiceError(400, "Send between 1 and 600 characters.")
            if not app.state.speaker.ready:
                raise ServiceError(404, "The voice isn't set up on this server.")
            return app.state.speaker.say(text)
        return Response(await run_in_threadpool(make), media_type="audio/wav")
    speaker.warm_up() if app.state.settings.voice_warm_up else None
