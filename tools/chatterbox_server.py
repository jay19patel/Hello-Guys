"""Chatterbox (open source, MIT) as a small local server for Creative Studio voiceovers. Run it on the Mac itself, not in
Docker, with the Chatterbox virtualenv's python: it then uses the Mac's GPU (MPS) and keeps the model loaded between
videos. The worker in Docker reaches it at http://host.docker.internal:8765 (AI settings → Voice → Chatterbox URL).

    <chatterbox-venv>/bin/python tools/chatterbox_server.py [--host 0.0.0.0] [--port 8765]

POST /speak {"lines": [...], "lang": "en", "take": 0, "ref": "<base64 WAV>", "exaggeration": 0.4, "cfg_weight": 0.5}
  -> {"wavs": [base64 24 kHz mono 16-bit WAV, one per line]}
"ref" is a 10-20 s recording of the voice to clone (a "My voice" from Creative Studio); without it Chatterbox's own
voice speaks. Every line of a take uses the same seed and calm settings, so the voice keeps one tone and pace across the
script; "take" changes the seed when a sentence is said again. Adapted from YTStudio's tools/chatterbox_server.py.
"""

import argparse
import base64
import hashlib
import io
import json
import logging
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import torch
import torchaudio

p = argparse.ArgumentParser()
p.add_argument("--host", default="127.0.0.1")  # 127.0.0.1 is enough for Docker Desktop's host.docker.internal
p.add_argument("--port", type=int, default=8765)
a = p.parse_args()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
_load = torch.load
torch.load = lambda *args, **kw: _load(*args, **{**kw, "map_location": torch.device(device)})  # saved for CUDA

from chatterbox.mtl_tts import ChatterboxMultilingualTTS  # noqa: E402

model = ChatterboxMultilingualTTS.from_pretrained(device=device)
DEFAULT_CONDS = model.conds
STYLE = {"exaggeration": 0.4, "cfg_weight": 0.5}  # calm, even narration: more exaggeration swings the tone line to line
SEED = 1234
CACHE = Path.home() / ".cache" / "hello-guys-chatterbox"  # finished sentences: a re-render re-says only what changed
CACHE.mkdir(parents=True, exist_ok=True)
VOICES: dict[str, object] = {}  # sha of a reference recording -> its prepared conditionals
TOKENS_PER_S = 25  # Chatterbox's speech tokens
LIMIT_VERSION = 2
cap = {"tokens": 1000}
_inference = model.t3.inference


def _capped(*args, **kw):  # generate() always allows 1000 tokens (40 s): a take that never stops costs minutes of GPU
    return _inference(*args, **{**kw, "max_new_tokens": min(kw.get("max_new_tokens") or 1000, cap["tokens"])})


model.t3.inference = _capped
logging.info("Chatterbox ready on %s, listening on http://%s:%d", device, a.host, a.port)


def use_voice(ref: bytes, exaggeration: float) -> str:
    """Make `ref` (a WAV) the speaking voice; returns its id. Prepared once per recording and exaggeration."""
    if not ref:
        model.conds = DEFAULT_CONDS
        return ""
    vid = hashlib.sha256(ref + str(exaggeration).encode()).hexdigest()[:16]
    if vid not in VOICES:
        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            f.write(ref)
            f.flush()
            model.prepare_conditionals(f.name, exaggeration=exaggeration)
        VOICES[vid] = model.conds
        logging.info("new voice %s prepared", vid)
    model.conds = VOICES[vid]
    return vid


def say(text: str, lang: str, take: int, style: dict) -> torch.Tensor:
    """One sentence. Chatterbox sometimes rambles or repeats after the words (a known failure): a take far longer than
    the text needs is made again, cooler, and the shortest take is kept."""
    limit = 2.5 + len(text) / 5  # seconds; calm narration runs 4-5 characters a second, babble twice that
    best: tuple[torch.Tensor, float] | None = None
    cap["tokens"] = int(TOKENS_PER_S * limit * 1.3)
    for temperature in (0.6, 0.5, 0.4):
        torch.manual_seed(SEED + take)
        wav = model.generate(text, language_id=lang, temperature=temperature, **style)
        seconds = wav.shape[-1] / model.sr
        if best is None or seconds < best[1]:
            best = (wav, seconds)
        if seconds <= limit:
            break
        logging.warning("%.1f s for %d characters (limit %.1f s): saying it again", seconds, len(text), limit)
    assert best is not None
    return best[0]


class Speak(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # health check
        self._reply(200, {"ok": True, "device": device})

    def do_POST(self) -> None:
        if self.path != "/speak":
            return self._reply(404, {"error": "POST /speak"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            lines, lang = [str(x) for x in body["lines"]], str(body.get("lang", "en"))
            take = int(body.get("take", 0))
            ref = base64.b64decode(body.get("ref") or "")
            style = {k: min(2.0, max(0.0, float(body.get(k, v)))) for k, v in STYLE.items()}
        except (ValueError, KeyError, TypeError) as e:
            return self._reply(400, {"error": f"bad request: {e}"})
        vid = use_voice(ref, style["exaggeration"])
        wavs = []
        for i, text in enumerate(lines):
            key = json.dumps([text, lang, take, SEED, style, vid, LIMIT_VERSION])
            hit = CACHE / f"{hashlib.sha256(key.encode()).hexdigest()}.wav"
            cached = hit.exists()
            if cached:
                raw = hit.read_bytes()
            else:
                buf = io.BytesIO()
                torchaudio.save(buf, say(text, lang, take, style).cpu(), model.sr, format="wav", encoding="PCM_S",
                                bits_per_sample=16)
                raw = buf.getvalue()
                hit.write_bytes(raw)
            wavs.append(base64.b64encode(raw).decode())
            logging.info("line %d/%d %s", i + 1, len(lines), "from cache" if cached else "done")
        self._reply(200, {"wavs": wavs})

    def _reply(self, code: int, data: dict) -> None:
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


HTTPServer((a.host, a.port), Speak).serve_forever()  # one request at a time: the GPU says one script at a time
