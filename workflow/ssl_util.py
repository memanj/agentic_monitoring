"""
HTTPS helpers for Slack/Discord webhooks.

macOS / some Python builds fail verify with "unable to get local issuer certificate".
Fix: `pip install certifi` (bundled with Streamlit) or run Python's "Install Certificates.command".

Last resort only: WEBHOOK_INSECURE_SSL=1 disables verification (insecure; MITM risk).
"""

from __future__ import annotations

import os
import ssl
import urllib.request


def webhook_ssl_context() -> ssl.SSLContext:
    if os.environ.get("WEBHOOK_INSECURE_SSL", "").lower() in ("1", "true", "yes"):
        return ssl._create_unverified_context()
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def urlopen_webhook(req: urllib.request.Request, *, timeout: float):
    ctx = webhook_ssl_context()
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))
    return opener.open(req, timeout=timeout)
