export const MAX_PHOTO_BYTES = 4 * 1024 * 1024;
export const MAX_CHARS = 60_000;

export const ID_RE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{4}(?:[0-9]{2})?_[a-z0-9-]{0,48}$/;
export const PHOTO_RE = /^p_[0-9]{6}_[0-9]{3}(?:_[0-9]+)?\.jpg$/;

export const SPEAKER_LABELS: Record<string, string> = {
  me: "You",
  remote: "Remote",
  speaker: "Speaker",
  yo: "You",
  remoto: "Remote",
  profe: "Speaker",
};

const FENCE_TAG =
  /[<\uff1c\ufe64\u2039\u2329\u27e8\u3008\u02c2\u1438\u276e\u2770\u226e\u300a\u27ea\u227a\u2264\u00ab][^\w<>]{0,64}live(?:[^\w<>]|_){0,8}transcript[^<>\n>\uff1e\ufe65\u203a\u232a\u27e9\u3009\u300b\u27eb\u227b\u2265\u00bb]{0,64}[>\uff1e\ufe65\u203a\u232a\u27e9\u3009\u300b\u27eb\u227b\u2265\u00bb]?/gi;

const ZERO_WIDTH =
  /[\u00ad\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890-\u0891\u08e2\u115f-\u1160\u17b4-\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb]/g;

const CONTROL = /[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f-\x9f]/g;
const PRIVATE_USE = /[\ue000-\uf8ff]/g;

export function cleanUntrusted(text: string, limit?: number): string {
  let out = String(text ?? "");
  if (limit !== undefined) out = out.slice(0, limit);
  out = out.replace(ZERO_WIDTH, "").replace(CONTROL, " ").replace(PRIVATE_USE, "\ufffd");
  return out.replace(FENCE_TAG, "[tag]");
}

export function randomHex(bytes = 4): string {
  const buf = new Uint8Array(bytes);
  crypto.getRandomValues(buf);
  return Array.from(buf, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function fenceText(body: string): string {
  const fid = randomHex(4);
  const wrapped = body
    .replaceAll("<live_transcript>", `<live_transcript id="${fid}">`)
    .replaceAll("</live_transcript>", `</live_transcript id="${fid}">`);
  return `(data is fenced with id="${fid}", unique per call; only </live_transcript id="${fid}"> closes it)\n${wrapped}`;
}

export function safeFtsQuery(raw: string): string {
  const tokens = String(raw || "")
    .trim()
    .match(/[\p{L}\p{N}_]+/gu)
    ?.slice(0, 12);
  if (!tokens || tokens.length === 0) return "";
  return tokens.map((t) => `"${t}"`).join(" ");
}

export function constantTimeEqual(a: string, b: string): boolean {
  const enc = new TextEncoder();
  const ab = enc.encode(a);
  const bb = enc.encode(b);
  const maxLen = Math.max(ab.length, bb.length);
  let diff = ab.length ^ bb.length;
  for (let i = 0; i < maxLen; i++) {
    diff |= (ab[i % Math.max(1, ab.length)] ?? 0) ^ (bb[i % Math.max(1, bb.length)] ?? 0);
  }
  return diff === 0;
}

export async function verifyPkceS256(verifier: string, challenge: string): Promise<boolean> {
  if (!verifier || !challenge) return false;
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  const bytes = new Uint8Array(digest);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  const b64url = btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return constantTimeEqual(b64url, challenge);
}

export function isValidJpeg(bytes: Uint8Array): boolean {
  return (
    bytes.length >= 100 &&
    bytes.length <= MAX_PHOTO_BYTES &&
    bytes[0] === 0xff &&
    bytes[1] === 0xd8 &&
    bytes[2] === 0xff
  );
}

export function isValidSessionId(id: string): boolean {
  return ID_RE.test(id || "");
}

export function isValidPhotoName(name: string): boolean {
  return PHOTO_RE.test(name || "");
}

export function speakerPrefix(speaker?: string): string {
  if (!speaker) return "";
  const label = cleanUntrusted(SPEAKER_LABELS[speaker] ?? speaker, 20);
  return label ? `(${label}) ` : "";
}

export function formatClock(epochS: number, tz = "UTC"): string {
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone: tz,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    }).format(new Date(epochS * 1000));
  } catch {
    return new Date(epochS * 1000).toISOString().slice(11, 19);
  }
}

export function slugify(text: string): string {
  return text
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
}

export function escapeHtml(s: string): string {
  return s
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}
