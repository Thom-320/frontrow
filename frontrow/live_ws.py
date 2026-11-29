"""Live audio stream handling: RFC 6455 stdlib WebSocket + optional Vosk provisional stream."""
from __future__ import annotations

import array
import base64
import hashlib
import json
import struct
import threading
import time

SAMPLE_RATE = 16000
BYTES_PER_S = SAMPLE_RATE * 2
MAX_UTTERANCE_S = 12.0
GAP_S = 1.0
RESEND_S = 30.0
MAX_MESSAGE = 8 + 5 * BYTES_PER_S
MAX_FRAME = 1 << 20
MAX_FRAGMENTS = 64
VOICE_PEAK = 100
VOICE_MIN_S = 0.3
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key.strip() + WS_GUID).encode()).digest()).decode()


class WSClosed(Exception):
    """Client closed, violated RFC 6455, or socket died."""


def _unmask(data: bytes, mask: bytes) -> bytes:
    n = len(data)
    key = int.from_bytes((mask * (n // 4 + 1))[:n], "big")
    return (int.from_bytes(data, "big") ^ key).to_bytes(n, "big")


def read_message(rfile, limit: int = MAX_MESSAGE, on_ping=None) -> tuple[int, bytes]:
    opcode, parts, total = None, [], 0
    while True:
        hdr = rfile.read(2)
        if len(hdr) < 2:
            raise WSClosed("socket closed")
        fin, op = hdr[0] & 0x80, hdr[0] & 0x0F
        if hdr[0] & 0x70:
            raise WSClosed("reserved bits set")
        masked, length = hdr[1] & 0x80, hdr[1] & 0x7F
        if not masked:
            raise WSClosed("unmasked client frame")
        if length == 126:
            length = struct.unpack(">H", rfile.read(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", rfile.read(8))[0]
        if length > MAX_FRAME or total + length > limit + 1024:
            raise WSClosed("message too large")
        mask = rfile.read(4)
        data = rfile.read(length)
        if len(mask) < 4 or len(data) < length:
            raise WSClosed("truncated frame")
        data = _unmask(data, mask)
        if op not in (0x0, 0x1, 0x2, 0x8, 0x9, 0xA):
            raise WSClosed("reserved opcode")
        if op >= 0x8:
            if not fin or length > 125:
                raise WSClosed("invalid control frame")
            if op == 0x8:
                raise WSClosed("client close")
            if op == 0x9 and on_ping:
                on_ping(data)
            continue
        if op == 0x0:
            if opcode is None:
                raise WSClosed("continuation without start")
        else:
            if opcode is not None:
                raise WSClosed("new message mid-fragment")
            opcode = op
        parts.append(data)
        total += length
        if len(parts) > MAX_FRAGMENTS:
            raise WSClosed("too many fragments")
        if fin:
            return opcode, b"".join(parts)


def encode_frame(opcode: int, data: bytes) -> bytes:
    length = len(data)
    if length < 126:
        hdr = struct.pack(">BB", 0x80 | opcode, length)
    elif length < 65536:
        hdr = struct.pack(">BBH", 0x80 | opcode, 126, length)
    else:
        hdr = struct.pack(">BBQ", 0x80 | opcode, 127, length)
    return hdr + data


def split_audio_message(message: bytes, now: float | None = None) -> tuple[float, bytes]:
    """Binary payload: float64 LE epoch ms + PCM16 LE mono 16 kHz."""
    if len(message) < 10 or len(message) > MAX_MESSAGE or (len(message) - 8) % 2:
        raise ValueError("invalid audio frame size")
    start = struct.unpack("<d", message[:8])[0] / 1000.0
    if start != start or abs((now or time.time()) - start) > 6 * 3600:
        raise ValueError("audio timestamp out of range")
    return start, message[8:]


_vosk_model = None
_vosk_lock = threading.Lock()


def vosk_recognizer(model_path: str):
    global _vosk_model
    from vosk import KaldiRecognizer, Model, SetLogLevel

    with _vosk_lock:
        if _vosk_model is None:
            SetLogLevel(-1)
            _vosk_model = Model(model_path)
    return KaldiRecognizer(_vosk_model, SAMPLE_RATE)


def has_voice(pcm: bytes) -> bool:
    if len(pcm) < VOICE_MIN_S * BYTES_PER_S:
        return False
    samples = array.array("h", pcm[: len(pcm) // 2 * 2])
    return max(map(abs, samples), default=0) >= VOICE_PEAK


class LiveStream:
    """Single session WebSocket audio accumulator feeding provisional words + firm queue."""

    def __init__(self, ident: str, recognizer, enqueue, publish):
        self.ident = ident
        self.rec = recognizer
        self.enqueue = enqueue
        self.publish = publish
        self.buf = bytearray()
        self.start: float | None = None
        self.end: float | None = None
        self.partial = ""
        self.pending: list[dict] = []
        self.lock = threading.Lock()
        self.last_seen = time.time()
        self._published = None

    def receive(self, start: float, pcm: bytes) -> float:
        with self.lock:
            self.last_seen = time.time()
            if self.end is not None:
                if self.end - RESEND_S < start < self.end:
                    overlap = int(round((self.end - start) * SAMPLE_RATE)) * 2
                    if overlap >= len(pcm):
                        return self.end
                    pcm, start = pcm[overlap:], self.end
                elif abs(start - self.end) > GAP_S:
                    self._flush(json.loads(self.rec.FinalResult()).get("text", ""))
                    self.start = start
            if self.start is None or not self.buf:
                self.start = start
            self.buf += pcm
            self.end = start + len(pcm) / BYTES_PER_S
            if self.rec.AcceptWaveform(pcm):
                self._flush(json.loads(self.rec.Result()).get("text", ""))
            elif len(self.buf) >= MAX_UTTERANCE_S * BYTES_PER_S:
                self._flush(json.loads(self.rec.FinalResult()).get("text", ""))
            else:
                self.partial = json.loads(self.rec.PartialResult()).get("partial", "")
            self._publish()
            return self.end

    def finish(self) -> None:
        with self.lock:
            if self.buf:
                self._flush(json.loads(self.rec.FinalResult()).get("text", ""))
                self._publish()

    def confirm(self, fallback: dict) -> None:
        with self.lock:
            self.pending = [p for p in self.pending if p is not fallback]
            self._publish()

    def _flush(self, text: str) -> None:
        pcm, start = bytes(self.buf), self.start
        self.buf.clear()
        self.start, self.partial = self.end, ""
        clean = " ".join(text.split())
        if not pcm or (not clean and not has_voice(pcm)):
            return
        fallback = {"t": round(start, 2), "f": round(self.end, 2), "x": clean, "m": "vosk"}
        self.pending.append(fallback)
        self.enqueue(self.ident, start, pcm, fallback)

    def _publish(self) -> None:
        phrases = [p for p in self.pending if p["x"]]
        if self.partial.strip():
            now = time.time()
            phrases.append({
                "t": round(self.start or now, 2),
                "f": round(self.end or now, 2),
                "x": self.partial.strip(),
                "m": "vosk",
            })
        sig = [(f["t"], f["f"], f["x"]) for f in phrases]
        if sig != self._published:
            self._published = sig
            self.publish(self.ident, phrases)
