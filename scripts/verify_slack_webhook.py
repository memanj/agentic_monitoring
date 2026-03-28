#!/usr/bin/env python3
"""Minimal Slack Incoming Webhook check. Uses same SSL path as the app.

  export SLACK_WEBHOOK_URL='https://hooks.slack.com/services/...'
  python3 scripts/verify_slack_webhook.py
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[1])
sys.path.insert(0, ROOT)

from workflow.ssl_util import urlopen_webhook


def main() -> int:
    url = (os.environ.get("SLACK_WEBHOOK_URL") or "").strip()
    if not url:
        print("Set SLACK_WEBHOOK_URL first.", file=sys.stderr)
        return 1
    if "hooks.slack.com" not in url:
        print("Warning: URL does not look like hooks.slack.com/services/...", file=sys.stderr)

    payload = {"text": "Liquor Ops: webhook test (verify_slack_webhook.py) — if you see this, Slack is OK."}
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen_webhook(req, timeout=20.0) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            print(f"HTTP {resp.status} body={raw!r}")
            if resp.status == 200 and raw in ("ok", ""):
                print("Check the Slack channel tied to this webhook — you should see the test line.")
                return 0
            print("Slack did not return ok — fix URL, app config, or SSL (pip install certifi).", file=sys.stderr)
            return 2
    except Exception as e:
        print(f"Request failed: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
