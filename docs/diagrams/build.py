#!/usr/bin/env python3
"""Draws the README diagram. Run `python3 docs/diagrams/build.py` after changing how the tool works.

Plain SVG without scripts or web fonts, because GitHub shows README images through <img>, which
loads neither. The drawing has its own ground, so it reads the same on a light and a dark page.
"""
from html import escape
from pathlib import Path

OUT_FILE = Path(__file__).parent / "how-it-works.svg"
WIDTH, HEIGHT = 1000, 560
GROUND, PANEL, LINE, LINE_STRONG = "#FBFBF6", "#FFFFFF", "#E6E8DF", "#D2D5CA"
INK, SECONDARY, MUTED = "#20231D", "#4A4D45", "#6F7268"
SPROUT, OLIVE, ERROR = "#B0D96C", "#66803B", "#C4271F"
HEADING = "Newsreader, Georgia, serif"
TEXT = "Geist, system-ui, -apple-system, 'Segoe UI', sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
LINE_HEIGHT = 20


def text(x, y, lines, size=14, color=SECONDARY, family=TEXT, weight=400, anchor="start"):
    spans = "".join(f'<tspan x="{x}" dy="{LINE_HEIGHT if i else 0}">{escape(line)}</tspan>'
                    for i, line in enumerate([lines] if isinstance(lines, str) else lines))
    return (f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" font-weight="{weight}" '
            f'fill="{color}" text-anchor="{anchor}">{spans}</text>')


def panel(x, y, width, height, title, lines, stroke=LINE):
    return (f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="12" fill="{PANEL}" stroke="{stroke}"/>'
            + text(x + 20, y + 32, title, 18, INK, HEADING, 500) + text(x + 20, y + 58, lines))


def pill(x, y, label, width, fill=GROUND, stroke=LINE_STRONG):
    return (f'<rect x="{x}" y="{y}" width="{width}" height="26" rx="13" fill="{fill}" stroke="{stroke}"/>'
            + text(x + width / 2, y + 17.5, label, 12.5, INK, MONO, 500, "middle"))


def arrow(path, color=SECONDARY, head="arrow", dashed=False):
    dash = ' stroke-dasharray="5 4"' if dashed else ""
    return f'<path d="{path}" fill="none" stroke="{color}" stroke-width="1.5"{dash} marker-end="url(#{head})"/>'


def marker(name, color):
    return (f'<marker id="{name}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto"><path d="M0 0L10 5L0 10z" fill="{color}"/></marker>')


TITLE = "How a search finds an earlier session"
body = [
    text(40, 52, TITLE, 26, INK, HEADING, 500),
    text(40, 78, "Every call refreshes the index first, then answers from it. Nothing runs in between.", 14, MUTED),

    # Left: the logs.
    panel(40, 110, 250, 300, "Session logs", ["~/.claude/projects/*/*.jsonl"]),
    text(60, 208, "Kept", 13, INK, weight=500),
    text(60, 230, ["what you typed", "what Claude answered", "session titles"]),
    text(60, 308, "Left out", 13, MUTED, weight=500),
    text(60, 330, ["tool output, images", "injected reminders", "subagent logs"], color=MUTED),

    # Middle: the refresh and the index files.
    arrow("M290 180H356"),
    panel(360, 110, 270, 130, "Refresh", ["Reads only the bytes added", "since the last call, and forgets", "deleted logs"], OLIVE),
    arrow("M495 240V276"),
    panel(360, 280, 270, 130, "One SQLite file per scope", []),
    pill(380, 328, "general.db", 110), text(502, 346, "everything else", 13, MUTED),
    pill(380, 366, "acme.db", 110), text(502, 384, "~/work/acme", 13, MUTED),

    # Right: what the agent runs.
    arrow("M630 345H665V160H696"),
    arrow("M665 250H696"),
    panel(700, 110, 260, 100, "", []), pill(720, 126, "search", 76, SPROUT, SPROUT),
    text(720, 174, ["ranks sessions by how many", "terms they match"]),
    panel(700, 220, 260, 80, "", []), pill(720, 234, "show", 76, SPROUT, SPROUT),
    text(720, 283, "reads one session near a term"),
    panel(700, 330, 260, 80, "", []), pill(720, 344, "raw", 76),
    text(720, 393, "exact string, tool output too"),
    arrow("M165 410V436H830V414", MUTED, "arrow-muted", dashed=True),
    text(497, 455, "raw skips the index and reads the logs themselves", 13, MUTED, anchor="middle"),

    # Bottom: the separation rule.
    f'<rect x="40" y="478" width="920" height="52" rx="12" fill="{PANEL}" stroke="{LINE}"/>',
    text(60, 509, "Started in ~/work/acme", 14, INK, weight=500),
    arrow("M232 504H286"), pill(292, 491, "acme.db", 90),
    arrow("M500 504H554", ERROR, "arrow-error"),
    f'<path d="M521 498l12 12M533 498l-12 12" stroke="{ERROR}" stroke-width="2"/>',
    pill(560, 491, "general.db", 104),
    text(682, 509, "refused: other scopes stay closed", 14, ERROR),
]
OUT_FILE.write_text(
    f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" width="{WIDTH}" role="img" '
    f'aria-label="{escape(TITLE)}"><defs>{marker("arrow", SECONDARY)}{marker("arrow-muted", MUTED)}'
    f'{marker("arrow-error", ERROR)}</defs>'
    f'<rect width="{WIDTH}" height="{HEIGHT}" rx="12" fill="{GROUND}"/>{"".join(body)}</svg>\n', encoding="utf-8")
