# Architecture — multimodal agents & orchestration

This document describes how **Video (CV)**, **Audio (ASR)**, and **POS** data flow into specialized agents and how **`LiquorStoreAgentWorkflow`** orchestrates them.

**Code references:** `workflow/run_workflow.py` (orchestrator), `workflow/agents.py` (agents), `workflow/policy.py` (tunable rules), `data/shift_segments.json` + `data/pos_events.csv` (demo inputs).

### Diagram exports (SVG)

These match the Mermaid below and render in GitHub, browsers, and most Markdown viewers:

| Diagram | File |
|--------|------|
| Full orchestration (inputs → agents → merge → outputs) | [`diagrams/architecture-orchestration.svg`](diagrams/architecture-orchestration.svg) |
| Video / Audio / POS → each agent | [`diagrams/architecture-modalities.svg`](diagrams/architecture-modalities.svg) |

![End-to-end orchestration](diagrams/architecture-orchestration.svg)

---

## 1. End-to-end orchestration

```mermaid
flowchart TB
  subgraph Inputs["Three input modes"]
    V["Video / CV signals<br/>───────────────<br/>In demo: mock_cv per segment<br/>e.g. customer_at_counter,<br/>checkout_steps_observed,<br/>away_from_pos_seconds…"]
    A["Audio / ASR<br/>───────────────<br/>In demo: mock_asr per segment<br/>e.g. transcript_excerpt,<br/>employee_greeting,<br/>silence_sec, personal_call…"]
    P["POS timeline<br/>───────────────<br/>pos_events.csv<br/>LINE_SCAN, VOID,<br/>DRAWER_OPEN, TENDER…"]
  end

  Bundle["Segment bundle + POS load<br/>load_segments_json · load_pos_csv<br/>→ AVSegment[] · POSEvent[]"]

  V --> Bundle
  A --> Bundle
  P --> Bundle

  WF["LiquorStoreAgentWorkflow.run()<br/>optional segment_id filter"]

  Bundle --> WF

  subgraph Agents["Agents — hypothesis producers"]
    PA["POSAnomalyAgent<br/><i>POS-only, global pass</i>"]
    UR["UnderRingAgent"]
    CS["CustomerServiceAgent"]
    XS["CheckoutSequenceAgent"]
    PS["POSPresenceAgent"]
  end

  WF -->|"once on full POS"| PA
  WF -->|"per active segment"| UR
  WF -->|"per active segment"| CS
  WF -->|"per active segment"| XS
  WF -->|"per active segment"| PS

  HY["Hypothesis[]<br/>agent · kind · severity · evidence"]

  UR --> HY
  CS --> HY
  XS --> HY
  PS --> HY
  PA --> HY

  MERGE["_merge_hypotheses<br/>group by segment_id · blend severity<br/>summary + recommended_actions"]
  IR["IncidentReport[]"]

  HY --> MERGE --> IR

  subgraph Out["Downstream"]
    UI["Streamlit UI"]
    SL["Slack / Discord"]
    CP["Copilot chat context"]
    LLM["Optional LLM digest<br/>(Slack only today)"]
  end

  IR --> UI
  IR --> SL
  IR --> CP
  IR -.-> LLM
```

---

## 2. Which modalities each agent consumes

Solid lines = primary signal for that agent. The orchestrator always passes **full `AVSegment`** (video + audio fields) to segment agents; each agent **reads only the fields it needs**.

![Modalities per agent](diagrams/architecture-modalities.svg)

```mermaid
flowchart LR
  subgraph M["Input modalities"]
    V["Video<br/>mock_cv"]
    A["Audio<br/>mock_asr"]
    POS["POS<br/>events"]
  end

  subgraph AGS["Agents"]
    UR["UnderRingAgent"]
    CS["CustomerServiceAgent"]
    XS["CheckoutSequenceAgent"]
    PS["POSPresenceAgent"]
    PO["POSAnomalyAgent"]
  end

  V --> UR
  A --> UR
  POS --> UR

  A --> CS

  V --> XS

  V --> PS
  A --> PS

  POS --> PO
```

| Agent | Video (`mock_cv`) | Audio (`mock_asr`) | POS |
|-------|-------------------|--------------------|-----|
| **UnderRingAgent** | Customer presence, scanner / bag-without-scan | Purchase-intent language in transcript | Windowed events: scans, voids, drawer |
| **CustomerServiceAgent** | (indirect via segment) | Greeting flags, silence, rudeness, transcript | — |
| **CheckoutSequenceAgent** | `checkout_steps_observed` vs policy order | — | — |
| **POSPresenceAgent** | Away-from-POS metrics, `employee_present_at_pos` | Personal-call keywords + `personal_call_detected` | — |
| **POSAnomalyAgent** | — | — | Full timeline (`NO_SALE`, orphan drawer) |

---

## 3. Merge scope

- **Per-segment incidents:** `SEG-001` … `SEG-004` — hypotheses from UnderRing, CustomerService, CheckoutSequence, and POSPresence for that segment are merged together.
- **POS-only bucket:** `POSAnomalyAgent` emits `segment_id = POS_ONLY` — merged separately from AV segments.

---

## 4. Replacing mocks with production

Today, **Video** and **Audio** arrive as structured fields inside each segment record. In production, the same boxes apply: a **CV pipeline** fills `mock_cv`-shaped facts; an **ASR/diarization** pipeline fills `mock_asr`-shaped facts; **POS** remains an event stream. Agents and policy do not need to change until you extend the schema (e.g. per-frame tracks, confidence scores).

To render Mermaid in GitHub, use the native renderer; in VS Code / Cursor, use a Mermaid preview extension.
