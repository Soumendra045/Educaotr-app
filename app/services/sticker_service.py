import logging
import os
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

# Resolves to <repo_root>/assets/stickers
STICKERS_DIR = Path(__file__).resolve().parents[2] / "assets" / "stickers"

STICKER_CATALOG: dict[str, str] = {
    "confused": "Scratching head with puzzled expression — use for confusing concepts, 'Wait, why?', or mystery questions.",
    "facepalm": "Funny exaggerated facepalm — use for foolish mistakes, bad habits, or 'don't do this' moments.",
    "panic": "Dramatic wide-eyed anime panic — use for errors, merge conflicts, bugs, crashes, or chaos.",
    "eureka": "Excited smile pointing finger up — use for 'Aha!' moments, clever tricks, analogies, or key insights.",
    "pointing": "Warm smile pointing right toward the diagram — use for introducing flows, examples, or code.",
    "celebrate": "Joyful double thumbs-up — use for lesson recaps, success states, or mastered concepts.",
}


def list_available_stickers() -> dict[str, str]:
    """Return {pose_name: description} for all ready transparent PNG stickers present on disk."""
    if not STICKERS_DIR.is_dir():
        return {}
    found: dict[str, str] = {}
    for p in sorted(STICKERS_DIR.glob("*.png")):
        if p.name.startswith("_"):
            continue
        stem = p.stem.lower()
        found[stem] = STICKER_CATALOG.get(stem, f"Expressive anime mascot sticker pose: {stem}.")
    return found


def copy_stickers_to_dir(target_dir: str) -> dict[str, str]:
    """
    Copy all ready sticker PNGs into `<target_dir>/stickers/` so headless Chromium
    renders them 100% offline using clean relative paths (`stickers/<pose>.png`).
    Returns {pose_name: relative_src}.
    """
    available = list_available_stickers()
    if not available:
        return {}
    dest_root = os.path.join(target_dir, "stickers")
    os.makedirs(dest_root, exist_ok=True)
    copied: dict[str, str] = {}
    for name in available:
        src = STICKERS_DIR / f"{name}.png"
        if not src.is_file():
            continue
        dst = os.path.join(dest_root, f"{name}.png")
        shutil.copy2(src, dst)
        copied[name] = f"stickers/{name}.png"
    logger.info("[Stickers] Copied %d mascot sticker(s) into render dir.", len(copied))
    return copied


def assign_stickers_for_scenes(scenes: list[dict]) -> list[tuple[str, str] | None]:
    """
    Python-controlled Sticker Director:
    - Places stickers on AT MOST 2-3 key moments per video (never spams every scene!).
    - NEVER repeats the same pose twice in one video.
    - Rotates placement/entrance (bottom-left-peek, side-left, side-right) so it feels dynamic.
    Returns a list aligned with `scenes` of `(pose_name, placement_hint)` or `None`.
    """
    available = set(list_available_stickers().keys())
    n = len(scenes)
    plan: list[tuple[str, str] | None] = [None] * n
    if not available or n == 0:
        return plan

    used_poses: set[str] = set()

    def _pick(*candidates: str) -> str | None:
        for c in candidates:
            if c in available and c not in used_poses:
                used_poses.add(c)
                return c
        return None

    # 1. Early problem / analogy / mistake scene (index 1 or 2)
    early_idx = None
    for i in range(1, min(4, n)):
        tpl = str(scenes[i].get("template") or "").lower()
        heading = str(scenes[i].get("heading") or "").lower()
        if tpl in ("analogy_list", "branch_redirect", "comparison", "segmented_value") or any(
            k in heading for k in ("mistake", "error", "conflict", "problem", "chaos", "wrong", "why", "who")
        ):
            early_idx = i
            break
    if early_idx is None and n >= 3:
        early_idx = 1
    if early_idx is not None:
        heading_l = str(scenes[early_idx].get("heading") or "").lower()
        pose = (
            _pick("facepalm", "confused", "eureka")
            if any(k in heading_l for k in ("mistake", "wrong", "chaos", "conflict", "avoid", "error", "bad"))
            else _pick("confused", "facepalm", "eureka")
        )
        if pose:
            plan[early_idx] = (pose, "left side peeking up beside the main visual")

    # 2. Middle key insight / aha / educator-tip scene (around 55%-75% through)
    if n >= 5:
        mid_idx = max(3, min(n - 2, int(round(n * 0.65))))
        if plan[mid_idx] is None:
            pose = _pick("eureka", "pointing", "confused")
            if pose:
                plan[mid_idx] = (pose, "right side integrated right beside the diagram")

    # 3. Final recap scene (last scene only)
    if n >= 4 and plan[n - 1] is None:
        pose = _pick("celebrate", "eureka")
        if pose:
            plan[n - 1] = (pose, "bottom-left corner popping up briefly for the closing celebration")

    return plan


def build_assigned_sticker_prompt(assignment: tuple[str, str] | None) -> str:
    """Return strict per-scene sticker directive: either ONE specific animated pose or NONE."""
    if not assignment:
        return (
            "STICKER RULE FOR THIS SCENE: Do NOT use any `<img>` sticker in this scene. "
            "Keep this scene 100% pure crisp motion graphics & SVG illustration."
        )
    pose, placement = assignment
    desc = STICKER_CATALOG.get(pose, f"Expressive mascot pose: {pose}")
    if pose in ("facepalm", "confused"):
        act = "Pop up on the key problem beat with a funny head-tilt shake (rotation: -6 to 6, repeat: 2, yoyo: true), hold ~7s, then softly duck down/fade out."
    elif pose == "panic":
        act = "Burst in with quick jitter shake and scale pop (scale: 0.7 -> 1.08 -> 1.0), hold ~6s, then exit cleanly."
    elif pose == "celebrate":
        act = "Jump in enthusiastically with `back.out(1.6)` bounce on the final takeaway beat with a gentle floating idle."
    else:
        act = "Slide in smoothly on the main aha/insight beat with a subtle pop, hold ~7-9s, then exit cleanly so the diagram takes full stage."
    return f"""
ASSIGNED MASCOT STICKER FOR THIS SCENE (USE EXACTLY THIS ONE — NO OTHER STICKER!):
- Image: `<img src="stickers/{pose}.png" alt="{pose}">` ({desc})
- Placement: **{placement}** (integrated INTO the scene composition beside the visual — NOT awkwardly stamped over text!).
- Size & polish: `width: 195px–235px; height: auto; object-fit: contain; filter: drop-shadow(0 14px 28px rgba(0,0,0,0.45));`
- Comic acting: {act}
""".strip()


def build_sticker_prompt_block(available: dict[str, str]) -> str:
    """Format the available anime mascot stickers for Gemini's bespoke scene prompt."""
    if not available:
        return ""
    lines = "\n".join(f'  - `stickers/{k}.png` ({desc})' for k, desc in available.items())
    return f"""
EXPRESSIVE ANIME MASCOT STICKERS AVAILABLE (USE WHEN FUNNY, CONFUSING, RELATABLE, OR INTRODUCING A CONCEPT!):
You have real transparent PNG anime-chibi educator mascot stickers bundled locally (ALLOWED via `<img src="stickers/<pose>.png">`):
{lines}
- Pick ONE sticker **only when it adds humor, emotion, or acting** (e.g., `facepalm` for foolish mistakes, `panic` for errors/conflicts, `confused` for tricky questions, `eureka` for aha moments, `pointing` beside diagrams, `celebrate` on recaps). Don't force a sticker onto every scene!
- Place it cleanly at the side (`width: 190px–250px; height: auto; object-fit: contain; filter: drop-shadow(0 14px 28px rgba(0,0,0,0.45));`), never overlapping text.
- **ACT IT OUT WITH GSAP!** Give the sticker comic physics matching the emotion:
  - `facepalm` / `confused`: subtle tilt shake (`rotation: -6` ↔ `6`) + gentle bounce
  - `panic`: quick jitter shake + scale pop
  - `eureka` / `celebrate`: playful `back.out(1.6)` jump + soft hover
  - `pointing`: slide in smoothly from the left edge!
""".strip()
