# Frontrow Agent Onboarding Playbook

> **Instructions for AI Harnesses & Agents (Claude Code, OpenCode, Codex, Antigravity, Cursor):**
> Follow these steps to install **Frontrow**, register its MCP server in the user's harness/client, and verify it works in one pass.

## 1. Detect Environment & Install
Check Python (`>= 3.10`) and OS:

```bash
python3 --version
uname -s
```

Clone and install `frontrow` into an isolated environment:

```bash
git clone https://github.com/Thom-320/frontrow.git ~/.local/share/frontrow-repo || true
cd ~/.local/share/frontrow-repo && git pull --ff-only
python3 -m venv .venv
./.venv/bin/pip install -e ".[screen]"
```

If on **macOS** (`uname -s` == `Darwin`) and `swiftc` is present, compile the zero-driver `ScreenCaptureKit` system audio tap:

```bash
make -C ~/.local/share/frontrow-repo/native/mac-audio-tap
```

## 2. Configure Speech-to-Text Backend
Inspect existing env vars before asking:
- If `GROQ_API_KEY` is set → recommend `FRONTROW_STT=groq` (fast, ~$0.04/hr).
- If `SONIOX_API_KEY` is set → recommend `FRONTROW_STT=soniox` (<0.4 s WebSocket streaming + diarization).
- Otherwise install local `faster-whisper` (`./.venv/bin/pip install -e ".[local]"`) for $0 offline CPU transcription (`FRONTROW_STT=local`).

## 3. Connect the User's Harness, Chatbot, or Client

Detect which clients are configured on the user's machine (`~/.claude.json`, `~/.opencode`, `~/.codex`, `~/.gemini`, etc.) and register Frontrow in them:

### Claude Code
```bash
claude mcp add frontrow -- ~/.local/share/frontrow-repo/.venv/bin/frontrow-mcp
```

### OpenCode / Codex / Antigravity / Claude Desktop / Cursor (JSON MCP config)
Add under `mcpServers` in the user's config file:

```json
{
  "mcpServers": {
    "frontrow": {
      "command": "/ABSOLUTE/PATH/TO/.venv/bin/frontrow-mcp",
      "env": {
        "FRONTROW_URL": "http://127.0.0.1:8796"
      }
    }
  }
}
```

### ChatGPT & Claude Web (Remote HTTP MCP)
Run `frontrow up --share` so the user gets an HTTPS URL (`https://<tunnel>/mcp`) + Bearer token + QR code for their phone.

## 4. Verify & Hand Off to User
1. Confirm `frontrow-mcp` responds to `tools/list`:
   ```bash
   printf '{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n' | ~/.local/share/frontrow-repo/.venv/bin/frontrow-mcp
   ```
   Verify `frontrow_transcript`, `frontrow_photo`, and `frontrow_search` appear.
2. Tell the user the exact command to launch capture + QR (`~/.local/share/frontrow-repo/.venv/bin/frontrow up --share`) and, on macOS, dual-channel capture (`~/.local/share/frontrow-repo/.venv/bin/frontrow mac --dual`).
