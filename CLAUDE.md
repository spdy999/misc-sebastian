# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

Sebastian is a self-hosted personal AI morning briefing system. n8n (Docker) orchestrates a daily 11 AM Asia/Bangkok workflow that reads Gmail + Google Calendar (Formula 1 calendar) + Google Tasks + Weather (Open-Meteo), summarizes with Gemini, converts to speech via Gemini TTS, and sends audio + text to Telegram and plays on Mac speakers.

## Common Commands

```bash
# Full idempotent setup — containers, provisioning, LaunchAgents, pmset.
# Safe to re-run any time, including after recreating the container.
./setup.sh

# Start n8n only
docker compose up -d

# Stop
docker compose down

# Logs
docker compose logs -f n8n

# First-time env config (before setup.sh)
cp .env.example .env   # fill in values

# Force cron re-registration (deactivate + activate cycle)
python3 morning_guard.py --ensure-active

# Mac audio server (auto-starts via LaunchAgent, manual start if needed)
python3 audio_server.py
```

After provisioning a fresh DB (new `n8n_data` volume), open http://localhost:5678/credentials and manually authorize the three Google OAuth2 credentials in the browser — this cannot be automated. The named volume survives `docker compose down` / container recreation; only `docker compose down -v` wipes it.

## Architecture

Everything lives in a single n8n workflow (`workflows/sebastian-morning-briefing.json`, workflow ID `Nnzl9xlORvTjLg5g` on the local instance).

**Data flow:**
```
Schedule (11AM) → Gmail + Get Calendar Events + Get Task Lists + Get Weather (parallel)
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

## Mac Wake Schedule + Morning Guard

Three layers keep the 11 AM trigger reliable on battery with the lid closed:

1. **pmset wake** at 10:55 (sleep at 11:15) — set by `setup.sh`:
   ```bash
   sudo pmset repeat wake MTWRFSU 10:55:00 sleep MTWRFSU 11:15:00
   pmset -g sched   # verify
   ```
2. **Morning guard LaunchAgent** (`com.sebastian.morningguard`, from `launchd/`) fires at 10:55 wrapped in `caffeinate -u -i`. **This is essential**: on battery + lid closed, a pmset wake is only a *DarkWake* and macOS goes back to sleep within ~6 seconds (observed 2026-07-10: pmset woke the Mac at 08:55:00, it re-entered sleep at 08:55:06, and the 9 AM cron never fired). `caffeinate -u` promotes the DarkWake to a full wake and holds it until the guard exits (~11:12). The guard (`morning_guard.py`) also: runs `docker compose up -d`, waits for n8n, cycles deactivate→activate to guarantee cron registration, and at 11:04 triggers the briefing manually if no execution started since 10:50. Logs: `/tmp/sebastian-guard.log`.
3. **Hibernation off on battery** — Apple Silicon ignores RTC wake alarms in hibernation/standby:
   ```bash
   sudo pmset -b hibernatemode 0   # regular sleep on battery (not hibernate)
   sudo pmset -b standby 0         # disable standby
   ```

The briefing time lives in four places that must stay in sync: the workflow cron (`0 11 * * *`), `morning_guard.py` time constants, `launchd/com.sebastian.morningguard.plist` (10:55), and the pmset schedule in `setup.sh`.

## Docker / Container Notes

- `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` must be set in `docker-compose.yml` environment to allow `$env.TELEGRAM_CHAT_ID` in node expressions (blocked by default in n8n 2.27.4).
- Use `docker stop sebastian-n8n && docker rm sebastian-n8n && docker compose up -d` (not `docker start`) to pick up env var changes — `docker start` reuses the old container.
- The SQLite DB lives in the `n8n_data` named volume and survives container recreation. Only `docker compose down -v` (or `docker volume rm`) wipes it — then run `./setup.sh` and re-authorize Google OAuth creds in browser.
- After ANY container recreation, run `python3 morning_guard.py --ensure-active` (or `./setup.sh`) — the DB can say `active=true` while no cron is registered.

## Mac Audio Server

`audio_server.py` listens on port 8765, receives base64 WAV via POST `/play`, and plays with `afplay`. It runs as a LaunchAgent that starts at login. Both LaunchAgents are templated in `launchd/` (with `__REPO__` / `__PYTHON__` placeholders) and installed by `setup.sh`:

```bash
# Install / reinstall both agents
./setup.sh

# Check they're running
launchctl list | grep sebastian   # audioserver + morningguard
# Logs
cat /tmp/sebastian-audio.log
cat /tmp/sebastian-guard.log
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
json.dump({"workflowData": wf, "runData": None, "startNodes": ["Every Morning 11AM"], "destinationNode": ""}, open('/tmp/run.json','w'))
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
- **PATCH always deregisters crons, and `POST /activate` on an already-active workflow is a silent NO-OP** (returns `active: true` but registers nothing). Verified 2026-07-10 by setting a cron 2 min out. Any activate must be preceded by `POST /rest/workflows/{id}/deactivate` — `provision.py`, `push_workflow.py`, and `morning_guard.py` all cycle deactivate→activate now.
- The "Activated workflow ..." log line only appears at n8n startup, NOT on API activation — its absence after an API activate proves nothing. To verify cron registration, temporarily set the cron a couple of minutes out and watch for a `trigger`-mode execution.
- If the 11 AM trigger is missed: check `/tmp/sebastian-guard.log` first (the guard should have caught it), then `docker logs sebastian-n8n | grep Deregistered`. Fix: `python3 morning_guard.py --ensure-active`.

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
