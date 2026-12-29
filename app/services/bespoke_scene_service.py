import asyncio
import json
import logging
import re
from typing import Any

from app.services.course_generator_service import call_gemini_json

logger = logging.getLogger(__name__)

_FORBIDDEN_RE = re.compile(
    r"(<script\b|javascript:|window\.location|document\.cookie|fetch\(|XMLHttpRequest|import\s*\(|@import|url\(\s*['\"]?https?:)",
    re.IGNORECASE,
)

# Rotate creative layout archetypes so consecutive scenes NEVER feel like the same template
CREATIVE_STYLES = [
    "Custom editorial SVG diagram with hand-drawn-style curved arrows, floating callout stamps, and animated stroke paths",
    "Interactive UI mockup (phone screen, browser window, card stack, notebook, or dashboard) transforming step by step",
    "Big kinetic typography mixed with bold numeric/stat callouts, angled highlight pills, and animated underline strokes",
    "Split-screen visual contrast (left side 'Before / Problem / Myth' vs right side 'After / Solution / Reality') with animated divider",
    "Central illustrated metaphor (custom multi-layer colored SVG object like a brain, compass, library, shield, funnel, bridge, or gears) with orbiting labeled nodes",
    "Animated timeline / vertical or winding S-curve journey with glowing milestone badges, mini notes, and a traveling dot/pill",
    "Zoom-in spotlight layout: overview miniature on one side, magnified detail panel with pointer callouts on the other",
    "Minimalist dark poster layout: one huge hero focal visual occupying 60% of the canvas with punchy 3-5 word annotations appearing on each beat",
]


def _validate_bespoke_payload(payload: Any) -> dict[str, str] | None:
    """Validate AI-generated scene HTML/CSS/GSAP for safety and completeness."""
    if not isinstance(payload, dict):
        return None
    html_part = str(payload.get("html") or "").strip()
    css_part = str(payload.get("css") or "").strip()
    js_part = str(payload.get("gsap_js") or "").strip()

    if len(html_part) < 40 or len(js_part) < 25:
        return None
    combined = f"{html_part}\n{css_part}\n{js_part}"
    if _FORBIDDEN_RE.search(combined):
        logger.warning("[BespokeScene] Rejected scene due to forbidden pattern.")
        return None
    # Prevent infinite repeats that can hang deterministic timeline rendering
    js_part = re.sub(r"repeat\s*:\s*-1", "repeat: 2", js_part)
    # Strip any accidental <style> or <script> wrapper tags
    css_part = re.sub(r"</?style[^>]*>", "", css_part, flags=re.IGNORECASE).strip()
    js_part = re.sub(r"</?script[^>]*>", "", js_part, flags=re.IGNORECASE).strip()
    # CRITICAL SAFETY: never allow CSS to permanently hide elements at opacity: 0
    css_part = re.sub(r"\bopacity\s*:\s*0(?:\.0+)?\s*;?", "", css_part, flags=re.IGNORECASE)
    return {"html": html_part, "css": css_part, "gsap_js": js_part}


def _pick_motion_style(course_title: str, lesson_title: str) -> str:
    """Vary animation feel dynamically by course topic so different courses feel distinct."""
    t = f"{course_title} {lesson_title}".lower()
    if any(k in t for k in ("ai", "llm", "ml", "machine learning", "neural", "prompt", "python", "deep learning")):
        return "Fluid neural-pulse motion: glowing orbiting nodes, flowing token dots, smooth power3.out reveals, and gentle scale pulses."
    if any(k in t for k in ("cloud", "cyber", "linux", "dns", "network", "ip", "server", "devops", "security", "git", "bash")):
        return "Snappy engineering motion: crisp packet hops along dashed SVG paths, sharp power2.out slides, and terminal/radar sweep effects."
    if any(k in t for k in ("iso", "sustain", "environment", "green", "climate", "eco", "energy", "water")):
        return "Calm organic motion: gentle arc draws, soft breathing blooms, smooth sine.out fades, and balanced circular cycle diagrams."
    if any(k in t for k in ("data", "sql", "analytics", "finance", "statistics", "excel", "bi", "database")):
        return "Precision dashboard motion: animated bar/ring gauges, counting numbers, crisp grid highlights, and confident power2.inOut glides."
    return "Warm editorial storytelling motion: playful back.out(1.25) card pops, spotlight zooms, speech-bubble callouts, and expressive curved arrows."


def _scope_css(css_text: str, scope_sel: str) -> str:
    """Prefix simple CSS rules with `#scene-{i}` so bespoke scenes never leak styles."""
    if not css_text.strip():
        return ""
    out: list[str] = []
    # Skip scoping inside @keyframes blocks
    parts = re.split(r"(@keyframes\s+[^{]+\{(?:[^{}]|\{[^{}]*\})*\})", css_text)
    for part in parts:
        if not part.strip():
            continue
        if part.lstrip().startswith("@keyframes"):
            out.append(part)
            continue
        for rule in part.split("}"):
            if "{" not in rule:
                continue
            sel_raw, body = rule.split("{", 1)
            body = body.strip()
            if not body:
                continue
            sels = [s.strip() for s in sel_raw.split(",") if s.strip()]
            scoped = []
            for s in sels:
                if s.startswith(scope_sel) or s.startswith("@"):
                    scoped.append(s)
                else:
                    scoped.append(f"{scope_sel} {s}")
            out.append(f"{', '.join(scoped)} {{ {body} }}")
    return "\n".join(out)


async def generate_one_bespoke_scene(
    *,
    course_title: str,
    lesson_title: str,
    scene: dict[str, Any],
    scene_index: int,
    scene_start: float,
    scene_duration: float,
    beat_timings: list[dict[str, Any]],
    theme: dict[str, Any],
    total_scenes: int,
    usage_collector: list[dict[str, Any]] | None = None,
) -> dict[str, str] | None:
    """
    Ask Gemini to design a completely UNIQUE, bespoke HTML + inline SVG + GSAP scene
    tailored specifically to this lesson concept and narration beats.
    Returns {"html", "css", "gsap_js"} or None if generation/validation fails.
    """
    scope_id = f"scene-{scene_index}"
    style_hint = CREATIVE_STYLES[scene_index % len(CREATIVE_STYLES)]
    motion_style = _pick_motion_style(course_title, lesson_title)
    beat_summary = [
        {
            "beat": bi,
            "start_offset": round(max(0.0, float(b["start"]) - scene_start), 2),
            "duration": round(float(b["duration"]), 2),
            "spoken": b["voice"][:240],
        }
        for bi, b in enumerate(beat_timings)
    ]

    prompt = f"""
You are an elite motion-graphics art director creating Scene {scene_index + 1}/{total_scenes}
for an engaging 1280x720 educational explainer video (style: Kurzgesagt / Fireship / high-end YouTube explainer).

Course: {course_title}
Lesson: {lesson_title}
Scene heading/concept: {scene.get("heading") or ""}
Scene raw data (use as factual source, DO NOT copy as a boring generic list):
{json.dumps(scene, ensure_ascii=False)[:1800]}

Exact Voiceover Beats (time offsets in seconds relative to scene start t0=0, total duration={scene_duration:.2f}s):
{json.dumps(beat_summary, ensure_ascii=False)}

Color Theme (keep harmonious, high contrast on dark background):
- primary accent: {theme["accent"]}
- soft accent: {theme["accent_soft"]}
- secondary accent: {theme["secondary"]}
- warm highlight pill: #FACC15 (dark text #0F172A)
- danger/contrast: #F43F5E
- success/mint: #34D399
- white text: #F8FAFC, muted text: #CBD5E1

CREATIVE DIRECTION FOR THIS SCENE (make it look genuinely CUSTOM, NOT a reusable card template!):
- Visual approach: {style_hint}
- Topic-matched animation feel: {motion_style}
- Build rich, colorful **custom inline SVG illustrations** (characters, objects, arrows, speech bubbles, mini UI screens, charts, dials, badges — crisp geometric vector art with multiple colors and subtle depth/shadows!).
- **NEVER leave the screen empty or top-left cramped:** fill the balanced 1280x720 canvas (centered), and show the main focal hero visual IMMEDIATELY at `t0 + 0.1s` while revealing callouts/highlights on each beat!
- Trigger a **new meaningful visual change every 4-7 seconds** synced to `beats`!
- Avoid generic 2x2 grids or boring stacked bullet boxes. Give the eye something fun and memorable to look at.
- Prefix ALL CSS class names and element IDs with `s{scene_index}-` (e.g., `.s{scene_index}-hero`, `#s{scene_index}-arrow1`).

STRICT TECHNICAL RULES:
- Canvas is 1280x720; put everything inside a full-size container positioned safely with ~48px padding (NO overflow, NO clipping, NO subtitles!).
- **NEVER write `opacity: 0` in CSS!** Keep every element visible by default and use `tl.from(...)` or `tl.fromTo(...)` so nothing can ever get stuck invisible.
- NO external URLs, NO `<img>`, NO `<script>`, NO `fetch()`, NO fonts other than system sans/monospace.
- Use `background: transparent` on your root wrapper (the video already renders a rich themed gradient backdrop + floating particles + top progress bar behind your scene!).
- In `gsap_js`, you have these variables & SAFE helpers already in scope:
  - `tl` (the master GSAP timeline)
  - `el` (the DOM element `#{scope_id}`)
  - `t0` (float, scene start time on master timeline in seconds)
  - `dur` (float, scene duration in seconds)
  - `beats` (array of objects with `start` [ABSOLUTE master time!] and `duration` in seconds)
  - `bt(i)` -> SAFE absolute start time of beat `i` (never crashes even if `i` is out of range!)
  - `bd(i)` -> SAFE duration of beat `i` in seconds
- ALWAYS use `bt(i)` instead of `beats[i].start`, and ALWAYS use `immediateRender: false` on any follow-up `tl.to(...)` opacity/transform tweak that runs after an initial reveal.
- Animate smoothly with SVG `strokeDashoffset` line draws, scale pops, and subtle camera focus shifts!
- Do NOT animate `el` itself (the parent engine handles scene fade-in/fade-out on `el`). Animate your inner elements only.
- Do NOT use `repeat: -1`.

Return ONLY a valid JSON object with EXACTLY these 3 string fields:
{{
  "html": "<div class='s{scene_index}-wrap'>...rich bespoke HTML + multi-color inline SVG...</div>",
  "css": ".s{scene_index}-wrap {{ ... }} ...",
  "gsap_js": "const w = el.querySelector('.s{scene_index}-wrap'); ..."
}}
""".strip()

    try:
        result = await call_gemini_json(
            prompt,
            purpose=f"bespoke_scene_{scene_index + 1}",
            usage_collector=usage_collector,
            temperature=0.75,
            timeout_seconds=120.0,
        )
        validated = _validate_bespoke_payload(result)
        if not validated:
            logger.warning("[BespokeScene] Scene %d failed validation, falling back to template.", scene_index + 1)
            return None
        validated["css"] = _scope_css(validated["css"], f"#{scope_id}")
        return validated
    except Exception as exc:
        logger.warning("[BespokeScene] Scene %d generation error (%s), falling back to template.", scene_index + 1, exc)
        return None


async def generate_bespoke_scenes_batch(
    *,
    course_title: str,
    lesson_title: str,
    scenes: list[dict[str, Any]],
    scene_durations: list[float],
    all_beat_timings: list[list[dict[str, Any]]],
    theme: dict[str, Any],
    usage_collector: list[dict[str, Any]] | None = None,
    concurrency: int = 4,
) -> list[dict[str, str] | None]:
    """Generate all bespoke HTML/SVG/GSAP scenes concurrently (returns None per slot on fallback)."""
    sem = asyncio.Semaphore(max(1, concurrency))
    total = len(scenes)

    starts: list[float] = []
    cursor = 0.0
    for d in scene_durations:
        starts.append(cursor)
        cursor += float(d)

    async def _run(i: int) -> dict[str, str] | None:
        async with sem:
            return await generate_one_bespoke_scene(
                course_title=course_title,
                lesson_title=lesson_title,
                scene=scenes[i],
                scene_index=i,
                scene_start=starts[i],
                scene_duration=float(scene_durations[i]),
                beat_timings=all_beat_timings[i],
                theme=theme,
                total_scenes=total,
                usage_collector=usage_collector,
            )

    logger.info(
        "[BespokeScene] Generating %d bespoke custom scenes in parallel (concurrency=%d)...",
        total,
        concurrency,
    )
    return await asyncio.gather(*(_run(i) for i in range(total)))
