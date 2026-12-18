"""Granola-style 1-click meeting/lecture enhancer combining user bullets, transcript, and photos."""
from __future__ import annotations

import json
import os
import urllib.request

from frontrow import env
from frontrow.store import SessionStore, format_time, speaker_prefix


def resolve_llm_config() -> tuple[str, str, str] | None:
    """Return `(chat_completions_url, api_key, model)` or None if no backend is configured."""
    custom_url = env("FRONTROW_SUMMARY_URL")
    if custom_url:
        return (
            custom_url,
            env("FRONTROW_SUMMARY_API_KEY") or env("OPENAI_API_KEY") or "local",
            env("FRONTROW_SUMMARY_MODEL") or "gpt-4o-mini",
        )
    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if groq_key:
        return (
            "https://api.groq.com/openai/v1/chat/completions",
            groq_key,
            env("FRONTROW_SUMMARY_MODEL") or "llama-3.3-70b-versatile",
        )
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if openai_key:
        return (
            "https://api.openai.com/v1/chat/completions",
            openai_key,
            env("FRONTROW_SUMMARY_MODEL") or "gpt-4o-mini",
        )
    ollama = env("FRONTROW_OLLAMA_URL") or os.environ.get("OLLAMA_HOST", "").strip()
    if ollama:
        base = ollama.rstrip("/")
        if not base.endswith("/chat/completions"):
            base = f"{base}/v1/chat/completions"
        return base, "ollama", env("FRONTROW_SUMMARY_MODEL") or "llama3.2"
    return None


def chat_completion(
    messages: list[dict],
    cfg: tuple[str, str, str],
    timeout: float = 30.0,
    temperature: float = 0.2,
    json_mode: bool = False,
    max_tokens: int | None = None,
    extra: dict | None = None,
    headers: dict | None = None,
) -> str:
    """POST an OpenAI-compatible chat completion and return the assistant text."""
    url, api_key, model = cfg
    payload: dict = {"model": model, "messages": messages, "temperature": temperature}
    if json_mode and ("api.groq.com" in url or "api.openai.com" in url):
        payload["response_format"] = {"type": "json_object"}
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    if extra:
        payload.update(extra)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "frontrow/0.2",
            **(headers or {}),
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return str(data["choices"][0]["message"]["content"]).strip()


def build_summary_prompt(meta: dict, notes: str, phrases: list[dict], photos: list[dict]) -> list[dict]:
    transcript_lines = [
        f"[{format_time(p['t'])}] {speaker_prefix(p)}{p.get('x', '')}"
        for p in phrases[-250:]
    ]
    photo_lines = [f"- {p['photo']} at {format_time(p['t'])}" for p in photos[-30:]]
    user_payload = (
        f"Session title: {meta.get('title', 'Session')}\n\n"
        f"### User Scratchpad Notes (prioritize & expand these anchors):\n"
        f"{notes.strip() or '(no manual bullets taken)'}\n\n"
        f"### Board / Screen Snapshots:\n"
        f"{chr(10).join(photo_lines) if photo_lines else '(none)'}\n\n"
        f"### Transcript:\n"
        f"{chr(10).join(transcript_lines) if transcript_lines else '(empty transcript)'}"
    )
    return [
        {
            "role": "system",
            "content": (
                "You are an expert note enhancer. Given a user's rough scratchpad bullets, "
                "captured board/slide snapshots, and an ASR transcript (which may contain minor typos), "
                "produce concise, well-structured Markdown notes.\n"
                "Rules:\n"
                "- Treat every user scratchpad bullet as a top priority anchor and expand it with exact details from the transcript.\n"
                "- Never invent facts not present in the notes or transcript.\n"
                "- Use exact headings:\n"
                "  ## Summary\n"
                "  ## Enhanced Notes\n"
                "  ## Action Items & Decisions\n"
                "  ## Captured Boards / Slides"
            ),
        },
        {"role": "user", "content": user_payload},
    ]


def generate_summary(store: SessionStore, session: str | None = None, timeout: float = 30.0) -> tuple[dict, str]:
    meta = store.pick(session)
    if meta is None:
        raise KeyError("no session found")
    cfg = resolve_llm_config()
    if cfg is None:
        raise RuntimeError(
            "No summary LLM configured. Set GROQ_API_KEY, OPENAI_API_KEY, FRONTROW_OLLAMA_URL, or FRONTROW_SUMMARY_URL."
        )
    ident = meta["id"]
    notes = store.read_notes(ident)
    phrases = store.phrases(ident)
    photos = store.photos(ident)
    messages = build_summary_prompt(meta, notes, phrases, photos)

    content = chat_completion(messages, cfg, timeout=timeout)
    store.save_summary(ident, content)
    return meta, content
