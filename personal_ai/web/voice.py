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
# English. Only voices whose recordings are in the public domain, so they can be used commercially: name -> (folder, sha256 of the model)
VOICES = {
    "en_US-kristin-medium": ("en/en_US/kristin/medium", "5849957f929cbf720c258f8458692d6103fff2f0e3d3b19c8259474bb06a18d4"),
    "en_US-ljspeech-high": ("en/en_US/ljspeech/high", "5d4f08ba6a2a48c44592eed3ce56bf85e9de3dd4e20df90541ae68a8310c029a"),
    "en_GB-cori-high": ("en/en_GB/cori/high", "470b4dd634c98f8a4850d7626ffc3dfc90774628eeef6605a6dd8f88f30a5903"),
}
# The other languages of the conversation: language -> (voice, which of its speakers). All may be used commercially; CREDITS says by whom
# they were recorded, as their licences ask. The Gujarati, Marathi and Tamil files hold several speakers.
OTHERS = {
    "hi": ("hi_IN-rasa_female-medium", None),
    "gu": ("gu_IN-google-medium", 14),
    "mr": ("mr_IN-google-medium", 1),
    "bn": ("bn_IN-rasa_female-medium", None),
    "ta": ("ta_IN-google-medium", 9),
    "te": ("te_IN-padmavathi-medium", None),
    "es": ("es_ES-sharvard-medium", 1),
    "fr": ("fr_FR-siwis-medium", None),
    "de": ("de_DE-kerstin-medium", None),
}
FILES = {
    "bn_IN-rasa_female-medium": ("bn/bn_IN/rasa_female/medium", "d6e3cf7b7ae66e0302a35741a96ab3e20d92b9ed2e2c1eae868c79e42a844a99"),
    "de_DE-kerstin-medium": ("de/de_DE/kerstin/medium", "c56d70475fb99248a20e60dafbcd107475e60d7e01deec18ba65201d288d015d"),
    "es_ES-sharvard-medium": ("es/es_ES/sharvard/medium", "234dc4cf0fdb53ccb76b9b2c4d7ef1330364762674c1b78c1b62d8608c528a54"),
    "fr_FR-siwis-medium": ("fr/fr_FR/siwis/medium", "b1d946fd68d0347155fa59bce0a018924abbef3c1561181db45ca463d83963ef"),
    "gu_IN-google-medium": ("gu/gu_IN/google/medium", "3286099de6e8850145f4a0fc8e4b294b7f3120af77e756e4fa71b4329bbb04d7"),
    "hi_IN-rasa_female-medium": ("hi/hi_IN/rasa_female/medium", "f382df5e397ec90d051731e5eb96c3489a5b0485c45e719b947007d50fb76f55"),
    "mr_IN-google-medium": ("mr/mr_IN/google/medium", "c6a6e32a2e0791e0651a2df6758c46d06f1edf7c7041a0c2671657836343ccf0"),
    "ta_IN-google-medium": ("ta/ta_IN/google/medium", "1a2c7e0e2aa79dc5992dd4c09a49e780d6604faa71b9e2219d0ea863c760f523"),
    "te_IN-padmavathi-medium": ("te/te_IN/padmavathi/medium", "414aa5960d91ceb6e45bbdf8c27fdc71af09f205130d7be4e99470f3c2cfa57d"),
}
CREDITS = """Spoken by Piper voices. Hindi and Bengali: Rasa, AI4Bharat (CC BY 4.0). Gujarati, Marathi and Tamil: Google, OpenSLR 78, 64 and 65 (CC BY-SA 4.0). \
Telugu: IndicVoices-R, AI4Bharat (CC BY 4.0). Spanish: Sharvard, University of Edinburgh (CC BY 3.0). French: SIWIS, University of Edinburgh (CC BY 4.0). \
German: Kerstin (public domain)."""
DEGREES = {"en": "degrees", "hi": "डिग्री", "gu": "ડિગ્રી", "mr": "अंश", "bn": "ডিগ্রি", "ta": "டிகிரி", "te": "డిగ్రీలు", "es": "grados", "fr": "degrés", "de": "Grad"}
LOADED = 2          # voices of other languages kept in memory at once
MAX_CHARS, MAX_CALLS, WINDOW = 600, 300, 600   # per request; per person in 10 minutes


def for_ears(text: str, lang: str = "en") -> str:
    """Small changes that make a sentence sound the way people say it."""
    text = re.sub(r"\s*[—–]\s*", ", ", text)
    text = re.sub(r"(-?\d+)\s*°\s*C\b", rf"\1 {DEGREES[lang]}", text)
    text = re.sub(r"(-?\d+)\s*°\s*F?", rf"\1 {DEGREES[lang]}", text)
    if lang != "en":
        return " ".join(text.split())
    text = re.sub(r"\bkm/h\b", "kilometres an hour", text)
    text = re.sub(r"\b0?(\d{1,2}):00\b", r"\1 o'clock", text) if not re.search(r":00\s*[ap]\.?m", text, re.I) else re.sub(r":00(\s*[ap])", r"\1", text)
    return " ".join(text.split())


class Speaker:
    def __init__(self, name: str, folder: Path = FOLDER):
        self.path = folder / f"{name}.onnx" if name in VOICES else None
        self.folder = folder
        self._voice, self._lock, self._said, self._others = None, threading.Lock(), OrderedDict(), OrderedDict()

    @property
    def ready(self) -> bool:
        return self._there(self.path)

    @staticmethod
    def _there(path: Path | None) -> bool:
        return bool(path and path.exists() and path.with_suffix(".onnx.json").exists() and importlib.util.find_spec("piper_tts"))

    def languages(self) -> list[str]:
        """The languages this server can speak."""
        return ["en"] * self.ready + [c for c, (name, _) in OTHERS.items() if self._there(self.folder / f"{name}.onnx")]

    def warm_up(self) -> None:
        """Load the voice in the background, so the first answer isn't late."""
        if self.ready and self._voice is None:
            threading.Thread(target=self._try_warm, name="voice", daemon=True).start()

    def _try_warm(self) -> None:
        try:
            self.say("Hello.")
        except Exception:
            log.exception("the voice could not be loaded")

    def _load(self, lang: str):
        """(the voice, which speaker). Voices of other languages are loaded when they are first needed."""
        from piper_tts import PiperVoice
        if lang == "en":
            if self._voice is None:
                self._voice = PiperVoice.load(str(self.path))
            return self._voice, None
        name, speaker = OTHERS[lang]
        if lang not in self._others:
            self._others[lang] = PiperVoice.load(str(self.folder / f"{name}.onnx"))
            while len(self._others) > LOADED:
                self._others.popitem(last=False)
        self._others.move_to_end(lang)
        return self._others[lang], speaker

    def say(self, text: str, lang: str = "en") -> bytes:
        """A WAV file. One at a time: two together would both be late."""
        text = for_ears(text, lang)
        key = hashlib.sha256(f"{lang} {text}".encode()).digest()
        with self._lock:
            if key in self._said:
                self._said.move_to_end(key)
                return self._said[key]
            from piper_tts import SynthesisConfig
            voice, speaker = self._load(lang)
            out = io.BytesIO()
            with wave.open(out, "wb") as w:  # a little slower and livelier than the default
                voice.synthesize_wav(text, w, syn_config=SynthesisConfig(speaker_id=speaker, length_scale=1.04, noise_scale=0.7, noise_w_scale=0.9))
            self._said[key] = out.getvalue()
            while len(self._said) > 24:      # short-lived, in memory only
                self._said.popitem(last=False)
            return self._said[key]


def download(name: str, folder: Path = FOLDER) -> Path:
    where, digest = {**VOICES, **FILES}[name]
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
    templates.env.globals["own_voice"] = lambda: " ".join(app.state.speaker.languages())
    templates.env.globals["voice_credits"] = CREDITS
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
            lang = str(form.get("lang") or "en")
            if lang not in app.state.speaker.languages():
                raise ServiceError(404, "The voice isn't set up on this server.")
            return app.state.speaker.say(text, lang)
        return Response(await run_in_threadpool(make), media_type="audio/wav")
    speaker.warm_up() if app.state.settings.voice_warm_up else None
