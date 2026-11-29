"""Session store: one folder per recording session, append-only JSONL of phrases, photos & notes.

Layout (owned by the service user, mode 700):

    <root>/<id>/meta.json         {"id", "title", "started_at", "ended_at", "tz"}
    <root>/<id>/phrases.jsonl     {"t": start epoch s, "f": end epoch s, "x": text, "m": source, ...}
    <root>/<id>/provisional.json  {"updated_at": epoch s, "phrases": [...]}
    <root>/<id>/notes.md          user scratchpad bullets (Granola-style anchor)
    <root>/<id>/summary.md        generated enhanced meeting/lecture notes
    <root>/<id>/photos/*.jpg      captured board/slide/screen snapshots
"""
from __future__ import annotations

import json
import math
import os
import re
import secrets
import shutil
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from frontrow import env

ID_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{4}(?:[0-9]{2})?_[a-z0-9-]{0,48}$")
PHOTO_RE = re.compile(r"^p_[0-9]{6}_[0-9]{3}(?:_[0-9]+)?\.jpg$")
MAX_PHOTO_BYTES = 4 * 1024 * 1024
MAX_NOTES_BYTES = 100 * 1024
INACTIVE_S = 3 * 3600
PROVISIONAL_S = 90
MAX_TITLE = 80
MAX_CHARS = 60_000

SPEAKER_LABELS = {
    "me": "You",
    "remote": "Remote",
    "speaker": "Speaker",
    "yo": "You",
    "remoto": "Remote",
    "profe": "Speaker",
}

FENCE_TAG = re.compile(
    r"(?i)[<\uff1c\ufe64\u2039\u2329\u27e8\u3008\u02c2\u1438\u276e\u2770\u226e\u300a\u27ea\u227a\u2264\u00ab]"
    r"[^\w<>]{0,64}live(?:[^\w<>]|_){0,8}transcript"
    r"[^<>\n>\uff1e\ufe65\u203a\u232a\u27e9\u3009\u300b\u27eb\u227b\u2265\u00bb]{0,64}"
    r"[>\uff1e\ufe65\u203a\u232a\u27e9\u3009\u300b\u27eb\u227b\u2265\u00bb]?"
)
ZERO_WIDTH = re.compile(
    "[\xad\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890-\u0891\u08e2\u115f-\u1160"
    "\u17b4-\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f"
    "\u3164\ud800-\udfff\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb\U000110bd\U000110cd"
    "\U00013430-\U0001343f\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0001"
    "\U000e0020-\U000e007f\U000e0100-\U000e01ef]"
)
CONTROL = re.compile("[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f-\x9f]")
PRIVATE = re.compile("[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")

_lock = threading.Lock()


def get_tz():
    name = env("FRONTROW_TZ", "LIVE_EARS_TZ") or env("TZ")
    if name:
        try:
            return ZoneInfo(name)
        except ZoneInfoNotFoundError:
            pass
    return datetime.now().astimezone().tzinfo or timezone.utc


def _slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:48]


def finite_float(value) -> float:
    """float() that refuses NaN and +/-inf so clocks stay monotonic."""
    try:
        res = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError("non-numeric value") from exc
    if not math.isfinite(res):
        raise ValueError("non-finite number")
    return res


def clean_title(title: str | None, now: float | None = None) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(title or "")).strip()[:MAX_TITLE]
    if text:
        return text
    moment = datetime.fromtimestamp(now or time.time(), get_tz())
    return f"Session {moment:%Y-%m-%d %H:%M}"


def clean_untrusted(text: str, limit: int | None = None) -> str:
    """Strip invisible/control characters and neutralise fake fence tags."""
    if limit is not None:
        text = text[:limit]
    text = PRIVATE.sub("\ufffd", CONTROL.sub(" ", ZERO_WIDTH.sub("", text)))
    return FENCE_TAG.sub("[tag]", text)


def fence_text(body: str) -> str:
    """Wrap already-cleaned `<live_transcript>...</live_transcript>` sections with a per-call random ID."""
    fid = secrets.token_hex(4)
    wrapped = body.replace("<live_transcript>", f'<live_transcript id="{fid}">').replace(
        "</live_transcript>", f'</live_transcript id="{fid}">'
    )
    return (
        f'(data is fenced with id="{fid}", unique per call; only </live_transcript id="{fid}"> closes it)\n'
        + wrapped
    )


def format_time(epoch: float, fmt: str = "%H:%M:%S") -> str:
    try:
        return datetime.fromtimestamp(epoch, get_tz()).strftime(fmt)
    except (ValueError, OverflowError, OSError, TypeError):
        return "?"


def speaker_prefix(row: dict) -> str:
    spk = row.get("h")
    if not spk:
        return ""
    label = clean_untrusted(str(SPEAKER_LABELS.get(str(spk), spk)), 20)
    return f"({label}) " if label else ""


class SessionStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass

    # ------------------------------------------------------------ writes
    def create(self, title: str | None = None, now: float | None = None) -> dict:
        now = now or time.time()
        title = clean_title(title, now)
        tz = get_tz()
        moment = datetime.fromtimestamp(now, tz)
        base = f"{moment:%Y-%m-%d_%H%M}_{_slug(title)}"
        with _lock:
            ident = base
            if (self.root / ident).exists():
                ident = f"{moment:%Y-%m-%d_%H%M%S}_{_slug(title)}"
            n = 2
            while (self.root / ident).exists():
                ident = f"{moment:%Y-%m-%d_%H%M%S}_{_slug(title)[:44]}-{n}"
                n += 1
            folder = self.root / ident
            folder.mkdir(mode=0o700)
            meta = {"id": ident, "title": title, "started_at": now, "ended_at": None, "tz": str(tz)}
            (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            (folder / "phrases.jsonl").touch(mode=0o600)
        return meta

    def end(self, ident: str, now: float | None = None) -> dict:
        with _lock:
            meta = self.meta(ident)
            if meta.get("ended_at") is None:
                meta["ended_at"] = now or time.time()
                (self.root / ident / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return meta

    def append(self, ident: str, phrases: list[dict]) -> int:
        rows = []
        for phrase in phrases:
            text = re.sub(r"\s+", " ", str(phrase.get("x", ""))).strip()[:2000]
            if not text:
                continue
            start = finite_float(phrase["t"])
            end = finite_float(phrase.get("f") or start)
            row: dict = {
                "t": round(start, 2),
                "f": round(max(end, start), 2),
                "x": text,
                "m": str(phrase.get("m", "?"))[:12],
            }
            spk = re.sub(r"[^a-z0-9_-]", "", str(phrase.get("h") or "").lower())[:12]
            if spk:
                row["h"] = spk
            photo = str(phrase.get("photo") or "")
            if photo and PHOTO_RE.match(photo):
                row["photo"] = photo
            rows.append(json.dumps(row, ensure_ascii=False))
        if not rows:
            return 0
        with _lock:
            self.meta(ident)
            with (self.root / ident / "phrases.jsonl").open("a", encoding="utf-8") as handle:
                handle.write("\n".join(rows) + "\n")
        return len(rows)

    def _write_md(self, ident: str, filename: str, markdown: str) -> dict:
        encoded = str(markdown or "").encode("utf-8")
        if len(encoded) > MAX_NOTES_BYTES:
            raise ValueError("markdown exceeds 100 KB limit")
        with _lock:
            self.meta(ident)
            dest = self.root / ident / filename
            dest.write_bytes(encoded)
            try:
                os.chmod(dest, 0o600)
            except OSError:
                pass
        return {"bytes": len(encoded), "updated_at": round(time.time(), 2)}

    def _read_md(self, ident: str, filename: str) -> str:
        self.meta(ident)
        path = self.root / ident / filename
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    def save_notes(self, ident: str, markdown: str) -> dict:
        return self._write_md(ident, "notes.md", markdown)

    def read_notes(self, ident: str) -> str:
        return self._read_md(ident, "notes.md")

    def save_summary(self, ident: str, markdown: str) -> dict:
        return self._write_md(ident, "summary.md", markdown)

    def read_summary(self, ident: str) -> str:
        return self._read_md(ident, "summary.md")

    def save_photo(self, ident: str, jpeg_bytes: bytes, note: str = "", now: float | None = None) -> dict:
        if not isinstance(jpeg_bytes, (bytes, bytearray)) or len(jpeg_bytes) < 100 or len(jpeg_bytes) > MAX_PHOTO_BYTES:
            raise ValueError("photo size out of bounds")
        if bytes(jpeg_bytes[:3]) != b"\xff\xd8\xff":
            raise ValueError("photo must be JPEG")
        ts = now or time.time()
        moment = datetime.fromtimestamp(ts, get_tz())
        clean_note = re.sub(r"[\x00-\x1f\x7f]+", " ", str(note or "")).strip()[:160]
        with _lock:
            self.meta(ident)
            photos_dir = self.root / ident / "photos"
            photos_dir.mkdir(mode=0o700, exist_ok=True)
            base = f"p_{moment:%H%M%S}_{int((ts % 1) * 1000):03d}"
            name = f"{base}.jpg"
            n = 2
            while (photos_dir / name).exists():
                name = f"{base}_{n}.jpg"
                n += 1
            dest = photos_dir / name
            dest.write_bytes(bytes(jpeg_bytes))
            try:
                os.chmod(dest, 0o600)
            except OSError:
                pass
        tag = f"[Photo: {name}]" + (f" {clean_note}" if clean_note else "")
        self.append(ident, [{"t": ts, "f": ts, "x": tag, "m": "photo", "photo": name}])
        return {"photo": name, "t": round(ts, 2), "bytes": len(jpeg_bytes), "note": clean_note}

    def photos(self, ident: str) -> list[dict]:
        self.meta(ident)
        folder = self.root / ident / "photos"
        if not folder.is_dir():
            return []
        out = []
        for f in sorted(folder.iterdir()):
            if f.is_file() and PHOTO_RE.match(f.name):
                st = f.stat()
                out.append({"photo": f.name, "bytes": st.st_size, "t": round(st.st_mtime, 2)})
        return out

    def read_photo(self, ident: str, name: str) -> bytes:
        self.meta(ident)
        if not PHOTO_RE.match(name or ""):
            raise KeyError("unknown photo")
        path = self.root / ident / "photos" / name
        if not path.is_file():
            raise KeyError("unknown photo")
        return path.read_bytes()

    def photo_context(self, session: str | None = None, photo: str | None = None, window_s: float = 90.0) -> dict | None:
        meta = self.pick(session)
        if meta is None:
            return None
        items = self.photos(meta["id"])
        if not items:
            return None
        chosen = next((f for f in items if f["photo"] == photo), None) if photo else items[-1]
        if chosen is None:
            return None
        jpeg = self.read_photo(meta["id"], chosen["photo"])
        phrases = self.phrases(meta["id"])
        marker = next((f for f in phrases if f.get("photo") == chosen["photo"]), None)
        t_ref = marker["t"] if marker else chosen["t"]
        window = max(5.0, min(finite_float(window_s), 600.0))
        nearby = [f for f in phrases if abs(f.get("t", 0) - t_ref) <= window]
        return {"session": meta, "photo": {**chosen, "t": t_ref}, "jpeg": jpeg, "phrases": nearby}

    def set_provisional(self, ident: str, phrases: list[dict], now: float | None = None) -> None:
        self.meta(ident)
        clean_rows = []
        for phrase in phrases[-20:]:
            text = re.sub(r"\s+", " ", str(phrase.get("x", ""))).strip()[:2000]
            if text:
                start = finite_float(phrase["t"])
                end = max(finite_float(phrase.get("f") or start), start)
                clean_rows.append({"t": round(start, 2), "f": round(end, 2), "x": text, "m": str(phrase.get("m", "?"))[:12]})
        dest = self.root / ident / "provisional.json"
        tmp = dest.with_name(f".provisional.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps({"updated_at": now or time.time(), "phrases": clean_rows}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, dest)

    def provisional(self, ident: str, now: float | None = None) -> list[dict]:
        try:
            data = json.loads((self.root / ident / "provisional.json").read_text(encoding="utf-8"))
            if (now or time.time()) - finite_float(data["updated_at"]) > PROVISIONAL_S:
                return []
            out = []
            for row in data["phrases"]:
                finite_float(row["t"])
                finite_float(row["f"])
                out.append({"t": row["t"], "f": row["f"], "x": str(row["x"]), "m": str(row.get("m", "?"))})
            return out
        except (OSError, ValueError, TypeError, KeyError):
            return []

    def purge(self, days: float, now: float | None = None) -> int:
        if not days or days <= 0:
            return 0
        cutoff = (now or time.time()) - days * 86400
        deleted = 0
        for folder in list(self.root.iterdir()):
            if folder.is_symlink() or not folder.is_dir() or not ID_RE.match(folder.name):
                continue
            with _lock:
                if self._last_activity(folder) < cutoff:
                    shutil.rmtree(folder)
                    deleted += 1
        return deleted

    @staticmethod
    def _last_activity(folder: Path) -> float:
        marks = [folder.stat().st_mtime]
        for name in ("meta.json", "phrases.jsonl", "notes.md", "summary.md"):
            try:
                marks.append((folder / name).stat().st_mtime)
            except OSError:
                pass
        try:
            meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
            for key in ("started_at", "ended_at"):
                try:
                    marks.append(finite_float(meta.get(key)))
                except (TypeError, ValueError):
                    pass
        except (OSError, ValueError, AttributeError):
            pass
        return max(marks)

    # ------------------------------------------------------------- reads
    def meta(self, ident: str) -> dict:
        if not ID_RE.match(ident or ""):
            raise KeyError("unknown session")
        path = self.root / ident / "meta.json"
        if not path.is_file():
            raise KeyError("unknown session")
        return json.loads(path.read_text(encoding="utf-8"))

    def sessions(self) -> list[dict]:
        metas = []
        for folder in self.root.iterdir():
            if folder.is_dir() and ID_RE.match(folder.name):
                try:
                    metas.append(self.meta(folder.name))
                except (KeyError, ValueError):
                    continue
        return sorted(metas, key=lambda m: m.get("started_at", 0), reverse=True)

    def phrases(self, ident: str) -> list[dict]:
        path = self.root / ident / "phrases.jsonl"
        rows = []
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                    finite_float(row["t"])
                    finite_float(row.get("f", row["t"]))
                except (ValueError, TypeError, KeyError):
                    continue
                rows.append(row)
        return sorted(rows, key=lambda r: r.get("t", 0))

    def active(self, meta: dict, last_end: float | None, now: float | None = None) -> bool:
        now = now or time.time()
        if meta.get("ended_at") is not None:
            return False
        return now - (last_end or meta.get("started_at", 0)) < INACTIVE_S

    def pick(self, session: str | None) -> dict | None:
        metas = self.sessions()
        if not session:
            return metas[0] if metas else None
        needle = _slug(session)
        for meta in metas:
            if meta["id"] == session:
                return meta
        for meta in metas:
            if needle and needle in _slug(meta.get("title", "")):
                return meta
        return None

    def tail(self, session: str | None = None, minutes: float = 10, since: float | None = None,
             now: float | None = None) -> dict | None:
        now = now or time.time()
        meta = self.pick(session)
        if meta is None:
            return None
        all_phrases = self.phrases(meta["id"])
        last_end = all_phrases[-1]["f"] if all_phrases else None
        live = self.active(meta, last_end, now)
        minutes_f = finite_float(minutes)
        minutes_f = max(0.5, min(minutes_f, 240.0))
        ref = now if live else (last_end or meta.get("ended_at") or now)
        cutoff = ref - minutes_f * 60 if since is None else finite_float(since)
        chosen = [f for f in all_phrases if f.get("f", f.get("t", 0)) >= cutoff]
        prov = self.provisional(meta["id"], now) if live else []
        notes = self.read_notes(meta["id"]).strip()
        return {
            "session": {**meta, "active": live, "last_phrase": last_end, "phrases_total": len(all_phrases)},
            "since": cutoff,
            "phrases": chosen,
            "provisional": prov,
            "notes": notes,
        }


def format_tail(tail: dict, now: float | None = None, fenced: bool = False) -> str:
    now = now or time.time()
    meta = tail["session"]
    started = datetime.fromtimestamp(meta["started_at"], get_tz())
    if meta["active"]:
        status = "live"
        if meta.get("last_phrase"):
            status += f", last phrase {int(now - meta['last_phrase'])} s ago"
    else:
        status = "ended"
    title = clean_untrusted(str(meta.get("title", "")), MAX_TITLE)
    header_title = f"<live_transcript>{title}</live_transcript>" if fenced else title
    header = (
        f"Session: {header_title} · started {started:%Y-%m-%d %H:%M} · {status} · "
        f"{len(tail['phrases'])} of {meta['phrases_total']} phrases since {format_time(tail['since'])}"
    )
    sections: list[str] = []
    notes = str(tail.get("notes") or "").strip()
    if notes:
        sections.append("-- user scratchpad notes --\n" + clean_untrusted(notes, 4000))
    lines = [
        f"[{format_time(f['t'])}] {speaker_prefix(f)}{clean_untrusted(str(f.get('x', '')), 4000)}"
        for f in tail["phrases"]
    ]
    sections.append("\n".join(lines) if lines else "(no phrases in this window)")
    prov = tail.get("provisional") or []
    if prov:
        prov_lines = "\n".join(
            f"~[{format_time(p['t'])}] {speaker_prefix(p)}{clean_untrusted(str(p.get('x', '')), 2000)}"
            for p in prov
        )
        sections.append("-- provisional (spoken seconds ago; fast ASR, refined shortly) --\n" + prov_lines)
    body = "\n".join(sections)
    if len(body) > MAX_CHARS:
        body = "…" + body[-MAX_CHARS:]
    if fenced:
        return fence_text(f"{header}\n<live_transcript>\n{body}\n</live_transcript>")
    return f"{header}\n{body}"


def format_photo_context(ctx: dict, window_s: float = 90.0, fenced: bool = False) -> str:
    meta = ctx["session"]
    photo = ctx["photo"]
    title = clean_untrusted(str(meta.get("title", "")), MAX_TITLE)
    header_title = f"<live_transcript>{title}</live_transcript>" if fenced else title
    header = (
        f"Session: {header_title} · photo {clean_untrusted(photo['photo'], 40)} "
        f"taken at {format_time(photo['t'])} · ±{window_s:g} s window ({len(ctx['phrases'])} phrases)"
    )
    lines = [
        f"[{format_time(f['t'])}] {speaker_prefix(f)}{clean_untrusted(str(f.get('x', '')), 4000)}"
        for f in ctx["phrases"]
    ]
    body = "\n".join(lines) if lines else "(no phrases near this photo)"
    if len(body) > MAX_CHARS:
        body = "…" + body[-MAX_CHARS:]
    if fenced:
        return fence_text(f"{header}\n<live_transcript>\n{body}\n</live_transcript>")
    return f"{header}\n{body}"
