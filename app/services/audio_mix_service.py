import logging
import os
import subprocess

logger = logging.getLogger(__name__)


def _generate_ambient_pad_mp3(duration_sec: float, out_path: str) -> None:
    """
    Generate a soft, warm, copyright-free ambient synth pad purely via FFmpeg ($0, offline).
    Uses a gentle Cmaj9 chord drone with slow breathing modulation + low-pass warmth.
    """
    dur = max(2.0, float(duration_sec))
    fade_out_start = max(0.5, dur - 2.5)
    # Soft warm sine chord: C3 (130.81), G3 (196.00), B3 (246.94), D4 (293.66), E4 (329.63)
    expr = (
        "0.22*sin(2*PI*130.81*t)"
        "+0.14*sin(2*PI*196.00*t)"
        "+0.10*sin(2*PI*246.94*t)"
        "+0.08*sin(2*PI*293.66*t)"
        "+0.06*sin(2*PI*329.63*t)"
    )
    af = (
        f"lowpass=f=720,"
        f"tremolo=f=0.12:d=0.35,"
        f"volume=0.065,"
        f"afade=t=in:st=0:d=1.8,"
        f"afade=t=out:st={fade_out_start:.2f}:d=2.5"
    )
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", f"aevalsrc='{expr}':s=24000:d={dur:.2f}",
        "-af", af,
        "-c:a", "libmp3lame",
        "-b:a", "64k",
        out_path,
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def _generate_pop_wav(out_path: str) -> None:
    """Tiny soft UI pop SFX (pure FFmpeg sine pitch drop, 80ms, $0)."""
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", "aevalsrc='0.35*sin(2*PI*(520-320*t/0.08)*t)*exp(-28*t)':s=24000:d=0.08",
        "-c:a", "pcm_s16le",
        out_path,
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def _generate_whoosh_wav(out_path: str) -> None:
    """Soft gentle scene-transition whoosh SFX (filtered pink noise envelope, 280ms, $0)."""
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", "anoisesrc=d=0.28:c=pink:r=24000:a=0.18",
        "-af", "bandpass=f=680:width_type=h:w=520,afade=t=in:st=0:d=0.10,afade=t=out:st=0.12:d=0.16,volume=0.55",
        "-c:a", "pcm_s16le",
        out_path,
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def mix_narration_with_ambience_and_sfx(
    *,
    narration_mp3: str,
    total_duration: float,
    scene_starts: list[float],
    beat_starts: list[float],
    tmp_dir: str,
    out_mp3_path: str,
) -> str:
    """
    Mix narration with:
    1. Soft copyright-free ambient music bed (~6.5% volume, fades in/out)
    2. Subtle transition whooshes at each scene change
    3. Gentle UI pop ticks at major beat reveals (capped so it never feels noisy)
    Returns out_mp3_path on success, or narration_mp3 if mixing fails.
    """
    try:
        pad_path = os.path.join(tmp_dir, "_ambient_pad.mp3")
        pop_path = os.path.join(tmp_dir, "_sfx_pop.wav")
        whoosh_path = os.path.join(tmp_dir, "_sfx_whoosh.wav")

        _generate_ambient_pad_mp3(total_duration, pad_path)
        _generate_pop_wav(pop_path)
        _generate_whoosh_wav(whoosh_path)

        # Build filter_complex mixing narration + pad + delayed whooshes + delayed pops
        inputs: list[str] = ["-i", narration_mp3, "-i", pad_path]
        filter_parts: list[str] = ["[0:a]volume=1.0[narr]", "[1:a]volume=1.0[pad]"]
        mix_labels: list[str] = ["[narr]", "[pad]"]
        idx = 2

        # Add transition whooshes (skip scene 0 at t=0)
        whoosh_times = [round(t, 2) for t in scene_starts[1:14] if t > 0.3]
        for wi, wt in enumerate(whoosh_times):
            ms = int(wt * 1000)
            inputs.extend(["-i", whoosh_path])
            lbl = f"w{wi}"
            filter_parts.append(f"[{idx}:a]adelay={ms}|{ms},volume=0.32[{lbl}]")
            mix_labels.append(f"[{lbl}]")
            idx += 1

        # Add soft pop ticks at beat starts (cap at 28 pops to keep FFmpeg graph lean & tasteful)
        pop_times = [round(t, 2) for t in beat_starts[:28] if t > 0.4]
        for pi, pt in enumerate(pop_times):
            ms = int(pt * 1000)
            inputs.extend(["-i", pop_path])
            lbl = f"p{pi}"
            filter_parts.append(f"[{idx}:a]adelay={ms}|{ms},volume=0.16[{lbl}]")
            mix_labels.append(f"[{lbl}]")
            idx += 1

        n_inputs = len(mix_labels)
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={n_inputs}:duration=first:dropout_transition=0:normalize=0[out]"
        )

        cmd = [
            "ffmpeg", "-y",
            *inputs,
            "-filter_complex", ";".join(filter_parts),
            "-map", "[out]",
            "-c:a", "libmp3lame",
            "-b:a", "112k",
            out_mp3_path,
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        logger.info(
            "[AudioMix] Mixed narration + ambient pad + %d whooshes + %d pops -> %s",
            len(whoosh_times),
            len(pop_times),
            out_mp3_path,
        )
        return out_mp3_path
    except Exception as exc:
        logger.warning("[AudioMix] Falling back to raw narration (mix failed: %s)", exc)
        return narration_mp3
