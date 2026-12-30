import json
import logging
import os
import re
import subprocess
from typing import Any

logger = logging.getLogger(__name__)

_BLACK_RE = re.compile(r"black_start:(?P<start>[\d.]+)\s+black_end:(?P<end>[\d.]+)\s+black_duration:(?P<dur>[\d.]+)")
_SILENCE_START_RE = re.compile(r"silence_start:\s*(?P<start>[\d.]+)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*(?P<end>[\d.]+)\s*\|\s*silence_duration:\s*(?P<dur>[\d.]+)")


def _probe_streams(mp4_path: str) -> dict[str, Any]:
    """Run ffprobe to inspect container duration and video/audio stream metadata."""
    cmd = [
        "ffprobe",
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        mp4_path,
    ]
    res = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return json.loads(res.stdout or "{}")


def _detect_black_segments(mp4_path: str, min_duration: float = 0.75) -> list[dict[str, float]]:
    """Detect sustained blank/black frames using ffmpeg blackdetect."""
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-i", mp4_path,
        "-vf", f"blackdetect=d={min_duration:.2f}:pix_th=0.06:pic_th=0.98",
        "-an",
        "-f", "null",
        "-",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    segments: list[dict[str, float]] = []
    for m in _BLACK_RE.finditer(res.stderr or ""):
        segments.append(
            {
                "start": round(float(m.group("start")), 2),
                "end": round(float(m.group("end")), 2),
                "duration": round(float(m.group("dur")), 2),
            }
        )
    return segments


def _detect_long_silences(mp4_path: str, min_duration: float = 4.0) -> list[dict[str, float]]:
    """Detect unusually long dead-air silence using ffmpeg silencedetect."""
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-i", mp4_path,
        "-af", f"silencedetect=noise=-45dB:d={min_duration:.2f}",
        "-vn",
        "-f", "null",
        "-",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    segments: list[dict[str, float]] = []
    last_start = 0.0
    for line in (res.stderr or "").splitlines():
        ms = _SILENCE_START_RE.search(line)
        if ms:
            last_start = float(ms.group("start"))
            continue
        me = _SILENCE_END_RE.search(line)
        if me:
            segments.append(
                {
                    "start": round(last_start, 2),
                    "end": round(float(me.group("end")), 2),
                    "duration": round(float(me.group("dur")), 2),
                }
            )
    return segments


def run_video_qa(
    mp4_path: str,
    *,
    expected_duration: float | None = None,
    intro_duration: float = 0.0,
    outro_duration: float = 0.0,
    sync_manifest: list[dict[str, Any]] | None = None,
    sync_tolerance_sec: float = 0.3,
) -> dict[str, Any]:
    """
    Lightweight automated QA report run right after rendering and before upload.
    Checks technical integrity, blank/black segments, and unusually long silence.
    """
    checks: list[dict[str, str]] = []
    warnings: list[str] = []
    errors: list[str] = []
    metrics: dict[str, Any] = {}

    if not mp4_path or not os.path.isfile(mp4_path):
        return {
            "status": "fail",
            "checks": [{"name": "file_exists", "result": "fail"}],
            "warnings": [],
            "errors": [f"Output file not found: {mp4_path}"],
            "metrics": {},
        }

    file_size = os.path.getsize(mp4_path)
    metrics["size_bytes"] = file_size
    if file_size < 10_000:
        errors.append(f"Rendered MP4 is unexpectedly small ({file_size} bytes).")
        checks.append({"name": "file_size", "result": "fail"})
    else:
        checks.append({"name": "file_size", "result": "pass"})

    try:
        info = _probe_streams(mp4_path)
    except Exception as exc:
        logger.warning("[VideoQA] ffprobe failed (%s); skipping deep QA checks.", exc)
        warnings.append(f"ffprobe unavailable or failed: {exc}")
        return {
            "status": "warning" if not errors else "fail",
            "checks": checks,
            "warnings": warnings,
            "errors": errors,
            "metrics": metrics,
        }

    streams = info.get("streams") or []
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    actual_dur = float((info.get("format") or {}).get("duration") or 0.0)
    metrics["duration_sec"] = round(actual_dur, 2)

    if not v_stream:
        errors.append("Missing video stream.")
        checks.append({"name": "video_stream", "result": "fail"})
    else:
        metrics["width"] = v_stream.get("width")
        metrics["height"] = v_stream.get("height")
        metrics["video_codec"] = v_stream.get("codec_name")
        checks.append({"name": "video_stream", "result": "pass"})

    if not a_stream:
        errors.append("Missing audio stream.")
        checks.append({"name": "audio_stream", "result": "fail"})
    else:
        metrics["audio_codec"] = a_stream.get("codec_name")
        checks.append({"name": "audio_stream", "result": "pass"})

    if expected_duration is not None and actual_dur > 0:
        diff = abs(actual_dur - float(expected_duration))
        metrics["duration_diff_sec"] = round(diff, 2)
        if diff > 5.0:
            warnings.append(f"Duration mismatch: actual {actual_dur:.1f}s vs expected {expected_duration:.1f}s.")
            checks.append({"name": "duration_match", "result": "warning"})
        else:
            checks.append({"name": "duration_match", "result": "pass"})

    # Visual blank/black segment check (ignore tiny edge transitions)
    try:
        black_segs = _detect_black_segments(mp4_path, min_duration=0.75)
        real_blanks = [
            b for b in black_segs
            if b["end"] > 0.8 and b["start"] < max(0.0, actual_dur - 0.8)
        ]
        metrics["black_segments"] = real_blanks
        if real_blanks:
            warnings.append(f"Detected {len(real_blanks)} blank/black segment(s): {real_blanks[:5]}")
            checks.append({"name": "blank_frames", "result": "warning"})
        else:
            checks.append({"name": "blank_frames", "result": "pass"})
    except Exception as exc:
        logger.warning("[VideoQA] blackdetect skipped: %s", exc)

    # Audio long-silence check (ignore intentional intro/outro bumpers)
    try:
        silences = _detect_long_silences(mp4_path, min_duration=4.0)
        body_silences = [
            s for s in silences
            if s["end"] > (intro_duration + 0.5)
            and s["start"] < max(0.0, actual_dur - outro_duration - 0.5)
        ]
        metrics["long_silences"] = body_silences
        if body_silences:
            warnings.append(f"Detected {len(body_silences)} long silence(s) >4s: {body_silences[:5]}")
            checks.append({"name": "audio_silence", "result": "warning"})
        else:
            checks.append({"name": "audio_silence", "result": "pass"})
    except Exception as exc:
        logger.warning("[VideoQA] silencedetect skipped: %s", exc)

    # Audio-visual sync manifest check (monotonic scene bounds + beat containment within tolerance)
    if sync_manifest:
        sync_issues: list[str] = []
        prev_end = intro_duration
        for s in sync_manifest:
            s_idx = int(s.get("scene_index", -1))
            s_start = float(s.get("start", 0.0))
            s_dur = float(s.get("duration", 0.0))
            s_end = s_start + s_dur
            if s_start < prev_end - sync_tolerance_sec:
                sync_issues.append(f"Scene {s_idx + 1} overlaps previous ({s_start:.2f}s < {prev_end:.2f}s)")
            for bi, b in enumerate(s.get("beats") or []):
                b_start = float(b.get("start", 0.0))
                b_end = b_start + float(b.get("duration", 0.0))
                if b_start < s_start - sync_tolerance_sec or b_end > s_end + sync_tolerance_sec:
                    sync_issues.append(
                        f"Scene {s_idx + 1} beat {bi} outside scene bounds ({b_start:.2f}-{b_end:.2f}s vs {s_start:.2f}-{s_end:.2f}s)"
                    )
            prev_end = s_end
        metrics["sync_scenes_checked"] = len(sync_manifest)
        metrics["sync_issues"] = sync_issues
        if sync_issues:
            warnings.append(f"Sync alignment warnings ({len(sync_issues)}): {sync_issues[:5]}")
            checks.append({"name": "sync_alignment", "result": "warning"})
        else:
            checks.append({"name": "sync_alignment", "result": "pass"})

    status = "fail" if errors else ("warning" if warnings else "pass")
    logger.info(
        "[VideoQA] status=%s duration=%.1fs size=%d warnings=%d errors=%d",
        status,
        actual_dur,
        file_size,
        len(warnings),
        len(errors),
    )
    return {
        "status": status,
        "checks": checks,
        "warnings": warnings,
        "errors": errors,
        "metrics": metrics,
    }
