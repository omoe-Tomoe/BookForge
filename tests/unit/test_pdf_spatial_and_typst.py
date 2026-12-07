"""Unit & integration tests for PDF spatial parsing, Typst reflow, and Visual Diff."""

from __future__ import annotations

from pathlib import Path

import pytest
from pypdf import PdfReader
from tests.fixtures.generator import create_sample_tech_pdf

from bookforge.parsers import PdfSpatialParser
from bookforge.schemas import BlockKind, ChunkTranslationInput, GlossaryTerm, QAStatus, RebuildRoute
from bookforge.service import BookForgeService


@pytest.mark.unit
def test_pdf_spatial_parser_fidelity_table_mask_footnote_and_xobject_dedup(tmp_path: Path) -> None:
    """Verify multi-line footnote non-truncation, table isolation, shared XObject dedup, and anchors."""
    pdf_path = create_sample_tech_pdf(tmp_path / "sample_tech_book.pdf")
    images_dir = tmp_path / "images"
    book_ir = PdfSpatialParser().parse(pdf_path, book_slug="tech_book", images_dir=images_dir)

    all_blocks = book_ir.all_blocks
    assert len(book_ir.chapters) == 3

    # 1. Running headers & bare page numbers suppressed
    all_texts = [b.source_text for b in all_blocks]
    assert not any(t.strip() == "Modern Book Translation Engineering" for t in all_texts)
    assert not any(t.strip() in {"1", "2", "3"} for t in all_texts)

    # 2. Multi-line footnote on page 1 must NOT be truncated
    footnotes = [b for b in all_blocks if b.kind == BlockKind.FOOTNOTE]
    assert len(footnotes) == 1
    fn = footnotes[0]
    assert "Notice that quadratic" in fn.source_text
    assert "FlashAttention tiling optimizations across long documents." in fn.source_text
    assert any("O(n^2)" in v for v in fn.anchors.values())

    # 3. Table cells isolated and NEVER bleeding into body paragraphs
    table_cells = [b for b in all_blocks if b.kind == BlockKind.TABLE_CELL]
    assert len(table_cells) == 9
    assert {c.source_text for c in table_cells} >= {"Metric", "Baseline", "Optimized", "94.5 ms", "128,000"}

    page2_body = [
        b for b in all_blocks if b.page == 2 and b.kind in (BlockKind.PARAGRAPH, BlockKind.HEADING)
    ]
    page2_body_joined = "\n".join(b.source_text for b in page2_body)
    assert "94.5 ms" not in page2_body_joined
    assert "Baseline" not in page2_body_joined
    assert "Optimized" not in page2_body_joined
    assert "strictly separated from table cells" in page2_body_joined

    # 4. Shared XObject image on pages 1 & 3 deduplicated to ONE unique asset
    assert len(book_ir.images) == 1
    asset = book_ir.images[0]
    assert asset.pages == [1, 3]
    extracted_files = list(images_dir.glob("*"))
    assert len(extracted_files) == 1

    # 5. All untranslatable anchors locked
    all_anchor_vals = {v for b in all_blocks for v in b.anchors.values()}
    assert "O(n^2)" in all_anchor_vals
    assert "$E = mc^2$" in all_anchor_vals
    assert "https://example.org/bookforge" in all_anchor_vals
    assert "[1]" in all_anchor_vals


def _translate_tech_block(src: str, protected: str) -> str:
    """Deterministic faithful Chinese mapping for the synthetic technical PDF fixture."""
    mapping = {
        "Chapter 1: Context Window Scaling": "第 1 章：上下文窗口扩展机制",
        "Chapter 2: Benchmark Tables and Tooling": "第 2 章：基准测试表格与工程工具",
        "Chapter 3: Visual Verification Loop": "第 3 章：视觉验证闭环",
        "Figure 1.1: Context Window memory scaling curve.": "图 1.1：上下文窗口显存占用扩展曲线。",
        "Figure 3.1: Shared diagram rendered again on page 3.": "图 3.1：在第 3 页复用的共享示意图。",
        "Metric": "指标",
        "Baseline": "基线方案",
        "Optimized": "优化方案",
        "Context Window": "上下文窗口",
        "32,000": "32,000",
        "128,000": "128,000",
        "Latency": "延迟",
        "94.5 ms": "94.5 ms",
        "18.5 ms": "18.5 ms",
    }
    if src in mapping:
        return mapping[src]
    if "Modern transformer architectures" in src:
        return (
            "现代 Transformer 架构在上下文窗口扩大时会呈现二次方注意力复杂度 {{FORMULA_1}}{{FOOTNOTE_1}}。"
            "在生产部署中，显存带宽会使延迟增加多达 42%，同时单节点 GPU 成本达到 $120。"
        )
    if "Energy equivalence" in src:
        return (
            "质能等价公式 {{FORMULA_1}} 与算法扩展规律一样遵循严格的符号不变量。"
            "可复现构建文档托管于 {{URL_1}}。"
        )
    if "Notice that quadratic" in src:
        return (
            "1 请注意，二次方 {{FORMULA_1}} 复杂度假设采用稠密因果注意力，尚未启用稀疏分块路由或跨长文档的 FlashAttention 分块优化。"
        )
    if "Table 2.1 summarizes" in src:
        return "表 2.1 总结了 2026 年引入 SQLite WAL 状态持久化与确定性校验门禁后取得的延迟优化成果。"
    if "Body text below the table" in src:
        return "表格下方的正文必须与表格单元格严格分离。任何表头或数值列均不得渗入本段正文。"
    if "Reusing the exact same XObject" in src:
        return "在第 3 页复用完全相同的 XObject 图片可验证 SHA-256 去重机制在全书范围内仅提取一份唯一图片文件。"
    return protected


@pytest.mark.unit
@pytest.mark.visual
def test_pdf_reflow_typst_rebuild_and_visual_diff(tmp_path: Path) -> None:
    """Verify Typst PDF compilation, pypdf validation, IR-to-EPUB export, and visual diff glyph check."""
    pdf_path = create_sample_tech_pdf(tmp_path / "inputs" / "sample_tech_book.pdf")
    svc = BookForgeService(tmp_path / "ws")

    manifest = svc.triage("tech_book", pdf_path)
    assert manifest.rebuild_route == RebuildRoute.REFLOW_TYPESET
    assert manifest.triage is not None
    assert manifest.triage.table_count >= 1
    assert manifest.triage.unique_image_count == 1

    svc.ingest("tech_book")
    svc.bible_upsert(
        "tech_book",
        terms=[
            GlossaryTerm(term_id="t_001", en="Context Window", zh="上下文窗口", strict=True),
            GlossaryTerm(term_id="t_002", en="Latency", zh="延迟", strict=False, aliases=["时延"]),
        ],
        title_zh="现代书籍翻译工程系统",
        approve_checkpoint=True,
    )

    while True:
        chunk = svc.get_chunk("tech_book", max_tokens=1000)
        if not chunk.blocks:
            break
        commits = [
            ChunkTranslationInput(
                block_id=b.block_id,
                final_zh=_translate_tech_block(b.source_text, b.protected_text),
                mqm_score=96.0,
            )
            for b in chunk.blocks
        ]
        svc.commit_chunk("tech_book", commits)

    qa = svc.qa_gate("tech_book")
    assert qa.status == QAStatus.PASS, f"Unexpected QA issues: {qa.issues}"

    rebuilt = svc.rebuild("tech_book", formats=["pdf", "epub", "bilingual_html"])
    pdf_info = rebuilt["outputs"]["pdf"]
    assert pdf_info["valid"] is True
    assert pdf_info["page_count"] >= 3
    assert len(pdf_info["embedded_fonts"]) >= 1

    # Independent pypdf verification
    reader = PdfReader(pdf_info["path"])
    assert len(reader.pages) == pdf_info["page_count"]
    full_text = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert "上下文窗口" in full_text
    assert "O(n^2)" in full_text

    # Also verify PDF -> EPUB and Bilingual HTML succeeded
    assert rebuilt["outputs"]["epub"]["valid"] is True
    assert Path(rebuilt["outputs"]["bilingual_html"]["path"]).exists()

    # Visual Diff rendering & 0 Glyph Missing warnings
    diff_res = svc.visual_diff("tech_book", pages=[1, 2, 3], dpi=120)
    assert diff_res.passed is True
    assert diff_res.glyph_missing_warnings == []
    assert len(diff_res.pages_rendered) == 3
    for pg in diff_res.pages_rendered:
        assert Path(pg.image_path).exists()
        assert pg.width > 800 and pg.height > 800
