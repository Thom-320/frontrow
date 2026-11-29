# Live Ears & Eyes MCP (`live-ears-mcp`)

Give **all your AI agents** (Claude Code, Claude Web, ChatGPT, Cursor, OpenCode, Codex) **live ears and eyes** via MCP — with **zero meeting bots**, **zero external Python runtime dependencies** for the core server, and audio that **never touches disk**.

- **Phone PWA (`/`):** Open from iPhone or Android (over localhost, LAN, or Tailscale) to stream live speech + snap board/slide photos directly into the session timeline.
- **Dual-channel desktop audio (`live-ears-mac-sensor`):** Stream both your microphone (`--speaker me`) and system/Zoom/Meet audio (`--speaker remote`) simultaneously into one unified transcript.
- **Two-tier latency:** Optional **0.5 s provisional text** over WebSocket (Vosk) upgraded in ~4–6 s by **firm STT**:
  - **Local (`faster-whisper`)** — \$0, private CPU inference
  - **Groq (`whisper-large-v3-turbo`)** — ~\$0.04/hr
  - **Soniox (`stt-rt-v6`)** — ~\$0.12/hr with automatic speaker diarization (`[S1]` / `[S2]`)
- **Dual MCP transports out of the box:**
  - **Stdio (`live-ears-mcp`)** for local CLI/IDE agents (Claude Code, Cursor, OpenCode, Claude Desktop)
  - **Built-in Streamable HTTP (`POST /mcp`)** with Bearer token auth for remote/mobile/web connectors

---

## Architecture

```mermaid
flowchart LR
    Phone["Phone / Browser PWA<br/>Mic + Board Camera"] -->|WS PCM16 / POST JPEG| Server
    Mac["Desktop Audio Sensor<br/>Mic (me) + System Audio (remote)"] -->|POST WAV chunks| Server
    Custom["Custom Sensors<br/>POST /api/sessions/&lt;id&gt;/phrases"] --> Server

    subgraph Server["live-ears-server (RAM audio queue, text+JPEG store)"]
        STT["Pluggable STT<br/>Local Whisper | Groq | Soniox"]
        Store["Session Store<br/>phrases.jsonl + provisional.json + photos/"]
        MCP["Built-in HTTP MCP (/mcp)<br/>live_transcript + live_photo"]
    end

    MCP -->|Streamable HTTP| Remote["ChatGPT / Claude Web"]
    Server -->|HTTP| Bridge["live-ears-mcp (stdio)"] --> LocalAgents["Claude Code / Cursor / OpenCode"]
```

---

## 30-Second Quickstart

### Option A: Pure Python (zero external deps with Groq or Soniox)

```bash
git clone https://github.com/Thom-320/live-ears-mcp.git
cd live-ears-mcp
python3 -m venv .venv && source .venv/bin/activate
pip install -e .

# Run locally with Groq (~$0.04/hr), or install `pip install -e ".[local]"` for $0 faster-whisper
export LIVE_EARS_STT=groq
export GROQ_API_KEY=your_key_here
live-ears-server
```

Open `http://127.0.0.1:8796/` in your browser, click **Start recording**, and use the camera button (**Snap board / slide**) at any time.

### Option B: Docker Compose (with local `faster-whisper`)

```bash
cp .env.example .env
# Edit LIVE_EARS_TOKEN in .env
docker compose up -d
```

---

## Connect Your Agents

### 1. Claude Code / Cursor / OpenCode (stdio MCP)

Add to `.mcp.json` or `~/.claude.json`:

```json
{
  "mcpServers": {
    "live-ears": {
      "command": "/path/to/live-ears-mcp/.venv/bin/live-ears-mcp",
      "env": {
        "LIVE_EARS_URL": "http://127.0.0.1:8796",
        "LIVE_EARS_TOKEN": ""
      }
    }
  }
}
```

### 2. Streamable HTTP MCP (`/mcp`)

Point any HTTP-capable MCP client at `http://<your-host>:8796/mcp` with header:

```text
Authorization: Bearer <LIVE_EARS_TOKEN>
```

Exposes two read-only tools:
- `live_transcript(minutes=10, session=None)` — returns live provisional + firm transcript lines with speaker tags and timestamps.
- `live_photo(photo=None, session=None, window_s=90)` — returns the latest (or named) board/slide JPEG as an MCP `image` block alongside `±window_s` seconds of spoken transcript around when the photo was taken.

---

## Multi-Channel Desktop Audio (Meetings without Bots)

On macOS with `ffmpeg` installed (and a virtual loopback device such as BlackHole or Microsoft Teams Audio for remote participants):

```bash
# List audio devices
live-ears-mac-sensor --list

# Stream your own mic tagged as (You)
live-ears-mac-sensor --device "MacBook Pro Microphone" --speaker me --title "1:1 Sync"

# In a second terminal, join the same active session with remote audio tagged as (Remote)
live-ears-mac-sensor --device "Microsoft Teams Audio" --speaker remote
```

---

## Pluggable STT Backends & Domain Glossaries

| Backend (`LIVE_EARS_STT`) | Cost | Latency | Notes |
|---|---|---|---|
| `local` (`faster-whisper`) | \$0 | ~2–5 s after pause | CPU `int8`, automatic idle unload |
| `groq` (`whisper-large-v3-turbo`) | ~\$0.04 / hr | ~0.5–1.5 s after pause | Falls back to `local` on error |
| `soniox` (`stt-rt-v6`) | ~\$0.12 / hr | ~1 s after pause | Native speaker diarization `[S1]` / `[S2]` |

Boost technical accuracy for lectures or meetings by setting `LIVE_EARS_GLOSSARIES=/path/to/glossaries.json`:

```json
{
  "robotics": "kinematics, Jacobian, quaternion, PID controller, Kalman filter, SLAM",
  "distributed": "Raft, Paxos, quorum, vector clock, idempotency, backpressure"
}
```

When a session title matches a key, those terms are automatically injected as decoder context (`initial_prompt` / Soniox `context.terms`).

---

## Extensible Sensor Protocol

Any external device or script can feed a session over HTTP:
- `POST /api/sessions` → `{"title": "..."}`
- `POST /api/sessions/<id>/audio?speaker=<tag>` (WAV mono 16-bit 16 kHz, `X-Start-Ms: <epoch_ms>`)
- `POST /api/sessions/<id>/photo` (`image/jpeg`, optional `X-Note: ...`)
- `POST /api/sessions/<id>/phrases` (`{"phrases": [{"t": epoch_s, "f": epoch_s, "x": "text", "h": "tag"}]}`)

---

## Security & Privacy

- **Audio never touches disk:** PCM buffers live in memory only while queued for transcription and are immediately discarded.
- **Prompt-injection defense:** Transcripts and photos are treated as untrusted data. All MCP outputs normalize/strip invisible control characters and wrap text inside per-call randomized `<live_transcript id="<hex>">` fences with `provenance.untrusted_content = true`.
- **Fail-closed remote binding:** Refuses to bind non-loopback interfaces (`0.0.0.0`) unless `LIVE_EARS_TOKEN` or `LIVE_EARS_TAILSCALE_USERS` is configured.

---

## Development

```bash
python3 -m unittest discover -s tests -v
```

MIT License — see [LICENSE](LICENSE).
