#!/usr/bin/env python3
"""Unified Frontrow CLI: zero-friction `frontrow up` + subcommands for sensors, search, and MCP."""
from __future__ import annotations

import argparse
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

from frontrow import env
from frontrow.search import SearchIndex, format_search_results
from frontrow.store import SessionStore
from frontrow.summarize import generate_summary

CONFIG_ENV = Path.home() / ".config" / "frontrow" / "env"


def _ensure_token() -> str:
    existing = env("FRONTROW_TOKEN", "LIVE_EARS_TOKEN")
    if existing:
        return existing
    if CONFIG_ENV.is_file():
        for line in CONFIG_ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("FRONTROW_TOKEN="):
                tok = line.split("=", 1)[1].strip().strip("\"'")
                if tok:
                    os.environ["FRONTROW_TOKEN"] = tok
                    return tok
    tok = secrets.token_urlsafe(24)
    CONFIG_ENV.parent.mkdir(parents=True, exist_ok=True)
    with CONFIG_ENV.open("a", encoding="utf-8") as fh:
        fh.write(f"FRONTROW_TOKEN={tok}\n")
    try:
        os.chmod(CONFIG_ENV, 0o600)
    except OSError:
        pass
    os.environ["FRONTROW_TOKEN"] = tok
    return tok


def _print_qr_if_available(url: str) -> None:
    qrencode = shutil.which("qrencode")
    if qrencode:
        proc = subprocess.run([qrencode, "-t", "UTF8", url], capture_output=True, text=True)
        if proc.returncode == 0 and proc.stdout:
            print(proc.stdout)


def _start_quick_tunnel(port: int, on_url) -> subprocess.Popen | None:
    bin_path = shutil.which("cloudflared")
    if not bin_path:
        return None
    proc = subprocess.Popen(
        [bin_path, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    def _watch():
        assert proc.stdout is not None
        for line in proc.stdout:
            m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
            if m:
                on_url(m.group(0))
                break

    threading.Thread(target=_watch, daemon=True, name="cloudflared-watch").start()
    return proc


def _cmd_up(args: argparse.Namespace) -> int:
    os.environ["FRONTROW_HOST"] = "127.0.0.1"
    os.environ["FRONTROW_PORT"] = str(args.port)
    if args.stt:
        os.environ["FRONTROW_STT"] = args.stt
    token = _ensure_token()

    local_url = f"http://127.0.0.1:{args.port}/?token={urllib.parse.quote(token)}"
    print("\n=== Frontrow ===")
    print(f"Local PWA:  {local_url}")
    print(f"Claude Code: claude mcp add frontrow --transport http http://127.0.0.1:{args.port}/mcp -H \"Authorization: Bearer {token}\"")

    tunnel_proc = None
    if args.share:
        found_url: list[str] = []
        done_evt = threading.Event()

        def _on_url(u: str) -> None:
            found_url.append(u)
            done_evt.set()

        tunnel_proc = _start_quick_tunnel(args.port, _on_url)
        if tunnel_proc is None:
            print("Note: install `cloudflared` (`brew install cloudflared`) for instant phone HTTPS via `--share`.")
        else:
            done_evt.wait(timeout=8.0)
            if found_url:
                share_url = f"{found_url[0]}/?token={urllib.parse.quote(token)}"
                print(f"Phone HTTPS: {share_url}")
                _print_qr_if_available(share_url)
            else:
                print("Waiting for cloudflared tunnel URL...")
    else:
        _print_qr_if_available(local_url)

    from frontrow import server as srv

    try:
        return srv.main([])
    finally:
        if tunnel_proc is not None:
            tunnel_proc.terminate()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frontrow", description="Frontrow CLI — live ears, vision & MCP.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_up = sub.add_parser("up", help="Start Frontrow server (+ optional HTTPS tunnel & QR for phone)")
    p_up.add_argument("--port", type=int, default=8796)
    p_up.add_argument("--share", action="store_true", help="Expose via Cloudflare Quick Tunnel if `cloudflared` is installed")
    p_up.add_argument("--stt", choices=["local", "groq", "soniox"], help="Override STT backend")

    sub.add_parser("server", help="Run server directly using environment variables")
    sub.add_parser("mcp", help="Run stdio MCP bridge")

    p_search = sub.add_parser("search", help="Search stored transcripts using SQLite FTS5")
    p_search.add_argument("query")
    p_search.add_argument("--session", help="Optional session id or title fragment")
    p_search.add_argument("--limit", type=int, default=15)

    p_sum = sub.add_parser("summarize", help="Generate Granola-style enhanced Markdown notes")
    p_sum.add_argument("--session", help="Optional session id or title fragment (default latest)")

    p_q = sub.add_parser("questions", help="Suggest questions about the last minutes of a class (bank; --generate uses Muse)")
    p_q.add_argument("--session", help="Optional session id or title fragment (default latest)")
    p_q.add_argument("--minutes", type=float, default=10)
    p_q.add_argument("--count", type=int, default=3)
    p_q.add_argument("--generate", action="store_true", help="Also write new questions with Muse via OpenCode Go")

    p_mac, _ = sub.add_parser("mac", help="Run macOS audio sensor"), None
    p_scr = sub.add_parser("screen", help="Run privacy-guarded passive screen sensor")

    # Pass remaining args cleanly to delegated modules when invoked as `frontrow mac ...`
    raw_argv = sys.argv[1:] if argv is None else argv
    if raw_argv and raw_argv[0] in ("mac", "screen"):
        mod_name = "frontrow.sensors.mac_audio" if raw_argv[0] == "mac" else "frontrow.sensors.screen_eye"
        mod = __import__(mod_name, fromlist=["main"])
        return mod.main(raw_argv[1:])

    args = parser.parse_args(raw_argv)
    if args.cmd == "up":
        return _cmd_up(args)
    if args.cmd == "server":
        from frontrow import server as srv
        return srv.main([])
    if args.cmd == "mcp":
        from frontrow import mcp_stdio
        return mcp_stdio.main()
    if args.cmd == "search":
        data_dir = env("FRONTROW_DATA_DIR", "LIVE_EARS_DATA_DIR", str(Path.home() / ".local" / "share" / "frontrow"))
        store = SessionStore(data_dir)
        hits = SearchIndex(store).search(args.query, session=args.session, limit=args.limit)
        print(format_search_results(args.query, hits, fenced=False))
        return 0
    if args.cmd == "summarize":
        data_dir = env("FRONTROW_DATA_DIR", "LIVE_EARS_DATA_DIR", str(Path.home() / ".local" / "share" / "frontrow"))
        store = SessionStore(data_dir)
        _, md = generate_summary(store, session=args.session)
        print(md)
        return 0
    if args.cmd == "questions":
        from frontrow.questions import QuestionBank, format_questions, suggest_questions
        data_dir = env("FRONTROW_DATA_DIR", "LIVE_EARS_DATA_DIR", str(Path.home() / ".local" / "share" / "frontrow"))
        store = SessionStore(data_dir)
        result = suggest_questions(
            store, args.session, minutes=args.minutes, count=args.count,
            generate=args.generate, bank=QuestionBank.from_env(store),
        )
        print(format_questions(result))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
