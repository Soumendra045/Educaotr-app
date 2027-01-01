import asyncio
import html
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.core.config import settings

logger = logging.getLogger(__name__)

# Unified Pure Black Cinema Palette (3Blue1Brown / Fireship / Apple Keynote Dark)
BG_DEEP = "#050507"
BG_NAVY = "#09090B"
BG_SLATE = "#111114"
CARD_BG = "#111114"
TEXT_WHITE = "#F8FAFC"
TEXT_MUTED = "#CBD5E1"
TEXT_DIM = "#64748B"
PILL_YELLOW = "#FACC15"
PILL_YELLOW_TEXT = "#0F172A"
CORAL = "#F43F5E"
MINT = "#34D399"
PURPLE = "#A78BFA"
SKY = "#38BDF8"
BEAT_PAUSE_SECONDS = 0.35

# Crisp Lucide-style inline SVG icons (24x24 viewBox) — 42 universal icons across all course topics
SVG_ICONS: dict[str, str] = {
    "leaf": '<path d="M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10Z"/><path d="M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12"/>',
    "campus": '<path d="M3 21h18"/><path d="M5 21V7l7-4 7 4v14"/><path d="M9 21v-4h6v4"/><path d="M9 10h.01"/><path d="M15 10h.01"/>',
    "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="m9 12 2 2 4-4"/>',
    "doc": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6"/><path d="M8 13h8"/><path d="M8 17h6"/>',
    "chart": '<path d="M3 3v18h18"/><path d="M7 16v-4"/><path d="M12 16V8"/><path d="M17 16v-6"/>',
    "users": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    "bulb": '<path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5"/><path d="M9 18h6"/><path d="M10 22h4"/>',
    "target": '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
    "gear": '<circle cx="12" cy="12" r="3"/><path d="M12 1v3m0 16v3M4.22 4.22l2.12 2.12m11.32 11.32 2.12 2.12M1 12h3m16 0h3M4.22 19.78l2.12-2.12M17.66 6.34l2.12-2.12"/>',
    "check": '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
    "clock": '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    "globe": '<circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10Z"/>',
    "cycle": '<path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/>',
    "book": '<path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/>',
    "alert": '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
    "award": '<circle cx="12" cy="8" r="6"/><path d="M15.477 12.89 17 22l-5-3-5 3 1.523-9.11"/>',
    "layers": '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
    "spark": '<path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z"/>',
    "search": '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    "code": '<polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/>',
    "server": '<rect x="2" y="2" width="20" height="8" rx="2"/><rect x="2" y="14" width="20" height="8" rx="2"/><line x1="6" y1="6" x2="6.01" y2="6"/><line x1="6" y1="18" x2="6.01" y2="18"/>',
    "terminal": '<polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/>',
    "laptop": '<rect x="3" y="4" width="18" height="12" rx="2"/><line x1="2" y1="20" x2="22" y2="20"/>',
    "database": '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/>',
    "cloud": '<path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>',
    "lock": '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    "key": '<circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/>',
    "mail": '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-10 6L2 7"/>',
    "wifi": '<path d="M5 12.55a11 11 0 0 1 14.08 0"/><path d="M1.42 9a16 16 0 0 1 21.16 0"/><path d="M8.53 16.11a6 6 0 0 1 6.95 0"/><line x1="12" y1="20" x2="12.01" y2="20"/>',
    "cpu": '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 1v3m6-3v3M9 20v3m6-3v3M20 9h3m-3 6h3M1 9h3m-3 6h3"/>',
    "route": '<circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/>',
    "timer": '<line x1="10" y1="2" x2="14" y2="2"/><line x1="12" y1="14" x2="15" y2="11"/><circle cx="12" cy="14" r="8"/>',
    "flame": '<path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/>',
    "rocket": '<path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z"/><path d="m12 15-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z"/>',
    "compass": '<circle cx="12" cy="12" r="10"/><polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76"/>',
    "eye": '<path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>',
    "brain": '<path d="M12 5a3 3 0 1 0-5.997.125 4 4 0 0 0-2.526 5.77 4 4 0 0 0 .556 6.588A4 4 0 1 0 12 18Z"/><path d="M12 5a3 3 0 1 1 5.997.125 4 4 0 0 1 2.526 5.77 4 4 0 0 1-.556 6.588A4 4 0 1 1 12 18Z"/>',
    "folder": '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
    "plug": '<path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/><path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/>',
    "puzzle": '<path d="M19.439 7.85c-.049.322.059.648.289.878l1.568 1.568c.47.47.706 1.087.706 1.704s-.235 1.233-.706 1.704l-1.611 1.611a.98.98 0 0 1-.837.276c-.47-.07-.802-.48-.968-.925a2.501 2.501 0 1 0-3.214 3.214c.446.166.855.497.925.968a.979.979 0 0 1-.276.837l-1.61 1.61a2.404 2.404 0 0 1-1.705.707 2.402 2.402 0 0 1-1.704-.706l-1.568-1.568a1.026 1.026 0 0 0-.877-.29c-.493.074-.84.504-1.02.968a2.5 2.5 0 1 1-3.237-3.237c.464-.18.894-.527.967-1.02a1.026 1.026 0 0 0-.289-.877l-1.568-1.568A2.402 2.402 0 0 1 1.998 12c0-.617.236-1.234.706-1.704L4.23 8.77c.24-.24.581-.353.917-.303.515.077.877.528 1.073 1.01a2.5 2.5 0 1 0 3.259-3.259c-.482-.196-.933-.558-1.01-1.073-.05-.336.062-.676.303-.917l1.525-1.525A2.402 2.402 0 0 1 12 1.998c.617 0 1.234.236 1.704.706l1.568 1.568c.23.23.556.338.877.29.493-.074.84-.504 1.02-.968a2.5 2.5 0 1 1 3.237 3.237c-.464.18-.894.527-.967 1.02Z"/>',
    "filter": '<polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/>',
    "scales": '<path d="m16 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z"/><path d="m2 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z"/><path d="M7 21h10"/><path d="M12 3v18"/><path d="M3 7h18"/>',
}


_MODULE_PALETTES: list[dict[str, str]] = [
    {
        "name": "indigo",
        "g1": "rgba(30, 44, 110, 0.78)",
        "g2": "rgba(12, 62, 92, 0.66)",
        "base": "#040814",
        "accent": "#60A5FA",
        "secondary": "#34D399",
        "tex": "tex-dots",
    },
]


def _classify_snippet_window(raw_lines: list[Any], flag_pill: str, theme: dict[str, Any]) -> tuple[str, str]:
    """Pick an accurate window title and prompt based on actual snippet content."""
    sample_parts: list[str] = []
    for raw in raw_lines:
        txt = raw.get("code") or raw.get("command") or raw.get("text") or "" if isinstance(raw, dict) else str(raw or "")
        if txt:
            sample_parts.append(str(txt).strip())
    joined = "\n".join(sample_parts)
    low = joined.lower()

    # Check application code BEFORE SQL so PHP/Python snippets with SELECT strings aren't labeled sql>
    code_markers = ("$stmt", "$pdo", "$_post", "$_get", "<?php", "->", "=>", "def ", "function ", "const ", "let ", "var ", "import ", "class ", "try {", "catch ", "return ", "console.log", "print(")
    if any(m in low for m in code_markers) or re.search(r"\bfrom\s+[a-z0-9_.]+\s+import\b", low):
        pill_low = (flag_pill or "").strip().lower()
        if any(pill_low.endswith(ext) for ext in (".php", ".py", ".js", ".ts", ".java", ".go", ".cs", ".rb")):
            return flag_pill.strip(), ""
        return "Code", ""

    sql_markers = ("select ", "insert into ", "update ", "delete from ", "create table ", "alter table ", "drop table ", "grant ", "revoke ")
    if any(m in low for m in sql_markers):
        return "SQL Query", "sql>"

    cli_markers = ("git ", "sudo ", "openssl ", "iptables ", "curl ", "ssh ", "scp ", "aws ", "docker ", "kubectl ", "systemctl ", "chmod ", "chown ", "apt ", "pip ", "npm ", "az ", "get-", "grep ", "ls ", "cd ", "mkdir ", "cat ", "echo ", "nmap ", "trufflehog ", "wireshark ")
    if any(m in low for m in cli_markers) or theme.get("is_cli"):
        return "Terminal", "~$"

    fallback_prompt = str(theme.get("prompt") or "")
    fallback_title = str(theme.get("term_title") or "Example")
    return fallback_title, fallback_prompt


def _pick_theme(course_title: str, lesson_title: str) -> dict[str, Any]:
    """Return a rich, DISTINCT background grading + accent + prompt palette per course domain."""
    text = f"{course_title} {lesson_title}".lower()
    if any(k in text for k in ("iso 14001", "sustain", "environment", "green", "ems", "climate", "eco", "energy", "water")):
        return {
            "accent": "#10B981", "accent_soft": "#6EE7B7", "secondary": "#F59E0B",
            "orb2": "#065F46", "bg1": "#0D3529", "bg2": "#061C15", "bg3": "#030D0A",
            "prompt": "", "term_title": "Clause / Example", "is_cli": False,
        }
    if any(k in text for k in ("ai", "llm", "ml", "machine learning", "neural", "prompt", "python", "deep learning", "nlp")):
        return {
            "accent": "#A78BFA", "accent_soft": "#DDD6FE", "secondary": "#38BDF8",
            "orb2": "#5B21B6", "bg1": "#22124D", "bg2": "#11092B", "bg3": "#070414",
            "prompt": ">>>", "term_title": "Example", "is_cli": False,
        }
    if any(k in text for k in ("data", "sql", "analytics", "finance", "statistics", "excel", "bi", "database")):
        return {
            "accent": "#FBBF24", "accent_soft": "#FDE68A", "secondary": "#38BDF8",
            "orb2": "#1E40AF", "bg1": "#112859", "bg2": "#081636", "bg3": "#030917",
            "prompt": "sql>", "term_title": "Query / Metric", "is_cli": False,
        }
    if any(k in text for k in ("cloud", "cyber", "linux", "dns", "network", "ip", "server", "domain", "devops", "security", "bash", "docker", "git")):
        return {
            "accent": "#34D399", "accent_soft": "#A7F3D0", "secondary": "#38BDF8",
            "orb2": "#0369A1", "bg1": "#0B2938", "bg2": "#061822", "bg3": "#020A10",
            "prompt": "~$", "term_title": "Terminal", "is_cli": True,
        }
    return {
        "accent": "#FB7185", "accent_soft": "#FECDD3", "secondary": "#FBBF24",
        "orb2": "#9A3412", "bg1": "#2F1633", "bg2": "#190C1F", "bg3": "#0B050F",
        "prompt": "", "term_title": "Example", "is_cli": False,
    }


def _looks_like_cli(text: str) -> bool:
    """Return True only when text actually looks like a shell/CLI command."""
    first = (text or "").strip().split(" ", 1)[0].lower()
    return first in (
        "dig", "cat", "grep", "ls", "cd", "ping", "curl", "sudo", "nslookup",
        "resolvectl", "host", "ip", "ss", "netstat", "docker", "git", "python",
        "python3", "pip", "npm", "node", "echo", "chmod", "chown", "systemctl",
    )


def _pick_accent_color(course_title: str, lesson_title: str) -> tuple[str, str]:
    theme = _pick_theme(course_title, lesson_title)
    return theme["accent"], theme["accent_soft"]


def _guess_icon(label: str, preferred: str | None = None) -> str:
    if preferred and preferred.strip().lower() in SVG_ICONS:
        return preferred.strip().lower()
    t = label.lower()
    mapping = [
        (("dns", "server", "resolver", "host", "authoritative", "tld", "root"), "server"),
        (("terminal", "linux", "bash", "dig", "ping", "nslookup", "cmd", "command", "/etc/"), "terminal"),
        (("laptop", "computer", "browser", "client", "device", "keyboard", "user machine"), "laptop"),
        (("database", "sql", "cache", "table", "storage", "record", "db"), "database"),
        (("cloud", "aws", "azure", "gcp", "deploy", "saas"), "cloud"),
        (("lock", "encrypt", "password", "auth", "privacy", "ssl", "tls"), "lock"),
        (("key", "token", "jwt", "api key", "secret", "ssh"), "key"),
        (("mail", "email", "mx", "smtp", "inbox"), "mail"),
        (("wifi", "wireless", "router", "signal", "bandwidth"), "wifi"),
        (("cpu", "processor", "chip", "compute", "hardware", "gpu"), "cpu"),
        (("route", "redirect", "path", "proxy", "gateway", "relay"), "route"),
        (("timer", "ttl", "countdown", "expire", "latency", "timeout"), "timer"),
        (("ai", "neural", "model", "llm", "brain", "prompt", "intelligent"), "brain"),
        (("folder", "directory", "path", "module"), "folder"),
        (("domain", "web", "global", "world", "internet", "url", "iso", "standard"), "globe"),
        (("green", "sustain", "eco", "environment", "waste", "energy", "water", "carbon"), "leaf"),
        (("campus", "university", "college", "school", "institution"), "campus"),
        (("policy", "law", "legal", "complian", "audit", "safe", "ethic", "risk", "secur"), "shield"),
        (("plan", "cycle", "pdca", "improv", "review", "repeat", "loop"), "cycle"),
        (("track", "kpi", "metric", "measure", "data", "chart", "score", "report"), "chart"),
        (("student", "faculty", "educator", "team", "staff", "people", "mentor"), "users"),
        (("doc", "register", "log", "checklist", "file", "paper", "thesis"), "doc"),
        (("goal", "objective", "target", "smart", "focus"), "target"),
        (("train", "learn", "curriculum", "teach", "book", "course", "read"), "book"),
        (("idea", "innovat", "tip", "brainstorm"), "bulb"),
        (("award", "certif", "accredit", "rank", "excellen"), "award"),
        (("mistake", "avoid", "warn", "error", "problem", "issue", "malware", "attack"), "alert"),
        (("code", "script", "program", "api", "json", "auto", "system", "tech"), "code"),
        (("search", "research", "find", "lookup", "resolve", "identif"), "search"),
        (("time", "date", "schedule", "milestone", "deadline"), "clock"),
    ]
    for keywords, icon in mapping:
        if any(k in t for k in keywords):
            return icon
    return "spark"


def _icon_svg(icon_name: str, stroke_color: str = "currentColor", size: int = 26) -> str:
    paths = SVG_ICONS.get(icon_name, SVG_ICONS["spark"])
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        f'stroke="{stroke_color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">'
        f'{paths}</svg>'
    )


def _strip_markdown(text: Any) -> str:
    s = str(text or "")
    s = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", s)
    s = re.sub(r"```[\w-]*", " ", s)
    s = s.replace("`", "")
    s = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", s)
    s = re.sub(r"(?m)^\s*>\s?", "", s)
    s = re.sub(r"(?m)^\s*[-*•]\s+", "", s)
    s = s.replace("**", "").replace("__", "").replace("~~", "")
    s = re.sub(r"(?<!\w)[*_](?!\s)|(?<!\s)[*_](?!\w)", "", s)
    s = re.sub(r"[*~|]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _strip_markdown_keep_hash(text: Any) -> str:
    """Keep `#` comments intact for terminal lines."""
    s = str(text or "").replace("`", "").replace("**", "").replace("__", "")
    return re.sub(r"\s+", " ", s).strip()


def _esc(val: Any) -> str:
    return html.escape(_strip_markdown(val))


def _render_highlighted_heading(heading_raw: Any, highlight_word: Any, color: str) -> str:
    """Render heading with one keyword colored + glowing underline (DNS-video headline style)."""
    clean = _strip_markdown(heading_raw)
    if not clean:
        return ""
    hw = _strip_markdown(highlight_word or "")
    if hw:
        pattern = re.compile(rf"(\b{re.escape(hw)}\b)", re.IGNORECASE)
        if pattern.search(clean):
            parts = pattern.split(clean, maxsplit=1)
            return (
                f'{html.escape(parts[0])}'
                f'<span class="hl-word" style="color:{color};border-bottom-color:{color}">{html.escape(parts[1])}</span>'
                f'{html.escape("".join(parts[2:]))}'
            )
    # Fallback: highlight the last meaningful word (length >= 4)
    tokens = clean.split()
    pick_idx = None
    for i in range(len(tokens) - 1, -1, -1):
        bare = re.sub(r"[^a-zA-Z0-9]", "", tokens[i])
        if len(bare) >= 4:
            pick_idx = i
            break
    if pick_idx is None:
        return html.escape(clean)
    rendered = []
    for i, tok in enumerate(tokens):
        if i == pick_idx:
            rendered.append(
                f'<span class="hl-word" style="color:{color};border-bottom-color:{color}">{html.escape(tok)}</span>'
            )
        else:
            rendered.append(html.escape(tok))
    return " ".join(rendered)


def _truncate_caption(text: str, max_chars: int = 128) -> str:
    clean = _strip_markdown(text)
    if len(clean) <= max_chars:
        return clean
    return clean[:max_chars].rsplit(" ", 1)[0] + "…"


def _extract_item(raw: Any, *, keep_hash: bool = False) -> tuple[str, str, str, str]:
    """Return (label, voice, icon, sub_or_tag)."""
    cleaner = _strip_markdown_keep_hash if keep_hash else _strip_markdown
    if isinstance(raw, dict):
        label = cleaner(raw.get("text") or raw.get("label") or raw.get("line") or "")
        voice = _strip_markdown(raw.get("voice") or raw.get("narration") or label)
        icon = _guess_icon(label, raw.get("icon"))
        sub = _strip_markdown(raw.get("sub") or raw.get("tag") or "")
        return label, (voice or label), icon, sub
    label = cleaner(raw)
    return label, _strip_markdown(label), _guess_icon(label), ""


def _particles_html(scene_index: int, accent: str) -> str:
    """Deterministic lightweight floating bokeh/square particles (CPU-friendly)."""
    palette = [accent, PILL_YELLOW, SKY, PURPLE, CORAL, "#94A3B8"]
    dots = []
    for p in range(18):
        x = ((scene_index * 37 + p * 53) % 94) + 3
        y = ((scene_index * 29 + p * 41) % 88) + 6
        sz = 4 + (p % 4) * 2
        col = palette[(scene_index + p) % len(palette)]
        radius = "50%" if p % 2 == 0 else "2px"
        op = 0.16 + (p % 3) * 0.08
        dots.append(
            f'<span class="pt" style="left:{x}%;top:{y}%;width:{sz}px;height:{sz}px;'
            f'background:{col};border-radius:{radius};opacity:{op:.2f}"></span>'
        )
    return "".join(dots)


def _extract_scene_beats(scene: dict[str, Any]) -> list[dict[str, Any]]:
    tpl = str(scene.get("template") or "checklist").strip().lower()
    heading = _strip_markdown(scene.get("heading") or "")

    if tpl in ("hook_title", "callout", "metric_ring", "segmented_value"):
        voice = _strip_markdown(
            scene.get("narration") or scene.get("subheading") or scene.get("body") or scene.get("caption") or heading
        )
        return [{"kind": "narration", "item_index": None, "voice": voice or heading}]

    beats: list[dict[str, Any]] = []
    intro = _strip_markdown(scene.get("intro_voice") or "")
    if intro:
        beats.append({"kind": "intro", "item_index": None, "voice": intro})
    elif heading:
        beats.append({"kind": "intro", "item_index": None, "voice": f"Let us explore {heading}."})

    if tpl == "branch_redirect":
        n_voice = _strip_markdown(scene.get("normal_voice") or scene.get("normal_title") or "This is the standard path.")
        a_voice = _strip_markdown(scene.get("alt_voice") or scene.get("alt_title") or "Or you can redirect it to your custom path.")
        beats.append({"kind": "item", "item_index": 0, "voice": n_voice})
        beats.append({"kind": "item", "item_index": 1, "voice": a_voice})
        return beats

    item_idx = 0
    if tpl == "terminal":
        for raw in (scene.get("lines") or [])[:5]:
            label, voice, _, _ = _extract_item(raw, keep_hash=True)
            if label:
                beats.append({"kind": "item", "item_index": item_idx, "voice": voice})
                item_idx += 1
    elif tpl in ("flow_diagram", "recap"):
        src = scene.get("steps") if tpl == "flow_diagram" else scene.get("items")
        max_nodes = 6 if tpl == "recap" else 4
        for raw in (src or [])[:max_nodes]:
            label, voice, _, _ = _extract_item(raw)
            if label:
                beats.append({"kind": "item", "item_index": item_idx, "voice": voice})
                item_idx += 1
    elif tpl == "analogy_list":
        for raw in (scene.get("items") or [])[:4]:
            if isinstance(raw, dict):
                t = _strip_markdown(raw.get("title") or raw.get("text") or "")
                v = _strip_markdown(raw.get("voice") or raw.get("narration") or t)
                if t:
                    beats.append({"kind": "item", "item_index": item_idx, "voice": v or t})
                    item_idx += 1
    elif tpl == "step_ladder":
        for raw in (scene.get("items") or [])[:4]:
            if isinstance(raw, dict):
                q = _strip_markdown(raw.get("question") or raw.get("text") or "")
                v = _strip_markdown(raw.get("voice") or raw.get("narration") or q)
                if q:
                    beats.append({"kind": "item", "item_index": item_idx, "voice": v or q})
                    item_idx += 1
    elif tpl == "spotlight_grid":
        for raw in (scene.get("items") or [])[:4]:
            label, voice, _, tag = _extract_item(raw)
            if label or tag:
                beats.append({"kind": "item", "item_index": item_idx, "voice": voice})
                item_idx += 1
    elif tpl == "comparison":
        for raw in (scene.get("left_items") or [])[:3]:
            label, voice, _, _ = _extract_item(raw)
            if label:
                beats.append({"kind": "item", "item_index": item_idx, "voice": voice})
                item_idx += 1
        for raw in (scene.get("right_items") or [])[:3]:
            label, voice, _, _ = _extract_item(raw)
            if label:
                beats.append({"kind": "item", "item_index": item_idx, "voice": voice})
                item_idx += 1
    else:
        for raw in (scene.get("items") or [])[:5]:
            label, voice, _, _ = _extract_item(raw)
            if label:
                beats.append({"kind": "item", "item_index": item_idx, "voice": voice})
                item_idx += 1

    if not beats:
        beats.append({
            "kind": "narration",
            "item_index": None,
            "voice": _strip_markdown(scene.get("narration") or heading or "Let us continue."),
        })
    return beats


def _render_scene_html(
    scene: dict[str, Any],
    index: int,
    start: float,
    duration: float,
    beat_timings: list[dict[str, Any]],
    theme: dict[str, str],
    is_last_in_module: bool = True,
    lesson_variant: int = 0,
    module_tex: str = "tex-clean",
) -> tuple[str, dict[str, Any]]:
    accent = theme["accent"]
    secondary = theme["secondary"]
    tpl = str(scene.get("template") or "checklist").strip().lower()
    heading_colors = [accent, PILL_YELLOW, SKY, PURPLE, CORAL]
    hl_color = heading_colors[index % len(heading_colors)]
    heading_html = _render_highlighted_heading(
        scene.get("heading") or f"Part {index + 1}",
        scene.get("highlight_word"),
        hl_color,
    )
    heading_plain = _esc(scene.get("heading") or f"Part {index + 1}")
    raw_token_label = str(scene.get("token_label") or "").strip()
    if not is_last_in_module and re.search(r"\bmodule\b.*\bcomplete\b", raw_token_label, re.IGNORECASE):
        raw_token_label = "Lesson Recap"
    token_label = _esc(raw_token_label)
    note = _esc(scene.get("note") or "")
    extra_meta: dict[str, Any] = {}

    if tpl == "hook_title":
        badge = _esc(scene.get("badge") or "EduSkills Lesson")
        subheading = _esc(scene.get("subheading") or "")
        hero_style = int(lesson_variant or 0) % 3
        sub_html = f'<p class="be-hero-sub">{subheading}</p>' if subheading else ""
        if hero_style == 1:
            body_html = f"""
        <div class="be-hero-centered anim-intro">
          <div class="be-hero-ring"></div>
          <div class="be-hero-pill">{badge}</div>
          <h1 class="be-hero-title be-hero-title-center">{heading_html}</h1>
          <div class="be-hero-bar be-hero-bar-center"></div>
          {sub_html}
        </div>
        """
        elif hero_style == 2:
            body_html = f"""
        <div class="be-hero-editorial anim-intro">
          <div class="be-hero-copy be-hero-copy-ed">
            <div class="be-hero-kicker">{badge}</div>
            <h1 class="be-hero-title">{heading_html}</h1>
            <div class="be-hero-bar"></div>
            {sub_html}
          </div>
          <div class="be-hero-ghost-num">{index + 1:02d}</div>
        </div>
        """
        else:
            body_html = f"""
        <div class="be-hero-wrap anim-intro">
          <div class="be-hero-num">{index + 1:02d}</div>
          <div class="be-hero-copy">
            <div class="be-hero-kicker">{badge}</div>
            <h1 class="be-hero-title">{heading_html}</h1>
            <div class="be-hero-bar"></div>
            {sub_html}
          </div>
        </div>
        """

    elif tpl == "segmented_value":
        seg_label = _esc(scene.get("label") or "")
        raw_segments = [str(x).strip() for x in (scene.get("segments") or [])[:5] if str(x).strip()]
        is_text_seg = any(len(x) > 5 for x in raw_segments)
        segments = [_esc(x) for x in raw_segments]
        sep = _esc(scene.get("separator") or ".")
        caption = _esc(scene.get("caption") or "")
        box_cls = "seg-box seg-box-text anim-card" if is_text_seg else "seg-box anim-card"
        row_cls = "seg-row seg-row-nowrap"
        seg_parts = []
        for si, seg in enumerate(segments):
            seg_parts.append(f'<div class="{box_cls}">{seg}</div>')
            if si < len(segments) - 1:
                seg_parts.append(f'<div class="seg-sep anim-intro">{sep}</div>')
        body_html = f"""
        <div class="heading-wrap anim-head">
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="seg-stage">
          {f'<div class="seg-label anim-intro">{seg_label}</div>' if seg_label else ''}
          <div class="{row_cls}">{''.join(seg_parts)}</div>
          {f'<div class="seg-caption anim-intro">{caption}</div>' if caption else ''}
        </div>
        """

    elif tpl == "analogy_list":
        card_title = _esc(scene.get("card_title") or "Contacts")
        raw_items = [x for x in (scene.get("items") or [])[:4] if isinstance(x, dict)]
        rows_html = []
        for i, it in enumerate(raw_items):
            badge = _esc(it.get("badge") or (str(it.get("title") or "?")[:1].upper()))
            title = _esc(it.get("title") or it.get("text") or "")
            sub = _esc(it.get("sub") or "")
            kind = str(it.get("kind") or ("analogy" if i < 2 else "tech")).lower()
            b_bg = PURPLE if kind == "analogy" else PILL_YELLOW
            rows_html.append(
                f'<div id="s{index}-item-{i}" class="an-row anim-item" data-accent="{b_bg}">'
                f'  <span class="an-avatar" style="background:{b_bg};color:#0B1222">{badge}</span>'
                f'  <div class="an-text">'
                f'    <div class="an-title">{title}</div>'
                f'    {f"<div class=\'an-sub\'>{sub}</div>" if sub else ""}'
                f'  </div>'
                f'</div>'
            )
        body_html = f"""
        <div class="heading-wrap anim-head">
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="an-stage">
          <div class="an-card anim-card">
            <div class="an-card-title">{card_title}</div>
            <div class="an-rows">{''.join(rows_html)}</div>
          </div>
        </div>
        """

    elif tpl == "step_ladder":
        raw_items = [x for x in (scene.get("items") or [])[:4] if isinstance(x, dict)]
        ladder_rows = []
        for i, it in enumerate(raw_items):
            q = _esc(it.get("question") or it.get("text") or "")
            cmd = _strip_markdown_keep_hash(it.get("command") or it.get("code") or "")
            prefix_html = '<span class="lad-p">$</span> ' if (cmd and _looks_like_cli(cmd)) else ""
            cmd_html = (
                f'<div class="lad-cmd">{prefix_html}{html.escape(cmd)}</div>'
                if cmd
                else ""
            )
            ladder_rows.append(
                f'<div class="lad-row">'
                f'  <div class="lad-num-col">'
                f'    <span id="s{index}-lnum-{i}" class="lad-num">{i + 1}</span>'
                f'    {"<span class=\'lad-line\'></span>" if i < len(raw_items) - 1 else ""}'
                f'  </div>'
                f'  <div id="s{index}-item-{i}" class="lad-card anim-item" data-accent="{PILL_YELLOW}">'
                f'    <div class="lad-q">{q}</div>'
                f'    {cmd_html}'
                f'  </div>'
                f'</div>'
            )
        body_html = f"""
        <div class="heading-wrap anim-head">
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="lad-list">{''.join(ladder_rows)}</div>
        """

    elif tpl == "spotlight_grid":
        raw_cards = [x for x in (scene.get("items") or [])[:4]]
        card_accents = [MINT, SKY, PILL_YELLOW, PURPLE]
        cards = []
        for i, raw in enumerate(raw_cards):
            label, _, icon_name, tag = _extract_item(raw)
            if not (label or tag):
                continue
            c = card_accents[i % len(card_accents)]
            tag_text = _esc(tag or f"0{i + 1}")
            code_snip = ""
            out_snip = ""
            if isinstance(raw, dict):
                code_snip = _strip_markdown_keep_hash(raw.get("code") or "")
                out_snip = _strip_markdown_keep_hash(raw.get("output") or "")
            mini_html = ""
            if code_snip or out_snip:
                mini_prefix = '<span class="mini-p">$</span> ' if (code_snip and _looks_like_cli(code_snip)) else ""
                c_line = f'<div class="mini-cmd">{mini_prefix}{html.escape(code_snip)}</div>' if code_snip else ""
                o_line = f'<div class="mini-out">{html.escape(out_snip)}</div>' if out_snip else ""
                mini_html = f'<div class="spot-mini">{c_line}{o_line}</div>'
            cards.append(
                f'<div id="s{index}-item-{i}" class="spot-card anim-spot" data-accent="{c}">'
                f'  <div class="spot-top">'
                f'    <span class="spot-tag" style="background:{c};color:#0B1222">{tag_text}</span>'
                f'    <div class="spot-icon" style="color:{c}">{_icon_svg(icon_name, c, 32)}</div>'
                f'  </div>'
                f'  <div class="spot-desc">{_esc(label)}</div>'
                f'  {mini_html}'
                f'</div>'
            )
        body_html = f"""
        <div class="heading-wrap anim-head">
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="spot-grid">{''.join(cards)}</div>
        """

    elif tpl == "branch_redirect":
        src_label = _esc(scene.get("source_label") or "Request")
        pill_text = token_label or _esc("example.local")
        n_title = _esc(scene.get("normal_title") or "Usual path")
        n_sub = _esc(scene.get("normal_sub") or "Standard destination")
        n_icon = _guess_icon(n_title, scene.get("normal_icon"))
        a_title = _esc(scene.get("alt_title") or "Custom choice")
        a_sub = _esc(scene.get("alt_sub") or "Redirected destination")
        a_icon = _guess_icon(a_title, scene.get("alt_icon"))
        body_html = f"""
        <div class="heading-wrap anim-head">
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="branch-stage">
          <div class="branch-left anim-card">
            <div class="sticker-badge">{_icon_svg(_guess_icon(src_label, "laptop"), SKY, 34)}</div>
            <div class="branch-src-label">{src_label}</div>
            <div class="token-pill branch-pill"><span class="tp-dot"></span>{pill_text}</div>
          </div>
          <svg class="branch-svg" viewBox="0 0 320 260" fill="none">
            <path id="s{index}-path-0" class="branch-path" d="M 8 130 C 130 130, 190 55, 312 55" stroke="{MINT}" stroke-width="3.5" stroke-linecap="round"/>
            <path id="s{index}-path-1" class="branch-path" d="M 8 130 C 130 130, 190 205, 312 205" stroke="{CORAL}" stroke-width="3.5" stroke-linecap="round"/>
            <polygon id="s{index}-head-0" points="302,48 316,55 302,62" fill="{MINT}"/>
            <polygon id="s{index}-head-1" points="302,198 316,205 302,212" fill="{CORAL}"/>
          </svg>
          <div class="branch-right">
            <div id="s{index}-item-0" class="branch-card branch-normal anim-spot" data-accent="{MINT}">
              <div class="branch-icon" style="color:{MINT}">{_icon_svg(n_icon, MINT, 28)}</div>
              <div>
                <div class="branch-title">{n_title}</div>
                <div class="branch-sub">{n_sub}</div>
              </div>
            </div>
            <div id="s{index}-item-1" class="branch-card branch-alt anim-spot" data-accent="{CORAL}">
              <div class="branch-icon" style="color:{CORAL}">{_icon_svg(a_icon, CORAL, 28)}</div>
              <div>
                <div class="branch-title">{a_title}</div>
                <div class="branch-sub">{a_sub}</div>
              </div>
            </div>
          </div>
        </div>
        """

    elif tpl == "metric_ring":
        card_title = _esc(scene.get("card_title") or "Cached value")
        val_text = _esc(scene.get("value_text") or "")
        meta_label = _esc(scene.get("meta_label") or "")
        try:
            ring_num = int(scene.get("ring_number") or 120)
        except (TypeError, ValueError):
            ring_num = 120
        try:
            ring_max = max(1, int(scene.get("ring_max") or max(100, ring_num)))
        except (TypeError, ValueError):
            ring_max = 100
        ring_unit = _esc(scene.get("ring_unit") or "units")
        ring_dir = str(scene.get("ring_direction") or "down").strip().lower()
        analogy_label = _esc(scene.get("analogy_label") or "Best before")
        analogy_sub = _esc(scene.get("analogy_sub") or "Refresh after it expires")
        analogy_icon = _guess_icon(analogy_label, scene.get("analogy_icon") or "timer")
        pct = max(0.08, min(1.0, ring_num / ring_max))
        circ = 2 * 3.14159 * 66
        target_offset = round(circ * (1.0 - pct), 2)
        extra_meta = {
            "ring_num": ring_num,
            "ring_max": ring_max,
            "ring_dir": ring_dir,
            "ring_circ": round(circ, 2),
            "ring_target_offset": target_offset,
        }
        body_html = f"""
        <div class="heading-wrap anim-head">
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="metric-stage">
          <div class="metric-card anim-card">
            <div class="metric-left">
              <div class="metric-kicker">{card_title}</div>
              {f'<div class="metric-token">{token_label}</div>' if token_label else ''}
              {f'<div class="metric-value">{val_text}</div>' if val_text else ''}
              {f'<div class="metric-meta">{meta_label}</div>' if meta_label else ''}
            </div>
            <div class="metric-ring-wrap">
              <svg width="164" height="164" viewBox="0 0 164 164">
                <circle cx="82" cy="82" r="66" stroke="rgba(148,163,184,0.18)" stroke-width="11" fill="none"/>
                <circle id="s{index}-ring" cx="82" cy="82" r="66" stroke="{PURPLE}" stroke-width="11"
                        stroke-linecap="round" fill="none"
                        stroke-dasharray="{circ:.2f}" stroke-dashoffset="{circ:.2f}"
                        transform="rotate(-90 82 82)"/>
              </svg>
              <div class="ring-center">
                <div id="s{index}-ring-num" class="ring-num">{ring_num}</div>
                <div class="ring-unit">{ring_unit}</div>
              </div>
            </div>
          </div>
          <div class="analogy-side anim-card">
            <div class="sticker-badge sticker-xl">{_icon_svg(analogy_icon, SKY, 54)}</div>
            <div class="analogy-title">{analogy_label}</div>
            <div class="analogy-sub">{analogy_sub}</div>
          </div>
        </div>
        """

    elif tpl == "terminal":
        raw_lines = [x for x in (scene.get("lines") or [])[:5]]
        lines_html = []
        term_lines_meta: list[str] = []
        flag_pill_raw = str(scene.get("flag_pill") or "").strip()
        term_title_raw, term_prompt_str = _classify_snippet_window(raw_lines, flag_pill_raw, theme)
        term_title_str = _esc(term_title_raw)
        for i, raw in enumerate(raw_lines):
            label, _, _, _ = _extract_item(raw, keep_hash=True)
            if not label:
                continue
            output_str = str(raw.get("output") or "").strip() if isinstance(raw, dict) else ""
            if " #" in label:
                cmd_part, cmt_part = label.split(" #", 1)
                term_lines_meta.append(label)
                rendered_text = f'{html.escape(cmd_part)} <span class="term-cmt">#{html.escape(cmt_part)}</span>'
            else:
                term_lines_meta.append(label)
                rendered_text = html.escape(label)
            p_html = f'<span class="term-prompt">{html.escape(term_prompt_str)}</span>' if term_prompt_str else ""
            out_html = (
                f'<div class="term-output">{html.escape(output_str)}</div>'
                if output_str
                else ""
            )
            lines_html.append(
                f'<div id="s{index}-item-{i}" class="term-entry anim-item">'
                f'<div class="term-line">'
                f'{p_html}'
                f'<span class="term-text-wrap"><span class="term-text" data-raw="{html.escape(label)}">{rendered_text}</span>'
                f'<span class="term-cursor"></span></span>'
                f'</div>'
                f'{out_html}'
                f'</div>'
            )
        hl_idx = scene.get("highlight_line")
        try:
            hl_idx_int = int(hl_idx) if hl_idx is not None else -1
        except (TypeError, ValueError):
            hl_idx_int = -1
        flag_pill_text = _esc(scene.get("flag_pill") or "")
        flag_pill_html = (
            f'<div id="s{index}-flag-pill" class="flag-pill anim-intro"><span class="fp-dot"></span>{flag_pill_text}</div>'
            if flag_pill_text
            else ""
        )
        extra_meta = {"term_lines": term_lines_meta, "highlight_line": hl_idx_int}
        body_html = f"""
        <div class="heading-wrap anim-head">
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="term-window anim-card">
          <div class="term-bar">
            <span class="dot red"></span><span class="dot yellow"></span><span class="dot green"></span>
            <span class="term-title">{term_title_str}</span>
          </div>
          <div class="term-body">{''.join(lines_html)}</div>
        </div>
        {flag_pill_html}
        """

    elif tpl in ("flow_diagram", "recap"):
        src = scene.get("steps") if tpl == "flow_diagram" else scene.get("items")
        max_nodes = 6 if tpl == "recap" else 4
        raw_nodes = [x for x in (src or [])[:max_nodes]]
        steps = []
        for raw in raw_nodes:
            label, voice, icon_name, sub = _extract_item(raw)
            if not label:
                continue
            reply = _esc(raw.get("reply") or "") if isinstance(raw, dict) else ""
            steps.append((label, voice, icon_name, sub, reply))
        pill_text = token_label or _esc("flow")
        wrap_two_rows = len(steps) > 4
        nodes = []
        for si, (label, _, icon_name, sub, reply) in enumerate(steps):
            sub_html = f'<div class="flow-sub">{_esc(sub)}</div>' if sub else ""
            reply_html = f'<div class="flow-reply">{reply}</div>' if reply else ""
            nodes.append(
                f'<div id="s{index}-item-{si}" class="flow-node{" flow-node-sm" if wrap_two_rows else ""} anim-item" data-accent="{accent}">'
                f'  <div class="flow-icon-box">{_icon_svg(icon_name, accent, 26)}</div>'
                f'  <div class="flow-label">{_esc(label)}</div>'
                f'  {sub_html}'
                f'  {reply_html}'
                f'</div>'
            )
            if not wrap_two_rows and si < len(steps) - 1:
                nodes.append(
                    f'<div id="s{index}-arrow-{si}" class="flow-arrow">'
                    f'<svg width="42" height="22" viewBox="0 0 42 22" fill="none">'
                    f'<line x1="2" y1="11" x2="34" y2="11" stroke="{secondary}" stroke-width="3" stroke-dasharray="5 4" stroke-linecap="round"/>'
                    f'<path d="M27 4L36 11L27 18" stroke="{secondary}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>'
                    f'</svg></div>'
                )
        recap_pack = int(lesson_variant or 0) % 3 if tpl == "recap" else 0
        kicker_html = '<div class="pill recap-kicker anim-intro">Key Takeaways</div>' if tpl == "recap" else ""
        if tpl == "recap" and recap_pack == 1:
            tl_rows = []
            for si, (label, _, icon_name, sub, _) in enumerate(steps):
                sub_html = f'<div class="rt-sub">{_esc(sub)}</div>' if sub else ""
                conn_html = '<span class="rt-line"></span>' if si < len(steps) - 1 else ""
                tl_rows.append(
                    f'<div class="rt-row">'
                    f'  <div class="rt-rail"><span class="rt-dot">{si + 1}</span>{conn_html}</div>'
                    f'  <div id="s{index}-item-{si}" class="rt-card anim-item" data-accent="{accent}">'
                    f'    <div class="rt-icon">{_icon_svg(icon_name, accent, 22)}</div>'
                    f'    <div class="rt-copy"><div class="rt-title">{_esc(label)}</div>{sub_html}</div>'
                    f'  </div>'
                    f'</div>'
                )
            extra_meta = {"node_count": len(steps), "has_token": False, "recap_style": "timeline"}
            body_html = f"""
        <div class="heading-wrap anim-head">
          {kicker_html}
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="recap-timeline">{''.join(tl_rows)}</div>
        """
        elif tpl == "recap" and recap_pack == 2:
            g_cards = []
            for si, (label, _, icon_name, sub, _) in enumerate(steps):
                sub_html = f'<div class="rg-sub">{_esc(sub)}</div>' if sub else ""
                g_cards.append(
                    f'<div id="s{index}-item-{si}" class="rg-card anim-item" data-accent="{secondary if si % 2 else accent}">'
                    f'  <div class="rg-top">'
                    f'    <span class="rg-idx">0{si + 1}</span>'
                    f'    <div class="rg-icon">{_icon_svg(icon_name, secondary if si % 2 else accent, 24)}</div>'
                    f'  </div>'
                    f'  <div class="rg-title">{_esc(label)}</div>'
                    f'  {sub_html}'
                    f'</div>'
                )
            extra_meta = {"node_count": len(steps), "has_token": False, "recap_style": "grid"}
            body_html = f"""
        <div class="heading-wrap anim-head">
          {kicker_html}
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="recap-grid-3">{''.join(g_cards)}</div>
        """
        else:
            extra_meta = {"node_count": len(steps), "has_token": not wrap_two_rows, "two_row": wrap_two_rows}
            token_html = (
                f'<div id="s{index}-token" class="token-pill floating-token"><span class="tp-dot"></span>{pill_text}</div>'
                if not wrap_two_rows
                else ""
            )
            row_cls = "flow-row flow-row-wrap" if wrap_two_rows else "flow-row"
            body_html = f"""
        <div class="heading-wrap anim-head">
          {kicker_html}
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="flow-stage">
          {token_html}
          <div class="{row_cls}">{''.join(nodes)}</div>
        </div>
        """

    elif tpl == "comparison":
        left_raw = str(scene.get("left_title") or "Avoid")
        right_raw = str(scene.get("right_title") or "Best Practice")
        left_title = _esc(left_raw)
        right_title = _esc(right_raw)
        left_rows = [r for r in (_extract_item(x) for x in (scene.get("left_items") or [])[:3]) if r[0]]
        right_rows = [r for r in (_extract_item(x) for x in (scene.get("right_items") or [])[:3]) if r[0]]

        def _is_risky_side(text: str) -> bool:
            t = text.lower()
            risky_kw = (
                "anomal", "avoid", "risk", "bad", "wrong", "attack", "danger",
                "mistake", "exfil", "breach", "untrusted", "legacy", "weak",
                "threat", "vulnerab", "issue", "problem", "error", "fail",
                "insecure", "unsafe", "before", "compromis", "malicious",
            )
            return any(k in t for k in risky_kw)

        def _is_safe_side(text: str) -> bool:
            t = text.lower()
            safe_kw = (
                "normal", "safe", "secure", "best", "good", "right", "recommended",
                "valid", "trusted", "allowed", "fixed", "after", "healthy", "clean",
                "protected", "verified", "standard", "expected", "proper",
            )
            return any(k in t for k in safe_kw)

        # Semantic color assignment: safe/normal = green (MINT), risky/anomalous = red (CORAL)
        left_risky = _is_risky_side(left_raw)
        right_risky = _is_risky_side(right_raw)
        left_safe = _is_safe_side(left_raw)
        right_safe = _is_safe_side(right_raw)
        if (left_safe and not right_safe) or (right_risky and not left_risky):
            left_color, right_color = MINT, CORAL
            left_bg, right_bg = "rgba(52, 211, 153, 0.18)", "rgba(244, 63, 94, 0.18)"
        else:
            left_color, right_color = CORAL, MINT
            left_bg, right_bg = "rgba(244, 63, 94, 0.18)", "rgba(52, 211, 153, 0.18)"

        li_idx = 0
        left_html = []
        for label, _, icon_name, _ in left_rows:
            left_html.append(
                f'<li id="s{index}-item-{li_idx}" class="cmp-li cmp-left-li anim-item">'
                f'<span class="li-icon" style="background:{left_bg}">{_icon_svg(icon_name, left_color, 20)}</span>'
                f'<span>{_esc(label)}</span></li>'
            )
            li_idx += 1
        right_html = []
        for label, _, icon_name, _ in right_rows:
            right_html.append(
                f'<li id="s{index}-item-{li_idx}" class="cmp-li cmp-right-li anim-item">'
                f'<span class="li-icon" style="background:{right_bg}">{_icon_svg(icon_name, right_color, 20)}</span>'
                f'<span>{_esc(label)}</span></li>'
            )
            li_idx += 1
        body_html = f"""
        <div class="heading-wrap anim-head">
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="compare-grid">
          <div class="compare-card compare-left anim-card" style="border-top: 5px solid {left_color}">
            <h3>{left_title}</h3>
            <ul>{''.join(left_html)}</ul>
          </div>
          <div class="compare-card compare-right anim-card" style="border-top: 5px solid {right_color}">
            <h3>{right_title}</h3>
            <ul>{''.join(right_html)}</ul>
          </div>
        </div>
        """

    elif tpl == "callout":
        highlight = _esc(scene.get("highlight") or heading_plain)
        body = _esc(scene.get("body") or "")
        body_html = f"""
        <div class="callout-wrap">
          <div class="callout-kicker anim-intro">
            <div class="sticker-badge sticker-sm">{_icon_svg(_guess_icon(heading_plain), accent, 24)}</div>
            <span>{heading_html}</span>
          </div>
          <div class="callout-big anim-intro">{highlight}</div>
          <div class="callout-accent-bar anim-callout-bar" style="background: linear-gradient(90deg, {accent}, {secondary})"></div>
          <p class="callout-body anim-intro">{body}</p>
        </div>
        """

    else:  # checklist
        rows = [r for r in (_extract_item(x) for x in (scene.get("items") or [])[:5]) if r[0]]
        items_html = "".join(
            f'<div id="s{index}-item-{i}" class="check-card anim-item">'
            f'<span class="check-icon">{_icon_svg(icon_name, accent, 22)}</span>'
            f'<span>{_esc(label)}</span></div>'
            for i, (label, _, icon_name, _) in enumerate(rows)
        )
        body_html = f"""
        <div class="heading-wrap anim-head">
          <h2 class="scene-heading">{heading_html}</h2>
        </div>
        <div class="check-list">{items_html}</div>
        """

    footnote_html = f'<div class="scene-footnote">{note}</div>' if note else ""
    # Minimal Breakeven-style top-left chapter badge (skip on Scene 0 opening hero)
    chip_raw = html.unescape(heading_plain)
    short_chip_text = _esc(chip_raw[:38] + ("…" if len(chip_raw) > 38 else ""))
    chapter_chip_html = (
        f'<div class="chapter-chip"><span class="chapter-num">{index + 1:02d}</span><span class="chapter-label">{short_chip_text}</span></div>'
        if index > 0 and short_chip_text
        else ""
    )
    # Minimal bottom-center 2-4 word anchor pill (NOT subtitles)
    anchor_raw = (scene.get("token_label") or scene.get("highlight_word") or "").strip()
    if not is_last_in_module and re.search(r"\bmodule\b.*\bcomplete\b", anchor_raw, re.IGNORECASE):
        anchor_raw = "Lesson Recap"
    anchor_words = " ".join(anchor_raw.split()[:4]).upper()
    anchor_html = (
        f'<div class="anchor-pill">{_esc(anchor_words)}</div>'
        if index > 0 and anchor_words and not note
        else ""
    )

    html_block = f"""
    <section
      id="scene-{index}"
      class="clip scene {module_tex}"
      data-scene-index="{index}"
      data-start="{start:.3f}"
      data-duration="{duration:.3f}"
      data-track-index="1"
    >
      {chapter_chip_html}
      <div class="brand-mark">EduSkills</div>
      <div class="scene-inner">
        {body_html}
      </div>
      {anchor_html}
      {footnote_html}
    </section>
    """
    meta = {
        "id": f"scene-{index}",
        "index": index,
        "start": round(start, 3),
        "duration": round(duration, 3),
        "template": tpl,
        "beats": beat_timings,
        **extra_meta,
    }
    return html_block, meta


def build_hyperframes_html(
    *,
    course_title: str,
    lesson_title: str,
    scenes: list[dict[str, Any]],
    scene_durations: list[float],
    all_beat_timings: list[list[dict[str, Any]]],
    audio_filename: str,
    width: int = 1280,
    height: int = 720,
    bespoke_scenes: list[dict[str, str] | None] | None = None,
    intro_duration: float = 0.0,
    outro_duration: float = 0.0,
    next_lesson_title: str | None = None,
    outro_takeaway: str | None = None,
    lesson_variant: int = 0,
    is_last_in_module: bool = True,
    module_index: int = 0,
) -> str:
    """Build a polished dark motion-graphics HyperFrames video supporting BOTH bespoke AI-written
    scenes (unique HTML/SVG/GSAP per scene), reusable EduSkills intro/outro bumpers,
    and graceful per-scene fallback templates."""
    theme = dict(_pick_theme(course_title, lesson_title))
    mod_pal = _MODULE_PALETTES[int(module_index or 0) % len(_MODULE_PALETTES)]
    theme["accent"] = mod_pal["accent"]
    theme["secondary"] = mod_pal["secondary"]
    accent = mod_pal["accent"]
    accent_soft = theme["accent_soft"]
    secondary = mod_pal["secondary"]
    mod_g1 = mod_pal["g1"]
    mod_g2 = mod_pal["g2"]
    mod_base = mod_pal["base"]
    mod_tex = mod_pal["tex"]
    orb2 = theme["orb2"]
    bg1 = theme["bg1"]
    bg2 = theme["bg2"]
    bg3 = theme["bg3"]

    intro_dur = max(0.0, float(intro_duration or 0.0))
    outro_dur = max(0.0, float(outro_duration or 0.0))
    cursor = intro_dur
    sections: list[str] = []
    scene_meta: list[dict[str, Any]] = []
    bespoke_css_blocks: list[str] = []
    bespoke_js_map: dict[int, str] = {}

    if intro_dur > 0:
        sections.append(f"""
    <section
      id="intro-bumper"
      class="clip bumper-scene"
      data-start="0.000"
      data-duration="{intro_dur:.3f}"
      data-track-index="1"
    >
      <div class="bumper-glow"></div>
      <div class="bumper-inner">
        <div class="bumper-mark">
          <svg width="64" height="64" viewBox="0 0 64 64" fill="none" aria-hidden="true">
            <polygon points="32,4 58,19 58,45 32,60 6,45 6,19" stroke="{accent}" stroke-width="3.5" fill="{accent}1A"/>
            <path d="M22 33L29 40L43 24" stroke="#FFFFFF" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
        </div>
        <div class="bumper-brand">EDUSKILLS</div>
        <div class="bumper-line"></div>
        <div class="bumper-sub">{_esc(lesson_title)}</div>
      </div>
    </section>
""")

    for idx, scene in enumerate(scenes):
        dur = max(1.5, float(scene_durations[idx]))
        custom = bespoke_scenes[idx] if (bespoke_scenes and idx < len(bespoke_scenes)) else None
        if custom and custom.get("html") and custom.get("gsap_js"):
            tex_cls = ("tex-dots", "tex-grid", "tex-slash")[idx % 3]
            block = f"""
    <section
      id="scene-{idx}"
      class="clip scene bespoke-scene"
      data-scene-index="{idx}"
      data-start="{cursor:.3f}"
      data-duration="{dur:.3f}"
      data-track-index="1"
    >
      <div class="brand-mark">EduSkills</div>
      <div class="bespoke-stage">
        {custom["html"]}
      </div>
    </section>
    """
            meta = {
                "id": f"scene-{idx}",
                "index": idx,
                "start": round(cursor, 3),
                "duration": round(dur, 3),
                "template": "bespoke",
                "beats": all_beat_timings[idx],
            }
            if custom.get("css"):
                bespoke_css_blocks.append(custom["css"])
            bespoke_js_map[idx] = custom["gsap_js"]
        else:
            block, meta = _render_scene_html(
                scene,
                idx,
                cursor,
                dur,
                all_beat_timings[idx],
                theme,
                is_last_in_module=is_last_in_module,
                lesson_variant=lesson_variant,
                module_tex=mod_tex,
            )
        sections.append(block)
        scene_meta.append(meta)
        cursor += dur

    outro_start = cursor
    if outro_dur > 0:
        next_html = (
            f'<div class="outro-next"><span class="outro-next-label">UP NEXT</span> {_esc(next_lesson_title)}</div>'
            if (next_lesson_title and next_lesson_title.strip())
            else f'<div class="outro-next">{_esc(course_title)}</div>'
        )
        takeaway_html = (
            f'<div class="outro-takeaway">{_esc(outro_takeaway.strip())}</div>'
            if (outro_takeaway and outro_takeaway.strip())
            else ""
        )
        sections.append(f"""
    <section
      id="outro-bumper"
      class="clip bumper-scene"
      data-start="{outro_start:.3f}"
      data-duration="{outro_dur:.3f}"
      data-track-index="1"
    >
      <div class="bumper-glow bumper-glow-outro"></div>
      <div class="bumper-inner">
        <div class="bumper-kicker">LESSON COMPLETE</div>
        <div class="bumper-brand outro-brand">EDUSKILLS</div>
        <div class="bumper-line"></div>
        {takeaway_html}
        {next_html}
      </div>
    </section>
""")
        cursor += outro_dur

    bespoke_css_extra = "\n".join(bespoke_css_blocks)
    bespoke_js_cases = "\n".join(
        f"        if (s.index === {i}) {{ try {{ const beats = s.beats || []; const bt = (bi) => (beats[bi] ? beats[bi].start : Math.min(t0 + dur - 0.4, t0 + 0.25 + bi * 2.2)); const bd = (bi) => (beats[bi] ? beats[bi].duration : 2.0); {js} }} catch (err) {{ console.error('bespoke scene {i} err', err); }} ensureBespokeVisible(); return; }}"
        for i, js in bespoke_js_map.items()
    )

    total_duration = cursor
    meta_json = json.dumps(scene_meta)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width={width}, height={height}" />
  <title>{_esc(lesson_title)}</title>
  <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: {width}px;
      height: {height}px;
      overflow: hidden;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, Arial, sans-serif;
      background: {BG_DEEP};
      color: {TEXT_WHITE};
    }}
    #root {{ position: relative; width: {width}px; height: {height}px; overflow: hidden; }}
    .scene {{
      position: absolute;
      inset: 0;
      display: flex;
      flex-direction: column;
      justify-content: center;
      padding: 82px 72px 78px;
      overflow: hidden;
      background:
        radial-gradient(circle at 18% 82%, {mod_g1} 0%, transparent 52%),
        radial-gradient(circle at 84% 26%, {mod_g2} 0%, transparent 50%),
        {mod_base};
      color: {TEXT_WHITE};
    }}
    .scene.tex-dots::before,
    .scene.tex-grid::before,
    .scene.tex-mesh::before {{
      content: "";
      position: absolute;
      inset: 0;
      pointer-events: none;
      opacity: 0.28;
      z-index: 0;
    }}
    .scene.tex-dots::before {{
      background-image: radial-gradient(rgba(255, 255, 255, 0.22) 1px, transparent 1px);
      background-size: 28px 28px;
    }}
    .scene.tex-grid::before {{
      background-image:
        linear-gradient(rgba(255, 255, 255, 0.08) 1px, transparent 1px),
        linear-gradient(90deg, rgba(255, 255, 255, 0.08) 1px, transparent 1px);
      background-size: 44px 44px;
    }}
    .scene.tex-mesh::before {{
      background-image: repeating-linear-gradient(
        -45deg,
        rgba(255, 255, 255, 0.05) 0,
        rgba(255, 255, 255, 0.05) 1px,
        transparent 1px,
        transparent 28px
      );
    }}
    .scene > * {{ position: relative; z-index: 1; }}
    /* Minimal Breakeven-inspired chapter chip + anchor pill */
    .chapter-chip {{
      position: absolute;
      top: 24px;
      left: 36px;
      z-index: 6;
      display: inline-flex;
      align-items: center;
      gap: 10px;
    }}
    .chapter-num {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-width: 30px;
      height: 26px;
      padding: 0 7px;
      border-radius: 7px;
      background: #38BDF8;
      color: #020B0D;
      font-size: 13px;
      font-weight: 900;
      letter-spacing: 0.02em;
    }}
    .chapter-label {{
      font-size: 15px;
      font-weight: 700;
      color: #F8FAFC;
      padding-bottom: 3px;
      border-bottom: 2px solid #34D399;
    }}
    .anchor-pill {{
      position: absolute;
      left: 50%;
      bottom: 24px;
      transform: translateX(-50%);
      z-index: 6;
      padding: 8px 20px 8px 18px;
      border-radius: 8px;
      background: rgba(6, 14, 20, 0.88);
      border: 1px solid rgba(56, 189, 248, 0.28);
      border-left: 4px solid #38BDF8;
      color: #F8FAFC;
      font-size: 14px;
      font-weight: 800;
      letter-spacing: 0.1em;
      text-transform: uppercase;
      white-space: nowrap;
      box-shadow: 0 10px 26px rgba(0, 0, 0, 0.45);
    }}
    /* Clean Chapter-style Opening Hero (01 + bold title) */
    .be-hero-wrap {{
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 36px;
      max-width: 980px;
      margin: 0 auto;
    }}
    .be-hero-num {{
      width: 136px;
      height: 136px;
      border-radius: 26px;
      background: #38BDF8;
      color: #020B0D;
      font-size: 62px;
      font-weight: 900;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      box-shadow: 0 18px 46px rgba(56, 189, 248, 0.28);
    }}
    .be-hero-copy {{ display: flex; flex-direction: column; gap: 12px; }}
    .be-hero-kicker {{
      font-size: 15px;
      font-weight: 800;
      letter-spacing: 0.16em;
      text-transform: uppercase;
      color: #38BDF8;
    }}
    .be-hero-title {{
      font-size: 54px;
      font-weight: 900;
      line-height: 1.08;
      color: #FFFFFF;
    }}
    .be-hero-title .hl-word {{ border-bottom: none; padding-bottom: 0; }}
    .be-hero-bar {{
      width: 160px;
      height: 4px;
      border-radius: 999px;
      background: #34D399;
      box-shadow: 0 0 14px rgba(52, 211, 153, 0.65);
      margin-top: 2px;
    }}
    .be-hero-sub {{
      font-size: 22px;
      font-weight: 400;
      color: #CBD5E1;
      line-height: 1.4;
      max-width: 680px;
      margin-top: 4px;
    }}
    .be-hero-centered {{
      position: relative;
      display: flex;
      flex-direction: column;
      align-items: center;
      text-align: center;
      gap: 16px;
      max-width: 920px;
      margin: 0 auto;
    }}
    .be-hero-ring {{
      position: absolute;
      width: 440px;
      height: 440px;
      border-radius: 50%;
      border: 1.5px solid {accent}33;
      box-shadow: 0 0 80px {accent}1A inset;
      pointer-events: none;
    }}
    .be-hero-pill {{
      padding: 7px 18px;
      border-radius: 999px;
      border: 1.5px solid {accent}66;
      background: {accent}18;
      color: {accent};
      font-size: 13px;
      font-weight: 800;
      letter-spacing: 0.14em;
      text-transform: uppercase;
    }}
    .be-hero-title-center {{ font-size: 56px; }}
    .be-hero-bar-center {{ margin: 4px auto 0; background: {accent}; }}
    .be-hero-editorial {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 40px;
      max-width: 1020px;
      margin: 0 auto;
      width: 100%;
    }}
    .be-hero-copy-ed {{ max-width: 720px; }}
    .be-hero-ghost-num {{
      font-size: 190px;
      font-weight: 900;
      line-height: 0.9;
      color: transparent;
      -webkit-text-stroke: 3px {accent}66;
      user-select: none;
      flex-shrink: 0;
    }}
    .bg-tex {{ position: absolute; inset: 0; pointer-events: none; opacity: 0.22; }}
    .tex-dots {{ background-image: radial-gradient(rgba(255,255,255,0.22) 1px, transparent 1px); background-size: 32px 32px; }}
    .tex-grid {{ background-image: linear-gradient(rgba(255,255,255,0.06) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.06) 1px, transparent 1px); background-size: 56px 56px; }}
    .tex-slash {{ background: linear-gradient(125deg, transparent 30%, {accent}14 50%, transparent 70%); }}
    #progress-track {{
      position: absolute;
      top: 0;
      left: 0;
      right: 0;
      height: 4px;
      background: rgba(255, 255, 255, 0.08);
      z-index: 20;
    }}
    #progress-fill {{
      height: 100%;
      width: 100%;
      background: linear-gradient(90deg, {accent}, {PILL_YELLOW});
      transform-origin: left center;
      transform: scaleX(0);
      box-shadow: 0 0 12px {accent};
    }}
    .term-text-wrap {{ display: inline-flex; align-items: center; gap: 6px; min-width: 0; flex: 1; }}
    .bg-particles {{ position: absolute; inset: 0; pointer-events: none; overflow: hidden; }}
    .pt {{ position: absolute; display: block; }}
    .bg-vignette {{
      position: absolute;
      inset: 0;
      background: radial-gradient(circle at center, transparent 42%, rgba(2, 6, 15, 0.72) 100%);
      pointer-events: none;
    }}
    .bg-orb {{ position: absolute; border-radius: 50%; pointer-events: none; opacity: 0.42; will-change: transform; }}
    .bg-orb-1 {{ width: 640px; height: 640px; right: -180px; top: -180px; background: radial-gradient(circle, {accent} 0%, transparent 70%); }}
    .bg-orb-2 {{ width: 580px; height: 580px; left: -160px; bottom: -160px; background: radial-gradient(circle, {orb2} 0%, transparent 70%); }}
    .brand-mark {{
      position: absolute;
      top: 26px;
      right: 40px;
      z-index: 4;
      font-size: 13px;
      font-weight: 700;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: rgba(203, 213, 225, 0.42);
    }}

    /* Segmented Value Breakdown ([190].[105].[176].[247]) */
    .seg-stage {{ display: flex; flex-direction: column; align-items: center; gap: 24px; margin-top: 12px; }}
    .seg-label {{ font-size: 20px; font-weight: 600; color: {TEXT_MUTED}; letter-spacing: 0.03em; }}
    .seg-row {{ display: flex; align-items: stretch; justify-content: center; gap: 14px; flex-wrap: nowrap; width: 100%; max-width: 1120px; }}
    .seg-row-nowrap {{ flex-wrap: nowrap; }}
    .seg-box {{
      min-width: 158px;
      padding: 32px 30px;
      border-radius: 20px;
      background: {CARD_BG};
      border: 2.5px solid {accent}88;
      color: {TEXT_WHITE};
      font-family: "Courier New", ui-monospace, monospace;
      font-size: 48px;
      font-weight: 900;
      text-align: center;
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: 0 18px 40px rgba(0, 0, 0, 0.45);
    }}
    .seg-box-text {{
      min-width: 0;
      flex: 1 1 0;
      max-width: 310px;
      padding: 24px 20px;
      font-size: 28px;
      line-height: 1.25;
      font-weight: 800;
      word-break: break-word;
    }}
    .seg-sep {{ display: flex; align-items: center; flex-shrink: 0; font-size: 38px; font-weight: 900; color: {accent}; }}
    .seg-caption {{ font-size: 22px; color: {TEXT_MUTED}; text-align: center; max-width: 820px; }}

    /* Analogy List (Contacts-style UI Card) */
    .an-stage {{ display: flex; justify-content: center; margin-top: 4px; }}
    .an-card {{
      width: 680px;
      background: {CARD_BG};
      border: 1.5px solid rgba(148, 163, 184, 0.25);
      border-radius: 22px;
      padding: 28px 30px;
      box-shadow: 0 22px 48px rgba(0, 0, 0, 0.48);
    }}
    .an-card-title {{ font-size: 24px; font-weight: 800; color: {TEXT_WHITE}; margin-bottom: 18px; }}
    .an-rows {{ display: flex; flex-direction: column; gap: 12px; }}
    .an-row {{
      display: flex;
      align-items: center;
      gap: 18px;
      padding: 14px 18px;
      border-radius: 14px;
      background: rgba(255, 255, 255, 0.04);
      border: 2px solid rgba(148, 163, 184, 0.16);
    }}
    .an-avatar {{
      width: 44px;
      height: 44px;
      border-radius: 50%;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 20px;
      font-weight: 900;
      flex-shrink: 0;
    }}
    .an-title {{ font-size: 21px; font-weight: 800; color: {TEXT_WHITE}; }}
    .an-sub {{ font-size: 15px; color: {TEXT_MUTED}; font-family: "Courier New", ui-monospace, monospace; margin-top: 2px; }}

    /* Step Ladder ("Check in this order") */
    .lad-list {{ display: flex; flex-direction: column; gap: 14px; margin-top: 6px; }}
    .lad-row {{ display: flex; align-items: stretch; gap: 18px; }}
    .lad-num-col {{ display: flex; flex-direction: column; align-items: center; width: 44px; flex-shrink: 0; padding-top: 14px; }}
    .lad-num {{
      width: 40px;
      height: 40px;
      border-radius: 50%;
      background: {MINT};
      color: #0B1222;
      font-size: 20px;
      font-weight: 900;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }}
    .lad-line {{ width: 3px; flex: 1; background: rgba(52, 211, 153, 0.4); margin-top: 6px; border-radius: 2px; }}
    .lad-card {{
      flex: 1;
      display: grid;
      grid-template-columns: 1.15fr 1fr;
      align-items: center;
      gap: 20px;
      padding: 16px 22px;
      border-radius: 16px;
      background: {CARD_BG};
      border: 2px solid rgba(148, 163, 184, 0.22);
      box-shadow: 0 10px 24px rgba(0, 0, 0, 0.3);
    }}
    .lad-q {{ font-size: 20px; font-weight: 700; color: {TEXT_WHITE}; }}
    .lad-cmd {{
      font-family: "Courier New", ui-monospace, monospace;
      font-size: 17px;
      color: #E2E8F0;
      background: #050914;
      border: 1px solid rgba(148, 163, 184, 0.2);
      border-radius: 10px;
      padding: 12px 16px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .lad-p {{ color: {MINT}; font-weight: 900; }}

    /* Mini terminal snippet inside spotlight_grid cards */
    .spot-mini {{
      background: #050914;
      border: 1px solid rgba(148, 163, 184, 0.2);
      border-radius: 10px;
      padding: 10px 14px;
      font-family: "Courier New", ui-monospace, monospace;
      font-size: 15px;
      line-height: 1.4;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }}
    .mini-cmd {{ color: #E2E8F0; }}
    .mini-p {{ color: {MINT}; font-weight: 800; }}
    .mini-out {{ color: {MINT}; font-weight: 700; }}

    /* Floating flag pill below terminal */
    .flag-pill {{
      align-self: center;
      display: inline-flex;
      align-items: center;
      gap: 9px;
      padding: 8px 22px;
      margin-top: 10px;
      margin-bottom: 18px;
      border-radius: 999px;
      background: {MINT};
      color: #0B1222;
      font-family: "Courier New", ui-monospace, monospace;
      font-size: 18px;
      font-weight: 900;
      box-shadow: 0 10px 26px rgba(52, 211, 153, 0.32);
    }}
    .fp-dot {{ width: 8px; height: 8px; border-radius: 50%; background: #0B1222; }}

    /* Speech-bubble reply on flow nodes + 2-row wrap for recap */
    .flow-reply {{
      margin-top: 6px;
      padding: 6px 12px;
      border-radius: 12px;
      max-width: 100%;
      line-height: 1.25;
      text-align: center;
      background: #F8FAFC;
      color: #0F172A;
      font-size: 12px;
      font-weight: 800;
    }}
    .flow-row-wrap {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 18px;
    }}
    .flow-node-sm {{ position: relative; padding: 20px 16px; }}
    .flow-node-sm:not(:last-child)::after {{
      content: "→";
      position: absolute;
      right: -15px;
      top: 50%;
      transform: translateY(-50%);
      color: {secondary};
      font-size: 18px;
      font-weight: 900;
      opacity: 0.85;
      z-index: 3;
    }}
    .flow-node-sm:nth-child(3)::after {{ content: ""; }}
    .term-line-hl {{
      background: rgba(52, 211, 153, 0.14);
      border-left: 4px solid {MINT};
    }}

    .top-chip {{
      position: absolute;
      top: 26px;
      right: 36px;
      z-index: 4;
      display: inline-flex;
      align-items: center;
      gap: 10px;
      padding: 6px 14px;
      border-radius: 999px;
      background: rgba(255,255,255,0.06);
      border: 1px solid rgba(255,255,255,0.14);
      color: #CBD5E1;
      font-size: 13px;
      font-weight: 700;
      letter-spacing: 0.04em;
    }}
    .wave-bars {{ display: flex; align-items: flex-end; gap: 3px; height: 13px; }}
    .wb {{ display: inline-block; width: 3px; height: 9px; border-radius: 3px; background: {accent}; transform-origin: bottom center; }}
    .scene-inner {{
      position: relative;
      z-index: 2;
      display: flex;
      flex-direction: column;
      justify-content: center;
      gap: 30px;
      transform-origin: center center;
    }}
    .heading-wrap {{ display: flex; flex-direction: column; gap: 10px; }}
    .scene-heading {{ font-size: 40px; font-weight: 800; color: {TEXT_WHITE}; line-height: 1.2; letter-spacing: -0.02em; }}
    .hl-word {{ border-bottom: 5px solid currentColor; padding-bottom: 2px; border-radius: 2px; }}

    /* Sticker-style die-cut icon badges */
    .sticker-badge {{
      width: 68px;
      height: 68px;
      border-radius: 20px;
      background: #17233B;
      border: 3px solid #F8FAFC;
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: 0 10px 26px rgba(0, 0, 0, 0.45);
      flex-shrink: 0;
    }}
    .sticker-lg {{ width: 76px; height: 76px; border-radius: 22px; }}
    .sticker-sm {{ width: 46px; height: 46px; border-radius: 14px; border-width: 2.5px; }}
    .sticker-xl {{ width: 112px; height: 112px; border-radius: 30px; border-width: 4px; }}

    /* Traveling yellow data pill */
    .token-pill {{
      display: inline-flex;
      align-items: center;
      gap: 9px;
      padding: 8px 18px;
      border-radius: 999px;
      background: {PILL_YELLOW};
      color: {PILL_YELLOW_TEXT};
      font-size: 16px;
      font-weight: 800;
      letter-spacing: -0.01em;
      box-shadow: 0 8px 24px rgba(250, 204, 21, 0.28);
      white-space: nowrap;
    }}
    .tp-dot {{ width: 7px; height: 7px; border-radius: 50%; background: {PILL_YELLOW_TEXT}; }}
    .floating-token {{
      position: absolute;
      top: -46px;
      left: 0;
      z-index: 6;
      opacity: 0;
    }}

    /* Hook title */
    .hero-wrap {{ max-width: 1020px; display: flex; flex-direction: column; gap: 22px; }}
    .hero-badge-row {{ display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }}
    .pill {{
      display: inline-block;
      align-self: flex-start;
      padding: 8px 18px;
      border-radius: 999px;
      background: {accent}22;
      border: 1.5px solid {accent};
      color: {accent_soft};
      font-size: 15px;
      font-weight: 700;
      letter-spacing: 0.06em;
      text-transform: uppercase;
    }}
    .recap-kicker {{ margin-bottom: 4px; }}
    /* Pack B Recap: Vertical stepped timeline */
    .recap-timeline {{
      display: flex;
      flex-direction: column;
      gap: 14px;
      max-width: 920px;
      width: 100%;
      margin: 10px auto 0;
    }}
    .rt-row {{ display: flex; align-items: stretch; gap: 18px; }}
    .rt-rail {{ display: flex; flex-direction: column; align-items: center; width: 40px; flex-shrink: 0; }}
    .rt-dot {{
      width: 34px;
      height: 34px;
      border-radius: 50%;
      background: {accent};
      color: #020B0D;
      font-size: 15px;
      font-weight: 900;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }}
    .rt-line {{ width: 2px; flex: 1; background: linear-gradient(180deg, {accent}88, {accent}22); margin-top: 4px; }}
    .rt-card {{
      flex: 1;
      display: flex;
      align-items: center;
      gap: 16px;
      padding: 15px 22px;
      border-radius: 14px;
      background: {CARD_BG};
      border: 1.5px solid rgba(148, 163, 184, 0.24);
      box-shadow: 0 12px 26px rgba(0, 0, 0, 0.35);
    }}
    .rt-icon {{
      width: 40px;
      height: 40px;
      border-radius: 10px;
      background: {accent}1F;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }}
    .rt-copy {{ display: flex; flex-direction: column; gap: 2px; }}
    .rt-title {{ font-size: 20px; font-weight: 800; color: {TEXT_WHITE}; }}
    .rt-sub {{ font-size: 15px; color: {TEXT_MUTED}; }}
    /* Pack C Recap: 3-column summary card grid */
    .recap-grid-3 {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 18px;
      max-width: 1080px;
      width: 100%;
      margin: 14px auto 0;
    }}
    .rg-card {{
      display: flex;
      flex-direction: column;
      gap: 12px;
      padding: 24px 22px;
      border-radius: 18px;
      background: {CARD_BG};
      border: 1.5px solid rgba(148, 163, 184, 0.26);
      box-shadow: 0 14px 32px rgba(0, 0, 0, 0.38);
    }}
    .rg-top {{ display: flex; align-items: center; justify-content: space-between; }}
    .rg-idx {{ font-size: 14px; font-weight: 900; letter-spacing: 0.1em; color: {accent}; }}
    .rg-icon {{
      width: 42px;
      height: 42px;
      border-radius: 12px;
      background: rgba(255, 255, 255, 0.06);
      display: flex;
      align-items: center;
      justify-content: center;
    }}
    .rg-title {{ font-size: 21px; font-weight: 800; color: {TEXT_WHITE}; line-height: 1.25; }}
    .rg-sub {{ font-size: 15px; color: {TEXT_MUTED}; line-height: 1.35; }}
    .hero-title {{ font-size: 56px; font-weight: 800; line-height: 1.16; letter-spacing: -0.025em; color: {TEXT_WHITE}; }}
    .hero-sub {{ font-size: 25px; line-height: 1.46; color: {TEXT_MUTED}; max-width: 880px; }}

    /* Spotlight 2x2 Grid */
    .spot-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 22px; }}
    .spot-card {{
      background: {CARD_BG};
      border: 2px solid rgba(148, 163, 184, 0.2);
      border-radius: 18px;
      padding: 26px 28px;
      min-height: 170px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 18px;
      box-shadow: 0 12px 30px rgba(0, 0, 0, 0.35);
      transform-origin: center center;
    }}
    .spot-top {{ display: flex; align-items: center; justify-content: space-between; }}
    .spot-tag {{
      display: inline-block;
      padding: 6px 16px;
      border-radius: 10px;
      font-size: 22px;
      font-weight: 900;
      letter-spacing: 0.01em;
    }}
    .spot-icon {{ opacity: 0.9; }}
    .spot-desc {{ font-size: 23px; font-weight: 700; color: {TEXT_WHITE}; line-height: 1.3; }}

    /* Branch Redirect (Curved Bezier Paths) */
    .branch-stage {{
      display: grid;
      grid-template-columns: 270px 1fr 360px;
      align-items: center;
      gap: 0;
      margin-top: 8px;
    }}
    .branch-left {{
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 14px;
      text-align: center;
    }}
    .branch-src-label {{ font-size: 18px; font-weight: 700; color: {TEXT_MUTED}; }}
    .branch-svg {{ width: 100%; height: 260px; overflow: visible; }}
    .branch-right {{ display: flex; flex-direction: column; gap: 38px; }}
    .branch-card {{
      display: flex;
      align-items: center;
      gap: 16px;
      padding: 22px 24px;
      border-radius: 16px;
      background: {CARD_BG};
      border: 2px solid rgba(148, 163, 184, 0.22);
      box-shadow: 0 14px 32px rgba(0, 0, 0, 0.35);
      transform-origin: left center;
    }}
    .branch-icon {{
      width: 50px;
      height: 50px;
      border-radius: 14px;
      background: rgba(255,255,255,0.06);
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }}
    .branch-title {{ font-size: 22px; font-weight: 800; color: {TEXT_WHITE}; }}
    .branch-sub {{ font-size: 15px; color: {TEXT_MUTED}; margin-top: 4px; }}

    /* Metric Ring + Analogy Sticker */
    .metric-stage {{
      display: grid;
      grid-template-columns: 1.55fr 0.9fr;
      align-items: center;
      gap: 44px;
      margin-top: 8px;
    }}
    .metric-card {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 28px;
      padding: 36px 40px;
      border-radius: 22px;
      background: {CARD_BG};
      border: 1.5px solid rgba(148, 163, 184, 0.24);
      box-shadow: 0 18px 44px rgba(0, 0, 0, 0.45);
    }}
    .metric-left {{ display: flex; flex-direction: column; gap: 14px; }}
    .metric-kicker {{ font-size: 17px; font-weight: 600; color: {TEXT_MUTED}; }}
    .metric-token {{ font-size: 32px; font-weight: 800; color: {PILL_YELLOW}; font-family: "Courier New", ui-monospace, monospace; }}
    .metric-value {{ font-size: 28px; font-weight: 800; color: {MINT}; font-family: "Courier New", ui-monospace, monospace; }}
    .metric-meta {{ font-size: 20px; font-weight: 700; color: {PURPLE}; font-family: "Courier New", ui-monospace, monospace; }}
    .metric-ring-wrap {{ position: relative; width: 164px; height: 164px; flex-shrink: 0; }}
    .ring-center {{
      position: absolute;
      inset: 0;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
    }}
    .ring-num {{ font-size: 40px; font-weight: 900; color: {PURPLE}; line-height: 1; }}
    .ring-unit {{ font-size: 15px; font-weight: 600; color: {TEXT_MUTED}; margin-top: 4px; }}
    .analogy-side {{ display: flex; flex-direction: column; align-items: center; gap: 14px; text-align: center; }}
    .analogy-title {{ font-size: 28px; font-weight: 800; color: {TEXT_WHITE}; }}
    .analogy-sub {{ font-size: 18px; color: {TEXT_MUTED}; }}

    /* Flow Diagram / Recap Journey with Hopping Pill */
    .flow-stage {{ position: relative; margin-top: 48px; }}
    .flow-row {{ display: flex; align-items: stretch; justify-content: center; gap: 10px; }}
    .flow-node {{
      flex: 1;
      background: {CARD_BG};
      border: 2px solid rgba(148, 163, 184, 0.25);
      border-radius: 18px;
      padding: 26px 18px;
      display: flex;
      flex-direction: column;
      align-items: center;
      text-align: center;
      gap: 10px;
      box-shadow: 0 14px 32px rgba(0, 0, 0, 0.35);
      transform-origin: center center;
    }}
    .flow-icon-box {{
      width: 56px;
      height: 56px;
      border-radius: 16px;
      background: {accent}1F;
      border: 1.5px solid {accent}80;
      display: flex;
      align-items: center;
      justify-content: center;
    }}
    .flow-label {{ font-size: 22px; font-weight: 800; color: {TEXT_WHITE}; line-height: 1.25; }}
    .flow-sub {{ font-size: 17px; color: {TEXT_MUTED}; }}
    .flow-arrow {{ display: flex; align-items: center; justify-content: center; flex-shrink: 0; }}

    .callout-accent-bar {{
      height: 4px;
      width: 100%;
      max-width: 560px;
      border-radius: 999px;
      margin: 14px 0 18px 0;
      transform-origin: left center;
    }}
    /* Comparison */
    .compare-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 26px; margin-top: 4px; }}
    .compare-card {{
      background: {CARD_BG};
      border: 1.5px solid rgba(148, 163, 184, 0.22);
      border-radius: 18px;
      padding: 24px 26px;
      box-shadow: 0 14px 32px rgba(0, 0, 0, 0.35);
    }}
    .compare-left {{ border-top: 5px solid {CORAL}; }}
    .compare-right {{ border-top: 5px solid {MINT}; }}
    .compare-card h3 {{ font-size: 24px; font-weight: 800; margin-bottom: 14px; color: {TEXT_WHITE}; }}
    .compare-card ul {{ list-style: none; display: flex; flex-direction: column; gap: 12px; }}
    .cmp-li {{
      display: flex;
      align-items: center;
      gap: 14px;
      font-size: 19px;
      line-height: 1.3;
      color: {TEXT_WHITE};
      padding: 11px 14px;
      border-radius: 12px;
      background: rgba(255, 255, 255, 0.05);
      border: 1.5px solid rgba(255, 255, 255, 0.12);
      transform-origin: left center;
    }}
    .li-icon {{ width: 34px; height: 34px; border-radius: 10px; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }}
    .li-icon-left {{ background: rgba(244, 63, 94, 0.18); }}
    .li-icon-right {{ background: rgba(52, 211, 153, 0.18); }}

    /* Typewriter Terminal */
    .term-window {{
      background: #050914;
      border: 1.5px solid rgba(148, 163, 184, 0.28);
      border-radius: 16px;
      overflow: hidden;
      box-shadow: 0 22px 48px rgba(0, 0, 0, 0.58);
    }}
    .term-bar {{
      display: flex;
      align-items: center;
      justify-content: flex-start;
      gap: 8px;
      padding: 12px 18px;
      background: #101A30;
      border-bottom: 1px solid rgba(148, 163, 184, 0.18);
    }}
    .dot {{ width: 12px; height: 12px; border-radius: 50%; }}
    .dot.red {{ background: #EF4444; }}
    .dot.yellow {{ background: #F59E0B; }}
    .dot.green {{ background: #10B981; }}
    .term-title {{ margin: 0 auto; font-size: 16px; font-weight: 600; color: #94A3B8; padding-right: 44px; }}
    .term-body {{ padding: 24px 30px; display: flex; flex-direction: column; gap: 14px; min-height: 220px; }}
    .term-entry {{ display: flex; flex-direction: column; gap: 6px; padding: 6px 10px; border-radius: 10px; }}
    .term-line {{
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
      font-family: "Courier New", ui-monospace, monospace;
      font-size: 23px;
      line-height: 1.38;
      color: #F8FAFC;
    }}
    .term-output {{
      font-family: "Courier New", ui-monospace, monospace;
      font-size: 19px;
      line-height: 1.35;
      color: #94A3B8;
      padding-left: 26px;
      border-left: 2px solid rgba(148, 163, 184, 0.25);
    }}
    .term-prompt {{ color: {MINT}; font-weight: 800; }}
    .term-cmt {{ color: {PILL_YELLOW}; opacity: 0.9; }}
    .term-cursor {{
      display: inline-block;
      width: 11px;
      height: 22px;
      background: #F8FAFC;
      border-radius: 1px;
      opacity: 0;
    }}

    /* Checklist */
    .check-list {{ display: flex; flex-direction: column; gap: 14px; }}
    .check-card {{
      display: flex;
      align-items: center;
      gap: 18px;
      background: {CARD_BG};
      border: 2px solid rgba(148, 163, 184, 0.22);
      border-radius: 16px;
      padding: 16px 22px;
      font-size: 22px;
      font-weight: 600;
      color: {TEXT_WHITE};
      box-shadow: 0 10px 24px rgba(0, 0, 0, 0.3);
      transform-origin: left center;
    }}
    .check-icon {{
      width: 44px;
      height: 44px;
      border-radius: 12px;
      background: {accent}20;
      border: 1.5px solid {accent};
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }}

    /* Callout */
    .callout-wrap {{ max-width: 980px; display: flex; flex-direction: column; gap: 22px; }}
    .callout-kicker {{
      display: inline-flex;
      align-items: center;
      gap: 14px;
      font-size: 24px;
      font-weight: 800;
      color: {TEXT_WHITE};
    }}
    .callout-big {{ font-size: 50px; font-weight: 800; line-height: 1.18; color: {TEXT_WHITE}; }}
    .callout-body {{ font-size: 25px; line-height: 1.46; color: {TEXT_MUTED}; }}

    .scene-footnote {{
      position: absolute;
      left: 72px;
      right: 72px;
      bottom: 20px;
      z-index: 4;
      font-size: 14px;
      text-align: center;
      color: {TEXT_DIM};
    }}
    .subtitle-dock {{
      position: absolute;
      left: 64px;
      right: 64px;
      bottom: 72px;
      z-index: 5;
      display: flex;
      justify-content: center;
      align-items: center;
      min-height: 42px;
      pointer-events: none;
    }}
    .subtitle-pill {{
      position: absolute;
      max-width: 92%;
      padding: 9px 20px;
      border-radius: 10px;
      background: rgba(5, 10, 20, 0.92);
      border: 1px solid rgba(255, 255, 255, 0.14);
      color: #F8FAFC;
      font-size: 17px;
      font-weight: 500;
      line-height: 1.32;
      text-align: center;
      box-shadow: 0 8px 22px rgba(0, 0, 0, 0.45);
      opacity: 0;
    }}
    .bespoke-stage {{
      position: absolute;
      inset: 0;
      z-index: 2;
      padding: 60px 72px 46px;
      display: flex;
      align-items: center;
      justify-content: center;
      overflow: hidden;
      box-sizing: border-box;
    }}
    /* Reusable EduSkills Intro / Outro Bumpers */
    .bumper-scene {{
      position: absolute;
      inset: 0;
      z-index: 10;
      display: flex;
      align-items: center;
      justify-content: center;
      background:
        radial-gradient(circle at 18% 82%, {mod_g1} 0%, transparent 52%),
        radial-gradient(circle at 84% 26%, {mod_g2} 0%, transparent 50%),
        {mod_base};
      overflow: hidden;
    }}
    .bumper-glow {{
      position: absolute;
      width: 520px;
      height: 520px;
      border-radius: 50%;
      background: radial-gradient(circle, {accent}2B 0%, transparent 68%);
      pointer-events: none;
    }}
    .bumper-glow-outro {{
      background: radial-gradient(circle, {accent}22 0%, transparent 68%);
    }}
    .bumper-inner {{
      position: relative;
      z-index: 2;
      display: flex;
      flex-direction: column;
      align-items: center;
      text-align: center;
      gap: 14px;
      padding: 0 72px;
    }}
    .bumper-mark {{ margin-bottom: 4px; }}
    .bumper-kicker {{
      font-size: 13px;
      font-weight: 800;
      letter-spacing: 0.22em;
      color: {accent};
      text-transform: uppercase;
    }}
    .bumper-brand {{
      font-size: 56px;
      font-weight: 900;
      letter-spacing: 0.14em;
      color: #FFFFFF;
      line-height: 1.05;
    }}
    .outro-brand {{ font-size: 46px; }}
    .bumper-line {{
      width: 120px;
      height: 3px;
      border-radius: 999px;
      background: {accent};
      box-shadow: 0 0 18px {accent}AA;
      transform-origin: center center;
    }}
    .bumper-sub {{
      max-width: 780px;
      font-size: 22px;
      font-weight: 500;
      color: #CBD5E1;
      line-height: 1.35;
      margin-top: 4px;
    }}
    .outro-next {{
      max-width: 780px;
      font-size: 20px;
      font-weight: 500;
      color: #CBD5E1;
      display: inline-flex;
      align-items: center;
      gap: 10px;
      margin-top: 6px;
    }}
    .outro-takeaway {{
      max-width: 820px;
      font-size: 21px;
      font-weight: 500;
      color: #E2E8F0;
      line-height: 1.4;
      margin-top: 4px;
    }}
    .outro-next-label {{
      font-size: 11px;
      font-weight: 800;
      letter-spacing: 0.14em;
      color: #050507;
      background: {accent};
      padding: 4px 10px;
      border-radius: 999px;
    }}
{bespoke_css_extra}
  </style>
</head>
<body>
  <div id="root" data-composition-id="main" data-start="0" data-width="{width}" data-height="{height}" data-duration="{total_duration:.3f}">
    <div id="progress-track"><div id="progress-fill"></div></div>
    <audio id="narration" src="{_esc(audio_filename)}" data-start="0" data-duration="{total_duration:.3f}" data-track-index="0"></audio>
    {''.join(sections)}
  </div>
  <script>
    (function () {{
      if (typeof gsap === "undefined") return;
      const meta = {meta_json};
      const accent = "{accent}";
      const lessonVariant = {int(lesson_variant or 0)};
      const animPack = lessonVariant % 3; // 0: Clean Slide, 1: Dynamic Wipe, 2: Focus Zoom
      const tl = gsap.timeline({{ paused: true }});

      const totalDur = {total_duration:.3f};
      const introDur = {intro_dur:.3f};
      const outroStart = {outro_start:.3f};
      const outroDur = {outro_dur:.3f};
      const progFill = document.getElementById("progress-fill");
      if (progFill && totalDur > 0) {{
        tl.fromTo(progFill, {{ scaleX: 0 }}, {{ scaleX: 1, duration: totalDur, ease: "none" }}, 0);
      }}

      // EduSkills ~2s Intro Bumper animation
      const introEl = document.getElementById("intro-bumper");
      if (introEl && introDur > 0) {{
        tl.set(introEl, {{ opacity: 1 }}, 0);
        const mark = introEl.querySelector(".bumper-mark");
        const brand = introEl.querySelector(".bumper-brand");
        const line = introEl.querySelector(".bumper-line");
        const sub = introEl.querySelector(".bumper-sub");
        if (mark) tl.fromTo(mark, {{ scale: 0.78, opacity: 0.4 }}, {{ scale: 1, opacity: 1, duration: 0.42, ease: "back.out(1.4)" }}, 0.05);
        if (brand) tl.fromTo(brand, {{ y: 14, opacity: 0.4 }}, {{ y: 0, opacity: 1, duration: 0.38, ease: "power3.out" }}, 0.14);
        if (line) tl.fromTo(line, {{ scaleX: 0 }}, {{ scaleX: 1, duration: 0.45, ease: "power2.out" }}, 0.25);
        if (sub) tl.fromTo(sub, {{ y: 10, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.35, ease: "power2.out" }}, 0.38);
        tl.to(introEl, {{ opacity: 0, duration: 0.28, ease: "power2.in", immediateRender: false }}, Math.max(0.5, introDur - 0.28));
      }}

      // EduSkills ~3s Outro Bumper animation (stays solidly visible right through the last frame!)
      const outroEl = document.getElementById("outro-bumper");
      if (outroEl && outroDur > 0) {{
        tl.set(outroEl, {{ opacity: 1 }}, outroStart);
        const obrand = outroEl.querySelector(".bumper-brand");
        const oline = outroEl.querySelector(".bumper-line");
        const onext = outroEl.querySelector(".outro-next");
        if (obrand) tl.fromTo(obrand, {{ y: 12, opacity: 0.65 }}, {{ y: 0, opacity: 1, duration: 0.35, ease: "power3.out" }}, outroStart + 0.05);
        if (oline) tl.fromTo(oline, {{ scaleX: 0 }}, {{ scaleX: 1, duration: 0.4, ease: "power2.out" }}, outroStart + 0.16);
        if (onext) tl.fromTo(onext, {{ y: 8, opacity: 0.4 }}, {{ y: 0, opacity: 1, duration: 0.35, ease: "power2.out" }}, outroStart + 0.28);
      }}

      meta.forEach((s) => {{
        const el = document.getElementById(s.id);
        if (!el) return;
        const t0 = s.start;
        const dur = s.duration;
        const tEnd = t0 + dur;
        const inner = el.querySelector(".scene-inner");

        // Varied motion preset per lesson & scene so consecutive lessons feel distinct
        const mStyle = (lessonVariant * 2 + s.index) % 4;
        const innerStart =
          mStyle === 0 ? {{ scale: 0.99, x: 0 }} :
          mStyle === 1 ? {{ scale: 1.01, x: 14 }} :
          mStyle === 2 ? {{ scale: 1.022, x: 0 }} :
                         {{ scale: 1.01, x: -14 }};
        const innerEnd =
          mStyle === 0 ? {{ scale: 1.018, x: 0 }} :
          mStyle === 1 ? {{ scale: 1.01, x: -14 }} :
          mStyle === 2 ? {{ scale: 0.994, x: 0 }} :
                         {{ scale: 1.01, x: 14 }};

        // Distinct scene transition per Animation Pack (clearly noticeable between Lesson 1, 2, 3!)
        if (s.index === 0 && introDur <= 0) {{
          tl.set(el, {{ opacity: 1 }}, 0);
        }} else if (animPack === 0) {{
          // Pack A: Crisp horizontal card-deck slide
          tl.fromTo(
            el,
            {{ opacity: 0, x: 90, scale: 0.99 }},
            {{ opacity: 1, x: 0, scale: 1, duration: 0.42, ease: "power3.out" }},
            t0
          );
        }} else if (animPack === 1) {{
          // Pack B: Dynamic horizontal curtain wipe
          tl.fromTo(
            el,
            {{ opacity: 1, clipPath: "inset(0 100% 0 0)" }},
            {{ opacity: 1, clipPath: "inset(0 0% 0 0)", duration: 0.48, ease: "power3.inOut" }},
            t0
          );
        }} else {{
          // Pack C: Focus zoom-through push
          tl.fromTo(
            el,
            {{ opacity: 0, scale: 1.12 }},
            {{ opacity: 1, scale: 1, duration: 0.44, ease: "power3.out" }},
            t0
          );
        }}
        if (dur > 1.2) {{
          const exitProps =
            animPack === 0 ? {{ opacity: 0, x: -48, duration: 0.22, ease: "power2.in", immediateRender: false }} :
            animPack === 2 ? {{ opacity: 0, scale: 0.94, duration: 0.22, ease: "power2.in", immediateRender: false }} :
                             {{ opacity: 0, duration: 0.20, ease: "power2.in", immediateRender: false }};
          tl.to(el, exitProps, Math.max(t0 + 0.35, tEnd - 0.26));
        }}

        // Gentle varied camera drift & ambient orb / particle float
        if (inner) tl.fromTo(inner, innerStart, {{ ...innerEnd, duration: dur, ease: "none" }}, t0);
        const orb1 = el.querySelector(".bg-orb-1");
        const orb2 = el.querySelector(".bg-orb-2");
        const orbDir = lessonVariant % 2 === 0 ? 1 : -1;
        if (orb1) tl.fromTo(orb1, {{ x: 0, y: 0 }}, {{ x: -60 * orbDir, y: 40 * (mStyle % 2 === 0 ? 1 : -1), duration: dur, ease: "none" }}, t0);
        if (orb2) tl.fromTo(orb2, {{ x: 0, y: 0 }}, {{ x: 52 * orbDir, y: -36 * (mStyle % 2 === 0 ? 1 : -1), duration: dur, ease: "none" }}, t0);
        el.querySelectorAll(".pt").forEach((pt, pi) => {{
          const dy = (pi % 2 === 0 ? -1 : 1) * (18 + (pi % 4) * 8);
          const dx = (pi % 3 === 0 ? 1 : -1) * (10 + (pi % 3) * 6);
          tl.fromTo(pt, {{ x: 0, y: 0 }}, {{ x: dx, y: dy, duration: dur, ease: "none" }}, t0);
        }});

        // Live voice wave bars
        el.querySelectorAll(".wb").forEach((wb, wi) => {{
          const beat = 0.3 + wi * 0.07;
          const repeats = Math.max(1, Math.floor(dur / beat));
          tl.fromTo(wb, {{ scaleY: 0.35 }}, {{ scaleY: 1.35, duration: beat, ease: "sine.inOut", repeat: repeats, yoyo: true }}, t0);
        }});

        // Bespoke AI-written custom scene animation + GUARANTEED continuous beat choreographer
        if (s.template === "bespoke") {{
          const stage = el.querySelector(".bespoke-stage");
          if (stage) {{
            // Gentle living camera push/drift (clamped so edge cards NEVER clip!)
            const driftX = (s.index % 2 === 0 ? -6 : 6);
            const driftY = (s.index % 3 === 0 ? -4 : 4);
            tl.fromTo(
              stage,
              {{ scale: 1.0, x: 0, y: 0 }},
              {{ scale: 1.018, x: driftX, y: driftY, duration: dur, ease: "none" }},
              t0
            );
          }}

          // Automatic [data-beat] spotlight choreographer (never dim headings OR wrappers containing headings!)
          const beatEls = Array.from(el.querySelectorAll("[data-beat]")).filter(
            (node) => !/^(H1|H2|H3)$/.test(node.tagName) && !node.querySelector("h1, h2, h3")
          );
          if (beatEls.length > 0 && Array.isArray(s.beats) && s.beats.length > 0) {{
            let prevBeatEls = [];
            s.beats.forEach((b, bi) => {{
              const btStart = b.start;
              const cur = beatEls.filter((node) => Number(node.getAttribute("data-beat")) === bi);
              if (cur.length === 0) return;

              if (prevBeatEls.length > 0) {{
                tl.to(
                  prevBeatEls,
                  {{ opacity: 0.72, scale: 0.99, y: 0, duration: 0.35, ease: "power2.out", immediateRender: false }},
                  btStart
                );
              }}
              tl.to(
                cur,
                {{
                  opacity: 1,
                  scale: 1.035,
                  y: -4,
                  duration: 0.42,
                  ease: "back.out(1.25)",
                  immediateRender: false,
                }},
                btStart
              );
              prevBeatEls = cur;
            }});
          }}

          // Safety guard: guarantee headings and bespoke root wrapper NEVER remain hidden or dimmed
          const ensureBespokeVisible = () => {{
            const roots = [];
            if (stage && stage.firstElementChild) roots.push(stage.firstElementChild);
            el.querySelectorAll("h1, h2, h3").forEach((h) => roots.push(h));
            if (roots.length > 0) {{
              tl.to(roots, {{ opacity: 1, duration: 0.25, ease: "power2.out", immediateRender: false }}, t0 + 0.12);
            }}
          }};

{bespoke_js_cases}
          ensureBespokeVisible();
          return;
        }}

        // Varied heading, intro & card reveals based on mStyle
        const head = el.querySelector(".anim-head");
        if (head) {{
          const hFrom =
            mStyle === 0 ? {{ opacity: 0, x: -24 }} :
            mStyle === 1 ? {{ opacity: 0, y: -18 }} :
            mStyle === 2 ? {{ opacity: 0, x: 24 }} :
                           {{ opacity: 0, scale: 0.95 }};
          tl.fromTo(head, hFrom, {{ opacity: 1, x: 0, y: 0, scale: 1, duration: 0.45, ease: "power3.out" }}, t0 + 0.08);
        }}
        el.querySelectorAll(".anim-intro").forEach((introEl, ii) => {{
          const iFrom =
            mStyle === 1 ? {{ opacity: 0, x: -20 }} :
            mStyle === 3 ? {{ opacity: 0, x: 20 }} :
                           {{ opacity: 0, y: 18 }};
          tl.fromTo(introEl, iFrom, {{ opacity: 1, x: 0, y: 0, duration: 0.45, ease: "power3.out" }}, t0 + 0.14 + ii * 0.16);
        }});
        el.querySelectorAll(".anim-callout-bar").forEach((barEl) => {{
          tl.fromTo(
            barEl,
            {{ scaleX: 0, opacity: 0.6 }},
            {{ scaleX: 1, opacity: 1, duration: Math.min(2.4, Math.max(0.8, dur * 0.45)), ease: "power2.out" }},
            t0 + 0.35
          );
        }});
        const cards = el.querySelectorAll(".anim-card");
        cards.forEach((card, ci) => {{
          let cFrom;
          if (s.template === "comparison" && cards.length >= 2) {{
            cFrom = ci === 0 ? {{ opacity: 0, x: -36, scale: 0.97 }} : {{ opacity: 0, x: 36, scale: 0.97 }};
          }} else if (mStyle === 1) {{
            cFrom = {{ opacity: 0, x: 28, scale: 0.98 }};
          }} else if (mStyle === 2) {{
            cFrom = {{ opacity: 0, scale: 0.9 }};
          }} else if (mStyle === 3) {{
            cFrom = {{ opacity: 0, x: -28, scale: 0.98 }};
          }} else {{
            cFrom = {{ opacity: 0, y: 22, scale: 0.97 }};
          }}
          const cEase = mStyle === 2 ? "back.out(1.25)" : "power3.out";
          tl.fromTo(card, cFrom, {{ opacity: 1, x: 0, y: 0, scale: 1, duration: 0.45, ease: cEase }}, t0 + 0.18 + ci * 0.16);
        }});

        // Template-specific initial states
        if (s.template === "spotlight_grid") {{
          el.querySelectorAll(".anim-spot").forEach((c) => {{
            gsap.set(c, {{ opacity: 0.34, scale: 0.98 }});
            const desc = c.querySelector(".spot-desc");
            const ic = c.querySelector(".spot-icon");
            if (desc) gsap.set(desc, {{ opacity: 0, y: 10 }});
            if (ic) gsap.set(ic, {{ opacity: 0.25, scale: 0.85 }});
          }});
        }} else if (s.template === "branch_redirect") {{
          el.querySelectorAll(".anim-spot").forEach((c) => gsap.set(c, {{ opacity: 0.28, x: 12 }}));
          el.querySelectorAll(".branch-path").forEach((p) => {{
            const len = p.getTotalLength ? p.getTotalLength() : 360;
            gsap.set(p, {{ strokeDasharray: len, strokeDashoffset: len }});
          }});
          [0, 1].forEach((hi) => {{
            const hd = document.getElementById(`s${{s.index}}-head-${{hi}}`);
            if (hd) gsap.set(hd, {{ opacity: 0 }});
          }});
        }} else if (s.template === "metric_ring") {{
          const ring = document.getElementById(`s${{s.index}}-ring`);
          const numEl = document.getElementById(`s${{s.index}}-ring-num`);
          if (ring && s.ring_circ !== undefined) {{
            tl.fromTo(
              ring,
              {{ strokeDashoffset: s.ring_circ }},
              {{ strokeDashoffset: s.ring_target_offset, duration: Math.min(2.6, dur * 0.65), ease: "power2.out" }},
              t0 + 0.35
            );
          }}
          if (numEl && s.ring_num !== undefined) {{
            const startVal = s.ring_dir === "up" ? 0 : s.ring_max;
            const counter = {{ v: startVal }};
            tl.to(counter, {{
              v: s.ring_num,
              duration: Math.min(2.6, dur * 0.65),
              ease: "power2.out",
              onUpdate: () => {{ numEl.textContent = String(Math.round(counter.v)); }}
            }}, t0 + 0.35);
          }}
        }} else if (s.template === "terminal") {{
          // Never show an empty terminal window during intro_voice!
          const firstEntry = document.getElementById(`s${{s.index}}-item-0`);
          el.querySelectorAll(".anim-item").forEach((it, idx) => {{
            gsap.set(it, {{ opacity: idx === 0 ? 0.72 : 0, y: idx === 0 ? 0 : 12 }});
          }});
          if (firstEntry) {{
            const firstOut = firstEntry.querySelector(".term-output");
            if (firstOut) gsap.set(firstOut, {{ opacity: 0, y: 4 }});
            tl.to(firstEntry, {{ opacity: 0.9, duration: 0.25, ease: "power2.out" }}, t0 + 0.2);
          }}
        }} else if (s.template === "step_ladder") {{
          // Never leave bare step numbers floating beside empty black space!
          el.querySelectorAll(".anim-item").forEach((it, idx) => {{
            gsap.set(it, {{ opacity: idx === 0 ? 0.48 : 0.14, y: idx === 0 ? 0 : 14 }});
          }});
          el.querySelectorAll(".lad-num").forEach((ln, idx) => gsap.set(ln, {{ opacity: idx === 0 ? 0.65 : 0.28, scale: idx === 0 ? 0.95 : 0.85 }}));
        }} else {{
          el.querySelectorAll(".anim-item").forEach((it) => gsap.set(it, {{ opacity: 0, y: 16 }}));
          el.querySelectorAll(".flow-arrow").forEach((arr) => gsap.set(arr, {{ opacity: 0, x: -12 }}));
          el.querySelectorAll(".lad-num").forEach((ln) => gsap.set(ln, {{ opacity: 0.22, scale: 0.85 }}));
        }}

        // Per-beat exact voice sync (no subtitles)
        let activeItem = null;
        s.beats.forEach((b, bi) => {{
          const bt = b.start;
          const bDur = b.duration;

          if (b.kind === "item" && b.item_index !== null && b.item_index !== undefined) {{
            if (s.template === "step_ladder") {{
              const lnum = document.getElementById(`s${{s.index}}-lnum-${{b.item_index}}`);
              if (lnum) tl.to(lnum, {{ opacity: 1, scale: 1, duration: 0.3, ease: "back.out(1.4)" }}, bt);
            }}
            const itemEl = document.getElementById(`s${{s.index}}-item-${{b.item_index}}`);
            const itemAccent = (itemEl && itemEl.getAttribute("data-accent")) || accent;

            if (activeItem) {{
              if (animPack === 2) {{
                // Pack C: Spotlight focus dims previous item sharply so the active one pops
                tl.to(activeItem, {{ opacity: 0.45, scale: 0.97, y: 0, borderColor: "rgba(148,163,184,0.2)", boxShadow: "0 6px 16px rgba(0,0,0,0.25)", duration: 0.3 }}, bt);
              }} else if (s.template === "spotlight_grid") {{
                tl.to(activeItem, {{ scale: 1, y: 0, borderColor: "rgba(148,163,184,0.28)", boxShadow: "0 10px 24px rgba(0,0,0,0.3)", duration: 0.28 }}, bt);
              }} else {{
                tl.to(activeItem, {{ scale: 1, y: 0, borderColor: "rgba(148,163,184,0.24)", boxShadow: "0 10px 24px rgba(0,0,0,0.3)", duration: 0.28 }}, bt);
              }}
            }}

            if (s.template === "spotlight_grid" && itemEl) {{
              tl.to(itemEl, {{
                opacity: 1, scale: 1.03, borderColor: itemAccent,
                boxShadow: `0 0 0 2px ${{itemAccent}}, 0 0 28px ${{itemAccent}}44`,
                duration: 0.42, ease: "back.out(1.2)"
              }}, bt);
              const desc = itemEl.querySelector(".spot-desc");
              const ic = itemEl.querySelector(".spot-icon");
              if (desc) tl.to(desc, {{ opacity: 1, y: 0, duration: 0.35, ease: "power2.out" }}, bt + 0.12);
              if (ic) tl.to(ic, {{ opacity: 1, scale: 1, duration: 0.35, ease: "back.out(1.4)" }}, bt + 0.1);
              activeItem = itemEl;
            }} else if (s.template === "branch_redirect" && itemEl) {{
              const pathEl = document.getElementById(`s${{s.index}}-path-${{b.item_index}}`);
              const headEl = document.getElementById(`s${{s.index}}-head-${{b.item_index}}`);
              if (pathEl) tl.to(pathEl, {{ strokeDashoffset: 0, duration: 0.55, ease: "power2.out" }}, bt);
              if (headEl) tl.to(headEl, {{ opacity: 1, duration: 0.18 }}, bt + 0.48);
              tl.to(itemEl, {{
                opacity: 1, x: 0, borderColor: itemAccent,
                boxShadow: `0 0 0 2px ${{itemAccent}}, 0 0 26px ${{itemAccent}}44`,
                duration: 0.4, ease: "power2.out"
              }}, bt + 0.22);
              activeItem = itemEl;
            }} else if (s.template === "terminal" && itemEl) {{
              tl.fromTo(itemEl, {{ opacity: 0, y: 6 }}, {{ opacity: 1, y: 0, duration: 0.2 }}, bt);
              const txtEl = itemEl.querySelector(".term-text");
              const curEl = itemEl.querySelector(".term-cursor");
              const outEl = itemEl.querySelector(".term-output");
              if (outEl) gsap.set(outEl, {{ opacity: 0, y: 4 }});
              let outDelay = 0.7;
              if (txtEl) {{
                const fullHtml = txtEl.innerHTML;
                const rawText = txtEl.getAttribute("data-raw") || txtEl.textContent || "";
                const rawLen = rawText.length;
                const typeDur = Math.min(Math.max(0.65, rawLen * 0.032), Math.max(0.95, bDur * 0.58));
                outDelay = 0.08 + typeDur + 0.14;
                const obj = {{ n: 0 }};
                txtEl.textContent = "";
                tl.to(
                  obj,
                  {{
                    n: rawLen,
                    duration: typeDur,
                    ease: "none",
                    onUpdate: () => {{
                      const count = Math.round(obj.n);
                      if (count >= rawLen) {{
                        txtEl.innerHTML = fullHtml;
                      }} else {{
                        txtEl.textContent = rawText.slice(0, count);
                      }}
                    }},
                  }},
                  bt + 0.05
                );
                if (curEl) {{
                  tl.fromTo(curEl, {{ opacity: 1 }}, {{ opacity: 0, duration: 0.35, repeat: Math.max(1, Math.floor(typeDur / 0.35)), yoyo: true }}, bt + 0.05);
                }}
              }}
              if (outEl) {{
                tl.to(outEl, {{ opacity: 1, y: 0, duration: 0.28, ease: "power2.out" }}, bt + outDelay);
              }}
              if (s.highlight_line !== undefined && s.highlight_line === b.item_index) {{
                itemEl.classList.add("term-line-hl");
              }}
              activeItem = itemEl;
            }} else if (itemEl) {{
              const itemFrom =
                animPack === 0 ? {{ opacity: 0, x: -36, y: 0, scale: 0.97 }} :
                animPack === 1 ? {{ opacity: 0, clipPath: "inset(0 100% 0 0)", scale: 1 }} :
                                 {{ opacity: 0, scale: 0.86, y: 12 }};
              const itemTo =
                animPack === 0 ? {{ opacity: 1, x: 0, y: -4, scale: 1.03, borderColor: itemAccent, boxShadow: `0 0 0 2px ${{itemAccent}}, 0 0 26px ${{itemAccent}}44`, duration: 0.42, ease: "power3.out" }} :
                animPack === 1 ? {{ opacity: 1, clipPath: "inset(0 0% 0 0)", scale: 1.02, borderColor: itemAccent, boxShadow: `0 0 0 2px ${{itemAccent}}, 0 0 30px ${{itemAccent}}55`, duration: 0.46, ease: "power3.inOut" }} :
                                 {{ opacity: 1, scale: 1.05, y: 0, borderColor: itemAccent, boxShadow: `0 0 0 2.5px ${{itemAccent}}, 0 0 34px ${{itemAccent}}55`, duration: 0.44, ease: "back.out(1.35)" }};
              tl.fromTo(itemEl, itemFrom, itemTo, bt);
              activeItem = itemEl;

              // Hop yellow token pill above the active flow/recap node
              if ((s.template === "flow_diagram" || s.template === "recap") && s.has_token) {{
                const tok = document.getElementById(`s${{s.index}}-token`);
                const count = Math.max(1, s.node_count || 3);
                const pct = ((b.item_index + 0.5) / count) * 100;
                const approxX = Math.max(0, Math.min(920, (pct / 100) * 1120 - 80));
                if (tok) {{
                  if (b.item_index === 0) {{
                    tl.fromTo(tok, {{ opacity: 0, x: approxX, y: -10 }}, {{ opacity: 1, x: approxX, y: 0, duration: 0.35, ease: "back.out(1.4)" }}, bt);
                  }} else {{
                    tl.to(tok, {{ x: approxX, duration: 0.45, ease: "power2.inOut" }}, bt);
                  }}
                }}
                if (b.item_index > 0) {{
                  const arrEl = document.getElementById(`s${{s.index}}-arrow-${{b.item_index - 1}}`);
                  if (arrEl) tl.fromTo(arrEl, {{ opacity: 0, x: -12 }}, {{ opacity: 1, x: 0, duration: 0.32, ease: "power2.out" }}, bt);
                }}
              }}
            }}
          }}
        }});
      }});

      window.__timelines = window.__timelines || {{}};
      window.__timelines.main = tl;
    }})();
  </script>
</body>
</html>
"""


def _trim_silence_to_mp3(input_path: str, out_mp3_path: str) -> None:
    """Trim excess leading/trailing silence, apply pitch-preserving TTS_SPEED, and encode to 96k MP3."""
    speed = float(getattr(settings, "TTS_SPEED", 1.08) or 1.0)
    speed = max(0.75, min(1.5, speed))
    af_chain = (
        "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,"
        "areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.08,areverse"
    )
    if abs(speed - 1.0) > 0.01:
        af_chain = f"{af_chain},atempo={speed:.3f}"
    try:
        cmd = [
            "ffmpeg", "-y",
            "-i", input_path,
            "-af", af_chain,
            "-c:a", "libmp3lame",
            "-b:a", "96k",
            out_mp3_path,
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        if os.path.isfile(out_mp3_path) and os.path.getsize(out_mp3_path) > 500:
            os.remove(input_path)
            return
    except Exception as exc:
        logger.warning("[VideoGen] Silence trim skipped (%s); converting raw TTS audio.", exc)

    # Fallback: plain encode without silence trimming
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-i", input_path, "-c:a", "libmp3lame", "-b:a", "96k", out_mp3_path],
            check=True,
            capture_output=True,
        )
        if os.path.exists(input_path):
            os.remove(input_path)
    except Exception:
        shutil.move(input_path, out_mp3_path)


async def _synthesize_via_maya_tts(text: str, out_mp3_path: str) -> bool:
    """Call Maya2-Native FastAPI server (e.g. Colab tunnel). Returns True on success."""
    maya_url = (getattr(settings, "MAYA_TTS_URL", None) or "").strip().rstrip("/")
    if not maya_url:
        return False
    import httpx

    endpoint = f"{maya_url}/tts"
    payload = {
        "text": text,
        "voice": (getattr(settings, "MAYA_TTS_VOICE", "Kayal") or "Kayal").strip(),
        "lang": (getattr(settings, "MAYA_TTS_LANG", "en") or "en").strip(),
        "normalize": True,
    }
    timeout_sec = float(getattr(settings, "MAYA_TTS_TIMEOUT_SECONDS", 90.0))
    raw_wav = f"{out_mp3_path}.maya.wav"
    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            resp = await client.post(endpoint, json=payload)
            resp.raise_for_status()
            if len(resp.content) < 500:
                raise RuntimeError(f"Maya TTS returned empty audio ({len(resp.content)} bytes)")
            Path(raw_wav).write_bytes(resp.content)
        await asyncio.to_thread(_trim_silence_to_mp3, raw_wav, out_mp3_path)
        return True
    except Exception as exc:
        if os.path.exists(raw_wav):
            os.remove(raw_wav)
        logger.warning("[VideoGen] Maya TTS failed (%s); falling back to edge-tts.", exc)
        return False


async def synthesize_scene_audio(text: str, out_mp3_path: str, voice: str | None = None) -> None:
    clean_text = _strip_markdown(text)
    if not clean_text:
        clean_text = "Let us continue with this lesson."

    provider = (getattr(settings, "TTS_PROVIDER", "edge") or "edge").strip().lower()
    maya_url = (getattr(settings, "MAYA_TTS_URL", None) or "").strip()
    if provider == "maya":
        if not maya_url:
            raise RuntimeError("TTS_PROVIDER=maya but MAYA_TTS_URL is not configured.")
        ok = await _synthesize_via_maya_tts(clean_text, out_mp3_path)
        if ok:
            return
        if not getattr(settings, "MAYA_FALLBACK_TO_EDGE", False):
            raise RuntimeError(
                f"Maya TTS failed at {maya_url}/tts and MAYA_FALLBACK_TO_EDGE=false. "
                "Restart your Colab Maya server/ngrok tunnel and retry."
            )
    elif provider != "edge" and maya_url:
        ok = await _synthesize_via_maya_tts(clean_text, out_mp3_path)
        if ok:
            return

    import edge_tts

    selected_voice = voice or settings.EDGE_TTS_VOICE or "en-IN-NeerjaNeural"
    selected_rate = (getattr(settings, "EDGE_TTS_RATE", "-8%") or "+0%").strip()
    raw_path = f"{out_mp3_path}.raw.mp3"
    communicate = edge_tts.Communicate(text=clean_text, voice=selected_voice, rate=selected_rate)
    await communicate.save(raw_path)
    await asyncio.to_thread(_trim_silence_to_mp3, raw_path, out_mp3_path)


def generate_silence_mp3(duration_sec: float, out_path: str) -> None:
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi",
        "-i", "anullsrc=r=24000:cl=mono",
        "-t", f"{duration_sec:.2f}",
        "-c:a", "libmp3lame",
        "-b:a", "64k",
        out_path,
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def probe_media_duration(file_path: str) -> float:
    cmd = [
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        file_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return max(0.4, float(result.stdout.strip()))


def concat_mp3_files(mp3_paths: list[str], output_path: str) -> None:
    list_file = output_path + ".concat.txt"
    with open(list_file, "w", encoding="utf-8") as fh:
        for p in mp3_paths:
            safe = p.replace("'", "'\\''")
            fh.write(f"file '{safe}'\n")
    cmd = [
        "ffmpeg", "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", list_file,
        "-c:a", "libmp3lame",
        "-b:a", "96k",
        output_path,
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def render_with_hyperframes_and_compress(
    project_dir: str,
    audio_path: str,
    final_mp4_path: str,
    fps: int = 24,
    audio_sample_rate: int = 48000,
) -> None:
    raw_mp4 = os.path.join(project_dir, "raw_render.mp4")
    render_cmd = [
        "hyperframes", "render",
        project_dir,
        "--output", raw_mp4,
        "--fps", str(fps),
    ]
    logger.info("[VideoGen] Running HyperFrames render: %s", " ".join(render_cmd))
    subprocess.run(render_cmd, check=True, capture_output=True, text=True)

    mux_cmd = [
        "ffmpeg", "-y",
        "-i", raw_mp4,
        "-i", audio_path,
        "-c:v", "libx264",
        "-preset", "fast",
        "-tune", "stillimage",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-ar", str(audio_sample_rate),
        "-shortest",
        "-movflags", "+faststart",
        final_mp4_path,
    ]
    logger.info("[VideoGen] Compressing & muxing final MP4...")
    subprocess.run(mux_cmd, check=True, capture_output=True, text=True)


async def build_lesson_video_mp4(
    *,
    course_title: str,
    lesson_title: str,
    scenes: list[dict[str, Any]],
    voice: str | None = None,
    usage_collector: list[dict[str, Any]] | None = None,
    next_lesson_title: str | None = None,
    outro_takeaway: str | None = None,
    sync_manifest_out: list[dict[str, Any]] | None = None,
    lesson_variant: int = 0,
    is_last_in_module: bool = True,
    module_index: int = 0,
) -> tuple[str, str, float]:
    tmp_dir = tempfile.mkdtemp(prefix="eduskills_hf_")
    try:
        use_bumpers = bool(getattr(settings, "ENABLE_BRAND_BUMPERS", True))
        intro_dur = max(0.0, float(getattr(settings, "BRAND_INTRO_SECONDS", 2.0))) if use_bumpers else 0.0
        outro_dur = max(0.0, float(getattr(settings, "BRAND_OUTRO_SECONDS", 3.0))) if use_bumpers else 0.0

        pause_mp3 = os.path.join(tmp_dir, "pause.mp3")
        generate_silence_mp3(BEAT_PAUSE_SECONDS, pause_mp3)

        all_mp3_paths: list[str] = []
        if intro_dur > 0:
            intro_mp3 = os.path.join(tmp_dir, "bumper_intro.mp3")
            generate_silence_mp3(intro_dur, intro_mp3)
            all_mp3_paths.append(intro_mp3)

        scene_durations: list[float] = []
        all_beat_timings: list[list[dict[str, Any]]] = []
        scene_starts: list[float] = []
        all_beat_starts: list[float] = []
        selected_voice = voice or settings.EDGE_TTS_VOICE or "en-IN-NeerjaNeural"
        scene_beats = [_extract_scene_beats(scene) for scene in scenes]

        # Synthesize all voice beats concurrently (5 at a time) — identical audio, ~3-4x faster
        tts_jobs: list[tuple[int, int, str, str]] = []
        beat_counter = 0
        for idx, beats in enumerate(scene_beats):
            for bi, b in enumerate(beats):
                beat_counter += 1
                mp3_path = os.path.join(tmp_dir, f"beat_{beat_counter:03d}.mp3")
                tts_jobs.append((idx, bi, b["voice"], mp3_path))

        tts_provider = (getattr(settings, "TTS_PROVIDER", "edge") or "edge").strip().lower()
        use_maya = tts_provider == "maya" and bool((getattr(settings, "MAYA_TTS_URL", None) or "").strip())
        active_voice_label = (
            f"maya:{getattr(settings, 'MAYA_TTS_VOICE', 'Kayal')}" if use_maya else selected_voice
        )
        tts_concurrency = 1 if use_maya else 5
        logger.info(
            "[VideoGen] Synthesizing %d voice beats across %d scenes (provider=%s, voice=%s, concurrency=%d)...",
            len(tts_jobs),
            len(scenes),
            tts_provider,
            active_voice_label,
            tts_concurrency,
        )
        sem = asyncio.Semaphore(tts_concurrency)

        async def _synth_and_probe(job: tuple[int, int, str, str]) -> tuple[int, int, str, float]:
            s_idx, b_idx, text, out_path = job
            async with sem:
                await synthesize_scene_audio(text, out_path, voice=selected_voice)
                dur = await asyncio.to_thread(probe_media_duration, out_path)
                return s_idx, b_idx, out_path, dur

        results = await asyncio.gather(*(_synth_and_probe(j) for j in tts_jobs))
        by_key = {(s_idx, b_idx): (out_path, dur) for s_idx, b_idx, out_path, dur in results}

        global_cursor = intro_dur
        for idx, beats in enumerate(scene_beats):
            scene_start = global_cursor
            scene_starts.append(round(scene_start, 3))
            beat_timings: list[dict[str, Any]] = []
            for bi, b in enumerate(beats):
                mp3_path, dur = by_key[(idx, bi)]
                all_mp3_paths.append(mp3_path)
                if b["kind"] == "item":
                    all_beat_starts.append(round(global_cursor, 3))
                beat_timings.append(
                    {
                        "kind": b["kind"],
                        "item_index": b["item_index"],
                        "voice": b["voice"],
                        "start": round(global_cursor, 3),
                        "duration": round(dur, 3),
                    }
                )
                global_cursor += dur

                if bi < len(beats) - 1 or idx < len(scenes) - 1:
                    all_mp3_paths.append(pause_mp3)
                    global_cursor += BEAT_PAUSE_SECONDS

            scene_dur = max(1.5, global_cursor - scene_start)
            scene_durations.append(scene_dur)
            all_beat_timings.append(beat_timings)

        if outro_dur > 0:
            outro_mp3 = os.path.join(tmp_dir, "bumper_outro.mp3")
            generate_silence_mp3(outro_dur, outro_mp3)
            all_mp3_paths.append(outro_mp3)
            global_cursor += outro_dur

        audio_filename = "narration.mp3"
        raw_audio = os.path.join(tmp_dir, audio_filename)
        concat_mp3_files(all_mp3_paths, raw_audio)

        # Audio mix: continuous bed (opt-in) OR clean voice + intro/outro brand stings + light transition whooshes
        master_audio = raw_audio
        if getattr(settings, "ENABLE_AUDIO_BED", False):
            from app.services.audio_mix_service import mix_narration_with_ambience_and_sfx

            mixed_audio = os.path.join(tmp_dir, "narration_mixed.mp3")
            master_audio = await asyncio.to_thread(
                mix_narration_with_ambience_and_sfx,
                narration_mp3=raw_audio,
                total_duration=global_cursor,
                scene_starts=scene_starts,
                beat_starts=all_beat_starts,
                tmp_dir=tmp_dir,
                out_mp3_path=mixed_audio,
            )
        elif getattr(settings, "ENABLE_BRAND_AUDIO_STINGS", True):
            from app.services.audio_mix_service import mix_intro_outro_stings_and_sfx

            typing_starts: list[float] = []
            pop_starts: list[float] = []
            for s_idx, scene in enumerate(scenes):
                is_term = str(scene.get("template") or "").strip().lower() == "terminal"
                for b in all_beat_timings[s_idx]:
                    if b.get("kind") == "item":
                        if is_term:
                            typing_starts.append(float(b["start"]) + 0.05)
                        else:
                            pop_starts.append(float(b["start"]))

            mixed_audio = os.path.join(tmp_dir, "narration_stings.mp3")
            master_audio = await asyncio.to_thread(
                mix_intro_outro_stings_and_sfx,
                narration_mp3=raw_audio,
                total_duration=global_cursor,
                intro_duration=intro_dur,
                outro_duration=outro_dur,
                scene_starts=scene_starts,
                tmp_dir=tmp_dir,
                out_mp3_path=mixed_audio,
                typing_starts=typing_starts,
                pop_starts=pop_starts,
            )

        # Path 2: Generate bespoke custom HTML/SVG/GSAP scenes in parallel (with per-scene template fallback)
        # "hybrid" (default): bespoke only for Scene 0 hook + up to 2 high-impact concept/story scenes
        # "bespoke": bespoke for every scene
        # "template": 100% deterministic templates
        bespoke_scenes: list[dict[str, str] | None] | None = None
        engine_mode = (getattr(settings, "VIDEO_ENGINE_MODE", "hybrid") or "hybrid").strip().lower()
        if engine_mode in ("bespoke", "hybrid"):
            from app.services.bespoke_scene_service import generate_bespoke_scenes_batch

            target_indices: list[int] | None = None
            if engine_mode == "hybrid" and scenes:
                picked: list[int] = [0]
                structured_tpls = {"terminal", "checklist", "recap", "comparison"}
                priority_tpls = {"callout", "analogy", "branch", "case_study", "diagram", "concept", "flow", "hero"}
                # First pass: prioritize non-structured storytelling scenes
                for i in range(1, len(scenes)):
                    if len(picked) >= 3:
                        break
                    tpl_name = str(scenes[i].get("template") or "").strip().lower()
                    if tpl_name in priority_tpls:
                        picked.append(i)
                # Second pass: fill up to 3 with any remaining non-structured scene
                for i in range(1, len(scenes)):
                    if len(picked) >= 3:
                        break
                    tpl_name = str(scenes[i].get("template") or "").strip().lower()
                    if i not in picked and tpl_name not in structured_tpls:
                        picked.append(i)
                target_indices = sorted(picked)

            theme = _pick_theme(course_title, lesson_title)
            bespoke_scenes = await generate_bespoke_scenes_batch(
                course_title=course_title,
                lesson_title=lesson_title,
                scenes=scenes,
                scene_durations=scene_durations,
                all_beat_timings=all_beat_timings,
                theme=theme,
                usage_collector=usage_collector,
                target_indices=target_indices,
            )
            ok_count = sum(1 for x in bespoke_scenes if x is not None)
            logger.info(
                "[VideoGen] Scene engine mode=%s done: %d/%d bespoke, %d template",
                engine_mode,
                ok_count,
                len(scenes),
                len(scenes) - ok_count,
            )

        html_content = build_hyperframes_html(
            course_title=course_title,
            lesson_title=lesson_title,
            scenes=scenes,
            scene_durations=scene_durations,
            all_beat_timings=all_beat_timings,
            audio_filename=os.path.basename(master_audio),
            width=settings.VIDEO_WIDTH,
            height=settings.VIDEO_HEIGHT,
            bespoke_scenes=bespoke_scenes,
            intro_duration=intro_dur,
            outro_duration=outro_dur,
            next_lesson_title=next_lesson_title,
            outro_takeaway=outro_takeaway,
            lesson_variant=lesson_variant,
            is_last_in_module=is_last_in_module,
            module_index=module_index,
        )
        index_html = os.path.join(tmp_dir, "index.html")
        Path(index_html).write_text(html_content, encoding="utf-8")

        if sync_manifest_out is not None:
            for i, scene in enumerate(scenes):
                sync_manifest_out.append(
                    {
                        "scene_index": i,
                        "template": (
                            "bespoke"
                            if (bespoke_scenes and i < len(bespoke_scenes) and bespoke_scenes[i])
                            else str(scene.get("template") or "checklist")
                        ),
                        "start": round(scene_starts[i], 3),
                        "duration": round(scene_durations[i], 3),
                        "beats": [
                            {
                                "kind": b["kind"],
                                "item_index": b["item_index"],
                                "start": b["start"],
                                "duration": b["duration"],
                            }
                            for b in all_beat_timings[i]
                        ],
                    }
                )

        final_mp4 = os.path.join(tmp_dir, "lesson.mp4")
        await asyncio.to_thread(
            render_with_hyperframes_and_compress,
            tmp_dir,
            master_audio,
            final_mp4,
            settings.VIDEO_FPS,
            int(getattr(settings, "VIDEO_AUDIO_SAMPLE_RATE", 48000)),
        )
        return tmp_dir, final_mp4, global_cursor
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
