import { DurableObject } from "cloudflare:workers";
import {
  cleanUntrusted,
  fenceText,
  formatClock,
  isValidJpeg,
  isValidPhotoName,
  isValidSessionId,
  MAX_CHARS,
  randomHex,
  safeFtsQuery,
  slugify,
  speakerPrefix,
} from "./security";
import type { Env, PhotoMeta, PhraseRow, SearchHit, SessionMeta } from "./types";

const INACTIVE_S = 3 * 3600;

export class FrontrowStore extends DurableObject<Env> {
  private sql: SqlStorage;

  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    ctx.blockConcurrencyWhile(async () => {
      this.sql.exec(`
        CREATE TABLE IF NOT EXISTS sessions (
          id TEXT PRIMARY KEY,
          title TEXT NOT NULL,
          started_at REAL NOT NULL,
          ended_at REAL,
          notes TEXT NOT NULL DEFAULT '',
          summary TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS phrases (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          session_id TEXT NOT NULL,
          t REAL NOT NULL,
          f REAL NOT NULL,
          speaker TEXT NOT NULL DEFAULT '',
          source TEXT NOT NULL DEFAULT 'ai',
          text TEXT NOT NULL,
          photo TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_phrases_session_t ON phrases(session_id, t);
        CREATE VIRTUAL TABLE IF NOT EXISTS phrases_fts USING fts5(
          session_id UNINDEXED,
          session_title,
          ts UNINDEXED,
          speaker UNINDEXED,
          text,
          tokenize='unicode61'
        );
        CREATE TABLE IF NOT EXISTS photos (
          name TEXT PRIMARY KEY,
          session_id TEXT NOT NULL,
          t REAL NOT NULL,
          note TEXT NOT NULL DEFAULT '',
          bytes INTEGER NOT NULL,
          jpeg_b64 TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_photos_session_t ON photos(session_id, t);
        CREATE TABLE IF NOT EXISTS oauth_clients (
          client_id TEXT PRIMARY KEY,
          client_name TEXT NOT NULL DEFAULT '',
          redirect_uris TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS oauth_codes (
          code TEXT PRIMARY KEY,
          client_id TEXT NOT NULL,
          redirect_uri TEXT NOT NULL,
          code_challenge TEXT NOT NULL DEFAULT '',
          expires_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS oauth_tokens (
          token TEXT PRIMARY KEY,
          client_id TEXT NOT NULL,
          created_at REAL NOT NULL
        );
      `);
    });
  }

  private tz(): string {
    return this.env.FRONTROW_TZ || "UTC";
  }

  private getMetaOrThrow(id: string): SessionMeta {
    if (!isValidSessionId(id)) throw new Error("unknown session");
    const rows = this.sql
      .exec<{ id: string; title: string; started_at: number; ended_at: number | null }>(
        "SELECT id, title, started_at, ended_at FROM sessions WHERE id = ?",
        id
      )
      .toArray();
    if (rows.length === 0) throw new Error("unknown session");
    return rows[0];
  }

  createSession(rawTitle?: string): SessionMeta {
    const now = Date.now() / 1000;
    const d = new Date(now * 1000);
    const cleaned = String(rawTitle || "")
      .replace(/[\x00-\x1f\x7f]+/g, " ")
      .trim()
      .slice(0, 80);
    const title = cleaned || `Session ${d.toISOString().slice(0, 16).replace("T", " ")}`;
    const datePart = d.toISOString().slice(0, 10);
    const hhmm = d.toISOString().slice(11, 16).replace(":", "");
    const hhmmss = d.toISOString().slice(11, 19).replaceAll(":", "");
    const slug = slugify(title);
    let id = `${datePart}_${hhmm}_${slug}`;
    if (this.sql.exec("SELECT 1 FROM sessions WHERE id = ?", id).toArray().length > 0) {
      id = `${datePart}_${hhmmss}_${slug}`;
    }
    let n = 2;
    while (this.sql.exec("SELECT 1 FROM sessions WHERE id = ?", id).toArray().length > 0) {
      id = `${datePart}_${hhmmss}_${slug.slice(0, 44)}-${n++}`;
    }
    this.sql.exec(
      "INSERT INTO sessions(id, title, started_at, ended_at) VALUES (?, ?, ?, NULL)",
      id,
      title,
      now
    );
    return { id, title, started_at: now, ended_at: null };
  }

  endSession(id: string): SessionMeta {
    const meta = this.getMetaOrThrow(id);
    if (meta.ended_at === null) {
      const now = Date.now() / 1000;
      this.sql.exec("UPDATE sessions SET ended_at = ? WHERE id = ?", now, id);
      meta.ended_at = now;
    }
    return meta;
  }

  listSessions(): SessionMeta[] {
    return this.sql
      .exec<SessionMeta>("SELECT id, title, started_at, ended_at FROM sessions ORDER BY started_at DESC LIMIT 100")
      .toArray();
  }

  pickSession(query?: string | null): SessionMeta | null {
    const metas = this.listSessions();
    if (!metas.length) return null;
    if (!query) return metas[0];
    const exact = metas.find((m) => m.id === query);
    if (exact) return exact;
    const needle = slugify(query);
    if (!needle) return null;
    return metas.find((m) => slugify(m.title).includes(needle)) ?? null;
  }

  getPhrases(id: string): PhraseRow[] {
    this.getMetaOrThrow(id);
    return this.sql
      .exec<{ t: number; f: number; speaker: string; source: string; text: string; photo: string }>(
        "SELECT t, f, speaker, source, text, photo FROM phrases WHERE session_id = ? ORDER BY t ASC",
        id
      )
      .toArray()
      .map((r) => ({
        t: r.t,
        f: r.f,
        x: r.text,
        m: r.source,
        ...(r.speaker ? { h: r.speaker } : {}),
        ...(r.photo ? { photo: r.photo } : {}),
      }));
  }

  appendPhrases(id: string, phrases: Array<{ t: number; f?: number; x: string; m?: string; h?: string; photo?: string }>): number {
    const meta = this.getMetaOrThrow(id);
    let count = 0;
    for (const p of phrases) {
      const text = String(p.x || "")
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 2000);
      if (!text) continue;
      const t = Number.isFinite(p.t) ? Number(p.t) : Date.now() / 1000;
      const f = Number.isFinite(p.f) ? Math.max(t, Number(p.f)) : t;
      const source = String(p.m || "ai").slice(0, 12);
      const speaker = String(p.h || "")
        .toLowerCase()
        .replace(/[^a-z0-9_-]/g, "")
        .slice(0, 12);
      const photo = p.photo && isValidPhotoName(p.photo) ? p.photo : "";
      this.sql.exec(
        "INSERT INTO phrases(session_id, t, f, speaker, source, text, photo) VALUES (?, ?, ?, ?, ?, ?, ?)",
        id,
        t,
        f,
        speaker,
        source,
        text,
        photo
      );
      this.sql.exec(
        "INSERT INTO phrases_fts(session_id, session_title, ts, speaker, text) VALUES (?, ?, ?, ?, ?)",
        id,
        meta.title,
        t,
        speaker,
        text
      );
      count++;
    }
    return count;
  }

  saveNotes(id: string, notes: string): { bytes: number; updated_at: number } {
    this.getMetaOrThrow(id);
    const trimmed = String(notes || "").slice(0, 100_000);
    this.sql.exec("UPDATE sessions SET notes = ? WHERE id = ?", trimmed, id);
    return { bytes: new TextEncoder().encode(trimmed).length, updated_at: Date.now() / 1000 };
  }

  readNotes(id: string): string {
    this.getMetaOrThrow(id);
    const row = this.sql.exec<{ notes: string }>("SELECT notes FROM sessions WHERE id = ?", id).one();
    return row.notes || "";
  }

  saveSummary(id: string, summary: string): { bytes: number; updated_at: number } {
    this.getMetaOrThrow(id);
    const trimmed = String(summary || "").slice(0, 100_000);
    this.sql.exec("UPDATE sessions SET summary = ? WHERE id = ?", trimmed, id);
    return { bytes: new TextEncoder().encode(trimmed).length, updated_at: Date.now() / 1000 };
  }

  readSummary(id: string): string {
    this.getMetaOrThrow(id);
    const row = this.sql.exec<{ summary: string }>("SELECT summary FROM sessions WHERE id = ?", id).one();
    return row.summary || "";
  }

  savePhoto(id: string, jpegBytes: Uint8Array, note = ""): PhotoMeta {
    this.getMetaOrThrow(id);
    if (!isValidJpeg(jpegBytes)) throw new Error("invalid JPEG payload");
    const ts = Date.now() / 1000;
    const d = new Date(ts * 1000);
    const hhmmss = d.toISOString().slice(11, 19).replaceAll(":", "");
    const ms = String(Math.floor((ts % 1) * 1000)).padStart(3, "0");
    let name = `p_${hhmmss}_${ms}.jpg`;
    let n = 2;
    while (this.sql.exec("SELECT 1 FROM photos WHERE name = ?", name).toArray().length > 0) {
      name = `p_${hhmmss}_${ms}_${n++}.jpg`;
    }
    const cleanNote = String(note || "")
      .replace(/[\x00-\x1f\x7f]+/g, " ")
      .trim()
      .slice(0, 160);
    let bin = "";
    for (let i = 0; i < jpegBytes.length; i += 8192) {
      bin += String.fromCharCode(...jpegBytes.subarray(i, i + 8192));
    }
    const b64 = btoa(bin);
    this.sql.exec(
      "INSERT INTO photos(name, session_id, t, note, bytes, jpeg_b64) VALUES (?, ?, ?, ?, ?, ?)",
      name,
      id,
      ts,
      cleanNote,
      jpegBytes.length,
      b64
    );
    const marker = `[Photo: ${name}]` + (cleanNote ? ` ${cleanNote}` : "");
    this.appendPhrases(id, [{ t: ts, f: ts, x: marker, m: "photo", photo: name }]);
    return { photo: name, t: Math.round(ts * 100) / 100, bytes: jpegBytes.length, note: cleanNote };
  }

  listPhotos(id: string): PhotoMeta[] {
    this.getMetaOrThrow(id);
    return this.sql
      .exec<{ name: string; t: number; bytes: number; note: string }>(
        "SELECT name, t, bytes, note FROM photos WHERE session_id = ? ORDER BY t ASC",
        id
      )
      .toArray()
      .map((r) => ({ photo: r.name, t: r.t, bytes: r.bytes, note: r.note }));
  }

  readPhoto(id: string, name: string): Uint8Array {
    this.getMetaOrThrow(id);
    if (!isValidPhotoName(name)) throw new Error("unknown photo");
    const rows = this.sql
      .exec<{ jpeg_b64: string }>("SELECT jpeg_b64 FROM photos WHERE session_id = ? AND name = ?", id, name)
      .toArray();
    if (rows.length === 0) throw new Error("unknown photo");
    const bin = atob(rows[0].jpeg_b64);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  photoContext(session?: string | null, photoName?: string | null, windowS = 90) {
    const meta = this.pickSession(session);
    if (!meta) return null;
    if (photoName && !isValidPhotoName(photoName)) return null;
    const rows = photoName
      ? this.sql
          .exec<{ name: string; t: number; bytes: number; jpeg_b64: string }>(
            "SELECT name, t, bytes, jpeg_b64 FROM photos WHERE session_id = ? AND name = ?",
            meta.id,
            photoName
          )
          .toArray()
      : this.sql
          .exec<{ name: string; t: number; bytes: number; jpeg_b64: string }>(
            "SELECT name, t, bytes, jpeg_b64 FROM photos WHERE session_id = ? ORDER BY t DESC LIMIT 1",
            meta.id
          )
          .toArray();
    if (rows.length === 0) return null;
    const p = rows[0];
    const win = Math.max(5, Math.min(Number.isFinite(windowS) ? windowS : 90, 600));
    const nearby = this.sql
      .exec<{ t: number; f: number; speaker: string; source: string; text: string }>(
        "SELECT t, f, speaker, source, text FROM phrases WHERE session_id = ? AND ABS(t - ?) <= ? ORDER BY t ASC",
        meta.id,
        p.t,
        win
      )
      .toArray();
    const tz = this.tz();
    const lines = nearby.map(
      (r) => `[${formatClock(r.t, tz)}] ${speakerPrefix(r.speaker)}${cleanUntrusted(r.text, 4000)}`
    );
    const header = `Session: <live_transcript>${cleanUntrusted(meta.title, 80)}</live_transcript> · photo ${cleanUntrusted(p.name, 40)} taken at ${formatClock(p.t, tz)} · ±${win} s window (${nearby.length} phrases)`;
    const body = (lines.length ? lines.join("\n") : "(no phrases near this photo)").slice(0, MAX_CHARS);
    return {
      session: meta,
      photo: { photo: p.name, t: p.t, bytes: p.bytes },
      jpeg_b64: p.jpeg_b64,
      plainText: `${header.replaceAll("<live_transcript>", "").replaceAll("</live_transcript>", "")}\n${body}`,
      fencedText: fenceText(`${header}\n<live_transcript>\n${body}\n</live_transcript>`),
    };
  }

  tail(session?: string | null, minutes = 10, since?: number | null) {
    const meta = this.pickSession(session);
    if (!meta) return null;
    const all = this.getPhrases(meta.id);
    const lastPhrase = all.length ? all[all.length - 1].f : null;
    const now = Date.now() / 1000;
    const active = meta.ended_at === null && now - (lastPhrase ?? meta.started_at) < INACTIVE_S;
    const mins = Math.max(0.5, Math.min(Number.isFinite(minutes) ? minutes : 10, 240));
    const ref = active ? now : (lastPhrase ?? meta.ended_at ?? now);
    const cutoff = since !== undefined && since !== null && Number.isFinite(since) ? since : ref - mins * 60;
    const chosen = all.filter((f) => f.f >= cutoff);
    const notes = this.readNotes(meta.id).trim();
    const tz = this.tz();
    const startedStr = new Date(meta.started_at * 1000).toISOString().slice(0, 16).replace("T", " ");
    const status = active ? (lastPhrase ? `live, last phrase ${Math.max(0, Math.round(now - lastPhrase))} s ago` : "live") : "ended";

    const sections: string[] = [];
    if (notes) sections.push("-- user scratchpad notes --\n" + cleanUntrusted(notes, 4000));
    const lines = chosen.map((r) => `[${formatClock(r.t, tz)}] ${speakerPrefix(r.h)}${cleanUntrusted(r.x, 4000)}`);
    sections.push(lines.length ? lines.join("\n") : "(no phrases in this window)");
    let body = sections.join("\n");
    if (body.length > MAX_CHARS) body = "…" + body.slice(-MAX_CHARS);

    const cleanTitle = cleanUntrusted(meta.title, 80);
    const plainHeader = `Session: ${cleanTitle} · started ${startedStr} · ${status} · ${chosen.length} of ${all.length} phrases since ${formatClock(cutoff, tz)}`;
    const fencedHeader = `Session: <live_transcript>${cleanTitle}</live_transcript> · started ${startedStr} · ${status} · ${chosen.length} of ${all.length} phrases since ${formatClock(cutoff, tz)}`;
    return {
      session: { ...meta, active, last_phrase: lastPhrase, phrases_total: all.length },
      since: cutoff,
      phrases: chosen,
      provisional: [] as PhraseRow[],
      notes,
      plainText: `${plainHeader}\n${body}`,
      fencedText: fenceText(`${fencedHeader}\n<live_transcript>\n${body}\n</live_transcript>`),
    };
  }

  search(rawQuery: string, session?: string | null, limit = 15) {
    const fts = safeFtsQuery(rawQuery);
    const lim = Math.max(1, Math.min(Number(limit) || 15, 50));
    let hits: SearchHit[] = [];
    if (fts) {
      let targetId: string | null = null;
      if (session) {
        const picked = this.pickSession(session);
        if (!picked) {
          return { hits: [], plainText: `Search results for "${cleanUntrusted(rawQuery, 120)}" (0 matches)\n(no matching phrases)`, fencedText: fenceText(`Search results for "${cleanUntrusted(rawQuery, 120)}" (0 matches)\n<live_transcript>\n(no matching phrases)\n</live_transcript>`) };
        }
        targetId = picked.id;
      }
      hits = targetId
        ? this.sql
            .exec<SearchHit>(
              "SELECT session_id, session_title AS title, ts AS t, speaker AS h, text AS x FROM phrases_fts WHERE phrases_fts MATCH ? AND session_id = ? ORDER BY bm25(phrases_fts), ts DESC LIMIT ?",
              fts,
              targetId,
              lim
            )
            .toArray()
        : this.sql
            .exec<SearchHit>(
              "SELECT session_id, session_title AS title, ts AS t, speaker AS h, text AS x FROM phrases_fts WHERE phrases_fts MATCH ? ORDER BY bm25(phrases_fts), ts DESC LIMIT ?",
              fts,
              lim
            )
            .toArray();
    }
    const tz = this.tz();
    const lines = hits.map((h) => {
      const stamp = `${new Date(h.t * 1000).toISOString().slice(0, 10)} ${formatClock(h.t, tz)}`;
      return `[${stamp}] [${cleanUntrusted(h.title, 60)}] ${speakerPrefix(h.h)}${cleanUntrusted(h.x, 500)}`;
    });
    const body = (lines.length ? lines.join("\n") : "(no matching phrases)").slice(0, MAX_CHARS);
    const header = `Search results for "${cleanUntrusted(rawQuery, 120)}" (${hits.length} matches)`;
    return {
      hits,
      plainText: `${header}\n${body}`,
      fencedText: fenceText(`${header}\n<live_transcript>\n${body}\n</live_transcript>`),
    };
  }

  // ------------------------------------------------------------- OAuth 2.1
  registerClient(clientName: string, redirectUris: string[]) {
    const clientId = `fr_${randomHex(8)}`;
    this.sql.exec(
      "INSERT INTO oauth_clients(client_id, client_name, redirect_uris) VALUES (?, ?, ?)",
      clientId,
      String(clientName || "MCP Client").slice(0, 80),
      JSON.stringify(redirectUris)
    );
    return { client_id: clientId, client_name: clientName, redirect_uris: redirectUris };
  }

  createAuthCode(clientId: string, redirectUri: string, codeChallenge = ""): string {
    const code = randomHex(20);
    const expires = Date.now() / 1000 + 300;
    this.sql.exec(
      "INSERT INTO oauth_codes(code, client_id, redirect_uri, code_challenge, expires_at) VALUES (?, ?, ?, ?, ?)",
      code,
      clientId,
      redirectUri,
      codeChallenge,
      expires
    );
    return code;
  }

  consumeAuthCode(code: string) {
    const rows = this.sql
      .exec<{ client_id: string; redirect_uri: string; code_challenge: string; expires_at: number }>(
        "SELECT client_id, redirect_uri, code_challenge, expires_at FROM oauth_codes WHERE code = ?",
        code
      )
      .toArray();
    if (rows.length === 0) return null;
    this.sql.exec("DELETE FROM oauth_codes WHERE code = ?", code);
    if (rows[0].expires_at < Date.now() / 1000) return null;
    return rows[0];
  }

  issueAccessToken(clientId: string): string {
    const token = `fro_${randomHex(24)}`;
    this.sql.exec(
      "INSERT INTO oauth_tokens(token, client_id, created_at) VALUES (?, ?, ?)",
      token,
      clientId,
      Date.now() / 1000
    );
    return token;
  }

  validateOAuthToken(token: string): boolean {
    if (!token) return false;
    return this.sql.exec("SELECT 1 FROM oauth_tokens WHERE token = ?", token).toArray().length > 0;
  }

  purgeOld(retentionDays: number): number {
    if (!retentionDays || retentionDays <= 0) return 0;
    const cutoff = Date.now() / 1000 - retentionDays * 86400;
    const old = this.sql
      .exec<{ id: string }>("SELECT id FROM sessions WHERE COALESCE(ended_at, started_at) < ?", cutoff)
      .toArray();
    for (const row of old) {
      this.sql.exec("DELETE FROM phrases_fts WHERE session_id = ?", row.id);
      this.sql.exec("DELETE FROM phrases WHERE session_id = ?", row.id);
      this.sql.exec("DELETE FROM photos WHERE session_id = ?", row.id);
      this.sql.exec("DELETE FROM sessions WHERE id = ?", row.id);
    }
    return old.length;
  }
}
