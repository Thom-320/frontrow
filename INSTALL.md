# Frontrow Agent Onboarding Playbook

> **Instructions for AI Agents (Claude Code, Cursor, OpenCode, Codex, Antigravity):**
> Follow these steps to install **Frontrow**, register its MCP server for the user, and verify it works in one pass.

## 1. Detect Environment & Install
Check Python (`>= 3.10`) and OS:

```bash
python3 --version
uname -s
```

Install `frontrow` into an isolated environment (prefer `uv` if installed, otherwise `python3 -m venv`):

```bash
# If installing from GitHub:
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
Ask the user only if unclear; otherwise inspect existing env vars:
- If `GROQ_API_KEY` is set → recommend `FRONTROW_STT=groq` (fast, ~$0.04/hr).
- If `SONIOX_API_KEY` is set → recommend `FRONTROW_STT=soniox` (<0.4 s WebSocket streaming + diarization).
- Otherwise install local `faster-whisper` (`./.venv/bin/pip install -e ".[local]"`) for $0 offline CPU transcription (`FRONTROW_STT=local`).

## 3. Register Frontrow in the User's MCP Client

### Option A: Claude Code (HTTP Streamable or stdio)
```bash
claude mcp add frontrow -- ~/.local/share/frontrow-repo/.venv/bin/frontrow-mcp
```

### Option B: Cursor / Claude Desktop / OpenCode JSON
Add to `.cursor/mcp.json`, `.mcp.json`, or `claude_desktop_config.json`:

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

## 4. Verify & Hand Off to User
1. Start the server (or instruct the user to run `./.venv/bin/frontrow up --share` so they get a phone QR code + `FRONTROW_TOKEN`).
2. Verify discovery and MCP tool listing:
   ```bash
   printf '{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n' | ./.venv/bin/frontrow-mcp
   ```
   Confirm `frontrow_transcript`, `frontrow_photo`, and `frontrow_search` are returned.
3. Tell the user the exact URL to open on their phone/browser and how to start dual-channel Mac capture (`frontrow mac --dual`).
