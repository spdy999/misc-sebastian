#!/usr/bin/env python3
"""Push workflows/sebastian-morning-briefing.json to the local n8n instance."""

import json
import os
import sys
import urllib.request
import urllib.error

BASE_URL = "http://localhost:5678"
WORKFLOW_ID = "Nnzl9xlORvTjLg5g"
WORKFLOW_FILE = os.path.join(os.path.dirname(__file__), "workflows", "sebastian-morning-briefing.json")


def load_env():
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    env = {}
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def request(method, path, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Cookie"] = f"n8n-auth={token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{BASE_URL}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read()), resp
    except urllib.error.HTTPError as e:
        print(f"HTTP {e.code}: {e.read().decode()}", file=sys.stderr)
        sys.exit(1)


def login(email, password):
    _, resp = request("POST", "/rest/login", {"emailOrLdapLoginId": email, "password": password})
    cookies = resp.getheader("Set-Cookie") or ""
    for part in cookies.split(";"):
        part = part.strip()
        if part.startswith("n8n-auth="):
            return part[len("n8n-auth="):]
    print("Login failed — could not extract n8n-auth cookie. Check N8N_EMAIL and N8N_PASSWORD in .env", file=sys.stderr)
    sys.exit(1)


def get_version_id(token):
    resp, _ = request("GET", f"/rest/workflows/{WORKFLOW_ID}", token=token)
    return resp["data"]["versionId"]


def push(token, version_id):
    wf = json.load(open(WORKFLOW_FILE))
    wf["versionId"] = version_id
    resp, _ = request("PATCH", f"/rest/workflows/{WORKFLOW_ID}", body=wf, token=token)
    return resp["data"]["versionId"]


def activate(token, version_id):
    # PATCH deregisters crons but can leave active=true in the DB, and
    # activate on an already-active workflow is a silent no-op. Deactivate
    # first so the cron is always freshly registered.
    try:
        request("POST", f"/rest/workflows/{WORKFLOW_ID}/deactivate", body={"versionId": version_id}, token=token)
    except SystemExit:
        pass  # already inactive
    request("POST", f"/rest/workflows/{WORKFLOW_ID}/activate", body={"versionId": version_id}, token=token)


def main():
    env = load_env()
    print("Logging in...")
    token = login(env["N8N_EMAIL"], env["N8N_PASSWORD"])

    print("Fetching current versionId...")
    version_id = get_version_id(token)

    print(f"Pushing {WORKFLOW_FILE}...")
    new_version_id = push(token, version_id)

    print("Activating workflow...")
    activate(token, new_version_id)

    print(f"Done. New versionId: {new_version_id}")


if __name__ == "__main__":
    main()
