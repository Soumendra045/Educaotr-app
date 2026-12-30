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


def _generate_typing_burst_wav(out_path: str) -> None:
    """Soft, realistic short keyboard-typing burst SFX (6 gentle micro-taps over 0.75s, $0)."""
    taps = "+".join(
        f"0.22*sin(2*PI*{(1150 + (i % 3) * 180)}*max(0,t-{i*0.115:.3f}))*exp(-95*max(0,t-{i*0.115:.3f}))*gte(t,{i*0.115:.3f})"
        for i in range(6)
    )
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", f"aevalsrc='{taps}':s=24000:d=0.80",
        "-af", "highpass=f=450,lowpass=f=3200,volume=0.45",
        "-c:a", "pcm_s16le",
        out_path,
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def _generate_chime_wav(expr: str, duration: float, out_path: str) -> None:
    """Generate a soft, warm harmonic bell chime via FFmpeg ($0, offline)."""
    fade_out = max(0.2, duration - 0.55)
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", f"aevalsrc='{expr}':s=24000:d={duration:.2f}",
        "-af", f"lowpass=f=2200,afade=t=in:st=0:d=0.04,afade=t=out:st={fade_out:.2f}:d=0.55,volume=0.22",
        "-c:a", "pcm_s16le",
        out_path,
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def mix_intro_outro_stings_and_sfx(
    *,
    narration_mp3: str,
    total_duration: float,
    intro_duration: float,
    outro_duration: float,
    scene_starts: list[float],
    tmp_dir: str,
    out_mp3_path: str,
    typing_starts: list[float] | None = None,
    pop_starts: list[float] | None = None,
) -> str:
    """
    Studio-clean mix (NO continuous background music drone during teaching):
    1. Soft branded chime sting on the ~2s Intro Bumper
    2. Subtle transition whooshes at slide/scene changes
    3. Soft keyboard typing burst when terminal commands appear
    4. Very light UI pop tick on key reveal beats
    5. Warm resolving chime sting on the ~3s Outro Bumper
    Returns out_mp3_path on success, or narration_mp3 on fallback.
    """
    try:
        inputs: list[str] = ["-i", narration_mp3]
        filter_parts: list[str] = ["[0:a]volume=1.0[narr]"]
        mix_labels: list[str] = ["[narr]"]
        idx = 1

        if intro_duration > 0.4:
            intro_wav = os.path.join(tmp_dir, "_sting_intro.wav")
            # Warm rising C5 + G5 chime
            _generate_chime_wav(
                "0.55*sin(2*PI*523.25*t)*exp(-2.8*t)+0.40*sin(2*PI*783.99*max(0,t-0.14))*exp(-2.4*max(0,t-0.14))*gte(t,0.14)",
                min(1.6, max(0.8, intro_duration - 0.15)),
                intro_wav,
            )
            inputs.extend(["-i", intro_wav])
            filter_parts.append(f"[{idx}:a]adelay=80|80,volume=0.85[sti]")
            mix_labels.append("[sti]")
            idx += 1

        whoosh_wav = os.path.join(tmp_dir, "_sfx_whoosh.wav")
        _generate_whoosh_wav(whoosh_wav)
        whoosh_times = [round(t, 2) for t in scene_starts[1:11] if t > intro_duration + 0.5]
        for wi, wt in enumerate(whoosh_times):
            ms = int(wt * 1000)
            inputs.extend(["-i", whoosh_wav])
            lbl = f"sw{wi}"
            filter_parts.append(f"[{idx}:a]adelay={ms}|{ms},volume=0.26[{lbl}]")
            mix_labels.append(f"[{lbl}]")
            idx += 1

        typing_times = [round(t, 2) for t in (typing_starts or [])[:12] if t > intro_duration + 0.4]
        if typing_times:
            typing_wav = os.path.join(tmp_dir, "_sfx_typing.wav")
            _generate_typing_burst_wav(typing_wav)
            for ti, tt in enumerate(typing_times):
                ms = int(tt * 1000)
                inputs.extend(["-i", typing_wav])
                lbl = f"st{ti}"
                filter_parts.append(f"[{idx}:a]adelay={ms}|{ms},volume=0.45[{lbl}]")
                mix_labels.append(f"[{lbl}]")
                idx += 1

        pop_times = [round(t, 2) for t in (pop_starts or [])[:18] if t > intro_duration + 0.4]
        if pop_times:
            pop_wav = os.path.join(tmp_dir, "_sfx_pop_soft.wav")
            _generate_pop_wav(pop_wav)
            for pi, pt in enumerate(pop_times):
                ms = int(pt * 1000)
                inputs.extend(["-i", pop_wav])
                lbl = f"sp{pi}"
                filter_parts.append(f"[{idx}:a]adelay={ms}|{ms},volume=0.14[{lbl}]")
                mix_labels.append(f"[{lbl}]")
                idx += 1

        if outro_duration > 0.5 and total_duration > outro_duration:
            outro_wav = os.path.join(tmp_dir, "_sting_outro.wav")
            # Warm resolving G4 + C5 + E5 chime
            _generate_chime_wav(
                "0.38*sin(2*PI*392.00*t)*exp(-2.0*t)+0.35*sin(2*PI*523.25*max(0,t-0.12))*exp(-2.0*max(0,t-0.12))*gte(t,0.12)+0.30*sin(2*PI*659.25*max(0,t-0.24))*exp(-1.9*max(0,t-0.24))*gte(t,0.24)",
                min(2.2, max(1.0, outro_duration - 0.3)),
                outro_wav,
            )
            outro_ms = int(max(0.0, total_duration - outro_duration + 0.1) * 1000)
            inputs.extend(["-i", outro_wav])
            filter_parts.append(f"[{idx}:a]adelay={outro_ms}|{outro_ms},volume=0.80[sto]")
            mix_labels.append("[sto]")
            idx += 1

        if len(mix_labels) == 1:
            return narration_mp3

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
            "-b:a", "128k",
            out_mp3_path,
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        logger.info(
            "[AudioMix] Mixed clean narration + stings + %d whooshes + %d typing + %d pops -> %s",
            len(whoosh_times),
            len(typing_times),
            len(pop_times),
            out_mp3_path,
        )
        return out_mp3_path
    except Exception as exc:
        logger.warning("[AudioMix] Sting mix skipped (%s); using raw narration.", exc)
        return narration_mp3
