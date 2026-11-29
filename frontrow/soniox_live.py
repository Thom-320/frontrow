"""Direct real-time WebSocket stream to Soniox (<0.4 s firm + diarized text, zero Vosk needed)."""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import socket
import ssl
import threading
import time

from frontrow import env
from frontrow.live_ws import BYTES_PER_S, GAP_S, RESEND_S, SAMPLE_RATE
from frontrow.stt import glossary_for, soniox_text_from_tokens, ws_client_frame, ws_client_read

log = logging.getLogger("frontrow.soniox_live")


def _default_connect(host: str, path: str, cfg: dict):
    ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
    raw = socket.create_connection((host, 443), timeout=10)
    sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
    hand = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {ws_key}\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    )
    sock.sendall(hand.encode("ascii"))
    rfile = sock.makefile("rb")
    status = rfile.readline().decode("latin-1").strip()
    if "101" not in status:
        sock.close()
        raise RuntimeError(f"soniox handshake failed: {status}")
    while rfile.readline().strip():
        pass
    sock.sendall(ws_client_frame(0x1, json.dumps(cfg).encode("utf-8")))
    return sock, rfile


class SonioxLiveStream:
    """Streaming WebSocket client directly to Soniox (`enable_endpoint_detection: true`)."""

    def __init__(
        self,
        ident: str,
        store,
        api_key: str,
        host: str = "stt-rt.soniox.com",
        path: str = "/transcribe-websocket",
        model: str = "stt-rt-v6",
        connect_fn=None,
    ):
        self.ident = ident
        self.store = store
        self.api_key = api_key
        self.host = host
        self.path = path
        self.model = model
        self._connect_fn = connect_fn or _default_connect

        self.start: float | None = None
        self.end: float | None = None
        self.partial = ""
        self.pending: list[dict] = []
        self.lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.last_seen = time.time()
        self._closed = False
        self._final_buf: list[dict] = []
        self._utterance_start: float | None = None

        meta = self.store.meta(ident)
        terms = [t.strip() for t in re.split(r"[,;]", glossary_for(meta.get("title", ""))) if t.strip()][:100]
        langs = [x.strip() for x in env("FRONTROW_SONIOX_LANGS", "LIVE_EARS_SONIOX_LANGS", "en,es").split(",") if x.strip()]
        cfg: dict[str, object] = {
            "api_key": self.api_key,
            "model": self.model,
            "audio_format": "pcm_s16le",
            "sample_rate": SAMPLE_RATE,
            "num_channels": 1,
            "language_hints": langs or ["en"],
            "enable_speaker_diarization": True,
            "enable_endpoint_detection": True,
        }
        if terms:
            cfg["context"] = {"terms": terms}

        self.sock, self.rfile = self._connect_fn(self.host, self.path, cfg)
        self._reader = threading.Thread(target=self._read_loop, daemon=True, name=f"soniox-live-{ident[:12]}")
        self._reader.start()

    def receive(self, start: float, pcm: bytes) -> float:
        with self.lock:
            if self._closed:
                raise RuntimeError("soniox stream closed")
            self.last_seen = time.time()
            if self.end is not None and self.end - RESEND_S < start < self.end:
                overlap = int(round((self.end - start) * SAMPLE_RATE)) * 2
                if overlap >= len(pcm):
                    return self.end
                pcm, start = pcm[overlap:], self.end
            elif self.end is not None and abs(start - self.end) > GAP_S:
                self._flush_finals(force=True)
                self.start = start
            if self.start is None:
                self.start = start
            if self._utterance_start is None:
                self._utterance_start = start
            self.end = start + len(pcm) / BYTES_PER_S

        with self.send_lock:
            self.sock.sendall(ws_client_frame(0x2, pcm))
        return self.end

    def confirm(self, fallback: dict) -> None:
        return None

    def finish(self) -> None:
        with self.lock:
            already = self._closed
            self._closed = True
        if not already:
            try:
                with self.send_lock:
                    self.sock.sendall(ws_client_frame(0x1, b""))
            except OSError:
                pass
            self._reader.join(timeout=3.0)
            self._flush_finals(force=True)
            self.partial = ""
            try:
                self.store.set_provisional(self.ident, [])
            except Exception:  # noqa: BLE001
                pass
            try:
                self.sock.close()
            except OSError:
                pass

    def _flush_finals(self, force: bool = False) -> None:
        if not self._final_buf:
            return
        text = soniox_text_from_tokens(self._final_buf)
        self._final_buf.clear()
        if not text:
            return
        t0 = self._utterance_start or self.start or time.time()
        t1 = max(t0, self.end or t0)
        self._utterance_start = self.end
        self.store.append(self.ident, [{"t": t0, "f": t1, "x": text, "m": "soniox-rt"}])

    def _read_loop(self) -> None:
        try:
            while True:
                try:
                    op, payload = ws_client_read(self.rfile, sock=self.sock)
                except EOFError:
                    break
                if op == 0x8:
                    break
                if op != 0x1 or not payload:
                    continue
                ev = json.loads(payload.decode("utf-8"))
                if ev.get("error_code") or ev.get("error_message"):
                    log.warning("soniox live error: %s", ev.get("error_message") or ev.get("error_code"))
                    break
                tokens = ev.get("tokens") or []
                finals = [t for t in tokens if isinstance(t, dict) and t.get("is_final")]
                non_finals = [t for t in tokens if isinstance(t, dict) and not t.get("is_final")]
                ended = any(t.get("text") == "<end>" for t in finals)
                with self.lock:
                    if finals:
                        self._final_buf.extend(t for t in finals if t.get("text") != "<end>")
                        if ended or len(self._final_buf) >= 24:
                            self._flush_finals()
                    self.partial = soniox_text_from_tokens(non_finals)
                    prov = []
                    if self.partial:
                        now = time.time()
                        prov.append({
                            "t": round(self._utterance_start or self.start or now, 2),
                            "f": round(self.end or now, 2),
                            "x": self.partial,
                            "m": "soniox-rt",
                        })
                    self.store.set_provisional(self.ident, prov)
                if ev.get("finished"):
                    break
        except Exception:  # noqa: BLE001
            log.exception("soniox live reader failed")
        finally:
            with self.lock:
                self._flush_finals(force=True)
                self._closed = True
