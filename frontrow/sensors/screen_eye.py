#!/usr/bin/env python3
"""Granola-inspired privacy-aware passive screen sensor for Frontrow (`screen-eye`).

Periodically inspects the active screen via macOS `screencapture` (immediately unlinking
the temporary file) and uploads a 1600px JPEG ONLY when perceptual visual diff >= threshold.
Automatically skips password managers and auth/login windows.
"""
from __future__ import annotations

import argparse
import io
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from frontrow import env
from frontrow.sensors.mac_audio import pick_or_create_session

DEFAULT_URL = env("FRONTROW_URL", "LIVE_EARS_URL", "http://127.0.0.1:8796").rstrip("/")
DEFAULT_TOKEN = env("FRONTROW_TOKEN", "LIVE_EARS_TOKEN")

SENSITIVE_BUNDLE_IDS = {
    "com.1password.1password",
    "com.agilebits.onepassword7",
    "com.bitwarden.desktop",
    "com.apple.passwords",
    "com.apple.keychainaccess",
    "org.keepassxc.keepassxc",
    "com.lastpass.lastpass",
}

SENSITIVE_TITLE_RE = re.compile(
    r"(login|log[\s-]*in|sign[\s-]*in|password|passkey|2fa|mfa|oauth|authorize|"
    r"incognito|private browsing|inprivate|keychain|1password|bitwarden)",
    re.I,
)


def is_sensitive_context(bundle_id: str, window_title: str) -> bool:
    """Block capture when a password manager or auth screen is in focus."""
    if (bundle_id or "").strip().lower() in SENSITIVE_BUNDLE_IDS:
        return True
    if SENSITIVE_TITLE_RE.search(window_title or ""):
        return True
    return False


def get_frontmost_context() -> tuple[str, str]:
    """Return `(bundle_id, window_title)` on macOS via AppleScript; `("", "")` on error."""
    script = (
        'tell application "System Events"\n'
        "set p to first application process whose frontmost is true\n"
        "set b to bundle identifier of p\n"
        'set t to ""\n'
        "try\n"
        "set t to name of front window of p\n"
        "end try\n"
        'return b & "||" & t\n'
        "end tell"
    )
    try:
        proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=2)
        if proc.returncode == 0 and "||" in proc.stdout:
            b, t = proc.stdout.strip().split("||", 1)
            return b.strip(), t.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "", ""


def visual_diff(img_a_bytes: bytes, img_b_bytes: bytes) -> float:
    """Compute normalized 16x16 grayscale mean absolute pixel difference in [0.0, 1.0]."""
    from PIL import Image

    def _sig(raw: bytes) -> list[int]:
        with Image.open(io.BytesIO(raw)) as im:
            small = im.convert("L").resize((16, 16), Image.Resampling.BILINEAR)
            if hasattr(small, "get_flattened_data"):
                return list(small.get_flattened_data())
            return list(small.getdata())

    a = _sig(img_a_bytes)
    b = _sig(img_b_bytes)
    return sum(abs(x - y) for x, y in zip(a, b)) / (len(a) * 255.0)


def resize_jpeg(raw: bytes, max_side: int = 1600, quality: int = 82) -> bytes:
    from PIL import Image

    with Image.open(io.BytesIO(raw)) as im:
        w, h = im.size
        scale = min(1.0, max_side / max(1, w, h))
        rgb = im.convert("RGB")
        if scale < 1.0:
            rgb = rgb.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=quality)
        return buf.getvalue()


def capture_display_jpeg() -> bytes | None:
    sc = shutil.which("screencapture") or "/usr/sbin/screencapture"
    if not os.path.exists(sc):
        raise RuntimeError("macOS `screencapture` not found")
    fd, tmp_path = tempfile.mkstemp(prefix="frontrow-eye-", suffix=".jpg")
    os.close(fd)
    try:
        proc = subprocess.run([sc, "-x", "-t", "jpg", tmp_path], capture_output=True, timeout=5)
        if proc.returncode != 0 or not os.path.exists(tmp_path):
            return None
        with open(tmp_path, "rb") as fh:
            return fh.read()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def upload_photo(base_url: str, session_id: str, jpeg: bytes, note: str, token: str = "") -> None:
    hdrs = {"X-Frontrow": "1", "Content-Type": "image/jpeg"}
    if note:
        hdrs["X-Note"] = re.sub(r"[\x00-\x1f\x7f]+", " ", note)[:160]
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"{base_url}/api/sessions/{urllib.parse.quote(session_id)}/photo",
        data=jpeg,
        headers=hdrs,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Privacy-guarded passive screen sensor for Frontrow.")
    parser.add_argument("--url", default=DEFAULT_URL, help="Base URL of Frontrow server")
    parser.add_argument("--token", default=DEFAULT_TOKEN, help="Optional Bearer token")
    parser.add_argument("--session", help="Existing session id to join")
    parser.add_argument("--title", help="Title if creating a new session")
    parser.add_argument("--interval", type=float, default=5.0, help="Seconds between checks (default 5)")
    parser.add_argument("--threshold", type=float, default=0.08, help="Visual diff threshold 0..1 (default 0.08)")
    parser.add_argument("--no-privacy-guard", action="store_true", help="Disable sensitive app/window skip list")
    args = parser.parse_args(argv)

    try:
        import PIL  # noqa: F401
    except ImportError:
        print("Error: Pillow is required (`pip install 'frontrow[screen]'` or `pip install pillow`).", file=sys.stderr)
        return 1

    base_url = args.url.rstrip("/")
    session_id = pick_or_create_session(base_url, args.session, args.title, token=args.token)
    print(f"Screen eye attached to {session_id} · interval={args.interval}s · threshold={args.threshold}")

    stopping = False

    def _on_sig(_s, _f):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, _on_sig)
    signal.signal(signal.SIGTERM, _on_sig)

    last_raw: bytes | None = None
    while not stopping:
        bundle, title = get_frontmost_context()
        if not args.no_privacy_guard and is_sensitive_context(bundle, title):
            time.sleep(max(1.0, args.interval))
            continue
        raw = capture_display_jpeg()
        if raw and (last_raw is None or visual_diff(last_raw, raw) >= args.threshold):
            try:
                jpeg = resize_jpeg(raw)
                note = f"screen:{bundle or 'desktop'}"
                upload_photo(base_url, session_id, jpeg, note=note, token=args.token)
                last_raw = raw
                print(f"Uploaded slide/screen change ({len(jpeg)} B, {note})")
            except Exception as exc:  # noqa: BLE001
                print(f"Screen upload warning: {exc}", file=sys.stderr)
        time.sleep(max(1.0, args.interval))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
