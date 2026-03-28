#!/usr/bin/env python3
"""Create placeholder video + WAV under media/ and media/scenarios/ for multimodal demo."""

from __future__ import annotations

import shutil
import subprocess
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "media"
SCENARIOS = MEDIA / "scenarios"

SCENARIO_NAMES = (
    "under_ring",
    "poor_greeting",
    "register_closeup",
    "aisle_phone",
)


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, capture_output=True)


def _write_silent_wav(path: Path, seconds: float = 4.0, rate: int = 16_000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    nframes = int(rate * seconds)
    with wave.open(str(path), "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * nframes)


def _short_mp4(path: Path, color: str) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=640x360:r=2:d=4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )


def main() -> int:
    MEDIA.mkdir(parents=True, exist_ok=True)
    SCENARIOS.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")

    base_wav = MEDIA / "shift_001_employee_mic.wav"
    _write_silent_wav(base_wav, seconds=3.0)
    print(f"Wrote silent WAV: {base_wav}")

    for name in SCENARIO_NAMES:
        wav = SCENARIOS / f"{name}.wav"
        _write_silent_wav(wav, seconds=4.0)
        print(f"Wrote {wav}")

    if ffmpeg:
        master = SCENARIOS / "_master.mp4"
        _short_mp4(master, "0x2a2a40")
        for i, name in enumerate(SCENARIO_NAMES):
            dst = SCENARIOS / f"{name}.mp4"
            shutil.copyfile(master, dst)
            print(f"Wrote {dst} (copy of master clip)")
        legacy = MEDIA / "counter_cam_01.mp4"
        shutil.copyfile(master, legacy)
        print(f"Wrote {legacy}")
    else:
        print(
            "ffmpeg not found — video placeholders skipped. "
            "Install ffmpeg and re-run to generate MP4s for st.video()."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
