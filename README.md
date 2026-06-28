# Sebastian — Personal AI Morning Briefing

A self-hosted morning briefing system that reads your Gmail, Google Calendar, and Google Tasks, summarizes them with Gemini AI, converts the summary to speech, and delivers it to your phone via Telegram every morning at 7 AM.

## Stack

| Component | Role |
|-----------|------|
| n8n (self-hosted, Docker) | Workflow orchestration |
| Gmail API | Fetch overnight emails |
| Google Calendar API | Fetch today's events |
| Google Tasks API | Fetch pending tasks |
| Gemini API (free tier) | Summarize data into briefing text |
| Google TTS | Convert summary to MP3 audio |
| Telegram Bot API | Deliver audio + text to your phone |

## Architecture

```
[Cron 7:00 AM]
      │
      ├──► Gmail API         ─┐
      ├──► Google Calendar   ─┼──► Gemini API ──► Google TTS ──► MP3
      └──► Google Tasks      ─┘          │
                                         └──────────────────────► Telegram
                                                                  (audio + text)
```

## Prerequisites

- Docker + Docker Compose installed on macOS
- A Google account with APIs enabled (see setup below)
- A Telegram bot token
- Gemini API key (free at aistudio.google.com)

## Quick Start

```bash
# 1. Clone and enter the project
git clone <this-repo>
cd sebastian

# 2. Start n8n
docker compose up -d

# 3. Open n8n
open http://localhost:5678
```

n8n stores all data in a named Docker volume (`n8n_data`) so it survives container restarts.

## Google API Setup

### Enable APIs

1. Go to [Google Cloud Console](https://console.cloud.google.com)
2. Create a new project (e.g. `sebastian-briefing`)
3. Enable these APIs:
   - Gmail API
   - Google Calendar API
   - Tasks API
   - Cloud Text-to-Speech API

### Create OAuth 2.0 Credentials

1. Go to **APIs & Services → Credentials → Create Credentials → OAuth client ID**
2. Application type: **Web application**
3. Authorized redirect URIs: `http://localhost:5678/rest/oauth2-credential/callback`
4. Download the JSON — you'll need the **Client ID** and **Client Secret** in n8n

### Connect in n8n

In n8n, add credentials for:
- **Google OAuth2 API** (shared credential used by Gmail, Calendar, Tasks nodes)
- **Google Cloud Natural Language / TTS** — use a Service Account JSON key or the same OAuth2 credential

## Gemini API Setup

1. Go to [Google AI Studio](https://aistudio.google.com/app/apikey)
2. Create an API key (free tier is sufficient)
3. In n8n, store it as an **HTTP Header Auth** credential:
   - Name: `Gemini API`
   - Header: `x-goog-api-key`
   - Value: `<your-api-key>`

## Telegram Bot Setup

1. Message [@BotFather](https://t.me/BotFather) on Telegram → `/newbot`
2. Copy the **bot token**
3. Start a chat with your new bot, then get your **chat ID**:
   ```
   https://api.telegram.org/bot<TOKEN>/getUpdates
   ```
4. In n8n, add a **Telegram** credential with the bot token

## n8n Workflow

Import or build the workflow with these nodes in order:

| # | Node | Type | Purpose |
|---|------|------|---------|
| 1 | Morning Trigger | Schedule | Fires at 07:00 Asia/Bangkok daily |
| 2 | Fetch Emails | Gmail | Last 12h, unread, inbox |
| 3 | Fetch Events | Google Calendar | Today's events |
| 4 | Fetch Tasks | Google Tasks | Incomplete tasks |
| 5 | Build Prompt | Code (JS) | Merge data into a Gemini prompt |
| 6 | Gemini Summary | HTTP Request | POST to Gemini API |
| 7 | Google TTS | HTTP Request | POST summary text, receive MP3 base64 |
| 8 | Decode Audio | Code (JS) | Base64 → binary file |
| 9 | Send Audio | Telegram | Send MP3 to your chat |
| 10 | Send Text | Telegram | Send summary text to your chat |

### Gemini API Request

- **Method:** POST  
- **URL:** `https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent`
- **Auth:** Header `x-goog-api-key: <your-key>`
- **Body:**
```json
{
  "contents": [{
    "parts": [{ "text": "{{ $json.prompt }}" }]
  }]
}
```

### Google TTS API Request

- **Method:** POST  
- **URL:** `https://texttospeech.googleapis.com/v1/text:synthesize`
- **Auth:** Google OAuth2
- **Body:**
```json
{
  "input": { "text": "{{ $json.summary }}" },
  "voice": { "languageCode": "en-US", "name": "en-US-Neural2-F" },
  "audioConfig": { "audioEncoding": "MP3" }
}
```
The response contains `audioContent` (base64-encoded MP3).

## Suggested Gemini Prompt Template

```
You are Sebastian, a personal assistant. Give a concise morning briefing in 3 sections:

EMAILS (last 12 hours):
{{ $json.emails }}

TODAY'S CALENDAR:
{{ $json.events }}

TASKS:
{{ $json.tasks }}

Keep the briefing under 200 words. Lead with the most important item.
Start with: "Good morning. Here is your briefing for [today's date]."
```

## Environment Variables (docker-compose)

| Variable | Value | Purpose |
|----------|-------|---------|
| `GENERIC_TIMEZONE` | `Asia/Bangkok` | Schedules use local time |
| `TZ` | `Asia/Bangkok` | Container system clock |
| `N8N_DIAGNOSTICS_ENABLED` | `false` | Disable telemetry |
| `N8N_VERSION_NOTIFICATIONS_ENABLED` | `false` | Suppress update popups |
| `N8N_TEMPLATES_ENABLED` | `false` | Cleaner UI |

## Useful Commands

```bash
# Start
docker compose up -d

# Stop
docker compose down

# View logs
docker compose logs -f n8n

# Restart
docker compose restart n8n

# Backup n8n data
docker run --rm -v sebastian_n8n_data:/data -v $(pwd):/backup alpine \
  tar czf /backup/n8n-backup.tar.gz -C /data .
```

## Project Structure

```
sebastian/
├── docker-compose.yml   # n8n container definition
└── README.md            # This file
```

Workflow JSON exports (once built) can be saved to `workflows/` for version control.
