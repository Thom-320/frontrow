import type { Env, PhotoMeta, PhraseRow } from "./types";

const HALLUCINATIONS =
  /(amara\.org|subtitles by|subscribe|thanks for watching|subt[ií]tulos (realizados )?por|suscr[ií]bete|gracias por ver el video|^\W*(thank you|thanks|gracias|m[uú]sica|music)\W*$)/i;

function bytesToBase64(bytes: Uint8Array): string {
  let bin = "";
  for (let i = 0; i < bytes.length; i += 8192) {
    bin += String.fromCharCode(...bytes.subarray(i, i + 8192));
  }
  return btoa(bin);
}

async function transcribeWithGroq(
  apiKey: string,
  wavBytes: Uint8Array,
  prompt: string,
  lang: string,
  startS: number
): Promise<PhraseRow[]> {
  const form = new FormData();
  form.append("model", "whisper-large-v3-turbo");
  if (lang && lang.toLowerCase() !== "auto") form.append("language", lang);
  form.append("response_format", "verbose_json");
  if (prompt) form.append("prompt", prompt);
  form.append("file", new Blob([wavBytes], { type: "audio/wav" }), "audio.wav");

  const resp = await fetch("https://api.groq.com/openai/v1/audio/transcriptions", {
    method: "POST",
    headers: { Authorization: `Bearer ${apiKey}` },
    body: form,
  });
  if (!resp.ok) throw new Error(`Groq HTTP ${resp.status}`);
  const data = (await resp.json()) as {
    text?: string;
    segments?: Array<{ text?: string; start?: number; end?: number; no_speech_prob?: number; avg_logprob?: number }>;
  };

  const out: PhraseRow[] = [];
  if (Array.isArray(data.segments) && data.segments.length > 0) {
    for (const seg of data.segments) {
      const text = String(seg.text || "").trim();
      if (!text || HALLUCINATIONS.test(text)) continue;
      if ((seg.no_speech_prob ?? 0) > 0.6 && (seg.avg_logprob ?? 0) < -1.0) continue;
      out.push({
        t: startS + Number(seg.start || 0),
        f: startS + Number(seg.end || 6),
        x: text,
        m: "groq",
      });
    }
  } else {
    const text = String(data.text || "").trim();
    if (text && !HALLUCINATIONS.test(text)) {
      out.push({ t: startS, f: startS + 6, x: text, m: "groq" });
    }
  }
  return out;
}

async function transcribeWithWorkersAI(
  ai: Ai,
  wavBytes: Uint8Array,
  prompt: string,
  lang: string,
  startS: number
): Promise<PhraseRow[]> {
  const input: Record<string, unknown> = {
    audio: bytesToBase64(wavBytes),
  };
  if (lang && lang.toLowerCase() !== "auto") input.language = lang;
  if (prompt) input.initial_prompt = prompt;

  const res = (await (ai as unknown as { run: (m: string, i: unknown) => Promise<unknown> }).run(
    "@cf/openai/whisper-large-v3-turbo",
    input
  )) as { text?: string; segments?: Array<{ text?: string; start?: number; end?: number }> };

  const out: PhraseRow[] = [];
  if (Array.isArray(res?.segments) && res.segments.length > 0) {
    for (const seg of res.segments) {
      const text = String(seg.text || "").trim();
      if (!text || HALLUCINATIONS.test(text)) continue;
      out.push({
        t: startS + Number(seg.start || 0),
        f: startS + Number(seg.end || 6),
        x: text,
        m: "cf-whisper",
      });
    }
  } else {
    const text = String(res?.text || "").trim();
    if (text && !HALLUCINATIONS.test(text)) {
      out.push({ t: startS, f: startS + 6, x: text, m: "cf-whisper" });
    }
  }
  return out;
}

export async function transcribeAudio(
  env: Env,
  wavBytes: Uint8Array,
  title: string,
  previousPhrases: PhraseRow[],
  startS: number,
  speaker?: string
): Promise<PhraseRow[]> {
  const lang = (env.FRONTROW_LANG || "en").trim();
  const tail = previousPhrases
    .slice(-3)
    .map((p) => p.x)
    .join(" ")
    .slice(-240);
  const prompt = [title, tail].filter(Boolean).join(". ").slice(0, 400);

  let rows: PhraseRow[] = [];
  if (env.GROQ_API_KEY) {
    try {
      rows = await transcribeWithGroq(env.GROQ_API_KEY, wavBytes, prompt, lang, startS);
    } catch {
      rows = await transcribeWithWorkersAI(env.AI, wavBytes, prompt, lang, startS);
    }
  } else {
    rows = await transcribeWithWorkersAI(env.AI, wavBytes, prompt, lang, startS);
  }
  if (speaker) {
    for (const r of rows) r.h = speaker;
  }
  return rows;
}

export async function summarizeSession(
  env: Env,
  title: string,
  notes: string,
  phrases: PhraseRow[],
  photos: PhotoMeta[]
): Promise<string> {
  const transcriptText = phrases
    .slice(-250)
    .map((p) => `[${new Date(p.t * 1000).toISOString().slice(11, 19)}] ${p.h ? `(${p.h}) ` : ""}${p.x}`)
    .join("\n");
  const photoText = photos.slice(-30).map((p) => `- ${p.photo}`).join("\n");

  const messages = [
    {
      role: "system",
      content:
        "You are an expert note enhancer. Given a user's rough scratchpad bullets, captured snapshots, " +
        "and an ASR transcript, produce concise Markdown notes with exact headings:\n" +
        "## Summary\n## Enhanced Notes\n## Action Items & Decisions\n## Captured Boards / Slides",
    },
    {
      role: "user",
      content:
        `Session title: ${title}\n\n` +
        `### User Scratchpad Notes (prioritize & expand):\n${notes.trim() || "(none)"}\n\n` +
        `### Snapshots:\n${photoText || "(none)"}\n\n` +
        `### Transcript:\n${transcriptText || "(empty)"}`,
    },
  ];

  if (env.GROQ_API_KEY) {
    const resp = await fetch("https://api.groq.com/openai/v1/chat/completions", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GROQ_API_KEY}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ model: "llama-3.3-70b-versatile", messages, temperature: 0.2 }),
    });
    if (resp.ok) {
      const data = (await resp.json()) as { choices?: Array<{ message?: { content?: string } }> };
      const txt = data.choices?.[0]?.message?.content?.trim();
      if (txt) return txt;
    }
  }

  const cfRes = (await (env.AI as unknown as { run: (m: string, i: unknown) => Promise<unknown> }).run(
    "@cf/meta/llama-3.1-8b-instruct-fast",
    { messages }
  )) as { response?: string };
  return String(cfRes?.response || "").trim();
}
