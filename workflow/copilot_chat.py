"""
Liquor-store copilot: speech-to-text (Whisper), chat (OpenAI-compatible), text-to-speech.

Uses the same HTTPS stack as `llm_narrator` (urllib + ssl_util).

Env:
  OPENAI_API_KEY
  OPENAI_MODEL (default gpt-4o-mini)
  OPENAI_BASE_URL (default https://api.openai.com/v1)
"""

from __future__ import annotations

import json
import os
import urllib.request
import uuid
from typing import Any, Sequence

from workflow.ssl_util import urlopen_webhook
from workflow.types import IncidentReport


def _base_url() -> str:
    return (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")


def _api_key(key: str | None) -> str:
    return (key or os.environ.get("OPENAI_API_KEY") or "").strip()


def transcribe_wav_bytes(
    audio_bytes: bytes,
    *,
    api_key: str | None = None,
    filename: str = "question.wav",
) -> str:
    """Transcribe audio from Streamlit `st.audio_input` (WAV blob)."""
    key = _api_key(api_key)
    if not key:
        raise ValueError("OPENAI_API_KEY is required for speech-to-text.")
    if not audio_bytes:
        raise ValueError("Empty audio.")

    boundary = uuid.uuid4().hex.encode("ascii")
    crlf = b"\r\n"
    parts: list[bytes] = []

    def field(name: str, value: str) -> None:
        parts.append(b"--" + boundary + crlf)
        parts.append(f'Content-Disposition: form-data; name="{name}"'.encode() + crlf + crlf)
        parts.append(value.encode("utf-8") + crlf)

    field("model", "whisper-1")
    parts.append(b"--" + boundary + crlf)
    parts.append(
        f'Content-Disposition: form-data; name="file"; filename="{filename}"'.encode("ascii")
        + crlf
    )
    parts.append(b"Content-Type: application/octet-stream" + crlf + crlf)
    parts.append(audio_bytes + crlf)
    parts.append(b"--" + boundary + b"--" + crlf)
    body = b"".join(parts)

    url = f"{_base_url()}/audio/transcriptions"
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary.decode()}",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    with urlopen_webhook(req, timeout=120.0) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    text = (raw.get("text") or "").strip()
    if not text:
        raise RuntimeError("Transcription returned no text.")
    return text


def text_to_speech_mp3(
    text: str,
    *,
    api_key: str | None = None,
    voice: str = "alloy",
    model: str = "tts-1",
) -> bytes:
    """Synthesize speech; OpenAI limit ~4096 chars — caller should truncate."""
    key = _api_key(api_key)
    if not key:
        raise ValueError("OPENAI_API_KEY is required for text-to-speech.")
    t = (text or "").strip()
    if not t:
        raise ValueError("No text to speak.")

    url = f"{_base_url()}/audio/speech"
    payload: dict[str, Any] = {
        "model": model,
        "input": t[:4096],
        "voice": voice,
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
    with urlopen_webhook(req, timeout=120.0) as resp:
        return resp.read()


def pack_workflow_context(
    incidents: Sequence[IncidentReport],
    *,
    run_note: str = "",
) -> str:
    if not incidents:
        base = run_note.strip() or "Latest workflow run:"
        return f"{base}\n\nNo incidents were flagged for the current policy and segment filter."

    lines = [run_note.strip() or "Recent fusion workflow:", ""]
    for inc in incidents[:12]:
        lines.append(
            f"- {inc.segment_id} severity={inc.severity} kinds={', '.join(inc.kinds[:6])}\n"
            f"  summary: {inc.summary[:600]}\n"
            f"  pos: {inc.pos_correlation[:300]}"
        )
    return "\n".join(lines)[:14000]


def copilot_chat_completion(
    messages: list[dict[str, str]],
    *,
    workflow_context: str,
    api_key: str | None = None,
    model: str | None = None,
) -> str:
    key = _api_key(api_key)
    if not key:
        raise ValueError("OPENAI_API_KEY is required for chat.")

    m = (model or os.environ.get("OPENAI_MODEL") or "gpt-4o-mini").strip()
    url = f"{_base_url()}/chat/completions"

    system = (
        "You are a concise liquor-store operations copilot for a hackathon demo. "
        "You answer questions about policy, incidents, checkout sequence, greetings, and time-away rules. "
        "Use ONLY the workflow context and conversation; if the user asks something not covered, say you "
        "do not have that data and suggest running the workflow or checking the POS tab. "
        "Keep answers short (a few sentences unless the user asks for detail). No markdown headers."
        "\n\n--- Workflow context ---\n"
        f"{workflow_context}"
    )

    full_messages = [{"role": "system", "content": system}] + [
        {"role": x["role"], "content": x["content"]} for x in messages if x.get("content", "").strip()
    ]

    payload = {
        "model": m,
        "temperature": 0.3,
        "max_tokens": 800,
        "messages": full_messages,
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
    with urlopen_webhook(req, timeout=90.0) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    choices = raw.get("choices") or []
    if not choices:
        raise RuntimeError("Empty model response.")
    content = (choices[0].get("message") or {}).get("content")
    if not content or not str(content).strip():
        raise RuntimeError("Empty model message.")
    return str(content).strip()
