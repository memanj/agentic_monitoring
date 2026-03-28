"""
Push incident summaries to Slack via an Incoming Webhook (stdlib only).

Setup:
  1. Slack → Apps → Incoming Webhooks → add to channel → copy URL
  2. Export SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...
  3. Optional: SLACK_MIN_SEVERITY=0.5 (only notify incidents at or above this score)
4. Optional LLM digest: OPENAI_API_KEY + LLM_SLACK_SUMMARY=1 (see workflow/llm_narrator.py)

Never commit the webhook URL — treat it like a password.

SSL: if you see CERTIFICATE_VERIFY_FAILED, run `pip install certifi` or set
WEBHOOK_INSECURE_SSL=1 only as a temporary workaround (insecure).
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Sequence

from workflow.ssl_util import urlopen_webhook
from workflow.types import IncidentReport

_MAX_SUMMARY_LEN = 550
_MAX_INCIDENTS = 12


def webhook_url_from_env() -> str:
    return (os.environ.get("SLACK_WEBHOOK_URL") or "").strip()


def min_severity_from_env(default: float = 0.0) -> float:
    raw = (os.environ.get("SLACK_MIN_SEVERITY") or "").strip()
    if not raw:
        return default
    try:
        return max(0.0, min(1.0, float(raw)))
    except ValueError:
        return default


def _mrkdwn_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_slack_message(
    incidents: Sequence[IncidentReport],
    *,
    store_label: str,
    source: str,
    run_note: str = "",
    llm_digest: str | None = None,
) -> dict:
    header = f"Liquor Ops — {store_label}"
    if len(header) > 130:
        header = header[:127] + "..."
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": header},
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"*Source:* {_mrkdwn_escape(source)}"
                    + (f" · {_mrkdwn_escape(run_note)}" if run_note else ""),
                }
            ],
        },
        {"type": "divider"},
    ]

    if llm_digest:
        d = llm_digest.strip()
        if len(d) > 2900:
            d = d[:2897] + "…"
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f":speech_balloon: *LLM owner digest*\n{_mrkdwn_escape(d)}",
                },
            }
        )
        blocks.append({"type": "divider"})

    if not incidents:
        blocks.append(
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": "No incidents matched this run."},
            }
        )
    else:
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*{len(incidents)}* incident group(s) need review:",
                },
            }
        )
        for inc in incidents[:_MAX_INCIDENTS]:
            kinds = ", ".join(inc.kinds[:6])
            if len(inc.kinds) > 6:
                kinds += f" (+{len(inc.kinds) - 6})"
            sev = float(inc.severity)
            emoji = ":red_circle:" if sev >= 0.75 else ":large_orange_circle:" if sev >= 0.5 else ":large_yellow_circle:"
            summary = inc.summary.replace("\n", " ").strip()
            if len(summary) > _MAX_SUMMARY_LEN:
                summary = summary[: _MAX_SUMMARY_LEN - 1] + "…"
            pos = inc.pos_correlation.replace("\n", " ").strip()
            if len(pos) > 240:
                pos = pos[:239] + "…"
            text = (
                f"{emoji} *{_mrkdwn_escape(inc.segment_id)}* · sev *{sev:.2f}*\n"
                f"_{_mrkdwn_escape(kinds)}_\n"
                f"{_mrkdwn_escape(summary)}\n"
                f"_:mag:_ POS: {_mrkdwn_escape(pos)}"
            )
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": text}})
        if len(incidents) > _MAX_INCIDENTS:
            blocks.append(
                {
                    "type": "context",
                    "elements": [
                        {
                            "type": "mrkdwn",
                            "text": f"_…and {len(incidents) - _MAX_INCIDENTS} more in the dashboard._",
                        }
                    ],
                }
            )

    # Top-level `text` is required for many Incoming Webhook configs (notifications, mobile, some clients).
    n = len(incidents)
    if n == 0:
        fallback_text = "Liquor Ops: no incidents this run."
    else:
        ids = ", ".join(inc.segment_id for inc in incidents[:5])
        if n > 5:
            ids += f" (+{n - 5} more)"
        fallback_text = f"Liquor Ops: {n} incident group(s) — {ids}"

    return {"text": fallback_text[:4000], "blocks": blocks}


def send_incident_digest(
    incidents: Sequence[IncidentReport],
    *,
    webhook_url: str,
    store_label: str = "Demo store",
    source: str = "agent workflow",
    run_note: str = "",
    min_severity: float | None = None,
    timeout_sec: float = 20.0,
) -> tuple[bool, str]:
    url = (webhook_url or "").strip()
    if not url:
        return False, "Slack webhook URL is empty."

    thresh = min_severity if min_severity is not None else min_severity_from_env(0.0)
    filtered = [inc for inc in incidents if float(inc.severity) + 1e-9 >= thresh]
    if thresh > 0 and not filtered and incidents:
        # Still POST so owners see *why* the channel stayed quiet.
        note = {
            "text": (
                f"Liquor Ops: no incidents met Slack threshold (≥{thresh:.2f}). "
                f"{len(incidents)} group(s) were below threshold — check dashboard."
            )
        }
        body = json.dumps(note).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen_webhook(req, timeout=timeout_sec) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
                if resp.status != 200:
                    return False, f"Slack HTTP {resp.status}: {raw}"
                if raw not in ("", "ok"):
                    return False, f"Slack unexpected body: {raw}"
                return True, "posted threshold skip notice"
        except Exception as e:
            return False, str(e)

    llm_digest: str | None = None
    if (os.environ.get("LLM_SLACK_SUMMARY") or "").lower() in ("1", "true", "yes"):
        try:
            from workflow.llm_narrator import summarize_for_owner

            llm_digest = summarize_for_owner(filtered, run_note=run_note)
        except Exception:
            llm_digest = None

    payload = build_slack_message(
        filtered,
        store_label=store_label,
        source=source,
        run_note=run_note,
        llm_digest=llm_digest,
    )
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen_webhook(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            if resp.status != 200:
                return False, f"Slack HTTP {resp.status}: {raw}"
            if raw not in ("", "ok"):
                return False, f"Slack unexpected body: {raw}"
            return True, raw or "ok"
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace") if e.fp else str(e)
        return False, f"Slack HTTP {e.code}: {detail}"
    except urllib.error.URLError as e:
        return False, f"Slack network error: {e.reason}"
    except Exception as e:
        return False, str(e)
