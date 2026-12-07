"""Chinese typography and punctuation validation checks."""

from __future__ import annotations

import re

from bookforge.parsers.anchors import AnchorProtector

CJK_RANGE = r"\u4e00-\u9fff"
# Half-width ASCII punctuation directly adjacent to CJK prose (excluding digit-comma-digit & time HH:MM).
HALF_WIDTH_AFTER_CJK_RE = re.compile(rf"([{CJK_RANGE}])\s*([,;:!?])")
HALF_WIDTH_BEFORE_CJK_RE = re.compile(rf"(?<!\d)([,;:!?])\s*([{CJK_RANGE}])")
HALF_WIDTH_PAREN_WITH_CJK_RE = re.compile(rf"\([^()]*[{CJK_RANGE}][^()]*\)")
URL_RE = re.compile(r"https?://\S+|mailto:\S+")
INLINE_CODE_RE = re.compile(r"`[^`]+`")


def check_cjk_punctuation(text: str) -> list[tuple[str, str]]:
    """Inspect translated Chinese prose for half-width punctuation violations.

    Returns a list of ``(severity, message)`` tuples where severity is 'error' or 'warning'.
    """
    cleaned = AnchorProtector.strip_placeholders(text)
    cleaned = URL_RE.sub(" ", cleaned)
    cleaned = INLINE_CODE_RE.sub(" ", cleaned)

    findings: list[tuple[str, str]] = []
    seen_snippets: set[str] = set()

    for pattern in (HALF_WIDTH_AFTER_CJK_RE, HALF_WIDTH_BEFORE_CJK_RE):
        for match in pattern.finditer(cleaned):
            punct = match.group(2) if pattern is HALF_WIDTH_AFTER_CJK_RE else match.group(1)
            start = max(0, match.start() - 6)
            end = min(len(cleaned), match.end() + 6)
            snippet = cleaned[start:end].strip()
            if snippet in seen_snippets:
                continue
            seen_snippets.add(snippet)
            fullwidth = {",": "，", ";": "；", ":": "：", "!": "！", "?": "？"}.get(punct, punct)
            findings.append(
                (
                    "error",
                    f"Half-width punctuation '{punct}' mixed into Chinese prose near '{snippet}'; use '{fullwidth}'.",
                )
            )

    for match in HALF_WIDTH_PAREN_WITH_CJK_RE.finditer(cleaned):
        snippet = match.group(0)
        findings.append(
            (
                "warning",
                f"Half-width parentheses wrapping Chinese text '{snippet}'; prefer full-width '（）'.",
            )
        )

    return findings
