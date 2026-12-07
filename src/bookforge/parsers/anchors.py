"""Deterministic anchor locking and restoration for untranslatable tokens."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class AnchorRule:
    """Single regex rule producing numbered placeholders of the form {{PREFIX_N}}."""

    prefix: str
    pattern: re.Pattern[str]


# Ordered from highest specificity / longest spans to shortest tokens.
DEFAULT_ANCHOR_RULES: tuple[AnchorRule, ...] = (
    # LaTeX display equations: $$...$$ and \[...\]
    AnchorRule("FORMULA", re.compile(r"\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]")),
    # LaTeX inline equations: \(...\) or $...$ containing math syntax (excludes currency ranges like $120 to $69.60)
    AnchorRule(
        "FORMULA",
        re.compile(
            r"\\\([\s\S]+?\\\)|(?<!\\)\$(?!\s)(?!\d[\d,]*(?:\.\d+)?(?:\s|$))([^$\n]*?[=^_\\α-ωΑ-Ω][^$\n]*?)(?<!\s)\$(?!\d)"
        ),
    ),
    # Backtick inline code spans
    AnchorRule("CODE", re.compile(r"`[^`\n]+`")),
    # URLs and email links (stop before CJK/full-width characters)
    AnchorRule(
        "URL",
        re.compile(
            r"(?:https?://[^\s<>\"'\)\]\u3000-\u9fff\uff00-\uffef]+|mailto:[^\s<>\"'\)\]\u3000-\u9fff\uff00-\uffef]+)"
        ),
    ),
    # Complexity & mathematical expressions such as O(n^2), O(n log n), softmax(QK^T / sqrt(d_k))
    AnchorRule(
        "FORMULA",
        re.compile(
            r"(?<![A-Za-z0-9_])(?:[OΘΩ]\([^()\n\u3000-\u9fff\uff00-\uffef]{1,40}\)|[a-zA-Z_][a-zA-Z0-9_]*\([^()\n\u3000-\u9fff\uff00-\uffef]*[\^_/=<>][^()\n\u3000-\u9fff\uff00-\uffef]*\))"
        ),
    ),
    # Explicit code function calls like font_manager.addfont() or bookforge_init()
    AnchorRule(
        "CODE",
        re.compile(r"(?<![A-Za-z0-9_])[a-zA-Z_][a-zA-Z0-9_.]*\(\)"),
    ),
    # Footnote markers like [1], [12]
    AnchorRule("FOOTNOTE", re.compile(r"\[\d{1,3}\]")),
)

EXISTING_PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")


class AnchorProtector:
    """Locks untranslatable tokens into numbered placeholders and restores them cleanly."""

    def __init__(self, rules: tuple[AnchorRule, ...] = DEFAULT_ANCHOR_RULES) -> None:
        self.rules = rules

    def protect(
        self,
        text: str,
        existing_anchors: dict[str, str] | None = None,
    ) -> tuple[str, dict[str, str]]:
        """Replace untranslatable tokens with {{TYPE_N}} placeholders.

        Existing {{...}} placeholders in ``text`` are never double-wrapped.
        """
        anchors: dict[str, str] = dict(existing_anchors or {})
        counters: dict[str, int] = {}
        for key in anchors:
            m = re.match(r"^\{\{([A-Z]+)_(\d+)", key)
            if m:
                prefix, num = m.group(1), int(m.group(2))
                counters[prefix] = max(counters.get(prefix, 0), num)

        protected = text
        for rule in self.rules:
            protected = self._apply_rule(protected, rule, anchors, counters)

        return protected, anchors

    def _apply_rule(
        self,
        text: str,
        rule: AnchorRule,
        anchors: dict[str, str],
        counters: dict[str, int],
    ) -> str:
        # Split on existing placeholders so we only match outside them.
        parts = EXISTING_PLACEHOLDER_RE.split(text)
        placeholders = EXISTING_PLACEHOLDER_RE.findall(text)
        out_parts: list[str] = []

        for idx, segment in enumerate(parts):
            if segment:

                def _replace(match: re.Match[str]) -> str:
                    token = match.group(0)
                    # Avoid matching trailing sentence punctuation in URLs
                    suffix = ""
                    if rule.prefix == "URL":
                        while token and token[-1] in ".,;:!?":
                            suffix = token[-1] + suffix
                            token = token[:-1]
                    counters[rule.prefix] = counters.get(rule.prefix, 0) + 1
                    key = f"{{{{{rule.prefix}_{counters[rule.prefix]}}}}}"
                    anchors[key] = token
                    return f"{key}{suffix}"

                segment = rule.pattern.sub(_replace, segment)
            out_parts.append(segment)
            if idx < len(placeholders):
                out_parts.append(placeholders[idx])

        return "".join(out_parts)

    @staticmethod
    def restore(text: str, anchors: dict[str, str]) -> str:
        """Restore all placeholders in ``text`` back to their original tokens."""
        if not anchors or not text:
            return text
        result = text
        # Multi-pass restoration handles any nested placeholder references safely.
        for _ in range(3):
            changed = False
            for placeholder, original in anchors.items():
                if placeholder in result:
                    result = result.replace(placeholder, original)
                    changed = True
            if not changed:
                break
        return result

    @staticmethod
    def strip_placeholders(text: str) -> str:
        """Remove all {{...}} placeholders for linguistic / numeric prose inspection."""
        return EXISTING_PLACEHOLDER_RE.sub(" ", text)
