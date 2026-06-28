# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

Sebastian is a self-hosted personal AI morning briefing system. n8n (Docker) orchestrates a daily 7 AM Asia/Bangkok workflow that reads Gmail + Google Calendar (Formula 1 calendar) + Google Tasks, summarizes with Gemini, converts to speech via Gemini TTS, and sends audio + text to Telegram and plays on Mac speakers.

## Common Commands

```bash
# Start n8n
docker compose up -d

# Stop
docker compose down

# Logs
docker compose logs -f n8n

# First-time setup (after starting n8n)
cp .env.example .env   # fill in values
python3 provision.py   # creates credentials + imports workflow

# Mac audio server (auto-starts via LaunchAgent, manual start if needed)
python3 audio_server.py
```

After `provision.py`, open http://localhost:5678/credentials and manually authorize the three Google OAuth2 credentials in the browser — this cannot be automated.

## Architecture

Everything lives in a single n8n workflow (`workflows/sebastian-morning-briefing.json`, workflow ID `Nnzl9xlORvTjLg5g` on the local instance).

**Data flow:**
```
Schedule (7AM) → Gmail + Get Calendar Events + Get Task Lists (parallel)
                                                 → Split Task Lists → Get Tasks Per List
              → Merge → Build Gemini Prompt (Code node)
              → Gemini Summary (HTTP Request) → Extract Summary Text (Code node)
              → Gemini TTS (HTTP Request) → Decode Audio (Code node)
              → Send Audio (Telegram) + Send Text (Telegram) + Play on Mac (HTTP → audio_server.py)
```

**Key node details:**
- **Get Emails**: Gmail node, `format=full` required (not `simple=true`) so `payload.headers` is available for subject/sender extraction. Limit 10.
- **Get Calendar Events**: HTTP Request to Google Calendar API, Formula 1 calendar (`62c7bb20...@group.calendar.google.com`), `singleEvents=true` required for recurring events.
- **Get Task Lists**: HTTP Request to `tasks.googleapis.com/tasks/v1/users/@me/lists` — fetches all task lists, not just `@default`.
- **Split Task Lists**: Code node that splits the list response into one item per list (`{ listId, listTitle }`).
- **Get Tasks Per List**: HTTP Request to `tasks.googleapis.com/tasks/v1/lists/{{ encodeURIComponent($json.listId) }}/tasks` — runs once per list.
- **Merge All Data**: `mode=append`, `numberInputs=3` (one per data source).
- **Build Gemini Prompt**: Tasks filtered to due-today only using Bangkok-timezone date string (`en-CA` locale). Tasks response is `{ kind: "tasks#tasks", items: [...] }` — must unwrap `items`.
- **Gemini Summary**: `gemini-2.5-flash-lite` — not a thinking model, 512 token limit is sufficient. If switching to `gemini-2.5-flash` (thinking model), use `maxOutputTokens: 2048` and filter `thought: true` parts in Extract Summary Text.
- **Extract Summary Text**: Uses `parts.find(p => !p.thought && p.text)` to skip thinking parts from thinking models.
- **Gemini TTS**: `gemini-3.1-flash-tts-preview`, voice `Charon`. Returns raw PCM audio — little-endian (do NOT byte-swap). TTS models do NOT support `systemInstruction`. The Decode Audio code node wraps it in a WAV header; `sampleRate` must go at header offset 24, not 26.
- **Play on Mac**: HTTP POST to `http://host.docker.internal:8765/play` with `$input.first().binary.audio.data` (base64 WAV). Handled by `audio_server.py` running as a LaunchAgent.

## Mac Audio Server

`audio_server.py` listens on port 8765, receives base64 WAV via POST `/play`, and plays with `afplay`. It runs as a LaunchAgent that starts at login:

```bash
# Install (already done)
cp ~/Library/LaunchAgents/com.sebastian.audioserver.plist  # already in place
launchctl load ~/Library/LaunchAgents/com.sebastian.audioserver.plist

# Check it's running
launchctl list | grep sebastian
# Logs
cat /tmp/sebastian-audio.log
```

## Modifying the Workflow via API

Always write the run payload to a temp file to avoid shell escaping issues:

```python
# Login
curl -si -X POST http://localhost:5678/rest/login \
  -H "Content-Type: application/json" \
  -d '{"emailOrLdapLoginId":"...","password":"..."}'
# Extract: n8n-auth=<JWT> from Set-Cookie header

# Update workflow
curl -s -X PATCH http://localhost:5678/rest/workflows/Nnzl9xlORvTjLg5g \
  -H "Cookie: n8n-auth=<JWT>" \
  -H "Content-Type: application/json" \
  -d @/tmp/workflow.json

# Trigger manual run (always re-fetch workflow first, write payload to file)
json.dump({"workflowData": wf, "runData": None, "startNodes": ["Every Morning 7AM"], "destinationNode": ""}, open('/tmp/run.json','w'))
curl -s -X POST http://localhost:5678/rest/workflows/Nnzl9xlORvTjLg5g/run \
  -H "Cookie: n8n-auth=<JWT>" \
  -H "Content-Type: application/json" \
  -d @/tmp/run.json
```

**API quirks:**
- Login field is `emailOrLdapLoginId`, not `email`
- Update uses `PATCH`, not `PUT`
- Activate uses `POST /rest/workflows/{id}/activate` with `{"versionId": "<versionId>"}` in body
- Execution `resultData.runData` is always empty via API (too large) — inspect `workflowData` from the execution snapshot instead to debug node config
- To find error node: parse `data.data` as JSON (it's a serialized list), scan for strings matching error keywords

## Gemini Model Notes

| Model | Use | Free tier |
|-------|-----|-----------|
| `gemini-2.5-flash-lite` | Summary (current) | Higher RPM |
| `gemini-2.5-flash` | Summary (fallback) | 20 RPM — use `maxOutputTokens: 2048` for thinking overhead |
| `gemini-2.0-flash` | — | limit 0, requires billing |
| `gemini-3.1-flash-tts-preview` | TTS (current) | — |
| `gemini-2.5-flash-preview-tts` | TTS (fallback) | — |

## Credentials (n8n)

| Name | Type | Used by |
|------|------|---------|
| `Gemini API` | httpHeaderAuth (`x-goog-api-key`) | Gemini Summary, Gemini TTS |
| `Google OAuth2 (Sebastian) - Gmail` | gmailOAuth2 | Get Emails |
| `Google OAuth2 (Sebastian) - Calendar` | googleCalendarOAuth2Api | Get Calendar Events |
| `Google OAuth2 (Sebastian) - Tasks` | googleTasksOAuth2Api | Get Task Lists, Get Tasks Per List |
| `Telegram Bot (Sebastian)` | telegramApi | Send Audio, Send Text Summary |

All secrets come from `.env` (gitignored). See `.env.example` for required keys.
