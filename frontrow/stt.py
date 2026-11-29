"""Pluggable speech-to-text worker: local faster-whisper ($0), Groq (~$0.04/h), or Soniox (~$0.12/h)."""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import queue
import re
import socket
import ssl
import struct
import threading
import time
import unicodedata
import urllib.request
import uuid
import wave
from pathlib import Path

from frontrow import env

log = logging.getLogger("frontrow.stt")

DEFAULT_GLOSSARIES = {
    "linear": "transpose matrix, singular values, eigenvalues, eigenvectors, kernel, image, orthonormal, positive semidefinite, rank, subspace",
    "algebra": "transpose matrix, singular values, eigenvalues, eigenvectors, kernel, image, orthonormal, positive semidefinite, rank, subspace",
    "calculus": "limit, continuity, partial derivative, gradient, Jacobian, improper integral, Taylor series, Stokes theorem",
    "probab": "random variable, conditional expectation, variance, covariance, normal distribution, Bayes, central limit theorem, Markov chain",
    "ml": "backpropagation, gradient descent, transformer, attention head, cross-entropy, regularization, embedding, fine-tuning",
    "systems": "latency, throughput, mutex, deadlock, ring buffer, WebSocket, backpressure, concurrency, file descriptor",
}

HALLUCINATIONS = re.compile(
    r"(amara\.org|subtitles by|subscribe|thanks for watching|"
    r"subt[ií]tulos (realizados )?por|suscr[ií]bete|gracias por ver el video|"
    r"^\W*(thank you|thanks|gracias|m[uú]sica|music)\W*$)",
    re.I,
)


def _norm_key(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()


def load_glossaries(path: str | None = None) -> dict[str, str]:
    table = dict(DEFAULT_GLOSSARIES)
    target = (path if path is not None else env("FRONTROW_GLOSSARIES", "LIVE_EARS_GLOSSARIES")).strip()
    if target and Path(target).is_file():
        try:
            extra = json.loads(Path(target).read_text(encoding="utf-8"))
            if isinstance(extra, dict):
                for k, v in extra.items():
                    if isinstance(k, str) and isinstance(v, str) and v.strip():
                        table[_norm_key(k)] = v.strip()
        except (OSError, ValueError):
            log.warning("could not read FRONTROW_GLOSSARIES at %s", target)
    return table


def glossary_for(title: str, glossaries_path: str | None = None) -> str:
    key = _norm_key(title or "")
    if not key:
        return ""
    table = load_glossaries(glossaries_path)
    seen: list[str] = []
    for pattern, terms in table.items():
        if pattern and pattern in key and terms not in seen:
            seen.append(terms)
    return "; ".join(seen)


def build_prompt(title: str, previous_phrases: list[dict], max_chars: int = 400,
                 glossaries_path: str | None = None) -> str:
    clean_t = (title or "").strip()
    gloss = glossary_for(clean_t, glossaries_path=glossaries_path)
    base = f"{clean_t}. Terms: {gloss}" if (clean_t and gloss) else (gloss or clean_t)
    if len(base) >= max_chars:
        return base[:max_chars]
    tail = " ".join(str(p.get("x", "")).strip() for p in previous_phrases[-3:] if p.get("x")).strip()
    if not tail:
        return base
    space = max_chars - len(base) - (2 if base else 0)
    if space <= 10:
        return base
    return f"{base}. {tail[-space:]}" if base else tail[-space:]


def wav_from_pcm(pcm: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def pcm_from_wav(body: bytes) -> bytes:
    with wave.open(io.BytesIO(body)) as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != 16000:
            raise ValueError("expected mono 16-bit 16 kHz WAV")
        return w.readframes(w.getnframes())


def build_groq_multipart(wav_bytes: bytes, prompt: str, model: str, lang: str = "en") -> tuple[bytes, str]:
    boundary = f"----frontrow-{uuid.uuid4().hex}"
    parts: list[bytes] = []

    def field(name: str, value: str) -> None:
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8")
        )

    field("model", model)
    if lang and lang.lower() != "auto":
        field("language", lang)
    field("response_format", "verbose_json")
    if prompt:
        field("prompt", prompt)
    parts.append(
        (
            f'--{boundary}\r\n'
            'Content-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode("utf-8")
        + wav_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def read_secret(env_var: str, primary_file_var: str, legacy_file_var: str, default_key_name: str) -> str:
    direct = os.environ.get(env_var, "").strip()
    if direct:
        return direct
    fpath = env(primary_file_var, legacy_file_var)
    if not fpath:
        return ""
    p = Path(fpath)
    if not p.is_file():
        return ""
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if "=" in s:
            k, v = s.split("=", 1)
            if k.strip() == default_key_name:
                return v.strip().strip("\"'")
            continue
        return s
    return ""


def ws_client_frame(opcode: int, data: bytes) -> bytes:
    length = len(data)
    mask = os.urandom(4)
    if length < 126:
        hdr = struct.pack(">BB", 0x80 | opcode, 0x80 | length)
    elif length < 65536:
        hdr = struct.pack(">BBH", 0x80 | opcode, 0x80 | 126, length)
    else:
        hdr = struct.pack(">BBQ", 0x80 | opcode, 0x80 | 127, length)
    n = len(data)
    key = int.from_bytes((mask * (n // 4 + 1))[:n], "big") if n else 0
    masked = (int.from_bytes(data, "big") ^ key).to_bytes(n, "big") if n else b""
    return hdr + mask + masked


def ws_client_read(rfile, sock=None) -> tuple[int, bytes]:
    opcode, parts = None, []
    while True:
        hdr = rfile.read(2)
        if len(hdr) < 2:
            raise EOFError("websocket closed")
        fin, op = hdr[0] & 0x80, hdr[0] & 0x0F
        length = hdr[1] & 0x7F
        if length == 126:
            length = struct.unpack(">H", rfile.read(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", rfile.read(8))[0]
        if hdr[1] & 0x80:
            mask = rfile.read(4)
            data = rfile.read(length)
            n = len(data)
            key = int.from_bytes((mask * (n // 4 + 1))[:n], "big") if n else 0
            data = (int.from_bytes(data, "big") ^ key).to_bytes(n, "big") if n else b""
        else:
            data = rfile.read(length)
        if len(data) < length:
            raise EOFError("incomplete websocket frame")
        if op == 0x8:
            return 0x8, data
        if op == 0x9:
            if sock is not None:
                sock.sendall(ws_client_frame(0xA, data))
            continue
        if op == 0xA:
            continue
        if op != 0x0:
            opcode = op
        parts.append(data)
        if fin:
            return opcode or 0x1, b"".join(parts)


def soniox_text_from_tokens(tokens: list[dict]) -> str:
    if not tokens:
        return ""
    speakers = {tok.get("speaker") for tok in tokens if tok.get("speaker") is not None}
    multi = len(speakers) > 1
    parts: list[str] = []
    current_spk = None
    for tok in tokens:
        txt = str(tok.get("text") or "")
        if not txt or txt == "<end>":
            continue
        spk = tok.get("speaker")
        if multi and spk is not None and spk != current_spk:
            current_spk = spk
            prefix = f"\n[S{spk}] " if parts else f"[S{spk}] "
            parts.append(prefix + txt.lstrip())
        else:
            parts.append(txt)
    return "".join(parts).strip()


def soniox_text_from_events(events: list[dict]) -> str:
    final_tokens: list[dict] = []
    for ev in events:
        if ev.get("error_code") or ev.get("error_message"):
            raise RuntimeError(f"soniox error: {ev.get('error_message') or ev.get('error_code')}")
        for tok in ev.get("tokens") or []:
            if isinstance(tok, dict) and tok.get("is_final", True):
                final_tokens.append(tok)
    return soniox_text_from_tokens(final_tokens)


class Transcriber:
    """Background chunk worker; audio lives strictly in RAM and never touches disk."""

    def __init__(self, store, stream_manager=None, backend: str | None = None, lang: str | None = None):
        self.store = store
        self.stream_manager = stream_manager
        chosen = (backend or env("FRONTROW_STT", "LIVE_EARS_STT", "local")).strip().lower()
        self.backend = "local" if chosen in ("", "whisper", "local") else chosen
        self.lang = (lang or env("FRONTROW_LANG", "LIVE_EARS_LANG", "en")).strip() or "en"
        self.model_name = env("FRONTROW_WHISPER_MODEL", "LIVE_EARS_WHISPER_MODEL", "small")
        self.threads = int(env("FRONTROW_THREADS", "LIVE_EARS_THREADS", "4"))
        self.unload_after_s = int(env("FRONTROW_UNLOAD_AFTER_S", "LIVE_EARS_UNLOAD_AFTER_S", "1200"))
        self.groq_url = env("FRONTROW_GROQ_URL", "LIVE_EARS_GROQ_URL", "https://api.groq.com/openai/v1/audio/transcriptions")
        self.groq_model = env("FRONTROW_GROQ_MODEL", "LIVE_EARS_GROQ_MODEL", "whisper-large-v3-turbo")
        self.soniox_host = env("FRONTROW_SONIOX_HOST", "LIVE_EARS_SONIOX_HOST", "stt-rt.soniox.com")
        self.soniox_path = env("FRONTROW_SONIOX_PATH", "LIVE_EARS_SONIOX_PATH", "/transcribe-websocket")
        self.soniox_model = env("FRONTROW_SONIOX_MODEL", "LIVE_EARS_SONIOX_MODEL", "stt-rt-v6")

        self.queue: queue.Queue = queue.Queue()
        self.model = None
        self.last_used = 0.0
        self.metrics: list[dict] = []
        self._thread = threading.Thread(target=self._loop, daemon=True, name="stt-worker")
        self._thread.start()

    def enqueue(self, ident: str, start: float, pcm: bytes, fallback: dict | None = None,
                speaker: str | None = None) -> int:
        self.queue.put((ident, start, pcm, time.time(), fallback, speaker))
        return self.queue.qsize()

    def _load_local(self):
        if self.model is None:
            from faster_whisper import WhisperModel

            t0 = time.time()
            self.model = WhisperModel(self.model_name, device="cpu", compute_type="int8", cpu_threads=self.threads)
            log.info("loaded faster-whisper model=%s in %.1fs", self.model_name, time.time() - t0)
        self.last_used = time.time()
        return self.model

    def _loop(self) -> None:
        while True:
            try:
                item = self.queue.get(timeout=60)
            except queue.Empty:
                if self.model is not None and time.time() - self.last_used > self.unload_after_s:
                    self.model = None
                    log.info("unloaded idle whisper model")
                continue
            try:
                self._transcribe(*item)
            except Exception:  # noqa: BLE001
                log.exception("chunk transcription failed")

    def _transcribe(self, ident: str, start: float, pcm: bytes, arrived: float,
                    fallback: dict | None = None, speaker: str | None = None) -> None:
        try:
            if self.backend == "groq":
                try:
                    self._groq(ident, start, pcm, arrived, fallback, speaker)
                    return
                except Exception:  # noqa: BLE001
                    log.warning("groq unavailable or failed; falling back to local whisper")
            elif self.backend == "soniox":
                try:
                    self._soniox(ident, start, pcm, arrived, fallback, speaker)
                    return
                except Exception:  # noqa: BLE001
                    log.warning("soniox unavailable or failed; falling back to local whisper")
            self._local(ident, start, pcm, arrived, fallback, speaker)
        except Exception:
            if fallback and fallback.get("x"):
                self.store.append(ident, [fallback])
            raise
        finally:
            if fallback is not None and self.stream_manager is not None:
                self.stream_manager.confirm(ident, fallback)

    def _record(self, ident: str, duration: float, t0: float, arrived: float,
                start: float, phrases: list[dict], fallback: dict | None, mode: str,
                speaker: str | None = None) -> None:
        if not phrases and fallback and len(fallback["x"].split()) >= 3:
            phrases = [fallback]
        if speaker:
            for p in phrases:
                p.setdefault("h", speaker)
        self.store.append(ident, phrases)
        done = time.time()
        self.metrics = (self.metrics + [{
            "audio_s": round(duration, 1),
            "proc_s": round(done - t0, 2),
            "wait_s": round(t0 - arrived, 2),
            "lag_s": round(done - (start + duration), 2),
            "phrases": len(phrases),
        }])[-20:]
        log.info("%s %.1fs -> %d phrases in %.2fs", mode, duration, len(phrases), done - t0)

    def _groq(self, ident: str, start: float, pcm: bytes, arrived: float,
              fallback: dict | None, speaker: str | None = None) -> None:
        key = read_secret("GROQ_API_KEY", "FRONTROW_GROQ_KEY_FILE", "LIVE_EARS_GROQ_KEY_FILE", "GROQ_API_KEY")
        if not key:
            raise RuntimeError("GROQ_API_KEY not configured")
        meta = self.store.meta(ident)
        prev = self.store.phrases(ident)[-3:]
        prompt = build_prompt(meta["title"], prev)
        body, ctype = build_groq_multipart(wav_from_pcm(pcm), prompt, self.groq_model, self.lang)
        req = urllib.request.Request(
            self.groq_url,
            data=body,
            headers={"Authorization": f"Bearer {key}", "Content-Type": ctype, "User-Agent": "frontrow/0.2"},
            method="POST",
        )
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        duration = len(pcm) / (2 * 16000)
        phrases = []
        segments = data.get("segments")
        if isinstance(segments, list) and segments:
            for seg in segments:
                text = str(seg.get("text") or "").strip()
                if not text or HALLUCINATIONS.search(text):
                    continue
                if float(seg.get("no_speech_prob") or 0.0) > 0.6 and float(seg.get("avg_logprob") or 0.0) < -1.0:
                    continue
                phrases.append({
                    "t": start + float(seg.get("start") or 0.0),
                    "f": start + float(seg.get("end") or duration),
                    "x": text,
                    "m": "groq",
                })
        else:
            text = str(data.get("text") or "").strip()
            if text and not HALLUCINATIONS.search(text):
                phrases.append({"t": start, "f": start + duration, "x": text, "m": "groq"})
        self._record(ident, duration, t0, arrived, start, phrases, fallback, "groq", speaker)

    def _soniox(self, ident: str, start: float, pcm: bytes, arrived: float,
                fallback: dict | None, speaker: str | None = None) -> None:
        key = read_secret("SONIOX_API_KEY", "FRONTROW_SONIOX_ENV_FILE", "LIVE_EARS_SONIOX_ENV_FILE", "SONIOX_API_KEY")
        if not key:
            raise RuntimeError("SONIOX_API_KEY not configured")
        meta = self.store.meta(ident)
        prev = self.store.phrases(ident)[-3:]
        context = build_prompt(meta["title"], prev)
        terms = [t.strip() for t in re.split(r"[,;]", glossary_for(meta["title"])) if t.strip()][:100]
        langs = [x.strip() for x in env("FRONTROW_SONIOX_LANGS", "LIVE_EARS_SONIOX_LANGS", "en,es").split(",") if x.strip()]
        cfg: dict[str, object] = {
            "api_key": key,
            "model": self.soniox_model,
            "audio_format": "pcm_s16le",
            "sample_rate": 16000,
            "num_channels": 1,
            "language_hints": langs or ["en"],
            "enable_speaker_diarization": True,
        }
        ctx: dict[str, object] = {}
        if terms:
            ctx["terms"] = terms
        if context:
            ctx["text"] = context
        if ctx:
            cfg["context"] = ctx

        t0 = time.time()
        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        raw = socket.create_connection((self.soniox_host, 443), timeout=10)
        sock = ssl.create_default_context().wrap_socket(raw, server_hostname=self.soniox_host)
        try:
            hand = (
                f"GET {self.soniox_path} HTTP/1.1\r\n"
                f"Host: {self.soniox_host}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            )
            sock.sendall(hand.encode("ascii"))
            rfile = sock.makefile("rb")
            status = rfile.readline().decode("latin-1").strip()
            if "101" not in status:
                raise RuntimeError(f"soniox handshake failed: {status}")
            while rfile.readline().strip():
                pass
            sock.sendall(ws_client_frame(0x1, json.dumps(cfg).encode("utf-8")))
            for pos in range(0, len(pcm), 32768):
                sock.sendall(ws_client_frame(0x2, pcm[pos:pos + 32768]))
            sock.sendall(ws_client_frame(0x1, b""))

            events: list[dict] = []
            while True:
                try:
                    op, payload = ws_client_read(rfile, sock=sock)
                except EOFError:
                    break
                if op == 0x8:
                    break
                if op == 0x1 and payload:
                    ev = json.loads(payload.decode("utf-8"))
                    events.append(ev)
                    if ev.get("finished"):
                        break
        finally:
            try:
                sock.close()
            except OSError:
                pass

        duration = len(pcm) / (2 * 16000)
        text = soniox_text_from_events(events)
        phrases = []
        if text and not HALLUCINATIONS.search(text):
            phrases.append({"t": start, "f": start + duration, "x": text, "m": "soniox"})
        self._record(ident, duration, t0, arrived, start, phrases, fallback, "soniox", speaker)

    def _local(self, ident: str, start: float, pcm: bytes, arrived: float,
               fallback: dict | None, speaker: str | None = None) -> None:
        import numpy as np

        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        meta = self.store.meta(ident)
        prev = self.store.phrases(ident)[-3:]
        prompt = build_prompt(meta["title"], prev)
        lang_arg = None if self.lang.lower() == "auto" else self.lang
        t0 = time.time()
        segments, _ = self._load_local().transcribe(
            audio,
            language=lang_arg,
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
            initial_prompt=prompt,
        )
        phrases = []
        for seg in segments:
            text = seg.text.strip()
            if not text or HALLUCINATIONS.search(text):
                continue
            if seg.no_speech_prob > 0.6 and seg.avg_logprob < -1.0:
                continue
            phrases.append({"t": start + seg.start, "f": start + seg.end, "x": text, "m": "whisper"})
        self._record(ident, len(audio) / 16000, t0, arrived, start, phrases, fallback, "local", speaker)
