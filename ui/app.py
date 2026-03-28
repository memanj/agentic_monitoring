"""
Hackathon demo UI — multimodal POS + video + audio with tunable policy.

Run from repo root:
  cd liquor_store_agentic_monitor
  python3 -m venv .venv && source .venv/bin/activate
  python3 -m pip install -r requirements-demo.txt
  python3 -m streamlit run ui/app.py

Optional copilot (Copilot chat tab): OPENAI_API_KEY for Whisper STT, chat, and TTS (env or secrets).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import traceback
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from workflow import discord_notifier
from workflow.copilot_chat import (
    copilot_chat_completion,
    pack_workflow_context,
    text_to_speech_mp3,
    transcribe_wav_bytes,
)
from workflow import slack_notifier
from workflow.policy import PolicyConfig
from workflow.run_workflow import LiquorStoreAgentWorkflow

_HAS_STREAMLIT_AUDIO_INPUT = hasattr(st, "audio_input")

st.set_page_config(
    page_title="Liquor Ops Copilot (demo)",
    page_icon="📹",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
<style>
    .stMetric label { font-size: 0.85rem !important; }
    div[data-testid="stExpander"] details summary p { font-weight: 600; }
</style>
""",
    unsafe_allow_html=True,
)

ARCHITECTURE = """
**Multimodal agents:** run **POS ingest**, **video extractors** (presence, checkout steps, away time), and **audio**
(transcript, greeting, off-task phrases) **in parallel**. Emit timestamped facts, **correlate** by register +
employee + time window, then **fusion agents** decide. For hackathon clips, facts come from `mock_cv` /
`mock_asr`; swap for real CV/ASR later.

**Queues:** not required for this demo — use Kafka when you scale to many stores and need replay.
"""


def _defaults() -> PolicyConfig:
    return PolicyConfig()


def _init_policy_session() -> None:
    d = _defaults()
    defaults = {
        "pol_enforce_seq": d.enforce_checkout_sequence,
        "pol_enforce_greet": d.enforce_greeting,
        "pol_enforce_away": d.enforce_away_time_limit,
        "pol_flag_calls": d.flag_personal_calls,
        "pol_steps_text": "\n".join(d.required_checkout_steps),
        "pol_greet_text": ", ".join(d.greeting_phrases),
        "pol_callkw_text": ", ".join(d.personal_call_keywords),
        "pol_away_min": float(d.max_away_minutes_per_period),
        "pol_away_hours": float(d.away_period_hours),
        "pol_silence": float(d.silence_threshold_sec),
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


def _tuple_from_lines_or_csv(text: str) -> tuple[str, ...]:
    parts = [p.strip() for p in text.replace(",", "\n").splitlines() if p.strip()]
    return tuple(parts)


def policy_from_session() -> PolicyConfig:
    d = _defaults()
    steps_txt = str(st.session_state.get("pol_steps_text", "")).strip()
    greet_txt = str(st.session_state.get("pol_greet_text", "")).strip()
    call_txt = str(st.session_state.get("pol_callkw_text", "")).strip()
    steps = _tuple_from_lines_or_csv(steps_txt) if steps_txt else d.required_checkout_steps
    greet = _tuple_from_lines_or_csv(greet_txt) if greet_txt else d.greeting_phrases
    callkw = _tuple_from_lines_or_csv(call_txt) if call_txt else d.personal_call_keywords
    return PolicyConfig(
        enforce_checkout_sequence=bool(st.session_state.get("pol_enforce_seq", True)),
        required_checkout_steps=steps,
        enforce_greeting=bool(st.session_state.get("pol_enforce_greet", True)),
        greeting_phrases=tuple(x.lower() for x in greet),
        enforce_away_time_limit=bool(st.session_state.get("pol_enforce_away", True)),
        max_away_minutes_per_period=float(st.session_state.get("pol_away_min", 5.0)),
        away_period_hours=float(st.session_state.get("pol_away_hours", 1.0)),
        flag_personal_calls=bool(st.session_state.get("pol_flag_calls", True)),
        personal_call_keywords=tuple(x.lower() for x in callkw),
        silence_threshold_sec=float(st.session_state.get("pol_silence", 8.0)),
    )


def _ensure_session() -> None:
    if "wf_state" not in st.session_state:
        st.session_state["wf_state"] = None
    if "wf_error" not in st.session_state:
        st.session_state["wf_error"] = None
    if "slack_notify" not in st.session_state:
        st.session_state["slack_notify"] = bool(os.environ.get("SLACK_WEBHOOK_URL"))
    if "slack_webhook_url" not in st.session_state:
        st.session_state["slack_webhook_url"] = ""
    if "slack_notify_result" not in st.session_state:
        st.session_state["slack_notify_result"] = None
    if "discord_notify" not in st.session_state:
        st.session_state["discord_notify"] = bool(os.environ.get("DISCORD_WEBHOOK_URL"))
    if "discord_webhook_url" not in st.session_state:
        st.session_state["discord_webhook_url"] = ""
    if "discord_notify_result" not in st.session_state:
        st.session_state["discord_notify_result"] = None
    if "chat_messages" not in st.session_state:
        st.session_state["chat_messages"] = []
    if "copilot_mic_hash" not in st.session_state:
        st.session_state["copilot_mic_hash"] = None
    if "copilot_last_mp3" not in st.session_state:
        st.session_state["copilot_last_mp3"] = None


def _openai_key_resolve() -> str:
    w = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if w:
        return w
    try:
        sec = st.secrets.get("OPENAI_API_KEY", None)
        if sec:
            return str(sec).strip()
    except Exception:
        pass
    return ""


def _workflow_context_for_copilot() -> str:
    state = st.session_state.get("wf_state")
    if state is None:
        return (
            "The fusion workflow has NOT been run in this Streamlit session yet. "
            "Tell the user they can run it from the Live run tab. Do not invent incidents."
        )
    note = (
        f"Policy snapshot: away≤{state.policy.max_away_minutes_per_period}m per "
        f"{state.policy.away_period_hours}h · greeting {'on' if state.policy.enforce_greeting else 'off'} · "
        f"sequence {'on' if state.policy.enforce_checkout_sequence else 'off'}"
    )
    return pack_workflow_context(state.incidents, run_note=note)


def _chat_append_user_and_reply(user_text: str, api_key: str) -> None:
    user_text = (user_text or "").strip()
    if not user_text:
        return
    msgs: list[dict[str, str]] = st.session_state["chat_messages"]
    msgs.append({"role": "user", "content": user_text})
    hist = [{"role": m["role"], "content": m["content"]} for m in msgs]
    ctx = _workflow_context_for_copilot()
    reply = copilot_chat_completion(hist, workflow_context=ctx, api_key=api_key)
    msgs.append({"role": "assistant", "content": reply})
    st.session_state["copilot_last_mp3"] = None
    if st.session_state.get("chat_tts", True):
        try:
            voice = str(st.session_state.get("copilot_voice", "alloy"))
            st.session_state["copilot_last_mp3"] = text_to_speech_mp3(
                reply, api_key=api_key, voice=voice
            )
        except Exception:
            pass


def _slack_webhook_resolve() -> str:
    w = (os.environ.get("SLACK_WEBHOOK_URL") or "").strip()
    if w:
        return w
    try:
        sec = st.secrets.get("SLACK_WEBHOOK_URL", None)
        if sec:
            return str(sec).strip()
    except Exception:
        pass
    return str(st.session_state.get("slack_webhook_url") or "").strip()


def _discord_webhook_resolve() -> str:
    w = (os.environ.get("DISCORD_WEBHOOK_URL") or "").strip()
    if w:
        return w
    try:
        sec = st.secrets.get("DISCORD_WEBHOOK_URL", None)
        if sec:
            return str(sec).strip()
    except Exception:
        pass
    return str(st.session_state.get("discord_webhook_url") or "").strip()


def _run_workflow() -> None:
    st.session_state["wf_error"] = None
    st.session_state["slack_notify_result"] = None
    st.session_state["discord_notify_result"] = None
    try:
        pol = policy_from_session()
        ids_raw = st.session_state.get("pol_segment_filter")
        segment_ids = None
        if isinstance(ids_raw, list) and len(ids_raw) > 0:
            segment_ids = set(str(x) for x in ids_raw)
        wf = LiquorStoreAgentWorkflow(ROOT, policy=pol)
        state = wf.run(segment_ids=segment_ids)
        st.session_state["wf_state"] = state
        note = (
            f"Away≤{state.policy.max_away_minutes_per_period}m/{state.policy.away_period_hours}h · "
            f"greeting={'on' if state.policy.enforce_greeting else 'off'}"
        )
        if st.session_state.get("slack_notify"):
            hook = _slack_webhook_resolve()
            if hook:
                try:
                    if not os.environ.get("OPENAI_API_KEY") and st.secrets.get("OPENAI_API_KEY"):
                        os.environ["OPENAI_API_KEY"] = str(st.secrets["OPENAI_API_KEY"]).strip()
                    if st.secrets.get("LLM_SLACK_SUMMARY") and not os.environ.get("LLM_SLACK_SUMMARY"):
                        os.environ["LLM_SLACK_SUMMARY"] = str(st.secrets["LLM_SLACK_SUMMARY"]).strip()
                except Exception:
                    pass
                ok, msg = slack_notifier.send_incident_digest(
                    state.incidents,
                    webhook_url=hook,
                    store_label="Demo store (Streamlit)",
                    source="Streamlit agent workflow",
                    run_note=note,
                )
                st.session_state["slack_notify_result"] = (ok, msg)
            else:
                st.session_state["slack_notify_result"] = (
                    False,
                    "Slack enabled but no URL (set SLACK_WEBHOOK_URL, .streamlit/secrets.toml, or sidebar field).",
                )
        if st.session_state.get("discord_notify"):
            hook = _discord_webhook_resolve()
            if hook:
                ok, msg = discord_notifier.send_incident_digest(
                    state.incidents,
                    webhook_url=hook,
                    store_label="Demo store (Streamlit)",
                    source="Streamlit agent workflow",
                    run_note=note,
                )
                st.session_state["discord_notify_result"] = (ok, msg)
            else:
                st.session_state["discord_notify_result"] = (
                    False,
                    "Discord enabled but no URL (set DISCORD_WEBHOOK_URL, .streamlit/secrets.toml, or sidebar field).",
                )
    except Exception:
        st.session_state["wf_state"] = None
        st.session_state["wf_error"] = traceback.format_exc()


@st.cache_data(show_spinner=False)
def _load_pos_df(csv_path: Path) -> pd.DataFrame:
    return pd.read_csv(csv_path)


@st.cache_data(show_spinner=False)
def _load_segments_bundle(json_path: Path) -> tuple[dict, pd.DataFrame]:
    raw = json.loads(json_path.read_text(encoding="utf-8"))
    rows = []
    for s in raw.get("segments", []):
        rows.append(
            {
                "segment_id": s.get("segment_id"),
                "use_case": s.get("use_case", ""),
                "title": s.get("use_case_title", ""),
                "start_utc": s.get("start_utc"),
                "end_utc": s.get("end_utc"),
                "register_id": s.get("register_id"),
                "employee_id": s.get("employee_id"),
                "video": s.get("video_path"),
                "audio": s.get("audio_path"),
                "customer_at_counter": s.get("mock_cv", {}).get("customer_at_counter"),
                "scanner_visible": s.get("mock_cv", {}).get("items_passed_scanner_visible"),
                "transcript_note": (s.get("mock_asr", {}).get("transcript_excerpt") or "")[:100],
            }
        )
    return raw, pd.DataFrame(rows)


def _apply_preset(strictness: str) -> None:
    d = _defaults()
    if strictness == "lenient":
        st.session_state.update(
            {
                "pol_enforce_seq": False,
                "pol_enforce_greet": False,
                "pol_enforce_away": False,
                "pol_flag_calls": False,
                "pol_silence": 12.0,
                "pol_away_min": 15.0,
            }
        )
    elif strictness == "standard":
        st.session_state.update(
            {
                "pol_enforce_seq": True,
                "pol_enforce_greet": True,
                "pol_enforce_away": True,
                "pol_flag_calls": True,
                "pol_silence": float(d.silence_threshold_sec),
                "pol_away_min": float(d.max_away_minutes_per_period),
                "pol_away_hours": float(d.away_period_hours),
                "pol_steps_text": "\n".join(d.required_checkout_steps),
                "pol_greet_text": ", ".join(d.greeting_phrases),
                "pol_callkw_text": ", ".join(d.personal_call_keywords),
            }
        )
    else:
        st.session_state.update(
            {
                "pol_enforce_seq": True,
                "pol_enforce_greet": True,
                "pol_enforce_away": True,
                "pol_flag_calls": True,
                "pol_silence": 5.0,
                "pol_away_min": 3.0,
                "pol_away_hours": 1.0,
                "pol_steps_text": "\n".join(d.required_checkout_steps),
                "pol_greet_text": ", ".join(d.greeting_phrases),
                "pol_callkw_text": ", ".join(d.personal_call_keywords),
            }
        )


def _render_incidents(where: str) -> None:
    state = st.session_state.get("wf_state")
    err = st.session_state.get("wf_error")
    if err:
        st.error("Workflow failed:")
        st.code(err, language="text")
        return
    if state is None:
        st.info(f"No results yet ({where}). Click **Run agent workflow**.")
        return
    if not state.incidents:
        st.warning("No incidents for this policy / segment filter.")
        return
    pol = state.policy
    st.caption(f"Policy snapshot: away ≤ {pol.max_away_minutes_per_period} min / {pol.away_period_hours} h · greeting **{'on' if pol.enforce_greeting else 'off'}** · sequence **{'on' if pol.enforce_checkout_sequence else 'off'}**")
    for inc in state.incidents:
        sev = float(inc.severity)
        color = "🔴" if sev >= 0.75 else "🟠" if sev >= 0.5 else "🟡"
        with st.container():
            st.markdown(f"#### {color} `{inc.segment_id}` · severity **{sev:.2f}**")
            st.caption(", ".join(inc.kinds))
            st.markdown(inc.summary[:1200] + ("…" if len(inc.summary) > 1200 else ""))
            st.markdown("**POS window:** " + inc.pos_correlation)
            for a in inc.recommended_actions:
                st.markdown(f"- {a}")
            st.divider()


def _media_block(video_rel: str, audio_rel: str) -> None:
    vpath = (ROOT / video_rel).resolve()
    apath = (ROOT / audio_rel).resolve()
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Video** (MP4 usually includes audio — unmute in the player)")
        if vpath.is_file() and vpath.stat().st_size > 0:
            st.video(str(vpath))
        else:
            st.warning(
                f"Missing: `{vpath}` — run `python3 scripts/fetch_live_demo_media.py` "
                f"(or `scripts/create_placeholder_media.py` for placeholders only)."
            )
    with c2:
        st.markdown("**Audio** (mono WAV extracted from the same clip — “employee mic” track)")
        if apath.is_file() and apath.stat().st_size > 0:
            st.audio(str(apath))
        else:
            st.warning(f"Missing: `{apath}`")


def _list_mp4_under_data(data_dir: Path) -> list[Path]:
    """All MP4s under data/ (recursive), de-duplicated by resolved path."""
    if not data_dir.is_dir():
        return []
    uniq: dict[str, Path] = {}
    for p in data_dir.rglob("*"):
        if not p.is_file() or p.suffix.lower() != ".mp4":
            continue
        uniq[str(p.resolve())] = p
    return sorted(uniq.values(), key=lambda x: x.as_posix().lower())


def _fmt_media_size(nbytes: int) -> str:
    if nbytes >= 1024 * 1024:
        return f"{nbytes / (1024 * 1024):.1f} MB"
    if nbytes >= 1024:
        return f"{nbytes / 1024:.0f} KB"
    return f"{nbytes} B"


def main() -> None:
    _ensure_session()
    _init_policy_session()

    st.title("Liquor store — multimodal incident demo")
    st.caption("Video + audio + POS — tune policy, run fusion agents, present at the hackathon.")

    data_dir = ROOT / "data"
    pos_csv = data_dir / "pos_events.csv"
    seg_json = data_dir / "shift_segments.json"
    pos_df = _load_pos_df(pos_csv)
    raw_seg, seg_df = _load_segments_bundle(seg_json)
    seg_ids = seg_df["segment_id"].dropna().tolist() if "segment_id" in seg_df.columns else []

    with st.sidebar:
        st.header("Store policy")
        st.caption("These drive the agents (mock CV/ASR today; same knobs with real models).")
        st.checkbox("Video: enforce checkout sequence", key="pol_enforce_seq")
        st.text_area(
            "Required step IDs (order matters, one per line)",
            key="pol_steps_text",
            height=120,
            help="Matches `mock_cv.checkout_steps_observed` keys from your extractor.",
        )
        st.checkbox("Audio: require warm greeting phrases", key="pol_enforce_greet")
        st.text_area(
            "Greeting phrases (comma or newline)",
            key="pol_greet_text",
            height=68,
        )
        st.checkbox("Video: cap time away from POS", key="pol_enforce_away")
        st.number_input("Max away minutes per rolling window", min_value=0.5, max_value=120.0, step=0.5, key="pol_away_min")
        st.number_input("Rolling window (hours)", min_value=0.25, max_value=24.0, step=0.25, key="pol_away_hours")
        st.checkbox("Audio: flag personal / off-task keywords", key="pol_flag_calls")
        st.text_area(
            "Call / off-task keywords",
            key="pol_callkw_text",
            height=68,
        )
        st.slider("Silence after question (seconds)", 2.0, 20.0, key="pol_silence")

        st.divider()
        st.caption("Presets")
        b1, b2, b3 = st.columns(3)
        with b1:
            if st.button("Lenient"):
                _apply_preset("lenient")
                st.rerun()
        with b2:
            if st.button("Standard"):
                _apply_preset("standard")
                st.rerun()
        with b3:
            if st.button("Strict"):
                _apply_preset("strict")
                st.rerun()

        st.divider()
        st.multiselect(
            "Run only these scenarios (empty = all)",
            options=seg_ids,
            default=[],
            key="pol_segment_filter",
        )

        st.divider()
        st.subheader("Slack alerts")
        st.checkbox(
            "Notify Slack after each workflow run",
            key="slack_notify",
            help="Incoming Webhook from env, secrets, or the field below (do not commit URLs).",
        )
        st.text_input(
            "Slack webhook URL (optional if SLACK_WEBHOOK_URL is set)",
            type="password",
            key="slack_webhook_url",
            autocomplete="off",
        )
        st.caption(
            "Apps → Incoming Webhooks. Optional: `SLACK_MIN_SEVERITY=0.5`. "
            "LLM digest: set `OPENAI_API_KEY` + `LLM_SLACK_SUMMARY=1` (env or secrets). "
            "**Rotate** any URL posted in chat."
        )

        st.subheader("Discord alerts")
        st.checkbox(
            "Notify Discord after each workflow run",
            key="discord_notify",
            help="Channel webhook from env, secrets, or the field below.",
        )
        st.text_input(
            "Discord webhook URL (optional if DISCORD_WEBHOOK_URL is set)",
            type="password",
            key="discord_webhook_url",
            autocomplete="off",
        )
        st.caption(
            "Channel → Integrations → Webhooks. Optional: `DISCORD_MIN_SEVERITY=0.5`."
        )

        st.divider()
        st.text(f"Project: {ROOT}")
        if st.button("Clear workflow results"):
            st.session_state["wf_state"] = None
            st.session_state["wf_error"] = None
            st.session_state["slack_notify_result"] = None
            st.session_state["discord_notify_result"] = None
            st.rerun()

    tab_live, tab_chat, tab_media, tab_policy, tab_arch, tab_pos, tab_inc = st.tabs(
        [
            "Live run",
            "Copilot chat",
            "Use cases & media",
            "Policy JSON",
            "Architecture",
            "POS log",
            "Incidents",
        ]
    )

    with tab_live:
        st.subheader("Run fusion agents")
        st.button(
            "Run agent workflow",
            type="primary",
            on_click=_run_workflow,
            key="btn_run_workflow",
        )
        st.markdown(
            "**Try this live:** switch **Strict** preset → only **SEG-004** in the filter → run → "
            "see away-time + personal-call incidents. Toggle **Lenient** to watch them disappear."
        )
        sn = st.session_state.get("slack_notify_result")
        if sn is not None:
            ok_sn, msg_sn = sn
            if ok_sn:
                st.success(f"Slack notification sent ({msg_sn}).")
            else:
                st.warning(f"Slack: {msg_sn}")
        dn = st.session_state.get("discord_notify_result")
        if dn is not None:
            ok_dn, msg_dn = dn
            if ok_dn:
                st.success(f"Discord notification sent ({msg_dn}).")
            else:
                st.warning(f"Discord: {msg_dn}")
        st.markdown("### Incident preview")
        _render_incidents("Live run tab")

    with tab_chat:
        st.subheader("Voice + text copilot")
        st.caption(
            "Microphone → Whisper transcription → model reply → optional spoken TTS. "
            "Uses **OPENAI_API_KEY** from the environment or `.streamlit/secrets.toml`."
        )
        key_chat = _openai_key_resolve()
        if not key_chat:
            st.info("Add `OPENAI_API_KEY` to run voice and text chat (same key as optional Slack LLM digest).")

        ctts1, ctts2, ctts3 = st.columns([1, 1, 1])
        with ctts1:
            st.checkbox("Read replies aloud (TTS)", value=True, key="chat_tts")
        with ctts2:
            st.selectbox(
                "TTS voice",
                options=["alloy", "echo", "fable", "onyx", "nova", "shimmer"],
                key="copilot_voice",
            )
        with ctts3:
            if st.button("Clear chat"):
                st.session_state["chat_messages"] = []
                st.session_state["copilot_last_mp3"] = None
                st.session_state["copilot_mic_hash"] = None
                st.rerun()

        if _HAS_STREAMLIT_AUDIO_INPUT:
            mic = st.audio_input("Record a question", key="copilot_mic")
            if mic is not None:
                raw = mic.getvalue()
                if raw:
                    h = hashlib.sha256(raw).hexdigest()
                    if st.session_state.get("copilot_mic_hash") != h:
                        st.session_state["copilot_mic_hash"] = h
                        if not key_chat:
                            st.warning("OPENAI_API_KEY is required for voice input.")
                        else:
                            try:
                                fname = getattr(mic, "name", None) or "speech.webm"
                                heard = transcribe_wav_bytes(
                                    raw, api_key=key_chat, filename=str(fname)
                                )
                                _chat_append_user_and_reply(heard, key_chat)
                            except Exception as ex:
                                st.error(f"Voice input failed: {ex}")
        else:
            st.warning(
                "Microphone widget unavailable. Upgrade: `pip install -U 'streamlit>=1.33'` "
                "and use a modern browser over **HTTPS** or **localhost** (mic access)."
            )

        if prompt := st.chat_input("Ask about incidents, policy, or the demo…"):
            if not key_chat:
                st.warning("OPENAI_API_KEY is required for chat.")
            else:
                _chat_append_user_and_reply(prompt, key_chat)

        for msg in st.session_state["chat_messages"]:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])

        mp3_last = st.session_state.get("copilot_last_mp3")
        if mp3_last and st.session_state.get("chat_tts", True) and key_chat:
            st.caption("Spoken reply")
            st.audio(mp3_last, format="audio/mpeg")

    with tab_media:
        st.subheader("Four scripted use cases + multimodal clips")
        with st.expander("Pull real video + audio for this tab (recommended for live demo)", expanded=False):
            st.markdown(
                "Downloads **MP4** into `media/scenarios/` (tries **Mixkit** counter/phone clips first; if blocked, "
                "uses **Pexels** retail-style fallbacks — see `scripts/fetch_live_demo_media.py`). "
                "**ffmpeg** extracts mono **WAV** when the file has an audio track."
            )
            st.code(
                "cd liquor_store_agentic_monitor\n"
                "python3 scripts/fetch_live_demo_media.py\n"
                "# or only guaranteed samples (no Mixkit):\n"
                "python3 scripts/fetch_live_demo_media.py --fallback-only",
                language="bash",
            )
        st.markdown(
            "1. **SEG-001** — items not rung + wrong checkout order · "
            "2. **SEG-002** — no greeting + rude tone · "
            "3. **SEG-003** — void / mis-ring · "
            "4. **SEG-004** — too long away from POS + personal call cues."
        )
        st.divider()
        st.subheader("MP4 files in `data/`")
        st.caption(
            "The **scenario expanders** below read `video_path` / `audio_path` from `shift_segments.json` "
            "(paths are **relative to the project root**, e.g. `media/scenarios/foo.mp4`). "
            "Dropping files only into `data/` does not attach them to a segment until you add or edit JSON entries. "
            "Everything under `data/**/*.mp4` is listed here for preview."
        )
        data_mp4s = _list_mp4_under_data(data_dir)
        if not data_mp4s:
            st.info("No `.mp4` files found under `data/` (including subfolders).")
        else:
            for vp in data_mp4s:
                rel = vp.relative_to(ROOT)
                with st.expander(
                    f"`{rel.as_posix()}` · {_fmt_media_size(vp.stat().st_size)}", expanded=False
                ):
                    st.video(str(vp))
        st.divider()
        for row in raw_seg.get("segments", []):
            sid = row.get("segment_id", "?")
            title = row.get("use_case_title", "")
            uc = row.get("use_case", "")
            with st.expander(f"`{sid}` — {title} (`{uc}`)", expanded=(sid == "SEG-001")):
                st.markdown(f"**Transcript (mock ASR):** _{row.get('mock_asr', {}).get('transcript_excerpt', '')}_")
                cv = row.get("mock_cv", {})
                if cv.get("checkout_steps_observed") is not None:
                    st.markdown(f"**Observed checkout steps:** `{cv.get('checkout_steps_observed')}`")
                if cv.get("away_from_pos_seconds_in_window"):
                    st.markdown(
                        f"**Away from POS:** {float(cv['away_from_pos_seconds_in_window']) / 60:.1f} min "
                        f"in {float(cv.get('away_tracking_window_seconds', 0)) / 3600:.1f} h window"
                    )
                _media_block(row.get("video_path", ""), row.get("audio_path", ""))

    with tab_policy:
        st.subheader("Effective policy (read-only)")
        st.json(asdict(policy_from_session()))

    with tab_arch:
        st.markdown(ARCHITECTURE)
        st.code(
            """
POS CSV ─────┐   Video model ────┐   Audio model ────┐
             ├─► Timeline + window ◄─┴─────────────────┘
             │
             ▼
        Fusion agents (ring, greet, sequence, presence)
             ▼
          Incidents
            """,
            language="text",
        )

    with tab_pos:
        st.subheader("POS timeline (mock)")
        st.dataframe(pos_df, use_container_width=True, hide_index=True)

    with tab_inc:
        st.subheader("Full incident queue")
        st.button(
            "Run agent workflow",
            type="secondary",
            on_click=_run_workflow,
            key="btn_run_workflow_incidents_tab",
        )
        _render_incidents("Incidents tab")


if __name__ == "__main__":
    main()
