#!/usr/bin/env python3
"""macOS audio sensor for live-ears-mcp: streams mic or system audio via ffmpeg (avfoundation).

Audio stays strictly in memory (16 kHz mono PCM16 WAV chunks); silence chunks are skipped.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import wave

DEFAULT_URL = os.environ.get("LIVE_EARS_URL", "http://127.0.0.1:8796").rstrip("/")
DEFAULT_TOKEN = os.environ.get("LIVE_EARS_TOKEN", "").strip()
SAMPLE_RATE = 16000
CHUNK_S = 6
SILENCE_RMS = 0.0025


def wav_from_pcm(pcm: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def rms_pcm16(pcm: bytes) -> float:
    n = len(pcm) // 2
    if n <= 0:
        return 0.0
    samples = struct.unpack(f"<{n}h", pcm[: n * 2])
    return math.sqrt(sum((s / 32768.0) ** 2 for s in samples) / n)


def ffmpeg_cmd(device: str, sample_rate: int = SAMPLE_RATE, ffmpeg_bin: str = "ffmpeg") -> list[str]:
    return [
        ffmpeg_bin,
        "-nostdin",
        "-loglevel",
        "error",
        "-f",
        "avfoundation",
        "-i",
        f":{device}",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "s16le",
        "pipe:1",
    ]


def api_json(
    url: str,
    path: str,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    token: str = "",
    timeout: float = 10.0,
) -> dict:
    hdrs = {"X-Live-Ears": "1", **(headers or {})}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{url}{path}", data=body, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def pick_or_create_session(url: str, session_id: str | None, title: str | None, token: str = "") -> str:
    if session_id:
        return session_id
    try:
        tail = api_json(url, "/api/tail?minutes=10", token=token)
        meta = tail.get("session") or {}
        if meta.get("active") and not title:
            return str(meta["id"])
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
    created = api_json(
        url,
        "/api/sessions",
        method="POST",
        body=json.dumps({"title": title or ""}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        token=token,
    )
    return str(created["id"])


def list_devices(ffmpeg_bin: str) -> None:
    proc = subprocess.run([ffmpeg_bin, "-f", "avfoundation", "-list_devices", "true", "-i", ""], capture_output=True, text=True)
    for line in (proc.stderr or "").splitlines():
        if "AVFoundation" in line or re.search(r"\[\d+\]", line):
            print(line)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stream macOS microphone or virtual system audio to live-ears-mcp.")
    parser.add_argument("--url", default=DEFAULT_URL, help="Base URL of live-ears-server")
    parser.add_argument("--token", default=DEFAULT_TOKEN, help="Optional Bearer token")
    parser.add_argument("--device", default="MacBook Pro Microphone", help="AVFoundation audio device name or index")
    parser.add_argument("--speaker", default="me", help="Speaker tag: me | remote | speaker")
    parser.add_argument("--session", help="Existing session id to join")
    parser.add_argument("--title", help="Title if creating a new session")
    parser.add_argument("--chunk-s", type=int, default=CHUNK_S, help="Seconds per chunk (default 6)")
    parser.add_argument("--list", action="store_true", help="List AVFoundation audio devices and exit")
    args = parser.parse_args(argv)

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        print("Error: `ffmpeg` not found on PATH.", file=sys.stderr)
        return 1
    if args.list:
        list_devices(ffmpeg_bin)
        return 0

    speaker = re.sub(r"[^a-z0-9_-]", "", args.speaker.lower())[:12] or "me"
    base_url = args.url.rstrip("/")
    session_id = pick_or_create_session(base_url, args.session, args.title, token=args.token)
    print(f"Streaming to session {session_id} · device='{args.device}' · speaker={speaker} (Ctrl+C to stop)")

    proc = subprocess.Popen(ffmpeg_cmd(args.device, SAMPLE_RATE, ffmpeg_bin), stdout=subprocess.PIPE)
    chunk_bytes = SAMPLE_RATE * 2 * max(2, args.chunk_s)
    stopping = False

    def _on_sig(_s, _f):
        nonlocal stopping
        stopping = True
        proc.terminate()

    signal.signal(signal.SIGINT, _on_sig)
    signal.signal(signal.SIGTERM, _on_sig)

    try:
        assert proc.stdout is not None
        while not stopping:
            t_start = time.time()
            pcm = proc.stdout.read(chunk_bytes)
            if not pcm:
                break
            if rms_pcm16(pcm) < SILENCE_RMS:
                continue
            wav_bytes = wav_from_pcm(pcm, SAMPLE_RATE)
            path = f"/api/sessions/{urllib.parse.quote(session_id)}/audio?speaker={urllib.parse.quote(speaker)}"
            try:
                api_json(
                    base_url,
                    path,
                    method="POST",
                    body=wav_bytes,
                    headers={"Content-Type": "audio/wav", "X-Start-Ms": str(round(t_start * 1000))},
                    token=args.token,
                )
            except Exception as exc:  # noqa: BLE001
                print(f"Upload warning: {exc}", file=sys.stderr)
    finally:
        proc.terminate()
        proc.wait(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
