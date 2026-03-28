# Agentic POS monitoring (liquor store demo)

Hackathon-style multimodal “store ops copilot”: correlate **POS**, **video-style signals**, and **audio / transcript** cues into explainable incidents and optional alerts.

---

## Built with

| Area | Technologies |
|------|----------------|
| **Language** | Python 3 |
| **UI** | [Streamlit](https://streamlit.io/) (≥ 1.33 for microphone input) |
| **Data in memory** | [pandas](https://pandas.pydata.org/) |
| **Demo data** | CSV (`pos_events.csv`), JSON (`shift_segments.json`) — **file-based; no database** |
| **HTTP / TLS** | `urllib` (stdlib), [certifi](https://github.com/certifi/python-certifi) for CA bundle on strict SSL builds |
| **Optional APIs** | [OpenAI](https://platform.openai.com/) (or compatible base URL): **Whisper** transcription, **chat completions**, **TTS**; [Slack Incoming Webhooks](https://api.slack.com/messaging/webhooks); [Discord](https://discord.com/developers/docs/resources/webhook) channel webhooks |
| **Media tooling** | [ffmpeg](https://ffmpeg.org/) / ffprobe (optional, local CLI) for WAV extract; demo downloads from **Mixkit** / **Pexels** CDNs |
| **Docs / diagrams** | Markdown, [Mermaid](https://mermaid.js.org/), SVG (`docs/diagrams/`) |
| **Deployment** | Runs **locally** or on any VM/container that serves Streamlit; secrets via env vars or `.streamlit/secrets.toml` — **no required cloud service** |

Python deps are pinned in [`requirements-demo.txt`](requirements-demo.txt).

---

## Inspiration

Independent retailers lose margin to **sweethearting**, sloppy checkout choreography, weak service, and **off-floor time**—but they rarely have the same tooling as big chains. We wanted a **credible demo** that shows how **agent-style specialists** (loss prevention, service quality, presence) could run **in parallel** over the same shift, grounded in **POS truth** and tunable **store policy**, without pretending a single monolithic model does everything.

---

## What it does

- **Ingests** a POS CSV and scripted **shift segments** with per-scenario **mock CV** and **mock ASR** (placeholders for real computer vision and speech).
- Runs **five rule-based agents** that emit **hypotheses** (incident kind, severity, rationale, evidence): under-ring / drawer patterns, customer service and greeting rules, checkout **step order**, time **away from POS**, and **personal-call** style audio cues, plus **POS-only** anomalies (`NO_SALE`, orphan drawer opens).
- **Merges** hypotheses per segment into **incident reports** with recommended next actions.
- **Streamlit UI** to tune policy (strict / lenient presets, segment filters), preview **video and audio** per scenario, run the workflow, and optionally notify **Slack** or **Discord**.
- **Copilot chat** (optional): microphone → **Whisper**, OpenAI chat with **workflow context**, and **TTS** for spoken replies—so stakeholders can ask “what happened in SEG-004?” in plain language.

---

## How we built it

- **Python**, **dataclasses**, and a small **orchestrator** (`LiquorStoreAgentWorkflow`) that loads `data/shift_segments.json` and `data/pos_events.csv`, runs agents, then `_merge_hypotheses` into `IncidentReport` objects.
- **Policy** centralized in `PolicyConfig` (greeting phrases, required checkout steps, away-time limits, keywords)—the same knobs surface in the UI sidebar.
- **HTTPS helpers** with **certifi** for reliable webhook delivery on strict Python SSL builds.
- **Media pipeline**: scripts to **fetch** stock retail clips (Mixkit / Pexels) and **extract** mono WAV with **ffmpeg** when available.
- **Docs**: `docs/ARCHITECTURE.md` with **Mermaid** diagrams and **SVG exports** for inputs (Video / Audio / POS) → agents → merge.

---

## Challenges we ran into

- **SSL verification** against Slack webhooks on some macOS Python installs—fixed by preferring **certifi** and documenting an insecure override only as a last resort.
- **Streamlit** lifecycle: running the workflow inside the right tab, **session state**, and **on_click** so reruns didn’t swallow results; **microphone** input requires **Streamlit ≥ 1.33** and a **secure context** (localhost / HTTPS).
- **Media paths**: the UI only plays scenarios wired in JSON (`video_path` / `audio_path` relative to project root); files dropped in `data/` needed either JSON updates or an explicit **“MP4s under data/”** preview section.
- **Slack API quirks**: Block Kit posts still need a top-level **`text`** fallback for notifications to behave consistently across clients.
- **Naming and filenames**: real clips with **spaces** in paths work, but they remind us to stay disciplined about paths in JSON and scripts.

---

## Accomplishments that we're proud of

- A **clear agent map**: each specialist has a **name**, **inputs**, and **incident kinds**, easy to explain to judges or store owners.
- **Policy-first UX**: non-engineers can see **why** an incident fired by changing presets and segment filters—**Strict vs Lenient** tells a story in one click.
- **Multimodal story** that’s **honest about mocks** while showing exactly where **real CV/ASR** would plug in.
- **Voice copilot** on top of deterministic fusion—**STT + chat + TTS** using the same API key story as optional Slack LLM digest.
- **Architecture artifacts** (markdown + SVG) that survive the demo and onboard the next developer.

---

## What we learned

- **Fusion beats one giant prompt** for operational monitoring: numeric POS rules plus structured “facts” from AV beat asking one LLM to hallucinate a whole investigation.
- **Merge logic** and **severity** need iteration—grouping by `segment_id` and blending scores is a start; production would want **deduplication**, **calibration**, and **human confirmation**.
- **Demo reliability** is a feature: **fallback CDNs**, **placeholder media**, and **clear env/secrets** docs save live presentations.
- **Observability** for webhooks (success vs empty body) matters as much as HTTP 200.

---

## What's next for agentic_POS_monitoring

- **Replace mocks** with real **CV tracks** (checkout steps, presence, dwell) and **ASR + diarization** with timestamps aligned to POS and segments.
- **Stronger POS alignment**: transaction-scoped windows, SKU-level reconciliation, multi-register stores.
- **Evaluation harness**: labeled segments, precision/recall per `incident_kind`, regression tests when policy or extractors change.
- **Scale-out**: event bus (e.g. Kafka), **idempotent** workers per store, **replay** for debugging.
- **MCP / tool-calling** so an LLM can **invoke** `run_workflow`, `list_incidents`, and `get_segment` instead of only summarizing static digests.
- **Product hardening**: per-store policy in a database, roles, escalation tiers, and **false-positive feedback** to tune thresholds.

---

## Share a live link (hosting)

### Option A — Streamlit Community Cloud (fastest for Streamlit)

Free tier, HTTPS URL, GitHub deploy—good default for a hackathon demo.

1. Push this repo to **GitHub** (e.g. `memanj/agentic_monitoring`).
2. Sign in at **[share.streamlit.io](https://share.streamlit.io/)** with GitHub.
3. **New app** → pick the repo → **Main file path:** `ui/app.py` (if the repo root is this project).
4. **Python 3.11** (or 3.10+) is fine; dependencies install from **`requirements.txt`** at the repo root.
5. **Secrets** (optional): in the app settings → Secrets, add TOML for webhooks / OpenAI, for example:

   ```toml
   OPENAI_API_KEY = "sk-..."
   SLACK_WEBHOOK_URL = "https://hooks.slack.com/services/..."
   DISCORD_WEBHOOK_URL = "https://discord.com/api/webhooks/..."
   ```

**Caveats**

- **Large MP4s** can make the repo heavy or hit GitHub limits; keep clips small or use **Git LFS**, or rely on the fetch script in CI (advanced). For a quick demo, a few compressed files under ~20–50 MB total usually works.
- **Microphone** (Copilot chat tab) may be limited in some browsers on shared hosts; **text chat** still works with `OPENAI_API_KEY`.
- Streamlit Cloud runs in the US region by default; note for data residency.

### Option B — Docker on Fly.io / Railway / Render / Cloud Run

A **`Dockerfile`** is included. Example with Docker locally:

```bash
docker build -t agentic-pos-demo .
docker run -p 8501:8501 -e OPENAI_API_KEY=sk-... agentic-pos-demo
```

Then point your platform at the container, set **port `8501`**, and add the same env vars as secrets. **ffmpeg** is in the image so you can regenerate WAVs in the container if needed.

### Option C — Hugging Face Spaces

Create a **Streamlit** Space, copy the app into it (or connect the repo), use **`requirements.txt`**, set **app file** to `ui/app.py` per Space settings. Add secrets in the Space **Settings → Repository secrets**.

---

## Quick start

```bash
cd liquor_store_agentic_monitor
python3 -m venv .venv && source .venv/bin/activate
python3 -m pip install -r requirements-demo.txt
python3 -m streamlit run ui/app.py
```

Same dependencies: **`requirements.txt`** (for cloud) matches **`requirements-demo.txt`** (local alias).

Optional: `python3 scripts/fetch_live_demo_media.py --fallback-only` for scenario MP4s under `media/scenarios/`. See `docs/ARCHITECTURE.md` for the full diagram.
