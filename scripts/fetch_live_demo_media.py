#!/usr/bin/env python3
"""
Pull real MP4 clips (with embedded audio) into media/scenarios/ for the Streamlit demo.

1) Tries Mixkit CDN first (retail / phone footage). Mixkit may return 403 without a normal browser
   session — if so, step 2 runs automatically.

2) Falls back to **Pexels** retail-style MP4s (HD, usually with audio) that match each scenario —
   see FALLBACK map below. Attribute creators per https://www.pexels.com/license/

Extracts mono 16 kHz WAV from each MP4 when ffmpeg is available (for the “employee mic” player).

Mixkit sources (check license on mixkit.co before commercial use):
  #15914 — woman pays cashier
  #15718 — cashiers + customer
  #38518 — walking on phone

Run:
  python3 scripts/fetch_live_demo_media.py
  python3 scripts/fetch_live_demo_media.py --fallback-only   # Pexels only (thematic)
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "media" / "scenarios"

MIXKIT: dict[str, tuple[str, str]] = {
    "under_ring": (
        "https://assets.mixkit.co/videos/15914/15914-720.mp4",
        "Mixkit #15914 — cashier / card payment",
    ),
    "poor_greeting": (
        "https://assets.mixkit.co/videos/15718/15718-720.mp4",
        "Mixkit #15718 — register interaction",
    ),
    "register_closeup": (
        "https://assets.mixkit.co/videos/15914/15914-720.mp4",
        "Mixkit #15914 — same counter clip",
    ),
    "aisle_phone": (
        "https://assets.mixkit.co/videos/38518/38518-720.mp4",
        "Mixkit #38518 — on phone while walking",
    ),
}

# Pexels CDN (HD) — retail / counter clips when Mixkit blocks bots; IDs match cashier POS search.
# License: https://www.pexels.com/license/
FALLBACK: dict[str, tuple[str, str]] = {
    "under_ring": (
        "https://videos.pexels.com/video-files/6023463/6023463-hd_1920_1080_25fps.mp4",
        "Pexels #6023463 — customer paying at register (card)",
    ),
    "poor_greeting": (
        "https://videos.pexels.com/video-files/4121754/4121754-hd_1920_1080_25fps.mp4",
        "Pexels #4121754 — counter / staff–customer interaction",
    ),
    "register_closeup": (
        "https://videos.pexels.com/video-files/3970164/3970164-hd_1920_1080_30fps.mp4",
        "Pexels #3970164 — checkout / POS context",
    ),
    "aisle_phone": (
        "https://videos.pexels.com/video-files/5498718/5498718-hd_1920_1080_25fps.mp4",
        "Pexels #5498718 — on-the-go / handheld (swap for phone-aisle B-roll if you prefer)",
    ),
}


def _download_urllib(url: str, dest: Path, *, referer: str | None) -> None:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
    }
    if referer:
        headers["Referer"] = referer
        headers["Origin"] = referer.rstrip("/")
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=180) as resp:  # noqa: S310 — curated allowlist
        dest.write_bytes(resp.read())


def _download_curl(url: str, dest: Path, *, referer: str | None) -> None:
    curl = shutil.which("curl")
    if not curl:
        raise RuntimeError("curl not found")
    cmd = [curl, "-fsSL", "--connect-timeout", "60", "-o", str(dest)]
    if referer:
        cmd.extend(["-H", f"Referer: {referer}"])
    cmd.append(url)
    subprocess.run(cmd, check=True, capture_output=True)


def _download(url: str, dest: Path, *, referer: str | None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        _download_urllib(url, dest, referer=referer)
    except Exception:
        _download_curl(url, dest, referer=referer)


def _probe_duration_sec(mp4: Path) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        out = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nk=1:nw=1",
                str(mp4),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return float(out.stdout.strip())
    except (subprocess.CalledProcessError, ValueError):
        return None


def _extract_wav(mp4: Path, wav: Path) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    try:
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(mp4),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(wav),
            ],
            check=True,
            capture_output=True,
        )
        return wav.is_file() and wav.stat().st_size > 0
    except subprocess.CalledProcessError:
        pass
    # Mixkit 720p is often video-only — emit silent WAV so UI “mic” track length matches clip.
    dur = _probe_duration_sec(mp4)
    if dur is None or dur <= 0:
        return False
    try:
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=16000:cl=mono",
                "-t",
                str(dur),
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(wav),
            ],
            check=True,
            capture_output=True,
        )
        return wav.is_file() and wav.stat().st_size > 0
    except subprocess.CalledProcessError:
        return False


def _referer_for_url(url: str) -> str | None:
    if "videos.pexels.com" in url:
        return "https://www.pexels.com/"
    if "assets.mixkit.co" in url:
        return "https://mixkit.co/"
    return None


def _fetch_one(stem: str, url: str, blurb: str, *, referer: str | None) -> bool:
    mp4 = OUT / f"{stem}.mp4"
    wav = OUT / f"{stem}.wav"
    print(f"{stem}: {blurb}")
    print(f"  ← {url}")
    try:
        _download(url, mp4, referer=referer)
    except Exception as e:
        print(f"  ERROR: {e}", file=sys.stderr)
        return False
    print(f"  MP4 {mp4.stat().st_size // 1024} KiB → {mp4}")
    if _extract_wav(mp4, wav):
        print(f"  WAV → {wav} (from clip audio, or silent if video had no track)")
    else:
        print("  (No WAV — install ffmpeg + ffprobe.)")
    return True


def main() -> int:
    p = argparse.ArgumentParser(description="Download demo MP4 (+ optional WAV) for liquor_store_agentic_monitor.")
    p.add_argument(
        "--fallback-only",
        action="store_true",
        help="Skip Mixkit; download Pexels fallbacks only.",
    )
    args = p.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    ok = 0
    for stem in MIXKIT:
        if not args.fallback_only:
            mix_url, mix_blurb = MIXKIT[stem]
            if _fetch_one(stem, mix_url, mix_blurb, referer="https://mixkit.co/"):
                ok += 1
                continue
            print("  Mixkit fetch failed — using fallback sample.", file=sys.stderr)
        fb_url, fb_blurb = FALLBACK[stem]
        ref = _referer_for_url(fb_url)
        if _fetch_one(stem, fb_url, fb_blurb, referer=ref):
            ok += 1

    if ok == 0:
        print("No clips downloaded.", file=sys.stderr)
        return 1
    print(f"\nOK: {ok}/{len(MIXKIT)} scenarios under {OUT}")
    print("Streamlit: Use cases & media tab will play these; swap MP4s anytime.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
