# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

Sebastian is a self-hosted personal AI morning briefing system. n8n (Docker) orchestrates a daily 9 AM Asia/Bangkok workflow that reads Gmail + Google Calendar (Formula 1 calendar) + Google Tasks + Weather (Open-Meteo), summarizes with Gemini, converts to speech via Gemini TTS, and sends audio + text to Telegram and plays on Mac speakers.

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
Schedule (9AM) → Gmail + Get Calendar Events + Get Task Lists + Get Weather (parallel)
                                                 → Split Task Lists → Get Tasks Per List
              → Merge → Build Gemini Prompt (Code node)
              → Gemini Summary (HTTP Request) → Extract Summary Text (Code node)
              → Gemini TTS (HTTP Request) → Decode Audio (Code node)
              → Send Audio (Telegram) + Send Text (Telegram) + Play on Mac (HTTP → audio_server.py)
```

**Key node details:**
- **Get Emails**: Gmail node, `format=full`, limit 10. n8n Gmail node (typeVersion 2.1) extracts `Subject`, `From`, `To` as **top-level fields** on the item — do NOT read from `payload.headers` (it only contains `mimeType`). Use `i.json.Subject` / `i.json.From` directly.
- **Get Calendar Events**: HTTP Request to Google Calendar API, Formula 1 calendar (`62c7bb20...@group.calendar.google.com`), `singleEvents=true` required for recurring events.
- **Get Task Lists**: HTTP Request to `tasks.googleapis.com/tasks/v1/users/@me/lists` — fetches all task lists, not just `@default`.
- **Split Task Lists**: Code node that splits the list response into one item per list (`{ listId, listTitle }`).
- **Get Tasks Per List**: HTTP Request to `tasks.googleapis.com/tasks/v1/lists/{{ encodeURIComponent($json.listId) }}/tasks` — runs once per list.
- **Get Weather**: HTTP GET to `https://api.open-meteo.com/v1/forecast` — Bangkok coords (`lat=13.7563, lon=100.5018`), no API key. Fetches `current` (temp, feels-like, humidity, wind, precip, weather_code) and `daily` (max/min temp, precipitation_sum). Identified in Build Gemini Prompt by presence of `current` + `daily` + `latitude` fields.
- **Merge All Data**: `mode=append`, `numberInputs=4` (emails, calendar, tasks, weather).
- **Build Gemini Prompt**: Tasks filtered to due-today only using Bangkok-timezone date string (`en-CA` locale). Tasks response is `{ kind: "tasks#tasks", items: [...] }` — must unwrap `items`. Weather section uses WMO code map to convert numeric `weather_code` to text (e.g. `80` → `"Rain showers"`).
- **Gemini Summary**: `gemini-2.5-flash` (current). `gemini-2.5-flash-lite` is the lighter fallback. Uses `maxOutputTokens: 2048`.
- **Extract Summary Text**: Uses `parts.find(p => !p.thought && p.text)` to skip thinking parts from thinking models.
- **Gemini TTS**: `gemini-2.5-flash-preview-tts`, voice `Charon`. Returns raw PCM audio — little-endian (do NOT byte-swap). TTS models do NOT support `systemInstruction`. The Decode Audio code node wraps it in a WAV header; `sampleRate` must go at header offset 24, not 26.
- **Play on Mac**: HTTP POST to `http://host.docker.internal:8765/play` with `$input.first().binary.audio.data` (base64 WAV). Handled by `audio_server.py` running as a LaunchAgent.

## Mac Wake Schedule

The Mac is scheduled to wake before n8n fires and sleep after it completes:

```bash
sudo pmset repeat wake MTWRFSU 08:55:00 sleep MTWRFSU 09:15:00
# Verify:
pmset -g sched
```

This is necessary when running on battery with the lid closed — without it, macOS sleeps before 9 AM and n8n misses the cron trigger.

**Caveat:** Apple Silicon enters *hibernation* (not regular sleep) on battery + lid closed. pmset wake alarms are ignored in hibernation. To make scheduled wakes reliable on battery, disable hibernation:

```bash
sudo pmset -b hibernatemode 0   # regular sleep on battery (not hibernate)
sudo pmset -b standby 0         # disable standby
```

Without this, the 9 AM trigger only fires if the Mac is plugged in or the lid is open at 9 AM.

## Docker / Container Notes

- `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` must be set in `docker-compose.yml` environment to allow `$env.TELEGRAM_CHAT_ID` in node expressions (blocked by default in n8n 2.27.4).
- Use `docker stop sebastian-n8n && docker rm sebastian-n8n && docker compose up -d` (not `docker start`) to pick up env var changes — `docker start` reuses the old container.
- Removing the container wipes the SQLite DB. Run `provision.py` to restore, then re-authorize Google OAuth creds in browser.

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
json.dump({"workflowData": wf, "runData": None, "startNodes": ["Every Morning 9AM"], "destinationNode": ""}, open('/tmp/run.json','w'))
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
- `push_workflow.py` must be followed by an activate call — PATCH alone with `active: false` in the JSON silently deregisters crons. `push_workflow.py` now calls activate automatically.
- If 9 AM trigger is missed: check `docker logs n8n | grep -E "Deregistered|Activated"` — "Deregistered" with no re-activation after startup = cron not running. Fix: deactivate + activate via API.

## Gemini Model Notes

| Model | Use | Free tier |
|-------|-----|-----------|
| `gemini-2.5-flash` | Summary (current) | 20 RPM — uses `maxOutputTokens: 2048` |
| `gemini-2.5-flash-lite` | Summary (fallback) | Higher RPM |
| `gemini-2.0-flash` | — | limit 0, requires billing |
| `gemini-2.5-flash-preview-tts` | TTS (current) | — |

## Credentials (n8n)

| Name | Type | Used by |
|------|------|---------|
| `Gemini API` | httpHeaderAuth (`x-goog-api-key`) | Gemini Summary, Gemini TTS |
| `Google OAuth2 (Sebastian) - Gmail` | gmailOAuth2 | Get Emails |
| `Google OAuth2 (Sebastian) - Calendar` | googleCalendarOAuth2Api | Get Calendar Events |
| `Google OAuth2 (Sebastian) - Tasks` | googleTasksOAuth2Api | Get Task Lists, Get Tasks Per List |
| `Telegram Bot (Sebastian)` | telegramApi | Send Audio, Send Text Summary |

All secrets come from `.env` (gitignored). See `.env.example` for required keys.
