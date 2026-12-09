#!/usr/bin/env python3
"""Zero-dependency stdio MCP bridge for Claude Code, Cursor, OpenCode, and Claude Desktop.

Connects to a running `frontrow-server` (`FRONTROW_URL`, default http://127.0.0.1:8796)
using standard library only, exposing `frontrow_transcript`, `frontrow_photo`, `frontrow_search`, and `frontrow_questions`.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request

from frontrow import __version__, env
from frontrow.server import MCP_TOOLS, NOTICE_PHOTO, NOTICE_SEARCH, NOTICE_TRANSCRIPT
from frontrow.store import clean_untrusted, fence_text

URL = env("FRONTROW_URL", "LIVE_EARS_URL", "http://127.0.0.1:8796").rstrip("/")
TOKEN = env("FRONTROW_TOKEN", "LIVE_EARS_TOKEN")
VERSION = "2025-06-18"


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}


def _fence_plain_response(raw: str) -> str:
    lines = raw.splitlines()
    header = clean_untrusted(lines[0], 240) if lines else ""
    body = clean_untrusted("\n".join(lines[1:])) if len(lines) > 1 else ""
    return fence_text(f"{header}\n<live_transcript>\n{body}\n</live_transcript>")


def read_transcript(minutes: float = 10, session: str | None = None) -> tuple[str, bool]:
    query = {"minutes": str(max(0.5, min(float(minutes), 240.0))), "format": "text"}
    if session:
        query["session"] = str(session)[:80]
    req = urllib.request.Request(f"{URL}/api/tail?{urllib.parse.urlencode(query)}", headers=_headers())
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return _fence_plain_response(r.read().decode("utf-8")), False
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "No matching session found (or none recorded yet).", False
        return f"ERROR: frontrow server returned HTTP {exc.code}.", True
    except (urllib.error.URLError, TimeoutError) as exc:
        return f"ERROR: cannot reach frontrow server at {URL} ({type(exc).__name__}).", True


def run_questions_remote(args: dict) -> tuple[list[dict], bool]:
    """Forward `frontrow_questions` to the server's own /mcp endpoint (it owns the bank and the model key)."""
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "frontrow_questions", "arguments": args}}
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{URL}/mcp", data=body, headers={**_headers(), "Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return [{"type": "text", "text": f"ERROR: frontrow server returned HTTP {exc.code}."}], True
    except (urllib.error.URLError, TimeoutError) as exc:
        return [{"type": "text", "text": f"ERROR: cannot reach frontrow server at {URL} ({type(exc).__name__})."}], True
    result = data.get("result") or {}
    content = [
        {"type": "text", "text": clean_untrusted(str(c.get("text") or ""))}
        for c in result.get("content") or []
        if isinstance(c, dict) and c.get("type") == "text"
    ]
    if not content:
        return [{"type": "text", "text": "ERROR: empty reply from frontrow server."}], True
    return content, bool(result.get("isError"))


def read_photo(photo: str | None = None, session: str | None = None, window_s: float = 90) -> tuple[list[dict], bool]:
    query = {"window": str(max(5.0, min(float(window_s), 600.0)))}
    if session:
        query["session"] = str(session)[:80]
    if photo:
        query["photo"] = str(photo)[:64]
    req = urllib.request.Request(f"{URL}/api/photo?{urllib.parse.urlencode(query)}", headers=_headers())
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
        fenced = _fence_plain_response(str(data.get("text") or ""))
        return [
            {"type": "text", "text": NOTICE_PHOTO},
            {"type": "image", "data": data["jpeg_b64"], "mimeType": "image/jpeg"},
            {"type": "text", "text": fenced},
        ], False
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return [{"type": "text", "text": "No photos found for this session."}], False
        return [{"type": "text", "text": f"ERROR: frontrow server returned HTTP {exc.code}."}], True
    except (urllib.error.URLError, TimeoutError) as exc:
        return [{"type": "text", "text": f"ERROR: cannot reach frontrow server at {URL} ({type(exc).__name__})."}], True


def run_search(query_text: str, session: str | None = None, limit: int = 15) -> tuple[str, bool]:
    query = {"q": str(query_text)[:200], "limit": str(max(1, min(int(limit), 50))), "format": "text"}
    if session:
        query["session"] = str(session)[:80]
    req = urllib.request.Request(f"{URL}/api/search?{urllib.parse.urlencode(query)}", headers=_headers())
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return _fence_plain_response(r.read().decode("utf-8")), False
    except urllib.error.HTTPError as exc:
        return f"ERROR: frontrow server returned HTTP {exc.code}.", True
    except (urllib.error.URLError, TimeoutError) as exc:
        return f"ERROR: cannot reach frontrow server at {URL} ({type(exc).__name__}).", True


def _reply(ident, result=None, error=None) -> None:
    msg = {"jsonrpc": "2.0", "id": ident}
    msg.update({"error": error} if error else {"result": result})
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method, ident = msg.get("method"), msg.get("id")
        if ident is None:
            continue
        if method == "initialize":
            requested = (msg.get("params") or {}).get("protocolVersion") or VERSION
            _reply(
                ident,
                {
                    "protocolVersion": requested,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "frontrow", "version": __version__},
                },
            )
        elif method == "ping":
            _reply(ident, {})
        elif method == "tools/list":
            _reply(ident, {"tools": MCP_TOOLS})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == "frontrow_transcript":
                try:
                    text, failed = read_transcript(args.get("minutes", 10), args.get("session"))
                except (TypeError, ValueError):
                    text, failed = "ERROR: minutes must be a number.", True
                content = (
                    [{"type": "text", "text": text}]
                    if failed
                    else [{"type": "text", "text": NOTICE_TRANSCRIPT}, {"type": "text", "text": text}]
                )
                _reply(
                    ident,
                    {
                        "content": content,
                        "isError": failed,
                        "_meta": {"provenance": {"untrusted_content": True, "source": "frontrow-transcript"}},
                    },
                )
            elif name == "frontrow_photo":
                try:
                    content, failed = read_photo(args.get("photo"), args.get("session"), args.get("window_s", 90))
                except (TypeError, ValueError):
                    content, failed = [{"type": "text", "text": "ERROR: window_s must be a number."}], True
                _reply(
                    ident,
                    {
                        "content": content,
                        "isError": failed,
                        "_meta": {"provenance": {"untrusted_content": True, "source": "frontrow-photo"}},
                    },
                )
            elif name == "frontrow_search":
                q = str(args.get("query") or "").strip()
                if not q:
                    _reply(ident, {"content": [{"type": "text", "text": "ERROR: query is required."}], "isError": True})
                    continue
                text, failed = run_search(q, args.get("session"), args.get("limit", 15))
                content = (
                    [{"type": "text", "text": text}]
                    if failed
                    else [{"type": "text", "text": NOTICE_SEARCH}, {"type": "text", "text": text}]
                )
                _reply(
                    ident,
                    {
                        "content": content,
                        "isError": failed,
                        "_meta": {"provenance": {"untrusted_content": True, "source": "frontrow-search"}},
                    },
                )
            elif name == "frontrow_questions":
                content, failed = run_questions_remote(args if isinstance(args, dict) else {})
                _reply(
                    ident,
                    {
                        "content": content,
                        "isError": failed,
                        "_meta": {"provenance": {"untrusted_content": True, "source": "frontrow-questions"}},
                    },
                )
            else:
                _reply(ident, error={"code": -32602, "message": "unknown tool"})
        else:
            _reply(ident, error={"code": -32601, "message": f"method not found: {method}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
