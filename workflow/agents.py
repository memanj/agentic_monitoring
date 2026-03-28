from __future__ import annotations

import string
from dataclasses import dataclass
from datetime import timedelta
from typing import Sequence

from workflow.policy import PolicyConfig
from workflow.types import AVSegment, Hypothesis, POSEvent


_PURCHASE_INTENT_TOKENS = (
    "ring",
    "checkout",
    "total",
    "how much",
    "handle",
    "bottle",
    "case",
    "twenty",
    "credit",
    "cash",
    "bag",
)
_RUDE_TOKENS = ("whatever", "stupid", "idiot", "shut up", "hurry up")


@dataclass
class PostureSignals:
    has_customer: bool
    scanner_motion: bool
    hand_bag_without_scan: bool
    transcript_lower: str
    customer_utterances: int
    employee_greeting: bool
    thanks_or_close: bool
    rudeness_hits: list[str]
    silence_sec: float


def _posture_from_segment(seg: AVSegment) -> PostureSignals:
    cv = seg.mock_cv
    asr = seg.mock_asr
    ex = str(asr.get("transcript_excerpt", "")).lower()
    rude = [w for w in asr.get("rudeness_keywords_hit", []) if w]
    return PostureSignals(
        has_customer=bool(cv.get("customer_at_counter")),
        scanner_motion=bool(cv.get("items_passed_scanner_visible")),
        hand_bag_without_scan=bool(cv.get("hand_to_bag_without_scan_motion")),
        transcript_lower=ex,
        customer_utterances=int(asr.get("customer_utterance_count", 0)),
        employee_greeting=bool(asr.get("employee_greeting")),
        thanks_or_close=bool(asr.get("employee_thanks_or_close")),
        rudeness_hits=rude,
        silence_sec=float(asr.get("employee_silence_after_question_sec", 0.0)),
    )


def pos_events_in_window(
    events: Sequence[POSEvent],
    *,
    register_id: str,
    employee_id: str,
    start,
    end,
) -> list[POSEvent]:
    return [
        e
        for e in events
        if e.register_id == register_id
        and e.employee_id == employee_id
        and start <= e.timestamp <= end
    ]


def _normalize_utterance(transcript_lower: str) -> str:
    t = transcript_lower.lower()
    for ch in string.punctuation:
        t = t.replace(ch, " ")
    return " ".join(t.split())


def _greeting_hits(transcript_lower: str, phrases: tuple[str, ...]) -> list[str]:
    """Match whole words / phrases so 'hi' does not fire inside 'this'."""
    norm = _normalize_utterance(transcript_lower)
    tokens = set(norm.split())
    hits: list[str] = []
    for p in phrases:
        s = p.strip().lower()
        if not s:
            continue
        if " " in s:
            if s in norm:
                hits.append(s)
        elif s in tokens:
            hits.append(s)
    return hits


def _checkout_steps_in_order(expected: tuple[str, ...], observed: list[str]) -> tuple[bool, list[str]]:
    """Return (ok, missing_steps): expected steps must appear as an ordered subsequence of observed."""
    if not expected:
        return True, []
    obs = [str(x) for x in observed]
    idx = 0
    missing: list[str] = []
    for want in expected:
        want_id = str(want)
        found_at: int | None = None
        for j in range(idx, len(obs)):
            if obs[j] == want_id:
                found_at = j
                break
        if found_at is None:
            missing.append(want_id)
        else:
            idx = found_at + 1
    return len(missing) == 0, missing


class UnderRingAgent:
    name = "under_ring_agent"

    def __init__(self, policy: PolicyConfig | None = None) -> None:
        self.policy = policy or PolicyConfig()

    def propose(
        self,
        seg: AVSegment,
        pos_timeline: Sequence[POSEvent],
    ) -> list[Hypothesis]:
        hypo: list[Hypothesis] = []
        p = _posture_from_segment(seg)
        if not p.has_customer:
            return hypo

        win_start = seg.start - timedelta(seconds=45)
        win_end = seg.end + timedelta(seconds=20)
        window_events = pos_events_in_window(
            pos_timeline,
            register_id=seg.register_id,
            employee_id=seg.employee_id,
            start=win_start,
            end=win_end,
        )
        types_in_win = {e.event_type for e in window_events}
        intent_hit = any(tok in p.transcript_lower for tok in _PURCHASE_INTENT_TOKENS)

        line_scans = [e for e in window_events if e.event_type in ("LINE_SCAN", "TENDER_COMPLETE")]

        suspicious_no_scan = (
            intent_hit
            and not p.scanner_motion
            and (p.hand_bag_without_scan or "LINE_SCAN" not in types_in_win)
        )

        sev_cap = min(1.0, float(self.policy.under_ring_severity_cap))

        if suspicious_no_scan:
            hypo.append(
                Hypothesis(
                    agent=self.name,
                    incident_kind="UNDER_RING_OR_SWEETHEARTING",
                    severity=min(0.82, sev_cap),
                    segment_id=seg.segment_id,
                    rationale=(
                        "Customer interaction with purchase-like language and counter presence, "
                        "but no reliable scan motion in vision signals and weak LINE_SCAN coverage "
                        "in the aligned POS window (items may not have been rung)."
                    ),
                    evidence={
                        "pos_events_in_window": [e.event_type for e in window_events],
                        "mock_cv": seg.mock_cv,
                        "transcript_excerpt": seg.mock_asr.get("transcript_excerpt"),
                    },
                )
            )

        if "DRAWER_OPEN" in types_in_win and "LINE_SCAN" not in types_in_win:
            hypo.append(
                Hypothesis(
                    agent=self.name,
                    incident_kind="DRAWER_OPEN_WITHOUT_RING",
                    severity=min(0.75, sev_cap),
                    segment_id=seg.segment_id,
                    rationale="Drawer open in window with no line items — policy exception.",
                    evidence={"pos_events_in_window": [e.event_type for e in window_events]},
                )
            )

        if line_scans and any("VOID" in e.event_type for e in window_events):
            hypo.append(
                Hypothesis(
                    agent=self.name,
                    incident_kind="POST_VOID_PATTERN",
                    severity=0.55,
                    segment_id=seg.segment_id,
                    rationale="Void activity near customer-facing window — review with receipt.",
                    evidence={"pos_events_in_window": [e.event_type for e in window_events]},
                )
            )

        return hypo


class CustomerServiceAgent:
    name = "customer_service_agent"

    def __init__(self, policy: PolicyConfig | None = None) -> None:
        self.policy = policy or PolicyConfig()

    def propose(self, seg: AVSegment) -> list[Hypothesis]:
        hypo: list[Hypothesis] = []
        p = _posture_from_segment(seg)
        pol = self.policy
        if p.customer_utterances <= 0:
            return hypo

        if pol.enforce_greeting:
            hits = _greeting_hits(p.transcript_lower, pol.greeting_phrases)
            mock_ok = p.employee_greeting or len(hits) > 0
            if not mock_ok:
                hypo.append(
                    Hypothesis(
                        agent=self.name,
                        incident_kind="INSUFFICIENT_GREETING",
                        severity=0.55,
                        segment_id=seg.segment_id,
                        rationale=(
                            "Customer spoke but no warm greeting/ack per policy phrases "
                            f"(expected any of: {', '.join(pol.greeting_phrases[:5])}…)."
                        ),
                        evidence={
                            "transcript_excerpt": seg.mock_asr.get("transcript_excerpt"),
                            "greeting_match": hits,
                        },
                    )
                )
        else:
            if not p.employee_greeting and p.customer_utterances >= 1:
                hypo.append(
                    Hypothesis(
                        agent=self.name,
                        incident_kind="POOR_GREETING_OR_ACK",
                        severity=0.45,
                        segment_id=seg.segment_id,
                        rationale="Customer spoke but mock ASR marked no greeting/ack.",
                        evidence={
                            "transcript_excerpt": seg.mock_asr.get("transcript_excerpt"),
                            "employee_greeting": p.employee_greeting,
                        },
                    )
                )

        if p.silence_sec >= pol.silence_threshold_sec:
            hypo.append(
                Hypothesis(
                    agent=self.name,
                    incident_kind="LONG_SILENCE_AFTER_QUESTION",
                    severity=0.5,
                    segment_id=seg.segment_id,
                    rationale=(
                        f"Employee silence after customer question exceeded "
                        f"{pol.silence_threshold_sec:.0f}s threshold."
                    ),
                    evidence={"employee_silence_after_question_sec": p.silence_sec},
                )
            )

        rude_extra = [t for t in _RUDE_TOKENS if t in p.transcript_lower]
        rude_all = list({*p.rudeness_hits, *rude_extra})
        if rude_all:
            hypo.append(
                Hypothesis(
                    agent=self.name,
                    incident_kind="RUDE_OR_DISMISSIVE_LANGUAGE",
                    severity=0.7,
                    segment_id=seg.segment_id,
                    rationale=f"Potential rude/dismissive language: {', '.join(rude_all)}.",
                    evidence={"rudeness_keywords_hit": rude_all},
                )
            )

        if p.has_customer and not p.thanks_or_close and rude_all:
            hypo.append(
                Hypothesis(
                    agent=self.name,
                    incident_kind="ABRUPT_CLOSE",
                    segment_id=seg.segment_id,
                    severity=0.4,
                    rationale="Dismissive language without thanks or polite close in signals.",
                    evidence={},
                )
            )

        return hypo


class CheckoutSequenceAgent:
    """Video-guided policy: transaction steps must occur in order (mock: checkout_steps_observed)."""

    name = "checkout_sequence_agent"

    def __init__(self, policy: PolicyConfig | None = None) -> None:
        self.policy = policy or PolicyConfig()

    def propose(self, seg: AVSegment) -> list[Hypothesis]:
        if not self.policy.enforce_checkout_sequence:
            return []
        p = _posture_from_segment(seg)
        if not p.has_customer:
            return []

        expected = self.policy.required_checkout_steps
        raw = seg.mock_cv.get("checkout_steps_observed")
        if raw is None:
            return []
        observed = [str(x) for x in raw]
        ok, missing = _checkout_steps_in_order(expected, observed)
        if ok:
            return []
        return [
            Hypothesis(
                agent=self.name,
                incident_kind="CHECKOUT_SEQUENCE_VIOLATION",
                severity=0.68,
                segment_id=seg.segment_id,
                rationale=(
                    "Checkout choreography did not follow required step order for this interaction. "
                    f"Missing or out-of-order vs policy: {missing}."
                ),
                evidence={
                    "required_steps": list(expected),
                    "observed_steps": observed,
                    "missing_or_out_of_order": missing,
                },
            )
        ]


class POSPresenceAgent:
    """
    Video: cumulative time away from POS in a rolling window.
    Audio: personal / off-task call cues while away or disengaged.
    """

    name = "pos_presence_agent"

    def __init__(self, policy: PolicyConfig | None = None) -> None:
        self.policy = policy or PolicyConfig()

    def propose(self, seg: AVSegment) -> list[Hypothesis]:
        hypo: list[Hypothesis] = []
        pol = self.policy
        cv = seg.mock_cv
        asr = seg.mock_asr

        away_sec = float(cv.get("away_from_pos_seconds_in_window", 0.0) or 0.0)
        window_sec = float(cv.get("away_tracking_window_seconds", 0.0) or 0.0)
        period_sec = max(1.0, pol.away_period_hours * 3600.0)
        limit_sec = max(0.0, pol.max_away_minutes_per_period * 60.0)

        if pol.enforce_away_time_limit and away_sec > 0 and window_sec > 0:
            if away_sec > limit_sec + 1e-6:
                hypo.append(
                    Hypothesis(
                        agent=self.name,
                        incident_kind="EXCESSIVE_TIME_AWAY_FROM_POS",
                        severity=min(0.85, 0.5 + (away_sec - limit_sec) / max(limit_sec, 60.0) * 0.2),
                        segment_id=seg.segment_id,
                        rationale=(
                            f"Vision/metrics show {away_sec / 60:.1f} min away from POS in a "
                            f"{window_sec / 3600:.2f} h window; policy allows at most "
                            f"{pol.max_away_minutes_per_period:.1f} min per {pol.away_period_hours:.1f} h."
                        ),
                        evidence={
                            "away_from_pos_seconds_in_window": away_sec,
                            "away_tracking_window_seconds": window_sec,
                            "policy_limit_seconds": limit_sec,
                            "policy_period_seconds": period_sec,
                        },
                    )
                )

        if not pol.flag_personal_calls:
            return hypo

        transcript = str(asr.get("transcript_excerpt", "")).lower()
        flagged_kw = [k for k in pol.personal_call_keywords if k.lower() in transcript]
        mock_flag = bool(asr.get("personal_call_detected"))
        at_pos_raw = cv.get("employee_present_at_pos")
        at_register = True if at_pos_raw is None else bool(at_pos_raw)

        if mock_flag or flagged_kw:
            severity = 0.62 if not at_register else 0.48
            hypo.append(
                Hypothesis(
                    agent=self.name,
                    incident_kind="PERSONAL_CALL_OR_OFF_TASK_CONVERSATION",
                    severity=severity,
                    segment_id=seg.segment_id,
                    rationale=(
                        "Audio suggests personal or off-task conversation; "
                        + (
                            "employee coverage at POS was low in vision mock."
                            if not at_register
                            else "employee was at register but script still warrants coaching review."
                        )
                    ),
                    evidence={
                        "keyword_hits": flagged_kw,
                        "personal_call_detected": mock_flag,
                        "employee_present_at_pos": at_register,
                        "transcript_excerpt": asr.get("transcript_excerpt"),
                    },
                )
            )

        return hypo


class POSAnomalyAgent:
    name = "pos_anomaly_agent"

    def propose(self, pos_timeline: Sequence[POSEvent]) -> list[Hypothesis]:
        hypo: list[Hypothesis] = []
        for i, e in enumerate(pos_timeline):
            if e.event_type == "NO_SALE":
                hypo.append(
                    Hypothesis(
                        agent=self.name,
                        incident_kind="NO_SALE_EVENT",
                        severity=0.35,
                        segment_id="POS_ONLY",
                        rationale=f"No-sale at {e.timestamp.isoformat()} — pair with AV if available.",
                        evidence={"timestamp": e.timestamp.isoformat(), "register_id": e.register_id},
                    )
                )
            if e.event_type == "DRAWER_OPEN" and e.transaction_id == "":
                next_line = pos_timeline[i + 1].event_type if i + 1 < len(pos_timeline) else ""
                if next_line not in ("LINE_SCAN", "TENDER_COMPLETE"):
                    hypo.append(
                        Hypothesis(
                            agent=self.name,
                            incident_kind="ORPHAN_DRAWER_OPEN",
                            severity=0.5,
                            segment_id="POS_ONLY",
                            rationale="Drawer open with no trailing tender in next event (heuristic).",
                            evidence={"timestamp": e.timestamp.isoformat()},
                        )
                    )
        return hypo
