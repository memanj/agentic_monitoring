from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from workflow.agents import (
    CheckoutSequenceAgent,
    CustomerServiceAgent,
    POSAnomalyAgent,
    POSPresenceAgent,
    UnderRingAgent,
)
from workflow.loaders import load_pos_csv, load_segments_json
from workflow.policy import PolicyConfig
from workflow.types import AVSegment, Hypothesis, IncidentReport, POSEvent


@dataclass
class WorkflowState:
    root: Path
    policy: PolicyConfig
    pos_events: list[POSEvent] = field(default_factory=list)
    segments: list[AVSegment] = field(default_factory=list)
    hypotheses: list[Hypothesis] = field(default_factory=list)
    incidents: list[IncidentReport] = field(default_factory=list)


def _pos_blurb_for_segment(seg: AVSegment, events: list[POSEvent]) -> str:
    from datetime import timedelta

    w0 = seg.start - timedelta(seconds=60)
    w1 = seg.end + timedelta(seconds=60)
    evs = [e for e in events if w0 <= e.timestamp <= w1 and e.register_id == seg.register_id]
    if not evs:
        return "No POS rows in ±60s window."
    bits = []
    for e in evs[:8]:
        bits.append(f"{e.timestamp.strftime('%H:%M:%S')} {e.event_type}")
    if len(evs) > 8:
        bits.append(f"... +{len(evs) - 8} more")
    return "; ".join(bits)


def _merge_hypotheses(hypos: list[Hypothesis]) -> list[IncidentReport]:
    by_seg: dict[str, list[Hypothesis]] = defaultdict(list)
    for h in hypos:
        by_seg[h.segment_id].append(h)

    reports: list[IncidentReport] = []
    for segment_id, group in by_seg.items():
        kinds = sorted({h.incident_kind for h in group})
        severity = min(1.0, sum(h.severity for h in group) / max(1, len({h.agent for h in group}) * 0.8))
        agents = sorted({h.agent for h in group})
        lines = [f"[{h.agent}] {h.incident_kind}: {h.rationale}" for h in group]
        summary = " | ".join(lines)
        actions: list[str] = []
        if any("UNDER_RING" in h.incident_kind or "DRAWER" in h.incident_kind for h in group):
            actions.append("Pull register journal + receipt images for the window.")
            actions.append("Compare vision item count vs POS line count when models are live.")
        if any("POOR_" in h.incident_kind or "RUDE" in h.incident_kind or "INSUFFICIENT_GREETING" in h.incident_kind for h in group):
            actions.append("Coach on greeting script; review full audio with sentiment / QA model.")
        if any("CHECKOUT_SEQUENCE" in h.incident_kind for h in group):
            actions.append("Replay clip for scan → bag → tender sequence; use as SOP training clip.")
        if any("EXCESSIVE_TIME_AWAY" in h.incident_kind for h in group):
            actions.append("Review coverage vs breaks; adjust schedule if chronic.")
        if any("PERSONAL_CALL" in h.incident_kind for h in group):
            actions.append("Reinforce phone / earbuds policy on floor and at register.")
        if not actions:
            actions.append("Human review clip + POS breadcrumb.")
        reports.append(
            IncidentReport(
                segment_id=segment_id,
                kinds=kinds,
                severity=round(severity, 3),
                summary=summary,
                pos_correlation="(filled per segment in orchestrator)",
                recommended_actions=actions,
                hypothesis_agents=agents,
            )
        )
    reports.sort(key=lambda r: -r.severity)
    return reports


class LiquorStoreAgentWorkflow:
    """
    Orchestrator: perceive → specialized agents → merge.

    Plug real CV/ASR by replacing mock_cv / mock_asr contents before calling agents.
    """

    def __init__(self, root: Path, policy: PolicyConfig | None = None) -> None:
        self.root = root.resolve()
        self.policy = policy or PolicyConfig()
        self._under_ring = UnderRingAgent(self.policy)
        self._cs = CustomerServiceAgent(self.policy)
        self._sequence = CheckoutSequenceAgent(self.policy)
        self._presence = POSPresenceAgent(self.policy)
        self._pos_only = POSAnomalyAgent()

    def run(self, segment_ids: set[str] | None = None) -> WorkflowState:
        data_dir = self.root / "data"
        pos_path = data_dir / "pos_events.csv"
        seg_path = data_dir / "shift_segments.json"

        state = WorkflowState(root=self.root, policy=self.policy)
        state.pos_events = load_pos_csv(pos_path)
        state.segments = load_segments_json(seg_path, base_dir=self.root)

        active = state.segments
        if segment_ids is not None:
            active = [s for s in state.segments if s.segment_id in segment_ids]

        state.hypotheses.extend(self._pos_only.propose(state.pos_events))

        for seg in active:
            state.hypotheses.extend(self._under_ring.propose(seg, state.pos_events))
            state.hypotheses.extend(self._cs.propose(seg))
            state.hypotheses.extend(self._sequence.propose(seg))
            state.hypotheses.extend(self._presence.propose(seg))

        merged = _merge_hypotheses(state.hypotheses)
        pos_map = {seg.segment_id: seg for seg in state.segments}
        for r in merged:
            if r.segment_id in pos_map:
                r.pos_correlation = _pos_blurb_for_segment(pos_map[r.segment_id], state.pos_events)
            elif r.segment_id == "POS_ONLY":
                r.pos_correlation = "Batch POS-only hypotheses (no segment alignment)."
        state.incidents = merged
        return state


def main() -> int:
    p = argparse.ArgumentParser(description="Liquor store multimodal incident workflow (mock AV).")
    p.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Project root (contains data/ and media/).",
    )
    p.add_argument(
        "--slack",
        action="store_true",
        help="POST incident digest to SLACK_WEBHOOK_URL (Incoming Webhook).",
    )
    p.add_argument(
        "--discord",
        action="store_true",
        help="POST incident digest to DISCORD_WEBHOOK_URL (channel webhook).",
    )
    args = p.parse_args()
    wf = LiquorStoreAgentWorkflow(args.root)
    state = wf.run()
    print("=== Incidents (merged) ===")
    for inc in state.incidents:
        print(f"\n[{inc.segment_id}] severity={inc.severity}")
        print("  kinds:", ", ".join(inc.kinds))
        print("  summary:", inc.summary[:500] + ("..." if len(inc.summary) > 500 else ""))
        print("  pos:", inc.pos_correlation)
        for a in inc.recommended_actions:
            print("  action:", a)
    print("\n=== Raw hypothesis count ===", len(state.hypotheses))
    note = f"Away≤{state.policy.max_away_minutes_per_period}m/{state.policy.away_period_hours}h"
    exit_code = 0
    if args.slack:
        from workflow.slack_notifier import send_incident_digest as slack_send
        from workflow.slack_notifier import webhook_url_from_env as slack_hook

        hook = slack_hook()
        if not hook:
            print("error: --slack requires SLACK_WEBHOOK_URL in the environment.", file=sys.stderr)
            return 2
        ok, msg = slack_send(
            state.incidents,
            webhook_url=hook,
            store_label="Demo store (CLI)",
            source="workflow.run_workflow",
            run_note=note,
        )
        print("Slack:", msg)
        if not ok:
            exit_code = 3
    if args.discord:
        from workflow.discord_notifier import send_incident_digest as discord_send
        from workflow.discord_notifier import webhook_url_from_env as discord_hook

        hook = discord_hook()
        if not hook:
            print("error: --discord requires DISCORD_WEBHOOK_URL in the environment.", file=sys.stderr)
            return 2 if exit_code == 0 else exit_code
        ok, msg = discord_send(
            state.incidents,
            webhook_url=hook,
            store_label="Demo store (CLI)",
            source="workflow.run_workflow",
            run_note=note,
        )
        print("Discord:", msg)
        if not ok:
            exit_code = 3
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
