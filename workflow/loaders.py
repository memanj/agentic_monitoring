from __future__ import annotations

import csv
import json
from pathlib import Path

from workflow.types import AVSegment, POSEvent, parse_ts


def load_pos_csv(path: Path) -> list[POSEvent]:
    rows: list[POSEvent] = []
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append(
                POSEvent(
                    timestamp=parse_ts(r["timestamp_utc"]),
                    register_id=r["register_id"],
                    employee_id=r["employee_id"],
                    event_type=r["event_type"],
                    transaction_id=r.get("transaction_id") or "",
                    line_sku=r.get("line_sku") or "",
                    qty=r.get("qty") or "",
                    total_cents=r.get("total_cents") or "",
                    notes=r.get("notes") or "",
                )
            )
    rows.sort(key=lambda e: e.timestamp)
    return rows


def load_segments_json(path: Path, base_dir: Path) -> list[AVSegment]:
    data = json.loads(path.read_text(encoding="utf-8"))
    out: list[AVSegment] = []
    for s in data["segments"]:
        out.append(
            AVSegment(
                segment_id=s["segment_id"],
                start=parse_ts(s["start_utc"]),
                end=parse_ts(s["end_utc"]),
                register_id=s["register_id"],
                employee_id=s["employee_id"],
                video_path=(base_dir / s["video_path"]).resolve(),
                audio_path=(base_dir / s["audio_path"]).resolve(),
                mock_cv=s["mock_cv"],
                mock_asr=s["mock_asr"],
                use_case=s.get("use_case") or "",
                use_case_title=s.get("use_case_title") or "",
            )
        )
    return out
