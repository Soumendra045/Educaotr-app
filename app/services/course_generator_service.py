import asyncio
import json
import logging
import re
import time
from decimal import Decimal
from typing import Any

import httpx
from fastapi import HTTPException, status

from app.core.config import settings

logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

# Standard USD pricing per 1,000,000 tokens (input_usd, output_usd)
MODEL_PRICING_PER_1M: dict[str, tuple[Decimal, Decimal]] = {
    "gemini-3.5-flash-lite": (Decimal("0.10"), Decimal("0.40")),
    "gemini-3.1-flash-lite": (Decimal("0.10"), Decimal("0.40")),
    "gemini-2.5-flash-lite": (Decimal("0.10"), Decimal("0.40")),
    "gemini-2.5-flash": (Decimal("0.30"), Decimal("2.50")),
    "gemini-2.0-flash-lite": (Decimal("0.075"), Decimal("0.30")),
    "gemini-2.0-flash": (Decimal("0.10"), Decimal("0.40")),
}
DEFAULT_PRICING_PER_1M = (Decimal("0.10"), Decimal("0.40"))
TRANSIENT_HTTP_STATUSES = {429, 500, 502, 503, 504}
DEFAULT_FALLBACK_MODELS = ("gemini-3.1-flash-lite", "gemini-2.5-flash")
RETRY_BACKOFF_SECONDS = (2, 4, 8)

EDUCATOR_SYSTEM_INSTRUCTION = (
    "You are a senior instructional designer creating practical, high-quality "
    "professional development courses for college and university educators in India "
    "(EduSkills Educator Community). Write clear, structured, actionable content "
    "with real academic, institutional, and classroom examples. Always return "
    "valid JSON matching the requested schema."
)


def normalize_gemini_model(raw_model: str | None) -> str:
    """Strip any accidental leading `models/` prefix from GEMINI_MODEL."""
    model = (raw_model or "gemini-2.5-flash-lite").strip()
    if model.startswith("models/"):
        model = model[len("models/") :]
    return model or "gemini-2.5-flash-lite"


def compute_gemini_cost(
    model: str,
    prompt_tokens: int,
    output_tokens: int,
) -> tuple[Decimal, Decimal, Decimal]:
    """Return (input_cost_usd, output_cost_usd, total_cost_usd) quantized to 8 decimal places."""
    norm_model = normalize_gemini_model(model)
    input_rate, output_rate = MODEL_PRICING_PER_1M.get(norm_model, DEFAULT_PRICING_PER_1M)
    one_million = Decimal("1000000")
    q = Decimal("0.00000001")
    input_cost = (Decimal(prompt_tokens) * input_rate / one_million).quantize(q)
    output_cost = (Decimal(output_tokens) * output_rate / one_million).quantize(q)
    total_cost = (input_cost + output_cost).quantize(q)
    return input_cost, output_cost, total_cost


def slugify_title(title: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9\s-]", "", title.strip().lower())
    cleaned = re.sub(r"[\s_-]+", "-", cleaned).strip("-")
    return cleaned[:200] or "community-course"


def format_duration_label(duration_hours: float) -> str:
    if abs(duration_hours - round(duration_hours)) < 1e-6:
        hrs = int(round(duration_hours))
        return "1 hour" if hrs == 1 else f"{hrs} hours"
    return f"{duration_hours:.1f} hours"


def _strip_code_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped, flags=re.IGNORECASE)
        stripped = re.sub(r"\s*```$", "", stripped)
    return stripped.strip()


async def call_gemini_json(
    prompt: str,
    *,
    purpose: str = "course_generation",
    usage_collector: list[dict[str, Any]] | None = None,
    system_instruction: str = EDUCATOR_SYSTEM_INSTRUCTION,
    temperature: float = 0.5,
    timeout_seconds: float = 90.0,
) -> dict[str, Any]:
    """Call Gemini REST API with JSON response mode, record token/cost metadata, and return parsed dict."""
    if not settings.GEMINI_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="GEMINI_API_KEY is not configured in environment.",
        )

    primary_model = normalize_gemini_model(settings.GEMINI_MODEL)
    candidate_models: list[str] = [primary_model]
    for fb in DEFAULT_FALLBACK_MODELS:
        if fb not in candidate_models:
            candidate_models.append(fb)

    payload: dict[str, Any] = {
        "system_instruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
        },
    }

    last_status = 503
    last_model = primary_model
    response: httpx.Response | None = None
    latency_ms = 0
    model = primary_model

    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        for candidate in candidate_models:
            model = candidate
            last_model = candidate
            url = f"{GEMINI_API_BASE}/{candidate}:generateContent"

            for attempt in range(len(RETRY_BACKOFF_SECONDS) + 1):
                logger.info(
                    "Gemini call starting: purpose=%s model=%s attempt=%d/%d temperature=%s",
                    purpose,
                    candidate,
                    attempt + 1,
                    len(RETRY_BACKOFF_SECONDS) + 1,
                    temperature,
                )
                t0 = time.perf_counter()
                try:
                    resp = await client.post(
                        url,
                        params={"key": settings.GEMINI_API_KEY},
                        json=payload,
                    )
                    latency_ms = int(round((time.perf_counter() - t0) * 1000))
                except httpx.RequestError as exc:
                    latency_ms = int(round((time.perf_counter() - t0) * 1000))
                    logger.warning(
                        "Gemini network error purpose=%s model=%s attempt=%d after %dms: %s",
                        purpose,
                        candidate,
                        attempt + 1,
                        latency_ms,
                        exc,
                    )
                    if attempt < len(RETRY_BACKOFF_SECONDS):
                        wait_s = RETRY_BACKOFF_SECONDS[attempt]
                        logger.info("Retrying in %ds...", wait_s)
                        await asyncio.sleep(wait_s)
                        continue
                    last_status = 503
                    resp = None
                    break

                if resp.status_code < 400:
                    response = resp
                    break

                last_status = resp.status_code
                err_preview = resp.text[:500]
                if resp.status_code in TRANSIENT_HTTP_STATUSES and attempt < len(RETRY_BACKOFF_SECONDS):
                    wait_s = RETRY_BACKOFF_SECONDS[attempt]
                    logger.warning(
                        "Gemini transient error (%s) purpose=%s model=%s attempt=%d after %dms. Retrying in %ds...",
                        resp.status_code,
                        purpose,
                        candidate,
                        attempt + 1,
                        latency_ms,
                        wait_s,
                    )
                    await asyncio.sleep(wait_s)
                    continue

                logger.error(
                    "Gemini API error (%s) purpose=%s model=%s after %dms: %s",
                    resp.status_code,
                    purpose,
                    candidate,
                    latency_ms,
                    err_preview,
                )
                if usage_collector is not None:
                    usage_collector.append(
                        {
                            "purpose": purpose,
                            "model": candidate,
                            "prompt_tokens": 0,
                            "output_tokens": 0,
                            "total_tokens": 0,
                            "input_cost_usd": Decimal("0"),
                            "output_cost_usd": Decimal("0"),
                            "total_cost_usd": Decimal("0"),
                            "latency_ms": latency_ms,
                            "status": "error",
                            "error_message": f"HTTP {resp.status_code}: {err_preview}",
                        }
                    )
                if resp.status_code not in TRANSIENT_HTTP_STATUSES and resp.status_code != 404:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail=f"Gemini API error ({resp.status_code}) for model '{candidate}'. Check GEMINI_API_KEY and GEMINI_MODEL.",
                    )
                break

            if response is not None:
                break
            logger.warning(
                "Falling back from model=%s after error (%s)...",
                candidate,
                last_status,
            )

    if response is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Gemini API unavailable ({last_status}) after retries and fallback models (last tried: '{last_model}'). Please try again shortly.",
        )

    data = response.json()
    usage_meta = data.get("usageMetadata") or {}
    prompt_tokens = int(usage_meta.get("promptTokenCount") or 0)
    output_tokens = int(usage_meta.get("candidatesTokenCount") or 0)
    total_tokens = int(usage_meta.get("totalTokenCount") or (prompt_tokens + output_tokens))
    input_cost, output_cost, total_cost = compute_gemini_cost(model, prompt_tokens, output_tokens)

    logger.info(
        "Gemini call finished: purpose=%s status=%s elapsed=%dms tokens=%d (in=%d out=%d) cost=$%s",
        purpose,
        response.status_code,
        latency_ms,
        total_tokens,
        prompt_tokens,
        output_tokens,
        total_cost,
    )

    if usage_collector is not None:
        usage_collector.append(
            {
                "purpose": purpose,
                "model": model,
                "prompt_tokens": prompt_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total_tokens,
                "input_cost_usd": input_cost,
                "output_cost_usd": output_cost,
                "total_cost_usd": total_cost,
                "latency_ms": latency_ms,
                "status": "success",
                "error_message": None,
            }
        )

    try:
        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        logger.error("Unexpected Gemini response format: %s", data)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unexpected response format from Gemini API.",
        ) from exc

    cleaned = _strip_code_fences(raw_text)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        logger.error("Failed to parse Gemini JSON: %s", cleaned[:600])
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Gemini returned invalid JSON. Please retry.",
        ) from exc

    if not isinstance(parsed, dict):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Expected a JSON object from Gemini.",
        )
    return parsed


async def generate_course_outline(
    *,
    topic: str,
    level: str,
    duration_hours: float,
    category_tag: str,
    reference_notes: str | None = None,
    usage_collector: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Step 1: Generate course metadata, outcomes, skills, and bite-sized 7-10 min lesson outline."""
    total_minutes = int(round(duration_hours * 60))
    target_lessons = max(4, int(round(total_minutes / 8.5)))
    if duration_hours <= 4.5:
        module_count = 5
    elif duration_hours <= 5.5:
        module_count = 6
    else:
        module_count = 7
    lessons_per_module = max(3, int(round(target_lessons / module_count)))
    ref_block = f"\nReference notes from admin:\n{reference_notes.strip()}\n" if reference_notes else ""

    prompt = f"""
Design a complete {duration_hours}-hour ({total_minutes} minutes) self-paced course for educators.

Topic: {topic}
Category: {category_tag}
Audience level: {level}
{ref_block}
Requirements:
- Tailor specifically for college/university educators (teaching, research, mentorship, accreditation, or institutional excellence).
- If level is "beginner", use clear, jargon-free language and assume no prior knowledge.
- Include exactly {module_count} modules totaling roughly {total_minutes} minutes (if the admin reference notes specify an exact module count, use that exact count instead).
- Each module should have {lessons_per_module} bite-sized lessons (strictly 7 to 10 minutes each, ~{target_lessons} lessons total).
- Every lesson's "duration_minutes" MUST be an integer between 7 and 10 (never above 10, never below 7).
- Mix lesson types: roughly 70% "video" lessons (explainer walkthroughs) and 30% "article" lessons (checklists, reference guides, reading).
- Every lesson MUST have "content_type": either "video" or "article".
- Cover every requested module/topic from the admin reference notes without dropping or replacing them.

Return ONLY a JSON object with this exact shape:
{{
  "title": "Compelling course title",
  "short_description": "1-2 sentence summary (max 220 chars)",
  "overview": "Detailed 2-3 paragraph course overview for educators",
  "learning_outcomes": ["4 to 6 concrete outcomes starting with action verbs"],
  "skills": ["5 to 8 concise skill tags"],
  "certificate_name": "Certificate title upon completion",
  "modules": [
    {{
      "title": "Module 1 title",
      "description": "1-2 sentence module goal",
      "duration_minutes": 60,
      "lessons": [
        {{
          "title": "Lesson title",
          "content_type": "video",
          "duration_minutes": 8,
          "focus": "Brief note on what this lesson teaches"
        }}
      ]
    }}
  ]
}}
""".strip()

    return await call_gemini_json(
        prompt,
        purpose="course_outline",
        usage_collector=usage_collector,
        temperature=0.45,
    )


async def generate_module_lessons_content(
    *,
    course_title: str,
    level: str,
    module_title: str,
    module_description: str,
    lessons_plan: list[dict[str, Any]],
    usage_collector: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Step 2: Generate rich article content, educator tip, and takeaways for each lesson in one module."""
    plan_json = json.dumps(lessons_plan, indent=2)
    prompt = f"""
Write rich, practical, educator-focused lesson content for the following module.

Course: {course_title}
Level: {level}
Module: {module_title}
Module goal: {module_description}

Lessons to write:
{plan_json}

Requirements for EACH lesson:
- "content_text": Well-structured Markdown (headings, bullet points, concrete academic/institutional examples, checklists or mini case study). Aim for 220 to 320 words per lesson so it fits a crisp 7-10 minute read.
- Use only modern, non-deprecated commands/APIs (e.g. `main` not `master`, `git switch`/`git restore`) and complete runnable steps (e.g. `git add` before `git commit`).
- Avoid AI clichés such as "mastering", "seamless", "unlock", "dive into", "empower", "revolutionize", and "journey".
- "educator_tip": 1 short, practical tip showing how a faculty member can apply this immediately in class, lab, mentoring, or department work.
- "key_takeaways": 3 to 4 crisp bullet strings.

Return ONLY a JSON object with this exact shape:
{{
  "lessons": [
    {{
      "title": "Exact lesson title",
      "content_text": "Markdown content...",
      "educator_tip": "Practical tip...",
      "key_takeaways": ["Takeaway 1", "Takeaway 2", "Takeaway 3"]
    }}
  ]
}}
""".strip()

    result = await call_gemini_json(
        prompt,
        purpose="module_lessons",
        usage_collector=usage_collector,
        temperature=0.5,
        timeout_seconds=120.0,
    )
    generated = result.get("lessons", [])
    if not isinstance(generated, list):
        generated = []

    # Backfill any missing or stub (< 300 chars) lessons individually so none fall back to 1-line focus text
    by_idx: list[dict[str, Any]] = [
        generated[i] if (i < len(generated) and isinstance(generated[i], dict)) else {}
        for i in range(len(lessons_plan))
    ]
    for i, plan_item in enumerate(lessons_plan):
        txt = str(by_idx[i].get("content_text") or "").strip()
        if len(txt) >= 300:
            continue
        logger.warning(
            "[CourseGen] Backfilling short/missing lesson %d/%d (%r, len=%d) in module %r",
            i + 1,
            len(lessons_plan),
            plan_item.get("title"),
            len(txt),
            module_title,
        )
        single_prompt = f"""
Write rich, practical, educator-focused lesson content for this SINGLE lesson.

Course: {course_title}
Level: {level}
Module: {module_title}
Module goal: {module_description}
Lesson plan:
{json.dumps(plan_item, indent=2)}

Requirements:
- "content_text": Well-structured Markdown (headings, bullets, concrete academic/team examples, mini checklist or case study). Aim for 240 to 350 words.
- Use only modern, non-deprecated commands/APIs (e.g. `main`, `git switch`/`git restore`) and complete runnable steps (e.g. `git add` before `git commit`).
- "educator_tip": 1 short practical tip for faculty.
- "key_takeaways": 3 to 4 crisp bullet strings.

Return ONLY a JSON object:
{{
  "title": "{str(plan_item.get('title') or '').replace('\"', '')}",
  "content_text": "Markdown content...",
  "educator_tip": "Practical tip...",
  "key_takeaways": ["Takeaway 1", "Takeaway 2", "Takeaway 3"]
}}
""".strip()
        try:
            refilled = await call_gemini_json(
                single_prompt,
                purpose="module_lessons_backfill",
                usage_collector=usage_collector,
                temperature=0.5,
                timeout_seconds=90.0,
            )
            if isinstance(refilled, dict) and len(str(refilled.get("content_text") or "").strip()) >= 200:
                by_idx[i] = refilled
        except Exception as exc:
            logger.warning("[CourseGen] Backfill failed for %r: %s", plan_item.get("title"), exc)

    return by_idx


async def regenerate_single_lesson_content(
    *,
    course_title: str,
    level: str,
    module_title: str,
    module_description: str | None,
    lesson_title: str,
    content_type: str = "video",
    instructions: str | None = None,
    usage_collector: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Regenerate rich, high-quality Markdown content, tip, and takeaways for one existing lesson."""
    word_target = "450 to 600 words" if content_type == "article" else "260 to 360 words"
    extra_note = f"\nSpecific admin instructions to follow:\n{instructions.strip()}\n" if instructions and instructions.strip() else ""
    prompt = f"""
Write rich, practical, high-quality educator-focused content for this SINGLE lesson.

Course: {course_title}
Level: {level}
Module: {module_title}
Module goal: {module_description or ''}
Lesson title: {lesson_title}
Lesson type: {content_type}
{extra_note}
Requirements:
- "content_text": Well-structured Markdown (clear headings, bullet points, concrete academic/team examples, and a mini checklist or worked example). Target length: {word_target}.
- Use ONLY current, non-deprecated APIs, commands, libraries, and standards.
- Include at least one memorable analogy and one realistic example faculty can use directly in class or research teams.
- "educator_tip": 1 short, actionable tip for faculty.
- "key_takeaways": 3 to 4 crisp bullet strings.

Return ONLY a JSON object with this exact shape:
{{
  "title": "{lesson_title.replace('\"', '')}",
  "content_text": "Markdown content...",
  "educator_tip": "Practical tip...",
  "key_takeaways": ["Takeaway 1", "Takeaway 2", "Takeaway 3"]
}}
""".strip()

    result = await call_gemini_json(
        prompt,
        purpose="regenerate_lesson_content",
        usage_collector=usage_collector,
        temperature=0.45,
        timeout_seconds=120.0,
    )
    return result if isinstance(result, dict) else {}


async def generate_module_quiz(
    *,
    course_title: str,
    level: str,
    module_title: str,
    lesson_titles: list[str],
    question_count: int = 3,
    usage_collector: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Generate a crisp 3-question quick check (with answers & explanations) for one module."""
    lessons_str = "\n".join(f"- {lt}" for lt in lesson_titles)
    prompt = f"""
Create {question_count} quick-check multiple-choice questions for this SINGLE module so learners immediately reinforce what they just learned.

Course: {course_title}
Level: {level}
Module: {module_title}
Lessons in this module:
{lessons_str}

Requirements:
- Focus STRICTLY on the lessons in this module (not other modules).
- Keep questions concise, practical, and unambiguous.
- Each question must have exactly 4 distinct options and 1 clearly correct answer. All 3 wrong options must be plausible technical alternatives (no joke/obvious distractors), and avoid AI clichés like "seamless" or "journey".
- Include a crisp 1-2 sentence explanation for the correct answer.

Return ONLY a JSON object with this exact shape:
{{
  "questions": [
    {{
      "question_text": "Question text?",
      "options": ["Option A", "Option B", "Option C", "Option D"],
      "correct_option_index": 0,
      "explanation": "Why this option is correct."
    }}
  ]
}}
""".strip()

    result = await call_gemini_json(
        prompt,
        purpose="module_quiz",
        usage_collector=usage_collector,
        temperature=0.4,
    )
    questions = result.get("questions", [])
    return questions if isinstance(questions, list) else []


async def generate_course_quiz(
    *,
    course_title: str,
    level: str,
    module_titles: list[str],
    question_count: int = 15,
    usage_collector: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Step 3: Generate scenario-based MCQ quiz questions covering all modules."""
    modules_str = "\n".join(f"- {m}" for m in module_titles)
    prompt = f"""
Create {question_count} high-quality multiple-choice quiz questions for this educator course.

Course: {course_title}
Level: {level}
Modules covered:
{modules_str}

Requirements:
- Spread questions evenly across all modules.
- Mix conceptual understanding with practical educator/institutional scenarios.
- Each question must have exactly 4 distinct options and 1 unambiguous correct answer. All 3 wrong options must be plausible technical alternatives (no joke/obvious distractors), and avoid AI clichés like "seamless" or "journey".
- Include a concise 1-2 sentence explanation for the correct answer.

Return ONLY a JSON object with this exact shape:
{{
  "questions": [
    {{
      "question_text": "Question text?",
      "options": ["Option A", "Option B", "Option C", "Option D"],
      "correct_option_index": 0,
      "explanation": "Why this option is correct."
    }}
  ]
}}
""".strip()

    result = await call_gemini_json(
        prompt,
        purpose="course_quiz",
        usage_collector=usage_collector,
        temperature=0.4,
    )
    questions = result.get("questions", [])
    return questions if isinstance(questions, list) else []


async def generate_module_assessment_bank(
    *,
    course_title: str,
    level: str,
    module_title: str,
    lesson_summaries: list[str],
    question_count: int = 24,
    usage_collector: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Generate a varied batch of final-assessment MCQs (with difficulty tags) for ONE module."""
    lessons_str = "\n".join(f"- {ls}" for ls in lesson_summaries)
    prompt = f"""
Create {question_count} unique, high-quality multiple-choice exam questions for this module's final assessment bank.

Course: {course_title}
Level: {level}
Module: {module_title}
Lessons covered:
{lessons_str}

Requirements:
- Spread questions evenly across ALL lessons listed above — NO duplicate or rephrased questions.
- Mix difficulties roughly evenly: "easy" (recall), "medium" (application), "hard" (scenario/troubleshooting).
- Use only modern, accurate commands/APIs and realistic educator/project scenarios.
- Each question MUST have exactly 4 distinct options and 1 unambiguous correct answer. All 3 wrong options must be plausible technical alternatives (no joke/obvious distractors), and avoid AI clichés like "seamless" or "journey".
- Include a concise 1-2 sentence explanation.

Return ONLY a JSON object with this exact shape:
{{
  "questions": [
    {{
      "question_text": "Question text?",
      "options": ["Option A", "Option B", "Option C", "Option D"],
      "correct_option_index": 0,
      "difficulty": "medium",
      "explanation": "Why this option is correct."
    }}
  ]
}}
""".strip()

    result = await call_gemini_json(
        prompt,
        purpose="final_assessment_bank",
        usage_collector=usage_collector,
        temperature=0.5,
        timeout_seconds=150.0,
    )
    questions = result.get("questions", [])
    return questions if isinstance(questions, list) else []


async def generate_lesson_video_scenes(
    *,
    course_title: str,
    level: str,
    module_title: str,
    lesson_title: str,
    lesson_content: str | None = None,
    educator_tip: str | None = None,
    target_minutes: int = 6,
    lesson_variant: int = 0,
    usage_collector: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """
    Generate a crisp 6-7 minute HyperFrames explainer storyboard (9-10 scenes)
    modeled on curiosity-driven storytelling:
    Problem -> Everyday Analogy -> Segmented Breakdown -> Highlighted Real Example
    -> Concept Cards w/ Mini Code/Output -> Relay w/ Replies -> Check-in-Order Ladder -> Journey Recap.
    """
    mins = max(3, int(target_minutes or 6))
    if mins <= 4:
        scene_count = 7
    elif mins <= 7:
        scene_count = 9
    else:
        scene_count = 10

    content_snippet = (lesson_content or "")[:3200]
    tip_line = f"\nEducator tip to weave in: {educator_tip}" if educator_tip else ""
    variant_hints = [
        "Prefer this visual flow for variety: hook_title -> analogy_list -> flow_diagram -> spotlight_grid -> step_ladder -> recap.",
        "Prefer this visual flow for variety: hook_title -> segmented_value -> branch_redirect -> comparison -> callout -> recap.",
        "Prefer this visual flow for variety: hook_title -> metric_ring -> spotlight_grid -> flow_diagram -> comparison -> recap.",
    ]
    variant_line = variant_hints[int(lesson_variant or 0) % len(variant_hints)]

    prompt = f"""
Create a {scene_count}-scene animated motion-graphics explainer video storyboard for this educator course lesson
(target duration: ~{mins} minutes; crisp, engaging visual changes every ~35-45 seconds; exact voice-to-visual sync).

Course: {course_title}
Level: {level}
Module: {module_title}
Lesson: {lesson_title}
Source notes:
{content_snippet}
{tip_line}

HOW TO EXPLAIN (MANDATORY NATURAL INSTRUCTOR STYLE — works for ANY subject):
- Start with a HUMAN PROBLEM, surprising question, or practical situation — NEVER a dry definition and NEVER "Welcome back to another exciting lesson."
- Stick to **ONE everyday analogy** consistently across the entire lesson BEFORE introducing jargon (e.g., Contacts list for DNS, Photocopy draft for Git branches, Fire drill for ISO).
- Write like an experienced teacher talking to a colleague: short, natural, conversational sentences with practical examples and smooth transitions.
- **STRICTLY AVOID AI cliché words/phrases:** NEVER use "unlock", "seamless", "dive into", "empower", "revolutionize", "cornerstone", "mastering", "journey", "in today's digital world", or "let's embark on a journey".
- **ACCURACY & COMPLETE STEPS:** Use simple, everyday words and consistent naming throughout (for Git, ALWAYS use `main`, NEVER write `master`). Include EVERY step a beginner needs — for Git ALWAYS show `git add` before `git commit` (e.g., edit file -> `git add` -> `git commit`). If showing terminal output that wasn't live-executed, add `"note": "Simulated output. Values will differ on your machine."`.
- Include **1 common mistake and how to fix it** right in the middle of the lesson.
- Use short curiosity-question headlines whenever possible (e.g., "Who decides the order?", "Why changes take a while", "Just the address, please").
- Pair abstract concepts with a tiny concrete example, formula, or command + output right on screen.
- End with **one clear takeaway + one small practice task** learners can try immediately, inside the final recap scene.

Available scene "template" types (NEVER repeat the same template back-to-back):
1. "hook_title"      -> fields: "badge", "heading", "highlight_word", "subheading", "token_label" (optional 2-3 word pill), "narration" (3 warm spoken sentences)
2. "segmented_value" -> (giant rounded breakdown boxes like [190].[105].[176].[247] or [Input] -> [Tokens] -> [Vector]!)
                        fields: "heading", "highlight_word", "label" (short label above boxes e.g. "IP address" or "Pipeline"),
                        "segments": array of 3-4 short strings (1-2 words/numbers each), "separator" ("." or "->" or "+"),
                        "caption" (1 crisp memorable line underneath), "narration" (3 spoken sentences explaining the human problem)
3. "analogy_list"    -> (clean phone-contacts-style UI card mapping everyday items -> technical concept!)
                        fields: "heading", "highlight_word", "card_title" (e.g. "Contacts" or "Cheat Sheet"), "intro_voice" (1-2 short sentences),
                        "items": array of 4 objects [{{"badge": "M", "title": "Mom", "sub": "555 0142", "kind": "analogy" or "tech", "voice": "1-2 spoken sentences"}}]
4. "flow_diagram"    -> (horizontal pipeline with hopping yellow pill + optional tiny speech-bubble reply per step!)
                        fields: "heading", "highlight_word", "token_label" (short 2-3 word pill), "intro_voice" (1-2 short sentences),
                        "steps": array of 3-4 objects [{{"text": "Short label (max 4 words)", "sub": "2-4 word hint", "reply": "optional short reply e.g. Ask the .com servers", "icon": "icon_name", "voice": "2 clear spoken sentences explaining this step"}}]
5. "spotlight_grid"  -> (2x2 spotlight cards: inactive dimmed, active glows & reveals WITH optional mini code/example box inside!)
                        fields: "heading", "highlight_word", "intro_voice" (1-2 short sentences),
                        "items": array of 4 objects [{{"tag": "Short code/tag (e.g. A, GET, Clause 4)", "text": "Short explanation (max 6 words)", "code": "optional short command/formula", "output": "optional short sample output", "icon": "icon_name", "voice": "2 clear spoken sentences with a concrete example"}}]
6. "branch_redirect" -> (decision/split path with curved Bezier arrows!)
                        fields: "heading", "highlight_word", "token_label", "source_label" (max 3 words), "intro_voice" (1-2 short sentences),
                        "normal_title", "normal_sub", "normal_icon", "normal_voice" (2 spoken sentences),
                        "alt_title", "alt_sub", "alt_icon", "alt_voice" (2 spoken sentences)
7. "metric_ring"     -> (data card + live SVG circular progress ring + analogy badge!)
                        fields: "heading", "highlight_word", "card_title", "token_label", "value_text", "meta_label",
                        "ring_number" (int), "ring_max" (int), "ring_unit", "ring_direction" ("down" or "up"),
                        "analogy_label", "analogy_sub", "analogy_icon", "narration" (3 spoken sentences tying metric to analogy)
8. "terminal"        -> (large macOS-style terminal with typewriter effect + OPTIONAL REAL OUTPUT LINE + GREEN HIGHLIGHTED KEY LINE + optional floating flag pill!)
                        fields: "heading", "highlight_word", "highlight_line" (optional 0-based index of the most important line to highlight),
                        "flag_pill" (optional short key flag/keyword pill displayed below terminal e.g. "+short"),
                        "note" (optional short footnote e.g. "Sample output. Your values will differ."), "intro_voice" (1-2 short sentences),
                        "lines": array of 3-4 objects [{{"text": "git switch -c feature/intro  # create branch", "output": "optional realistic deterministic output line e.g. Switched to a new branch 'feature/intro'", "voice": "2 clear spoken sentences explaining this line and its result"}}]
9. "step_ladder"     -> ("Check in this order" — vertical numbered circles 1-4: plain-English question left + exact command/action box right!)
                        fields: "heading", "highlight_word", "intro_voice" (1-2 short sentences),
                        "items": array of 4 objects [{{"question": "Short question (max 7 words)", "command": "short command/check/action", "voice": "2 clear spoken sentences"}}]
10. "comparison"     -> fields: "heading", "highlight_word", "intro_voice" (1-2 short sentences),
                        "left_title", "left_items": array of 3 objects [{{"text": "Short point", "icon": "icon_name", "voice": "2 spoken sentences"}}],
                        "right_title", "right_items": array of 3 objects [{{"text": "Short point", "icon": "icon_name", "voice": "2 spoken sentences"}}]
11. "callout"        -> fields: "heading", "highlight_word", "highlight", "body", "note", "narration" (3 spoken sentences)
12. "recap"          -> (big-picture journey recap — supports 4 to 6 nodes, automatically wraps into a clean 2-row S-curve!)
                        fields: "heading", "highlight_word", "token_label" (short 2-3 word pill), "intro_voice" (1-2 short sentences),
                        "items": array of 4-6 objects [{{"text": "Short takeaway (max 4 words)", "sub": "2-3 word note", "icon": "icon_name", "voice": "1-2 crisp spoken sentences"}}]

Available "icon" values:
leaf, campus, shield, doc, chart, users, bulb, target, gear, check, clock, globe, cycle, book, alert, award, layers, spark, search, code, server, terminal, laptop, database, cloud, lock, key, mail, wifi, cpu, route, timer, flame, rocket, compass, eye, brain, folder, plug, puzzle, filter, scales

Strict Rules:
- **FOLLOW THIS EXACT VISUAL FLOW FOR VARIETY:** {variant_line} (Only swap a middle scene for "terminal" when showing real CLI commands, code, or SQL queries.)
- Scene 1 MUST be "hook_title".
- The FINAL scene MUST ALWAYS be "recap" (4-6 connected nodes summarizing the whole journey). Put any Educator Tip callout BEFORE the final recap.
- Do NOT repeat the same default sequence (`analogy_list -> comparison -> terminal -> step_ladder -> callout`) across consecutive lessons in a module.
- Keep every "intro_voice" to ONE short crisp sentence (max ~10 words) so visuals start popping in immediately without empty screens.
- Keep every flow "reply" pill to 2-4 short words max (no truncation).
- Use "terminal" (with highlight_line / flag_pill) ONLY for real CLI commands, Python/JS code, SQL queries, or config files — NEVER put plain English sentences inside a terminal.
- Aim for ~55-75 spoken words per item (and 3-4 clear spoken sentences per narration scene) so a 9-scene lesson naturally runs **4.5 to 6 minutes** — never short 2-minute summaries!
- Every "highlight_word" MUST appear verbatim inside that scene's "heading".
- Every "voice" and "narration" string MUST be natural, warm spoken English for a female narrator — conversational, zero fluff.
- NEVER include markdown symbols (no **, *, ##, #, `, •, emojis) anywhere except optional "# comment" inside terminal lines.
- Keep on-screen text short and punchy (3-7 words) — let the voiceover do the deeper teaching.

Return ONLY a JSON object with this shape:
{{
  "scenes": [
    {{
      "template": "hook_title",
      "badge": "Lesson Overview",
      "heading": "How DNS finds every site",
      "highlight_word": "DNS",
      "token_label": "youtube.com",
      "subheading": "One simple system turns human names into numbers computers use.",
      "narration": "Warm spoken introduction with zero markdown."
    }}
  ]
}}
""".strip()

    result = await call_gemini_json(
        prompt,
        purpose="lesson_video_scenes",
        usage_collector=usage_collector,
        temperature=0.4,
        timeout_seconds=150.0,
    )
    scenes = result.get("scenes", [])
    return scenes if isinstance(scenes, list) else []
