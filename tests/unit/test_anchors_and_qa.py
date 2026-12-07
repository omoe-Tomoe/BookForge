"""Unit tests for AnchorProtector and all 6 deterministic QA hard gates (fault injection)."""

from __future__ import annotations

import pytest

from bookforge.parsers.anchors import AnchorProtector
from bookforge.qa import DeterministicQAGate
from bookforge.schemas import (
    Block,
    BlockKind,
    Glossary,
    GlossaryTerm,
    QACategory,
    QAStatus,
    TranslationState,
)


@pytest.mark.unit
def test_anchor_protector_locks_and_restores_all_token_types() -> None:
    protector = AnchorProtector()
    src = (
        "Attention scales as O(n^2) with $E = mc^2$, uses `bookforge_init()`, "
        "links to https://example.org/docs, and cites[1]."
    )
    protected, anchors = protector.protect(src)

    assert "O(n^2)" not in protected
    assert "$E = mc^2$" not in protected
    assert "`bookforge_init()`" not in protected
    assert "https://example.org/docs" not in protected
    assert "[1]" not in protected
    assert len(anchors) == 5
    assert protector.restore(protected, anchors) == src


@pytest.mark.unit
def test_anchor_protector_does_not_treat_currency_as_latex() -> None:
    protector = AnchorProtector()
    src = "Cost dropped from $120 to $69.60 per million requests."
    protected, anchors = protector.protect(src)
    assert anchors == {}
    assert protected == src


def _make_clean_block_and_glossary() -> tuple[Block, Glossary]:
    protector = AnchorProtector()
    src = (
        "Attention cost scales as O(n^2) with Context Window length[1], "
        "and caching reduces Latency by 42% (saving $120 in 2026)."
    )
    protected, anchors = protector.protect(src)
    block = Block(
        block_id="ch01_p001_b001",
        chapter_id="ch_01",
        page=1,
        order=0,
        kind=BlockKind.PARAGRAPH,
        source_text=src,
        protected_text=protected,
        anchors=anchors,
        translation=TranslationState(
            final_zh=(
                "注意力开销随上下文窗口长度按 {{FORMULA_1}} 增长{{FOOTNOTE_1}}，"
                "启用缓存后延迟降低 42%（2026 年可节省 $120）。"
            )
        ),
    )
    glossary = Glossary(
        terms=[
            GlossaryTerm(
                term_id="t_001",
                en="Context Window",
                zh="上下文窗口",
                strict=True,
                forbidden=["内容窗口", "语境窗"],
            ),
            GlossaryTerm(
                term_id="t_002",
                en="Latency",
                zh="延迟",
                strict=False,
                aliases=["时延"],
                forbidden=["潜伏期"],
            ),
        ]
    )
    return block, glossary


@pytest.mark.unit
def test_qa_gate_passes_clean_translation() -> None:
    block, glossary = _make_clean_block_and_glossary()
    report = DeterministicQAGate().evaluate_blocks("demo", [block], glossary)
    assert report.status == QAStatus.PASS
    assert report.error_count == 0
    assert report.warning_count == 0


@pytest.mark.unit
@pytest.mark.parametrize(
    ("fault_name", "mutated_zh", "expected_category"),
    [
        (
            "missing_footnote",
            "注意力开销随上下文窗口长度按 {{FORMULA_1}} 增长，启用缓存后延迟降低 42%（2026 年可节省 $120）。",
            QACategory.ANCHOR_FIDELITY,
        ),
        (
            "mutated_formula",
            "注意力开销随上下文窗口长度按 O(n^3) 增长{{FOOTNOTE_1}}，启用缓存后延迟降低 42%（2026 年可节省 $120）。",
            QACategory.ANCHOR_FIDELITY,
        ),
        (
            "forbidden_glossary_term",
            "注意力开销随内容窗口长度按 {{FORMULA_1}} 增长{{FOOTNOTE_1}}，启用缓存后潜伏期降低 42%（2026 年可节省 $120）。",
            QACategory.GLOSSARY_FORBIDDEN,
        ),
        (
            "mutated_numeric_value",
            "注意力开销随上下文窗口长度按 {{FORMULA_1}} 增长{{FOOTNOTE_1}}，启用缓存后延迟降低 45%（2026 年可节省 $120）。",
            QACategory.NUMERIC_CONSISTENCY,
        ),
        (
            "untranslated_english_residual",
            "注意力开销随上下文窗口长度按 {{FORMULA_1}} 增长{{FOOTNOTE_1}}，and caching reduces latency significantly 延迟降低 42%（2026 年可节省 $120）。",
            QACategory.UNTRANSLATED_RESIDUAL,
        ),
        (
            "halfwidth_cjk_punctuation",
            "注意力开销随上下文窗口长度按 {{FORMULA_1}} 增长{{FOOTNOTE_1}}, 启用缓存后延迟降低 42%（2026 年可节省 $120）。",
            QACategory.CJK_PUNCTUATION,
        ),
    ],
)
def test_qa_gate_fault_injection_blocks_all_six_defect_classes(
    fault_name: str,
    mutated_zh: str,
    expected_category: QACategory,
) -> None:
    """Verify deterministic QA gate blocks all six defect categories."""
    block, glossary = _make_clean_block_and_glossary()
    block.translation.final_zh = mutated_zh
    report = DeterministicQAGate().evaluate_blocks("demo", [block], glossary)
    assert report.status == QAStatus.BLOCKED, f"Fault '{fault_name}' was not blocked!"
    assert report.error_count >= 1
    categories = {issue.category for issue in report.issues}
    assert expected_category in categories, (
        f"Expected {expected_category} for '{fault_name}', got {categories}"
    )


@pytest.mark.unit
def test_soft_glossary_emits_warning_not_error() -> None:
    block, glossary = _make_clean_block_and_glossary()
    # Replace '延迟' with unlisted neutral phrasing '响应速度' -> soft term warning, still PASS
    block.translation.final_zh = (
        "注意力开销随上下文窗口长度按 {{FORMULA_1}} 增长{{FOOTNOTE_1}}，"
        "启用缓存后响应速度提升 42%（2026 年可节省 $120）。"
    )
    report = DeterministicQAGate().evaluate_blocks("demo", [block], glossary)
    assert report.status == QAStatus.PASS
    assert report.error_count == 0
    assert report.warning_count == 1
    assert report.issues[0].category == QACategory.GLOSSARY_SOFT


@pytest.mark.unit
def test_japanese_source_qa_gate_catches_untranslated_kana_and_allows_glosses() -> None:
    from bookforge.parsers.pdf_spatial import _join_wrapped_lines
    from bookforge.parsers.triage import _detect_simple_lang

    assert _detect_simple_lang("本書はアニメ制作を中心とする重要用語を解説した用語集です。") == "ja"
    assert _join_wrapped_lines(["本書はアニメ制作を", "中心とする用語集です。"]) == "本書はアニメ制作を中心とする用語集です。"

    ja_block = Block(
        block_id="ch01_p001_b001",
        chapter_id="ch_01",
        page=1,
        order=0,
        kind=BlockKind.PARAGRAPH,
        source_text="本書はアニメ制作を中心とする用語集です。",
        protected_text="本書はアニメ制作を中心とする用語集です。",
        translation=TranslationState(
            final_zh="本书是一本以动画制作为核心的术语词典（アニメ用語事典）。"
        ),
    )
    empty_gloss = Glossary(terms=[])
    ok_rep = DeterministicQAGate().evaluate_blocks("ja_demo", [ja_block], empty_gloss)
    assert ok_rep.status == QAStatus.PASS

    ja_block.translation.final_zh = "本书はアニメ制作を中心とする术语词典です。"
    bad_rep = DeterministicQAGate().evaluate_blocks("ja_demo", [ja_block], empty_gloss)
    assert bad_rep.status == QAStatus.BLOCKED
    assert any(i.category == QACategory.UNTRANSLATED_RESIDUAL for i in bad_rep.issues)

