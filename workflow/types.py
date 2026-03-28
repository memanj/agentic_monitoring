from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def parse_ts(s: str) -> datetime:
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s).astimezone(timezone.utc)


@dataclass
class POSEvent:
    timestamp: datetime
    register_id: str
    employee_id: str
    event_type: str
    transaction_id: str
    line_sku: str
    qty: str
    total_cents: str
    notes: str


@dataclass
class AVSegment:
    segment_id: str
    start: datetime
    end: datetime
    register_id: str
    employee_id: str
    video_path: Path
    audio_path: Path
    mock_cv: dict[str, Any]
    mock_asr: dict[str, Any]
    use_case: str = ""
    use_case_title: str = ""


@dataclass
class Hypothesis:
    agent: str
    incident_kind: str
    severity: float
    segment_id: str
    rationale: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class IncidentReport:
    segment_id: str
    kinds: list[str]
    severity: float
    summary: str
    pos_correlation: str
    recommended_actions: list[str]
    hypothesis_agents: list[str]
