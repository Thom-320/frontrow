"""SQLite FTS5 incremental full-text search across all stored Frontrow sessions."""
from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from frontrow.store import (
    MAX_CHARS,
    SessionStore,
    SPEAKER_LABELS,
    clean_untrusted,
    fence_text,
    finite_float,
    get_tz,
)

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def safe_fts_query(raw: str) -> str:
    """Turn arbitrary user input into a safe FTS5 AND query without syntax errors."""
    tokens = _TOKEN_RE.findall(str(raw or "").strip())[:12]
    if not tokens:
        return ""
    return " ".join(f'"{t}"' for t in tokens)


class SearchIndex:
    """Maintains `<root>/search.db` incrementally from `phrases.jsonl` files."""

    def __init__(self, store: SessionStore, db_path: str | Path | None = None):
        self.store = store
        self.db_path = Path(db_path) if db_path else (store.root / "search.db")
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return contextlib.closing(conn)

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            with conn:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS phrases_fts USING fts5("
                    "session_id UNINDEXED, session_title, ts UNINDEXED, speaker UNINDEXED, text, "
                    "tokenize='unicode61')"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS indexed_files("
                    "session_id TEXT PRIMARY KEY, mtime REAL NOT NULL, size INTEGER NOT NULL)"
                )

    def sync(self) -> int:
        """Incrementally index modified sessions; returns count of re-indexed sessions."""
        metas = self.store.sessions()
        active_ids = {m["id"]: m for m in metas}
        updated = 0
        with self._lock, self._connect() as conn:
            with conn:
                known = {
                    row["session_id"]: (row["mtime"], row["size"])
                    for row in conn.execute("SELECT session_id, mtime, size FROM indexed_files")
                }
                for gone_id in set(known) - set(active_ids):
                    conn.execute("DELETE FROM phrases_fts WHERE session_id = ?", (gone_id,))
                    conn.execute("DELETE FROM indexed_files WHERE session_id = ?", (gone_id,))

                for ident, meta in active_ids.items():
                    pfile = self.store.root / ident / "phrases.jsonl"
                    if not pfile.is_file():
                        continue
                    st = pfile.stat()
                    sig = (st.st_mtime, st.st_size)
                    if known.get(ident) == sig:
                        continue
                    title = str(meta.get("title") or ident)
                    rows = []
                    for line in pfile.read_text(encoding="utf-8", errors="ignore").splitlines():
                        try:
                            row = json.loads(line)
                            ts = finite_float(row["t"])
                            text = str(row.get("x") or "").strip()
                        except (ValueError, TypeError, KeyError):
                            continue
                        if text:
                            rows.append((ident, title, ts, str(row.get("h") or ""), text))
                    conn.execute("DELETE FROM phrases_fts WHERE session_id = ?", (ident,))
                    if rows:
                        conn.executemany(
                            "INSERT INTO phrases_fts(session_id, session_title, ts, speaker, text) VALUES (?, ?, ?, ?, ?)",
                            rows,
                        )
                    conn.execute(
                        "INSERT OR REPLACE INTO indexed_files(session_id, mtime, size) VALUES (?, ?, ?)",
                        (ident, sig[0], sig[1]),
                    )
                    updated += 1
        return updated

    def search(self, query: str, session: str | None = None, limit: int = 15) -> list[dict]:
        fts_q = safe_fts_query(query)
        if not fts_q:
            return []
        self.sync()
        lim = max(1, min(int(limit), 50))
        target_id: str | None = None
        if session:
            picked = self.store.pick(session)
            if picked is None:
                return []
            target_id = picked["id"]

        sql = (
            "SELECT session_id, session_title, ts, speaker, text "
            "FROM phrases_fts WHERE phrases_fts MATCH ?"
        )
        params: list = [fts_q]
        if target_id:
            sql += " AND session_id = ?"
            params.append(target_id)
        sql += " ORDER BY bm25(phrases_fts), ts DESC LIMIT ?"
        params.append(lim)

        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            {
                "session_id": r["session_id"],
                "title": r["session_title"],
                "t": r["ts"],
                "h": r["speaker"],
                "x": r["text"],
            }
            for r in rows
        ]


def format_search_results(query: str, hits: list[dict], fenced: bool = False) -> str:
    clean_q = clean_untrusted(str(query or ""), 120)
    header = f'Search results for "{clean_q}" ({len(hits)} matches)'
    tz = get_tz()
    lines = []
    for hit in hits:
        ts_str = datetime.fromtimestamp(float(hit["t"]), tz).strftime("%Y-%m-%d %H:%M:%S")
        title = clean_untrusted(str(hit.get("title") or hit["session_id"]), 60)
        spk = str(hit.get("h") or "")
        spk_pref = f"({clean_untrusted(SPEAKER_LABELS.get(spk, spk), 20)}) " if spk else ""
        text = clean_untrusted(str(hit.get("x") or ""), 500)
        lines.append(f"[{ts_str}] [{title}] {spk_pref}{text}")
    body = "\n".join(lines) if lines else "(no matching phrases)"
    if len(body) > MAX_CHARS:
        body = body[:MAX_CHARS] + "…"
    if fenced:
        return fence_text(f"{header}\n<live_transcript>\n{body}\n</live_transcript>")
    return f"{header}\n{body}"
