"""
Optional LLM layer on top of rule-based agents (stdlib + OpenAI-compatible HTTPS).

Enable for Slack digests:
  export OPENAI_API_KEY=sk-...
  export LLM_SLACK_SUMMARY=1

Optional:
  export OPENAI_MODEL=gpt-4o-mini
  export OPENAI_BASE_URL=https://api.openai.com/v1   # trailing path added below

**MCP later:** Model Context Protocol exposes *tools* (e.g. run_workflow, load_pos_window) to a
host (Cursor, Claude Desktop, or a Python MCP client). Your LLM then *calls* those tools instead of
you hard-coding the pipeline order. Typical steps:
  1. Implement an MCP server (stdio or HTTP) that registers tools mapping to Python functions.
  2. Tools might be: `list_incidents`, `run_fusion_agents`, `send_slack_digest`, `get_segment_av`.
  3. The chat agent picks tools based on user questions (“what happened at register 1?”).
  4. Keep deterministic fusion in Python; use the LLM for *routing*, *summarization*, and *Q&A*.

This module is only *summarization* (no tool loop) so the demo stays simple and cheap.
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Sequence

from workflow.ssl_util import urlopen_webhook
from workflow.types import IncidentReport


def _pack_incidents(incidents: Sequence[IncidentReport], *, run_note: str) -> str:
    lines = [f"Policy note: {run_note}", ""]
    for inc in incidents[:15]:
        lines.append(
            f"- {inc.segment_id} severity={inc.severity} kinds={', '.join(inc.kinds[:5])}\n"
            f"  summary: {inc.summary[:500]}\n"
            f"  pos: {inc.pos_correlation[:400]}"
        )
    return "\n".join(lines)[:12000]


def summarize_for_owner(
    incidents: Sequence[IncidentReport],
    *,
    run_note: str = "",
    api_key: str | None = None,
) -> str | None:
    """
    Return 2–4 bullet lines for Slack, or None if disabled / error.

    Reads OPENAI_API_KEY from env if api_key is None.
    """
    key = (api_key or os.environ.get("OPENAI_API_KEY") or "").strip()
    if not key:
        return None
    if (os.environ.get("LLM_SLACK_SUMMARY") or "").lower() not in ("1", "true", "yes"):
        return None

    model = (os.environ.get("OPENAI_MODEL") or "gpt-4o-mini").strip()
    base = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    url = f"{base}/chat/completions"

    user_text = _pack_incidents(incidents, run_note=run_note)
    if not incidents:
        user_text = "No incidents in this run. Say one reassuring line for the store owner."

    payload = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 350,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You write short owner-facing bullet points for independent retail loss-prevention alerts. "
                    "Use ONLY facts from the user message. Max 4 bullets, plain language, no markdown headers. "
                    "If severity is high, say review today. Do not invent SKUs, names, or video content."
                ),
            },
            {"role": "user", "content": user_text},
        ],
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    try:
        with urlopen_webhook(req, timeout=60.0) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        choices = raw.get("choices") or []
        if not choices:
            return None
        content = (choices[0].get("message") or {}).get("content")
        if not content or not str(content).strip():
            return None
        return str(content).strip()[:3000]
    except Exception:
        return None
