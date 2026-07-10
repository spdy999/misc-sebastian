#!/usr/bin/env python3
"""
Sebastian morning guard.

Runs at 10:55 daily via LaunchAgent (com.sebastian.morningguard), wrapped in
`caffeinate -u -i` so the pmset DarkWake is promoted to a full wake and the
Mac stays awake through the 11 AM briefing. Without this, a battery + lid-closed
wake lasts ~6 seconds before macOS sleeps again and the n8n cron never fires.

What it does:
  1. Waits for n8n to be reachable (Docker may still be thawing after wake).
  2. Ensures the workflow is active; re-activates it if the cron was
     deregistered (the PATCH-with-active:false n8n bug).
  3. At 11:04, if no execution has started since 10:50, triggers the briefing
     manually as a fallback.
  4. Exits at 11:12, releasing the caffeinate wake assertion.

If started after 11:30 (e.g. launchd ran the missed job when the lid opened
in the afternoon), it only ensures the workflow is active and exits — no
surprise briefing.

Flags:
  --ensure-active   login + activate if inactive, then exit (used by setup.sh)
  --check           report what guard mode sees, but never trigger a run

Logs to stdout; the LaunchAgent redirects to /tmp/sebastian-guard.log.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "http://localhost:5678"
WORKFLOW_NAME = "Sebastian Morning Briefing"
TRIGGER_NODE = "Every Morning 11AM"
REPO = os.path.dirname(os.path.abspath(__file__))

# These must stay in sync with the briefing cron (0 11 * * *), the LaunchAgent
# StartCalendarInterval (10:55), and the pmset wake/sleep schedule (10:55/11:15).
FALLBACK_CHECK_AT = (11, 4)   # trigger fallback run if nothing ran by this time
RUN_WINDOW_START = (10, 50)   # executions after this count as "today's briefing"
HOLD_UNTIL = (11, 12)         # keep the wake assertion until the audio is done
TOO_LATE_AFTER = (11, 30)     # past this, only ensure-active (no late briefing)


def log(msg):
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def load_env():
    env = {}
    path = os.path.join(REPO, ".env")
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    env.update(os.environ)
    return env


def api(method, path, body=None, cookie=None, return_headers=False):
    req = urllib.request.Request(BASE + path, method=method)
    req.add_header("Content-Type", "application/json")
    if cookie:
        req.add_header("Cookie", cookie)
    data = json.dumps(body).encode() if body is not None else None
    resp = urllib.request.urlopen(req, data=data, timeout=30)
    raw = resp.read().decode()
    parsed = json.loads(raw) if raw.strip() else {}
    return (parsed, resp.headers) if return_headers else parsed


def ensure_container_up():
    env = {**os.environ,
           "PATH": "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")}
    try:
        r = subprocess.run(["docker", "compose", "up", "-d"], cwd=REPO, env=env,
                           capture_output=True, text=True, timeout=120)
        log(f"docker compose up -d: rc={r.returncode} {r.stderr.strip()[-200:]}")
    except Exception as e:
        log(f"docker compose up failed (continuing, n8n may already run): {e}")


def wait_for_n8n(max_seconds=480):
    deadline = time.time() + max_seconds
    while time.time() < deadline:
        try:
            urllib.request.urlopen(BASE + "/healthz", timeout=3)
            log("n8n is up")
            return True
        except Exception:
            time.sleep(5)
    log(f"ERROR: n8n not reachable after {max_seconds}s")
    return False


def login(env):
    body = {"emailOrLdapLoginId": env["N8N_EMAIL"], "password": env["N8N_PASSWORD"]}
    _, headers = api("POST", "/rest/login", body, return_headers=True)
    for h in headers.get_all("Set-Cookie") or []:
        if h.startswith("n8n-auth="):
            return h.split(";")[0]
    log("ERROR: login succeeded but no n8n-auth cookie returned")
    sys.exit(1)


def find_workflow(cookie):
    data = api("GET", "/rest/workflows", cookie=cookie).get("data", [])
    wf = next((w for w in data if w.get("name") == WORKFLOW_NAME), None)
    if not wf:
        log(f"ERROR: workflow '{WORKFLOW_NAME}' not found — run provision.py")
        sys.exit(1)
    return wf


def ensure_active(cookie):
    # Always cycle deactivate -> activate. A PATCH can leave the DB saying
    # active=true while the cron is deregistered, and activate on an
    # already-active workflow is a silent no-op — cycling is the only way
    # to guarantee the cron is registered.
    wf = find_workflow(cookie)
    full = api("GET", f"/rest/workflows/{wf['id']}", cookie=cookie)
    version_id = (full.get("data") or full).get("versionId")
    if wf.get("active"):
        api("POST", f"/rest/workflows/{wf['id']}/deactivate",
            {"versionId": version_id}, cookie=cookie)
    act = api("POST", f"/rest/workflows/{wf['id']}/activate",
              {"versionId": version_id}, cookie=cookie)
    active = (act.get("data") or act).get("active")
    log(f"workflow {wf['id']}: activation cycled (was_active={wf.get('active')}, "
        f"now={active}) — cron freshly registered")
    return wf["id"]


def local_time_today(hour, minute):
    return datetime.now().astimezone().replace(
        hour=hour, minute=minute, second=0, microsecond=0)


def executions_since(cookie, since_local):
    since_utc = since_local.astimezone(timezone.utc)
    data = api("GET", "/rest/executions?limit=20", cookie=cookie).get("data", {})
    results = data.get("results", data if isinstance(data, list) else [])
    hits = []
    for e in results:
        started = e.get("startedAt")
        if not started:
            continue
        dt = datetime.fromisoformat(started.replace("Z", "+00:00"))
        if dt >= since_utc:
            hits.append(e)
    return hits


def trigger_run(cookie, wf_id):
    full = api("GET", f"/rest/workflows/{wf_id}", cookie=cookie)
    wf = full.get("data") or full
    payload = {
        "workflowData": wf,
        "runData": None,
        "startNodes": [TRIGGER_NODE],
        "destinationNode": "",
    }
    resp = api("POST", f"/rest/workflows/{wf_id}/run", payload, cookie=cookie)
    log(f"fallback run triggered: {json.dumps(resp)[:200]}")


def sleep_until(target):
    remaining = (target - datetime.now().astimezone()).total_seconds()
    if remaining > 0:
        log(f"sleeping {int(remaining)}s until {target.strftime('%H:%M:%S')}")
        time.sleep(remaining)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "guard"
    env = load_env()
    if not env.get("N8N_EMAIL") or not env.get("N8N_PASSWORD"):
        log("ERROR: N8N_EMAIL / N8N_PASSWORD missing from .env")
        sys.exit(1)

    if mode == "guard":
        ensure_container_up()
    if not wait_for_n8n(60 if mode != "guard" else 480):
        sys.exit(1)
    cookie = login(env)

    if mode == "--ensure-active":
        ensure_active(cookie)
        return

    now = datetime.now().astimezone()
    log(f"guard started (mode={mode})")
    wf_id = ensure_active(cookie)

    if now > local_time_today(*TOO_LATE_AFTER):
        log("started after 11:30 — ensure-active only, no late briefing")
        return

    sleep_until(local_time_today(*FALLBACK_CHECK_AT))

    ran = executions_since(cookie, local_time_today(*RUN_WINDOW_START))
    if ran:
        log(f"briefing already ran ({len(ran)} execution(s) since 10:50) — no action")
    elif mode == "--check":
        log("no execution since 10:50 — WOULD trigger fallback run (--check, skipped)")
    else:
        log("no execution since 10:50 — triggering fallback run")
        trigger_run(cookie, wf_id)

    if mode != "--check":
        sleep_until(local_time_today(*HOLD_UNTIL))
    log("guard done")


if __name__ == "__main__":
    main()
