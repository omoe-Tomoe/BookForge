"""Six deterministic hard QA gates blocking defective builds."""

from __future__ import annotations

import re
import uuid
from decimal import Decimal, InvalidOperation

from bookforge.parsers.anchors import EXISTING_PLACEHOLDER_RE, AnchorProtector
from bookforge.qa.typography import check_cjk_punctuation
from bookforge.schemas import (
    Block,
    BlockKind,
    Entity,
    Glossary,
    GlossaryTerm,
    QACategory,
    QAIssue,
    QAReport,
    QASeverity,
    QAStatus,
    utc_now_iso,
)
from bookforge.storage.database import StateManager, compile_english_term_pattern

SKIP_TRANSLATION_KINDS = frozenset(
    {BlockKind.CODE_BLOCK, BlockKind.FORMULA_BLOCK, BlockKind.IMAGE_PLACEHOLDER}
)

PERCENT_RE = re.compile(r"(?<![A-Za-z0-9_])(\d+(?:,\d{3})*(?:\.\d+)?)\s*%")
CURRENCY_RE = re.compile(
    r"(?:([$€£¥])|\b(USD|EUR|GBP|RMB|CNY)\b)\s*(\d+(?:,\d{3})*(?:\.\d+)?)"
)
NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_.-])(\d+(?:,\d{3})*(?:\.\d+)?)(?![A-Za-z0-9_])")
ENGLISH_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
ENGLISH_RUN_RE = re.compile(r"(?:\b[A-Za-z][A-Za-z'-]*\b[\s,;-]*){5,}")
CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
HIRAGANA_RE = re.compile(r"[\u3041-\u3096]")
KANA_RUN_RE = re.compile(r"[\u3041-\u3096\u30a1-\u30faー]{4,}")
PAREN_TERM_RE = re.compile(r"[（(【\[「『][^）)】\]」』]{1,30}[）)】\]」』]")
FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")

CN_DIGITS: dict[str, tuple[str, ...]] = {
    "0": ("0", "零", "〇"),
    "1": ("1", "一", "单"),
    "2": ("2", "二", "两", "双"),
    "3": ("3", "三"),
    "4": ("4", "四"),
    "5": ("5", "五"),
    "6": ("6", "六"),
    "7": ("7", "七"),
    "8": ("8", "八"),
    "9": ("9", "九"),
    "10": ("10", "十"),
}

CURRENCY_ALIASES: dict[str, tuple[str, ...]] = {
    "$": ("$", "＄", "美元", "美金", "USD"),
    "USD": ("$", "＄", "美元", "美金", "USD"),
    "€": ("€", "欧元", "EUR"),
    "EUR": ("€", "欧元", "EUR"),
    "£": ("£", "英镑", "GBP"),
    "GBP": ("£", "英镑", "GBP"),
    "¥": ("¥", "￥", "元", "人民币", "日元", "RMB", "CNY"),
    "RMB": ("¥", "￥", "元", "人民币", "RMB", "CNY"),
    "CNY": ("¥", "￥", "元", "人民币", "RMB", "CNY"),
}


def _normalize_decimal(num_str: str) -> Decimal | None:
    try:
        return Decimal(num_str.replace(",", "")).normalize()
    except InvalidOperation:
        return None


def _extract_target_numbers(target_text: str) -> set[Decimal]:
    nums: set[Decimal] = set()
    for m in NUMBER_RE.finditer(target_text):
        d = _normalize_decimal(m.group(1))
        if d is not None:
            nums.add(d)
    # Support Chinese scale expressions: e.g. 100万 -> 1000000, 1.5亿 -> 150000000, 50千 -> 50000
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*([千万元亿万])", target_text):
        val = _normalize_decimal(m.group(1))
        unit = m.group(2)
        if val is None:
            continue
        mult = {"千": Decimal("1000"), "万": Decimal("10000"), "亿": Decimal("100000000")}.get(unit)
        if mult is not None:
            nums.add((val * mult).normalize())
    return nums


def _number_present_in_target(num_str: str, target_text: str, target_nums: set[Decimal]) -> bool:
    norm = _normalize_decimal(num_str)
    if norm is None:
        return True
    if norm in target_nums:
        return True
    plain = num_str.replace(",", "")
    if plain in CN_DIGITS:
        return any(tok in target_text for tok in CN_DIGITS[plain])
    return False


class DeterministicQAGate:
    """Executes all 6 mandatory deterministic QA checks on translated blocks."""

    def run(
        self,
        state: StateManager,
        chapter_id: str | None = None,
        save_run: bool = True,
    ) -> QAReport:
        blocks = state.list_blocks(chapter_id=chapter_id)
        glossary = state.get_glossary()
        entities = state.get_entities()
        report = self.evaluate_blocks(
            book_slug=state.paths.book_slug,
            blocks=blocks,
            glossary=glossary,
            entities=entities,
            chapter_id=chapter_id,
        )
        if save_run:
            state.save_qa_run(report)
        return report

    def evaluate_blocks(
        self,
        book_slug: str,
        blocks: list[Block],
        glossary: Glossary,
        entities: list[Entity] | None = None,
        chapter_id: str | None = None,
    ) -> QAReport:
        entities = entities or []
        issues: list[QAIssue] = []

        # Gate 1: Block count, uniqueness, reading order, and completeness
        self._check_block_integrity(blocks, issues)

        compiled_terms = [(term, compile_english_term_pattern(term.en)) for term in glossary.terms]
        keep_en_patterns = [
            compile_english_term_pattern(term.en) for term in glossary.terms if term.keep_en
        ]
        entity_patterns = [compile_english_term_pattern(ent.name_en) for ent in entities]

        for block in blocks:
            target = block.translation.effective_zh.strip()
            if block.kind in SKIP_TRANSLATION_KINDS:
                if target:
                    self._check_anchors(block, target, issues)
                continue

            if not target:
                issues.append(
                    QAIssue(
                        block_id=block.block_id,
                        chapter_id=block.chapter_id,
                        category=QACategory.BLOCK_INTEGRITY,
                        severity=QASeverity.ERROR,
                        message="Block has empty translation (missing draft_zh/final_zh).",
                        source_excerpt=block.source_text[:120],
                        suggestion="Translate this block and commit via `bookforge chunk commit`.",
                    )
                )
                continue

            # Gate 2: Untranslatable anchor 100% fidelity
            self._check_anchors(block, target, issues)

            # Gate 3: Two-tier glossary check (strict, forbidden, soft)
            self._check_glossary(block, target, compiled_terms, issues)

            # Gate 4: Numeric, percentage, date, and currency consistency
            self._check_numerics(block, target, issues)

            # Gate 5: Untranslated English prose residual detection
            self._check_untranslated_residual(
                block, target, keep_en_patterns, entity_patterns, issues
            )

            # Gate 6: Chinese typography & punctuation norm
            self._check_typography(block, target, issues)

        error_count = sum(1 for i in issues if i.severity == QASeverity.ERROR)
        warning_count = sum(1 for i in issues if i.severity == QASeverity.WARNING)
        status = QAStatus.PASS if error_count == 0 else QAStatus.BLOCKED

        return QAReport(
            run_id=f"qa_{uuid.uuid4().hex[:10]}",
            book_slug=book_slug,
            chapter_id=chapter_id,
            status=status,
            total_blocks_checked=len(blocks),
            error_count=error_count,
            warning_count=warning_count,
            issues=issues,
            checked_at=utc_now_iso(),
        )

    @staticmethod
    def _check_block_integrity(blocks: list[Block], issues: list[QAIssue]) -> None:
        if not blocks:
            issues.append(
                QAIssue(
                    block_id="__book__",
                    chapter_id="__all__",
                    category=QACategory.BLOCK_INTEGRITY,
                    severity=QASeverity.ERROR,
                    message="No blocks found to verify. Ingest the book first.",
                )
            )
            return

        seen_ids: set[str] = set()
        prev_order = -1
        for block in blocks:
            if block.block_id in seen_ids:
                issues.append(
                    QAIssue(
                        block_id=block.block_id,
                        chapter_id=block.chapter_id,
                        category=QACategory.BLOCK_INTEGRITY,
                        severity=QASeverity.ERROR,
                        message=f"Duplicate block_id '{block.block_id}' detected.",
                    )
                )
            seen_ids.add(block.block_id)
            if block.order < prev_order:
                issues.append(
                    QAIssue(
                        block_id=block.block_id,
                        chapter_id=block.chapter_id,
                        category=QACategory.BLOCK_INTEGRITY,
                        severity=QASeverity.ERROR,
                        message=f"Block reading order regressed ({block.order} < {prev_order}).",
                    )
                )
            prev_order = block.order

    @staticmethod
    def _check_anchors(block: Block, target: str, issues: list[QAIssue]) -> None:
        expected_keys = set(block.anchors.keys())
        for placeholder, original in block.anchors.items():
            src_count = block.protected_text.count(placeholder)
            tgt_count = target.count(placeholder)
            if tgt_count != src_count:
                issues.append(
                    QAIssue(
                        block_id=block.block_id,
                        chapter_id=block.chapter_id,
                        category=QACategory.ANCHOR_FIDELITY,
                        severity=QASeverity.ERROR,
                        message=(
                            f"Anchor '{placeholder}' (original: '{original}') count mismatch: "
                            f"expected {src_count}, found {tgt_count}."
                        ),
                        source_excerpt=block.protected_text[:120],
                        target_excerpt=target[:120],
                        suggestion=f"Preserve exact anchor token '{placeholder}' verbatim.",
                    )
                )

        # Detect hallucinated or corrupted placeholders
        found_placeholders = set(EXISTING_PLACEHOLDER_RE.findall(target))
        stray = sorted(found_placeholders - expected_keys)
        for token in stray:
            issues.append(
                QAIssue(
                    block_id=block.block_id,
                    chapter_id=block.chapter_id,
                    category=QACategory.ANCHOR_FIDELITY,
                    severity=QASeverity.ERROR,
                    message=f"Unexpected or corrupted anchor token '{token}' found in translation.",
                    target_excerpt=target[:120],
                    suggestion="Remove stray placeholder or restore exact anchor ID from protected_text.",
                )
            )

    @staticmethod
    def _check_glossary(
        block: Block,
        target: str,
        compiled_terms: list[tuple[GlossaryTerm, re.Pattern[str]]],
        issues: list[QAIssue],
    ) -> None:
        for term, pattern in compiled_terms:
            if term.scope != "global" and term.scope != block.chapter_id:
                continue
            if not pattern.search(block.source_text):
                continue

            for bad in term.forbidden:
                if bad and bad in target:
                    issues.append(
                        QAIssue(
                            block_id=block.block_id,
                            chapter_id=block.chapter_id,
                            category=QACategory.GLOSSARY_FORBIDDEN,
                            severity=QASeverity.ERROR,
                            message=(
                                f"Forbidden translation '{bad}' used for term '{term.en}' "
                                f"(term_id={term.term_id}); required '{term.zh}'."
                            ),
                            source_excerpt=block.source_text[:120],
                            target_excerpt=target[:120],
                            suggestion=f"Replace '{bad}' with '{term.zh}'.",
                        )
                    )

            if term.keep_en:
                if not pattern.search(target):
                    issues.append(
                        QAIssue(
                            block_id=block.block_id,
                            chapter_id=block.chapter_id,
                            category=QACategory.GLOSSARY_STRICT,
                            severity=QASeverity.ERROR,
                            message=(
                                f"Keep-English term '{term.en}' (term_id={term.term_id}) "
                                "missing from translation."
                            ),
                            source_excerpt=block.source_text[:120],
                            target_excerpt=target[:120],
                            suggestion=f"Retain English term '{term.en}' verbatim.",
                        )
                    )
            elif term.strict:
                if term.zh not in target:
                    issues.append(
                        QAIssue(
                            block_id=block.block_id,
                            chapter_id=block.chapter_id,
                            category=QACategory.GLOSSARY_STRICT,
                            severity=QASeverity.ERROR,
                            message=(
                                f"Strict glossary term '{term.en}' -> '{term.zh}' "
                                f"(term_id={term.term_id}) missing in translation."
                            ),
                            source_excerpt=block.source_text[:120],
                            target_excerpt=target[:120],
                            suggestion=f"Use exact strict translation '{term.zh}'.",
                        )
                    )
            else:
                acceptable = [term.zh, *term.aliases]
                if not any(cand and cand in target for cand in acceptable):
                    issues.append(
                        QAIssue(
                            block_id=block.block_id,
                            chapter_id=block.chapter_id,
                            category=QACategory.GLOSSARY_SOFT,
                            severity=QASeverity.WARNING,
                            message=(
                                f"Soft glossary term '{term.en}' preferred '{term.zh}' "
                                f"(aliases: {term.aliases}) not found in translation."
                            ),
                            source_excerpt=block.source_text[:120],
                            target_excerpt=target[:120],
                            suggestion=f"Verify if '{term.zh}' is more appropriate here.",
                        )
                    )

    @staticmethod
    def _check_numerics(block: Block, target: str, issues: list[QAIssue]) -> None:
        src_clean = AnchorProtector.strip_placeholders(block.protected_text).translate(
            FULLWIDTH_DIGITS
        )
        tgt_clean = AnchorProtector.strip_placeholders(target).translate(FULLWIDTH_DIGITS)
        target_nums = _extract_target_numbers(tgt_clean)

        # 1. Percentages
        checked_positions: set[tuple[int, int]] = set()
        for m in PERCENT_RE.finditer(src_clean):
            checked_positions.add((m.start(1), m.end(1)))
            num_str = m.group(1)
            norm = _normalize_decimal(num_str)
            has_pct_symbol = "%" in tgt_clean or "％" in tgt_clean or "百分之" in tgt_clean
            if norm is not None and (
                not _number_present_in_target(num_str, tgt_clean, target_nums)
                or not has_pct_symbol
            ):
                issues.append(
                    QAIssue(
                        block_id=block.block_id,
                        chapter_id=block.chapter_id,
                        category=QACategory.NUMERIC_CONSISTENCY,
                        severity=QASeverity.ERROR,
                        message=f"Percentage '{m.group(0)}' from source not preserved in translation.",
                        source_excerpt=src_clean[:120],
                        target_excerpt=tgt_clean[:120],
                        suggestion=f"Preserve exact percentage '{num_str}%'.",
                    )
                )

        # 2. Currencies
        for m in CURRENCY_RE.finditer(src_clean):
            checked_positions.add((m.start(3), m.end(3)))
            currency_sym = m.group(1) or m.group(2) or ""
            num_str = m.group(3)
            aliases = CURRENCY_ALIASES.get(currency_sym, (currency_sym,))
            has_curr = any(a in tgt_clean for a in aliases)
            if not _number_present_in_target(num_str, tgt_clean, target_nums) or not has_curr:
                issues.append(
                    QAIssue(
                        block_id=block.block_id,
                        chapter_id=block.chapter_id,
                        category=QACategory.NUMERIC_CONSISTENCY,
                        severity=QASeverity.ERROR,
                        message=f"Currency value '{m.group(0)}' from source not preserved in translation.",
                        source_excerpt=src_clean[:120],
                        target_excerpt=tgt_clean[:120],
                        suggestion=f"Preserve exact amount '{num_str}' and currency unit.",
                    )
                )

        # 3. Remaining numbers (integers, years, decimals)
        for m in NUMBER_RE.finditer(src_clean):
            if (m.start(1), m.end(1)) in checked_positions:
                continue
            num_str = m.group(1)
            if not _number_present_in_target(num_str, tgt_clean, target_nums):
                issues.append(
                    QAIssue(
                        block_id=block.block_id,
                        chapter_id=block.chapter_id,
                        category=QACategory.NUMERIC_CONSISTENCY,
                        severity=QASeverity.ERROR,
                        message=f"Numeric value '{num_str}' from source missing or altered in translation.",
                        source_excerpt=src_clean[:120],
                        target_excerpt=tgt_clean[:120],
                        suggestion=f"Verify and restore exact numeric value '{num_str}'.",
                    )
                )

    @staticmethod
    def _check_untranslated_residual(
        block: Block,
        target: str,
        keep_en_patterns: list[re.Pattern[str]],
        entity_patterns: list[re.Pattern[str]],
        issues: list[QAIssue],
    ) -> None:
        src_clean = AnchorProtector.strip_placeholders(block.protected_text)
        tgt_clean = AnchorProtector.strip_placeholders(target)
        for pat in (*keep_en_patterns, *entity_patterns):
            tgt_clean = pat.sub(" ", tgt_clean)
            src_clean = pat.sub(" ", src_clean)

        # Strip URLs and inline code tokens
        tgt_clean = re.sub(r"https?://\S+|`[^`]+`", " ", tgt_clean)
        src_clean = re.sub(r"https?://\S+|`[^`]+`", " ", src_clean)

        # Japanese source -> check untranslated Hiragana prose outside parenthetical term glosses
        src_hiragana = HIRAGANA_RE.findall(src_clean)
        if len(src_hiragana) >= 4:
            tgt_without_glosses = PAREN_TERM_RE.sub(" ", tgt_clean)
            rem_hiragana = HIRAGANA_RE.findall(tgt_without_glosses)
            if len(rem_hiragana) >= 4:
                kana_match = KANA_RUN_RE.search(tgt_without_glosses)
                snippet = kana_match.group(0) if kana_match else "".join(rem_hiragana[:10])
                issues.append(
                    QAIssue(
                        block_id=block.block_id,
                        chapter_id=block.chapter_id,
                        category=QACategory.UNTRANSLATED_RESIDUAL,
                        severity=QASeverity.ERROR,
                        message=(
                            f"Untranslated Japanese prose residual detected ({len(rem_hiragana)} hiragana chars, e.g. '{snippet}')."
                        ),
                        source_excerpt=block.source_text[:120],
                        target_excerpt=target[:120],
                        suggestion="Translate remaining Japanese prose into Chinese (keep original terms only inside parentheses if desired).",
                    )
                )
                return

        run_match = ENGLISH_RUN_RE.search(tgt_clean)
        if run_match:
            issues.append(
                QAIssue(
                    block_id=block.block_id,
                    chapter_id=block.chapter_id,
                    category=QACategory.UNTRANSLATED_RESIDUAL,
                    severity=QASeverity.ERROR,
                    message=(
                        f"Untranslated English sentence/phrase detected: '{run_match.group(0).strip()}'."
                    ),
                    source_excerpt=block.source_text[:120],
                    target_excerpt=target[:120],
                    suggestion="Translate remaining English prose into Chinese.",
                )
            )
            return

        src_words = ENGLISH_WORD_RE.findall(src_clean)
        tgt_cjk = CJK_CHAR_RE.findall(tgt_clean)
        if len(src_words) >= 5 and len(tgt_cjk) == 0:
            issues.append(
                QAIssue(
                    block_id=block.block_id,
                    chapter_id=block.chapter_id,
                    category=QACategory.UNTRANSLATED_RESIDUAL,
                    severity=QASeverity.ERROR,
                    message="Block appears completely untranslated (zero CJK characters in target).",
                    source_excerpt=block.source_text[:120],
                    target_excerpt=target[:120],
                    suggestion="Provide Chinese translation for this block.",
                )
            )

    @staticmethod
    def _check_typography(block: Block, target: str, issues: list[QAIssue]) -> None:
        for sev_str, msg in check_cjk_punctuation(target):
            issues.append(
                QAIssue(
                    block_id=block.block_id,
                    chapter_id=block.chapter_id,
                    category=QACategory.CJK_PUNCTUATION,
                    severity=QASeverity.ERROR if sev_str == "error" else QASeverity.WARNING,
                    message=msg,
                    target_excerpt=target[:120],
                    suggestion="Replace half-width punctuation in Chinese prose with full-width CJK punctuation.",
                )
            )
