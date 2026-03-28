from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PolicyConfig:
    """Tunable store policy — drives multimodal agents (mock or real extractors)."""

    # Video: checkout choreography (replace mock_cv.checkout_steps_observed with CV output later)
    enforce_checkout_sequence: bool = True
    required_checkout_steps: tuple[str, ...] = (
        "acknowledge_customer",
        "scan_items",
        "offer_bag",
        "take_payment",
        "thank_customer",
    )

    # Audio: greeting quality (keywords in transcript; complements mock_asr.employee_greeting)
    enforce_greeting: bool = True
    greeting_phrases: tuple[str, ...] = (
        "welcome",
        "hi ",
        "hello",
        "good morning",
        "good afternoon",
        "how can i help",
        "what can i get",
        "thanks for coming",
        "thank you for shopping",
    )

    # Video: time away from POS in a rolling window (e.g. max 5 minutes away per 1 hour)
    enforce_away_time_limit: bool = True
    max_away_minutes_per_period: float = 5.0
    away_period_hours: float = 1.0

    # Audio: personal call / off-task while not at register
    flag_personal_calls: bool = True
    personal_call_keywords: tuple[str, ...] = (
        "mom",
        "pick up the kids",
        "see you tonight",
        "text me",
        "on my phone",
        "hold on",
    )

    # Customer service thresholds
    silence_threshold_sec: float = 8.0

    # Under-ring heuristic tuning
    under_ring_severity_cap: float = 0.85
