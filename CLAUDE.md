# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

Sebastian is a self-hosted personal AI morning briefing system. n8n (Docker) orchestrates a daily 7 AM Asia/Bangkok workflow that reads Gmail + Google Calendar (Formula 1 calendar) + Google Tasks, summarizes with Gemini, converts to speech via Gemini TTS, and sends audio + text to Telegram.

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
```

After `provision.py`, open http://localhost:5678/credentials and manually authorize the three Google OAuth2 credentials in the browser — this cannot be automated.

## Architecture

Everything lives in a single n8n workflow (`workflows/sebastian-morning-briefing.json`, workflow ID `ZfzZsV6BpgcU7cwX` on the local instance).

**Data flow:**
```
Schedule (7AM) → Gmail + Google Calendar + Google Tasks (parallel)
              → Merge → Build Gemini Prompt (Code node)
              → Gemini Summary (HTTP Request) → Extract Text (Code node)
              → Gemini TTS (HTTP Request) → Decode Audio (Code node)
              → Send Audio (Telegram) + Send Text (Telegram)
```

**Key node details:**
- **Get Emails**: Gmail node, `format=full` required (not `simple=true`) so `payload.headers` is available for subject/sender extraction. Limit 10.
- **Get Calendar Events**: HTTP Request to Google Calendar API, Formula 1 calendar (`62c7bb20...@group.calendar.google.com`), `singleEvents=true` required for recurring events.
- **Get Tasks**: HTTP Request directly to `tasks.googleapis.com/tasks/v1/lists/@default/tasks` — n8n's built-in googleTasks node rejects `@default` list ID.
- **Merge All Data**: `mode=append`, `numberInputs=3` (one per data source).
- **Gemini TTS**: Returns raw PCM audio — little-endian (do NOT byte-swap). The Decode Audio code node wraps it in a WAV header; `sampleRate` must go at header offset 24, not 26.

## Modifying the Workflow via API

The workflow is managed via n8n's REST API. Pattern used throughout:

```python
# Login
curl -si -X POST http://localhost:5678/rest/login \
  -H "Content-Type: application/json" \
  -d '{"emailOrLdapLoginId":"...","password":"..."}'
# Extract: n8n-auth=<JWT> from Set-Cookie header

# Update workflow
curl -s -X PATCH http://localhost:5678/rest/workflows/ZfzZsV6BpgcU7cwX \
  -H "Cookie: n8n-auth=<JWT>" \
  -H "Content-Type: application/json" \
  -d '<full workflow JSON>'

# Trigger manual run (always re-fetch workflow first)
curl -s -X POST http://localhost:5678/rest/workflows/ZfzZsV6BpgcU7cwX/run \
  -H "Cookie: n8n-auth=<JWT>" \
  -H "Content-Type: application/json" \
  -d '{"workflowData":<fetched_wf>,"runData":null,"startNodes":["Every Morning 7AM"],"destinationNode":""}'
```

**API quirks:**
- Login field is `emailOrLdapLoginId`, not `email`
- Update uses `PATCH`, not `PUT`
- Activate uses `POST /rest/workflows/{id}/activate` with `{"versionId": "<versionId>"}` in body
- Execution `resultData.runData` is always empty via API (too large) — inspect `workflowData` from the execution snapshot instead to debug node config

## Credentials (n8n)

| Name | Type | Used by |
|------|------|---------|
| `Gemini API` | httpHeaderAuth (`x-goog-api-key`) | Gemini Summary, Gemini TTS |
| `Google OAuth2 (Sebastian) - Gmail` | gmailOAuth2 | Get Emails |
| `Google OAuth2 (Sebastian) - Calendar` | googleCalendarOAuth2Api | Get Calendar Events |
| `Google OAuth2 (Sebastian) - Tasks` | googleTasksOAuth2Api | Get Tasks |
| `Telegram Bot (Sebastian)` | telegramApi | Send Audio, Send Text Summary |

All secrets come from `.env` (gitignored). See `.env.example` for required keys.
