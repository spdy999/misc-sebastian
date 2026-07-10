#!/usr/bin/env bash
# Sebastian — idempotent infrastructure setup.
#
# Safe to re-run any time, including after recreating the Docker container
# or the n8n volume. The repo is the source of truth:
#   - docker-compose.yml     → n8n container (data persists in n8n_data volume)
#   - provision.py           → credentials + workflow import + activation
#   - launchd/*.plist        → audio server + morning guard LaunchAgents
#   - pmset                  → wake 10:55 / sleep 11:15 daily (needs sudo)
#
# Note: if the n8n_data volume was deleted (docker compose down -v), the
# Google OAuth credentials must be re-authorized in the browser afterwards:
# http://localhost:5678/credentials

set -euo pipefail
cd "$(dirname "$0")"

if [ ! -f .env ]; then
    echo "ERROR: .env missing. cp .env.example .env and fill in values." >&2
    exit 1
fi

echo "== [1/4] Docker =="
docker compose up -d

echo "== [2/4] Provision n8n (credentials + workflow + activate) =="
python3 provision.py

echo "== [3/4] LaunchAgents =="
PY="$(command -v python3)"
mkdir -p "$HOME/Library/LaunchAgents"
for tpl in launchd/*.plist; do
    name="$(basename "$tpl")"
    dst="$HOME/Library/LaunchAgents/$name"
    sed -e "s|__REPO__|$PWD|g" -e "s|__PYTHON__|$PY|g" "$tpl" > "$dst"
    launchctl unload "$dst" 2>/dev/null || true
    launchctl load "$dst"
    echo "  installed $name"
done

echo "== [4/4] Power schedule (sudo) =="
# Wake 5 min before the 11:00 briefing; the morning guard's caffeinate holds
# the wake until ~11:12. hibernatemode 0 + standby 0 on battery are required
# on Apple Silicon: RTC wake alarms are ignored in hibernation/standby.
if sudo -n true 2>/dev/null || [ -t 0 ]; then
    sudo pmset repeat wake MTWRFSU 10:55:00 sleep MTWRFSU 11:15:00
    sudo pmset -b hibernatemode 0 standby 0
    pmset -g sched
else
    echo "  SKIPPED (no sudo in non-interactive shell). Run manually:"
    echo "    sudo pmset repeat wake MTWRFSU 10:55:00 sleep MTWRFSU 11:15:00"
    echo "    sudo pmset -b hibernatemode 0 standby 0"
fi

echo
echo "Done. Verify:"
echo "  launchctl list | grep sebastian"
echo "  pmset -g sched"
echo "  tail /tmp/sebastian-guard.log   (after next 10:55 run)"
