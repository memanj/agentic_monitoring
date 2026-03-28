"""
Push incident summaries to Discord via a channel Webhook (stdlib only).

Setup:
  1. Discord → target channel → Edit channel → Integrations → Webhooks → New Webhook → Copy URL
  2. Export DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
  3. Optional: DISCORD_MIN_SEVERITY=0.5 (only notify incidents at or above this score)

Production: use a Discord bot + Gateway for slash commands, threads, and richer interactions.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Sequence

from workflow.ssl_util import urlopen_webhook
from workflow.types import IncidentReport

_MAX_SUMMARY_LEN = 900
_MAX_INCIDENTS = 10
_MAX_FIELD_VALUE = 1020


def webhook_url_from_env() -> str:
    return (os.environ.get("DISCORD_WEBHOOK_URL") or "").strip()


def min_severity_from_env(default: float = 0.0) -> float:
    raw = (os.environ.get("DISCORD_MIN_SEVERITY") or "").strip()
    if not raw:
        return default
    try:
        return max(0.0, min(1.0, float(raw)))
    except ValueError:
        return default


def _escape_discord(s: str) -> str:
    """Avoid breaking embed text (minimal escape)."""
    return s.replace("\\", "\\\\").replace("`", "'")


def _severity_color(sev: float) -> int:
    if sev >= 0.75:
        return 0xE74C3C
    if sev >= 0.5:
        return 0xE67E22
    return 0xF1C40F


def build_discord_payload(
    incidents: Sequence[IncidentReport],
    *,
    store_label: str,
    source: str,
    run_note: str = "",
) -> dict:
    """Discord webhook JSON: username + embeds (fields per incident)."""
    title = f"Liquor Ops — {_escape_discord(store_label)}"
    if len(title) > 250:
        title = title[:247] + "..."
    desc_lines = [f"**Source:** {_escape_discord(source)}"]
    if run_note:
        desc_lines.append(f"**Run:** {_escape_discord(run_note)}")
    description = "\n".join(desc_lines)
    if len(description) > 4090:
        description = description[:4087] + "..."

    top_sev = max((float(i.severity) for i in incidents), default=0.0)
    embed: dict = {
        "title": title,
        "description": description,
        "color": _severity_color(top_sev) if incidents else 0x3498DB,
        "fields": [],
    }

    if not incidents:
        embed["fields"].append(
            {
                "name": "Status",
                "value": "No incidents matched this run.",
                "inline": False,
            }
        )
    else:
        embed["fields"].append(
            {
                "name": "Summary",
                "value": f"**{len(incidents)}** incident group(s) need review.",
                "inline": False,
            }
        )
        for inc in incidents[:_MAX_INCIDENTS]:
            kinds = ", ".join(inc.kinds[:8])
            if len(inc.kinds) > 8:
                kinds += f" (+{len(inc.kinds) - 8})"
            sev = float(inc.severity)
            summary = inc.summary.replace("\n", " ").strip()
            if len(summary) > _MAX_SUMMARY_LEN:
                summary = summary[: _MAX_SUMMARY_LEN - 1] + "…"
            pos = inc.pos_correlation.replace("\n", " ").strip()
            if len(pos) > 300:
                pos = pos[:299] + "…"
            value = (
                f"**Kinds:** {_escape_discord(kinds)}\n"
                f"**Detail:** {_escape_discord(summary)}\n"
                f"**POS:** {_escape_discord(pos)}"
            )
            if len(value) > _MAX_FIELD_VALUE:
                value = value[: _MAX_FIELD_VALUE - 1] + "…"
            embed["fields"].append(
                {
                    "name": f"🔔 `{_escape_discord(inc.segment_id)}` · sev **{sev:.2f}**",
                    "value": value,
                    "inline": False,
                }
            )
        if len(incidents) > _MAX_INCIDENTS:
            embed["fields"].append(
                {
                    "name": "More",
                    "value": f"…and **{len(incidents) - _MAX_INCIDENTS}** more in the dashboard.",
                    "inline": False,
                }
            )

    return {
        "username": "Liquor Ops Agent",
        "embeds": [embed],
    }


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
    """
    POST digest to Discord. Returns (success, detail).

    Filters by min_severity when provided (inclusive).
    """
    url = (webhook_url or "").strip()
    if not url:
        return False, "Discord webhook URL is empty."

    thresh = min_severity if min_severity is not None else min_severity_from_env(0.0)
    filtered = [inc for inc in incidents if float(inc.severity) + 1e-9 >= thresh]
    if thresh > 0 and not filtered and incidents:
        return True, f"Skipped Discord: no incidents ≥ severity {thresh:.2f}"

    payload = build_discord_payload(filtered, store_label=store_label, source=source, run_note=run_note)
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
            if resp.status not in (200, 204):
                return False, f"Discord HTTP {resp.status}: {raw}"
            return True, raw or "204"
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace") if e.fp else str(e)
        return False, f"Discord HTTP {e.code}: {detail}"
    except urllib.error.URLError as e:
        return False, f"Discord network error: {e.reason}"
    except Exception as e:
        return False, str(e)
