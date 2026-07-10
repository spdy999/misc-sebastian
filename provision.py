#!/usr/bin/env python3
"""
Sebastian provisioning script.

Sets up n8n credentials and imports the workflow from scratch.
Run once after `docker compose up -d`.

Usage:
    cp .env.example .env   # fill in your values
    python3 provision.py
"""

import json
import os
import subprocess
import sys
import time

BASE = "http://localhost:5678"
WORKFLOW_FILE = "workflows/sebastian-morning-briefing.json"


def load_env():
    env = {}
    if os.path.exists(".env"):
        for line in open(".env"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    env.update(os.environ)
    return env


def curl_raw(method, path, body=None, token=None):
    cmd = ["curl", "-s", "-X", method, BASE + path, "-H", "Content-Type: application/json"]
    if token:
        cmd += ["-H", f"Cookie: {token}"]
    if body is not None:
        cmd += ["-d", json.dumps(body)]
    return subprocess.run(cmd, capture_output=True, text=True).stdout


def curl(method, path, body=None, token=None):
    out = curl_raw(method, path, body, token)
    return json.loads(out) if out.strip() else {}


def curl_with_header(method, path, body=None, token=None):
    cmd = ["curl", "-si", "-X", method, BASE + path, "-H", "Content-Type: application/json"]
    if token:
        cmd += ["-H", f"Cookie: {token}"]
    if body:
        cmd += ["-d", json.dumps(body)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    headers, _, body = result.stdout.partition("\r\n\r\n")
    return headers, json.loads(body) if body.strip() else {}


def wait_for_n8n():
    print("Waiting for n8n to be ready", end="", flush=True)
    for _ in range(30):
        try:
            out = subprocess.run(
                ["curl", "-sf", BASE + "/healthz"],
                capture_output=True, text=True, timeout=3
            ).stdout
            if "ok" in out:
                print(" ready.")
                return
        except Exception:
            pass
        print(".", end="", flush=True)
        time.sleep(2)
    print("\nERROR: n8n did not start in time. Run `docker compose up -d` first.")
    sys.exit(1)


def login(email, password):
    headers, resp = curl_with_header("POST", "/rest/login", {
        "emailOrLdapLoginId": email,
        "password": password
    })
    token_line = next((l for l in headers.split("\r\n") if "n8n-auth=" in l), "")
    if not token_line:
        # Try owner setup if first run
        setup = curl("POST", "/rest/owner/setup", {
            "email": email,
            "password": password,
            "firstName": "Sebastian",
            "lastName": "Admin"
        })
        if setup.get("data"):
            print("  Created owner account.")
            return login(email, password)
        print(f"ERROR: Login failed. Response: {resp}")
        sys.exit(1)
    return "n8n-auth=" + token_line.split("n8n-auth=")[1].split(";")[0]


def get_or_create_credential(token, name, cred_type, data):
    existing = curl("GET", "/rest/credentials", token=token).get("data", [])
    found = next((c for c in existing if c.get("name") == name), None)
    if found:
        print(f"  Credential '{name}' already exists (id={found['id']})")
        return found["id"]
    result = curl("POST", "/rest/credentials", {
        "name": name,
        "type": cred_type,
        "data": data
    }, token)
    cred_id = result.get("data", {}).get("id")
    print(f"  Created credential '{name}' (id={cred_id})")
    return cred_id


def get_existing_workflow(token, name):
    workflows = curl("GET", "/rest/workflows", token=token).get("data", [])
    return next((w for w in workflows if w.get("name") == name), None)


def main():
    env = load_env()

    required = ["N8N_EMAIL", "N8N_PASSWORD", "GEMINI_API_KEY",
                "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET",
                "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]
    missing = [k for k in required if not env.get(k)]
    if missing:
        print(f"ERROR: Missing in .env: {', '.join(missing)}")
        sys.exit(1)

    wait_for_n8n()

    # --- Login ---
    print("\n[1/4] Logging in to n8n...")
    token = login(env["N8N_EMAIL"], env["N8N_PASSWORD"])
    print("  OK")

    # --- Credentials ---
    print("\n[2/4] Creating credentials...")

    gemini_id = get_or_create_credential(token, "Gemini API", "httpHeaderAuth", {
        "name": "x-goog-api-key",
        "value": env["GEMINI_API_KEY"]
    })

    gmail_id = get_or_create_credential(token, "Google OAuth2 (Sebastian) - Gmail", "gmailOAuth2", {
        "clientId": env["GOOGLE_CLIENT_ID"],
        "clientSecret": env["GOOGLE_CLIENT_SECRET"]
    })

    calendar_id = get_or_create_credential(token, "Google OAuth2 (Sebastian) - Calendar", "googleCalendarOAuth2Api", {
        "clientId": env["GOOGLE_CLIENT_ID"],
        "clientSecret": env["GOOGLE_CLIENT_SECRET"]
    })

    tasks_id = get_or_create_credential(token, "Google OAuth2 (Sebastian) - Tasks", "googleTasksOAuth2Api", {
        "clientId": env["GOOGLE_CLIENT_ID"],
        "clientSecret": env["GOOGLE_CLIENT_SECRET"]
    })

    telegram_id = get_or_create_credential(token, "Telegram Bot (Sebastian)", "telegramApi", {
        "accessToken": env["TELEGRAM_BOT_TOKEN"]
    })

    # --- Load workflow template ---
    print("\n[3/4] Importing workflow...")
    with open(WORKFLOW_FILE) as f:
        wf = json.load(f)

    # Inject credential IDs into nodes
    cred_map = {
        "gmailOAuth2":              {"id": gmail_id,     "name": "Google OAuth2 (Sebastian) - Gmail"},
        "googleCalendarOAuth2Api":  {"id": calendar_id,  "name": "Google OAuth2 (Sebastian) - Calendar"},
        "googleTasksOAuth2Api":     {"id": tasks_id,     "name": "Google OAuth2 (Sebastian) - Tasks"},
        "httpHeaderAuth":           {"id": gemini_id,    "name": "Gemini API"},
        "telegramApi":              {"id": telegram_id,  "name": "Telegram Bot (Sebastian)"},
    }

    for node in wf.get("nodes", []):
        for cred_type, cred_ref in node.get("credentials", {}).items():
            if cred_type in cred_map:
                node["credentials"][cred_type] = cred_map[cred_type]

    # Check if workflow already exists
    existing = get_existing_workflow(token, wf["name"])
    if existing:
        wf_id = existing["id"]
        print(f"  Workflow '{wf['name']}' exists (id={wf_id}), updating...")
        wf["nodes"] = wf.get("nodes", [])
        result = curl_raw("PATCH", f"/rest/workflows/{wf_id}", {**existing, **wf}, token)
        result = json.loads(result) if result.strip() else {}
    else:
        result = curl("POST", "/rest/workflows", wf, token)

    wf_data = result.get("data", result)
    wf_id = wf_data.get("id")
    if not wf_id:
        print(f"ERROR creating workflow: {json.dumps(result, indent=2)[:300]}")
        sys.exit(1)
    print(f"  Workflow saved (id={wf_id})")

    # --- Activate ---
    print("\n[4/4] Activating workflow...")
    wf_full = curl("GET", f"/rest/workflows/{wf_id}", token=token)
    version_id = (wf_full.get("data") or wf_full).get("versionId")
    # Cycle deactivate -> activate: the PATCH above deregisters crons but may
    # leave active=true, and activating an already-active workflow is a no-op.
    curl("POST", f"/rest/workflows/{wf_id}/deactivate", {"versionId": version_id}, token)
    act = curl("POST", f"/rest/workflows/{wf_id}/activate", {"versionId": version_id}, token)
    active = (act.get("data") or act).get("active")
    print(f"  Active: {active}")

    # --- Summary ---
    print(f"""
Done! Sebastian is running.

  Workflow:  http://localhost:5678/workflow/{wf_id}
  Schedule:  11:00 Asia/Bangkok daily

IMPORTANT — authorize Google credentials in the browser:
  1. Open http://localhost:5678/credentials
  2. Click each Google credential → "Connect my account"
  3. Sign in with {env['N8N_EMAIL']}

The workflow will fail until all Google credentials are authorized.
""")


if __name__ == "__main__":
    main()
