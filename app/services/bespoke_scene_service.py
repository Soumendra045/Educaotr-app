import asyncio
import json
import logging
import re
from typing import Any

from app.services.course_generator_service import call_gemini_json
from app.services.sticker_service import assign_stickers_for_scenes, build_assigned_sticker_prompt

logger = logging.getLogger(__name__)

_FORBIDDEN_RE = re.compile(
    r"(<script\b|javascript:|window\.location|document\.cookie|fetch\(|XMLHttpRequest|import\s*\(|@import|url\(\s*['\"]?https?:)",
    re.IGNORECASE,
)

# Rotate creative layout archetypes so consecutive scenes NEVER feel like the same template
CREATIVE_STYLES = [
    "Cold-open live packet/action scenario: clean headline on top + 2-3 iconic SVG actors (e.g., laptop -> Wi-Fi -> server, or login form -> DB) with an animated packet/token traveling across dashed lines, changing color/state from risky plaintext (red) to protected/solved (green) across beats",
    "Persistent anchor + swapping stage: 3-4 compact pill tabs along the bottom matching the beats; as each tab lights up, the large open stage above smoothly swaps in a fresh mini-animation (e.g., sliding postcard -> sealed lock box -> arrow round-trip diagram)",
    "Animated sequence diagram: two vertical dashed lifelines (e.g., Client vs Server) with step-by-step directional arrows drawing across, simultaneous state badges appearing on both sides, and a glowing completed zone at the bottom",
    "Split-screen visual contrast (left 'Before / Risk' in coral red vs right 'After / Safe' in mint green) separated by a sharp vertical animated divider line (horizontal wipe motion)",
    "Large kinetic typography poster: ONE giant bold statement or metric occupying 55% of the frame with crisp underline sweep and concise 3-4 word callout annotations (scale-reveal motion)",
    "Evolving scenario illustration: ONE central object/document/chain that visibly transforms across beats (old items get crisp red diagonal strikethroughs, nodes merge, edits snap in, conflicts turn green)",
    "Live visual strip paired with terminal/code window: animated traveling tokens or a scanning magnifying glass ABOVE a realistic dark terminal/diff window with progressive line highlights and realistic simulated output BELOW",
    "Concentric ring / radial summary build: central icon floating on #050507 with 3-4 callout cards positioned cleanly on left/right corners connected by dashed lines as matching colored rings draw around the center one by one",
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
    # Prevent gsap_js from leaving elements permanently dimmed/invisible (e.g. opacity: 0.2/0.3/0.4)
    js_part = re.sub(
        r"(\bopacity\s*:\s*)0?\.[0-3]\d?\b",
        r"\g<1>0.72",
        js_part,
    )
    # Prevent accidental tl.set(el, { opacity: 0 }) or hiding root wrapper immediately
    js_part = re.sub(
        r"\b(?:tl|gsap)\.set\s*\(\s*el\s*,[^)]*\)\s*;?",
        "",
        js_part,
    )
    # Prevent vertical flex wrappers from pushing heading to top and content to bottom with an empty gap
    css_part = re.sub(
        r"(flex-direction\s*:\s*column[^}]*?)justify-content\s*:\s*space-between",
        r"\1justify-content: center",
        css_part,
        flags=re.IGNORECASE,
    )
    css_part = re.sub(
        r"justify-content\s*:\s*space-between([^}]*?flex-direction\s*:\s*column)",
        r"justify-content: center\1",
        css_part,
        flags=re.IGNORECASE,
    )
    # Strip astral-plane Unicode emojis that render as empty tofu boxes in headless Linux Chromium
    html_part = re.sub(r"[\U0001F000-\U0001FFFF\u2600-\u27BF]+", "", html_part)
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
    assigned_sticker: tuple[str, str] | None = None,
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

CREATIVE DIRECTION FOR THIS SCENE (Pure Black Cinema — think 3Blue1Brown / Fireship / Apple Keynote Dark):
- Visual approach: {style_hint}
- Topic-matched animation feel: {motion_style}
- **STRICT BRAND COLOR DISCIPLINE (EduSkills Identity):** Keep the background **pure still `#050507` black** (no moving blobs or animated background gradients behind text). Use **Green (`#34D399` / `{theme["accent"]}`)** mainly for the active step / what matters *now*, **Red (`#F43F5E`)** strictly for errors/mistakes, and **Yellow (`#FACC15`)** strictly for warnings/cautions.
- **STOP REPETITIVE CARD GRIDS (CRITICAL!):** Do NOT default to 4 rounded cards in a 2x2 grid! Float diagrams, curved SVG arrows, evolving visual metaphors, split-screen comparisons, and clean typography **directly on the pure `#050507` black canvas**. Use flat `#111114` containers (`border: 1px solid #27272A`) ONLY for actual code/terminal/UI windows — never wrap ordinary concepts in identical boxes.
- **OPENING SCENE RULE (Scene 1):** If this is Scene 1, NEVER leave the right half empty — pair the punchy headline/question on the left with a rich animated hero SVG showing the real-world problem or scenario immediately!
- **MOBILE-FRIENDLY TYPOGRAPHY & BIGGER DIAGRAMS:** Headlines `46px-56px` (`#FFFFFF`), body/labels at least `20px-24px` (`#E2E8F0` / `#CBD5E1`), max **3-6 words per label**, NO paragraphs, NO tiny `11-15px` descriptions. Make SVG diagrams large and bold. Keep at least **28px clearance** between SVG curves/arrows and any text label so lines never cut across titles.
- **NO CUT-OFF COMMANDS:** Keep terminal/code lines concise (max ~46 chars per line) and style code/command text with `overflow-wrap: anywhere; max-width: 100%;` so no character is ever clipped off the right edge.
- **VISUAL STORYTELLING & REALISM:** Show the idea *happening* visually across beats (e.g., packets traveling across nodes and turning from red plaintext to green encrypted hashes, old versions getting a crisp red strikethrough X, a magnifying glass scanning packets, or bottom tabs swapping a live stage above). Use realistic commands and deterministic outputs — never invent random fake hashes/errors. If you show simulated CLI output, add a subtle dim footnote `Simulated output. Values will differ on your machine.`.
- **SEMANTIC COLOR ACCURACY:** Use **Green (`#34D399`)** for safe/normal/valid/protected states and **Red (`#F43F5E`)** for risky/anomalous/legacy/attack states — never swap them.
- **ANIMATION VARIETY:** Do NOT animate every element with the same pop/duration! Vary reveal speed intentionally (quick `0.25s` labels, smooth `0.55s` stroke draws, `0.45s` focal shifts, natural brief pauses between beats).
- **NEVER leave the screen empty, dim, or top-left cramped:** fill the balanced 1280x720 canvas! Keep the headline AND main hero visual at `opacity: 1` immediately at `t0` (animate them with crisp `y`/`x`/`scale` pops and SVG line draws — do NOT fade the whole scene or headline up from `opacity: 0`!).
- **PURE MOTION GRAPHICS ONLY:** Do NOT use any `<img>` tags or character stickers. Focus 100% on crisp, rich custom inline SVG diagrams, UI mockups, animated arrows, code/example windows, and kinetic typography.
- **TRUE VISUAL RHYTHM (CRITICAL — NO FROZEN SLIDES!):**
  - Tag each key visual block/step/card/line with `data-beat="0"`, `data-beat="1"`, `data-beat="2"`, etc. matching the `beats` array index!
  - Our parent engine automatically spotlights each `[data-beat="i"]` element at its exact spoken timestamp (active pops forward & glows, others gently step back) — AND you should ALSO trigger your own SVG arrow draws, traveling dots, live counters, or state transforms on `bt(i)` so something visibly moves every **4-6 seconds**!
- Prefix ALL CSS class names and element IDs with `s{scene_index}-` (e.g., `.s{scene_index}-hero`, `#s{scene_index}-arrow1`).

STRICT TECHNICAL RULES:
- Canvas is 1280x720; put everything inside a full-size container positioned safely with ~48px padding (NO overflow, NO clipping, NO subtitles!).
- **NEVER write `opacity: 0` in CSS or `gsap.set(..., {{ opacity: 0 }})`!** Keep every element visible by default. For entrances on inner elements use crisp `y`/`x`/`scale` movement or brief `tl.from(..., {{ opacity: 0.35 }})`, and NEVER leave any heading or card dimmed below `opacity: 0.72`.
- **NO Unicode emojis anywhere** (Docker Linux Chromium shows them as blank boxes!). Always draw crisp inline `<svg>` icons, letters, or numbers instead.
- **NO overlapping or clipped text/SVG:** Keep ALL cards/columns safely inside `max-width: 1120px` (NEVER overflow past right/bottom edges!), give SVG `viewBox` labels generous horizontal margin so words like `main` are never cut off, and keep `$` prompts on the SAME line as their command (`display: inline-flex; align-items: baseline; white-space: nowrap; flex-shrink: 0;`).
- **BALANCED VERTICAL CENTERING (NO EMPTY MIDDLE GAP!):** On your outer `.s{scene_index}-wrap` container, ALWAYS use `display: flex; flex-direction: column; justify-content: center; gap: 28px;` — NEVER use `justify-content: space-between` on a full-height column (it pushes the heading to the top and leaves a huge empty black gap in the middle!).
- **HEADLINE ACCURACY:** If your headline mentions a number (e.g. "Two", "Three", "Four"), make sure it matches the EXACT count of items rendered on screen.
- **NO literal production labels on screen:** NEVER write text like "Scene 7", "Scene 1/9", "Beat 2", or internal template names anywhere in the visible HTML.
- **TOP-RIGHT SAFE ZONE:** Leave the top-right `160px x 48px` corner empty for the `EDUSKILLS` watermark (do not place pills or badges there).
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
    target_indices: list[int] | None = None,
) -> list[dict[str, str] | None]:
    """Generate bespoke HTML/SVG/GSAP scenes concurrently (returns None per slot on fallback or skipped index)."""
    sem = asyncio.Semaphore(max(1, concurrency))
    total = len(scenes)
    sticker_plan: list[tuple[str, str] | None] = [None] * total
    selected = set(target_indices) if target_indices is not None else set(range(total))

    starts: list[float] = []
    cursor = 0.0
    for d in scene_durations:
        starts.append(cursor)
        cursor += float(d)

    async def _run(i: int) -> dict[str, str] | None:
        if i not in selected:
            return None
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
                assigned_sticker=sticker_plan[i],
                usage_collector=usage_collector,
            )

    logger.info(
        "[BespokeScene] Generating %d/%d bespoke custom scenes in parallel (concurrency=%d)...",
        len(selected),
        total,
        concurrency,
    )
    return await asyncio.gather(*(_run(i) for i in range(total)))
