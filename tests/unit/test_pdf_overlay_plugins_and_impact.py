"""Unit & integration tests for 2-column PDF overlay, parser plugins, chart redraw, and impact tracking."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from pypdf import PdfReader
from tests.fixtures.generator import create_sample_academic_2col_pdf

from bookforge.parsers import DoclingPdfParser, MinerUPdfParser, list_pdf_parsers
from bookforge.schemas import (
    BlockKind,
    BlockStatus,
    ChartSeries,
    ChartSpec,
    ChunkTranslationInput,
    GlossaryTerm,
    QAStatus,
    RebuildRoute,
)
from bookforge.service import BookForgeService


def _translate_academic_block(src: str, protected: str, verbose_tight_box: bool = False) -> str:
    if "Deterministic Translation Gates" in src:
        return "面向多栏学术论文的确定性翻译质量门禁"
    if "Ada Lin, Grace Chen" in src:
        return "林艾达、陈格蕾丝 — 系统出版实验室，2026"
    if src.strip() == "1. Introduction":
        return "1. 引言"
    if "Scientific papers rely on dense" in src:
        return (
            "学术论文通常采用紧凑的双栏版面，其中 {{FORMULA_1}} 等公式与插图紧密对应。"
            "扩大上下文窗口会使显存压力增加 42%，因此精准追踪延迟指标至关重要。"
        )
    if src.strip() == "2. Method":
        return "2. 方法"
    if "Our layout-preserving overlay" in src:
        return (
            "我们的版面锁定回填引擎会擦除原始边界框内的源语言文本，"
            "并在译文超出目标几何空间时自动启用三级行距与字号降级自适应策略。"
        )
    if "Tight box note" in src:
        if verbose_tight_box:
            return (
                "紧凑边界框补充说明：在本项极其严苛的对比实验条件下，经过多轮端到端缓存优化与流水线重排后，"
                "系统的整体平均延迟显著下降了 35%，并且该说明故意拉长以验证三级溢出告警与视觉标红机制是否准确触发。"
            )
        return "紧凑框说明：延迟下降 35%。"
    if src.strip() == "3. Experimental Results":
        return "3. 实验结果"
    if "Across 12 benchmark documents" in src:
        return (
            "在全部 12 份基准文档测试中，确定性质量门禁在零模型推理开销下拦截了 100% 的注入锚点、"
            "术语、数值与标点故障。"
        )
    if "Figure 1: Latency comparison" in src:
        return "图 1：上下文窗口预算从 8,000 到 128,000 词元区间的延迟对比。"
    if src.strip() == "4. Conclusion":
        return "4. 结论"
    if "Combining strict Pydantic BookIR" in src:
        return "将严格的 Pydantic BookIR 数据契约与视觉对比验证相结合，可为学术文献提供可靠的中文译本。"
    return protected


@pytest.mark.unit
@pytest.mark.visual
def test_2col_pdf_overlay_3tier_fallback_chart_redraw_and_incremental_impact(tmp_path: Path) -> None:
    """Verify 2-column routing, 3-tier overlay fallback, vector chart localization, and glossary impact."""
    pdf_path = create_sample_academic_2col_pdf(tmp_path / "inputs" / "academic_2col.pdf")
    svc = BookForgeService(tmp_path / "ws")

    manifest = svc.triage("paper_2col", pdf_path)
    assert manifest.triage is not None
    assert manifest.triage.avg_columns >= 1.55
    assert manifest.rebuild_route == RebuildRoute.LAYOUT_PRESERVING

    ingest_res = svc.ingest("paper_2col")
    assert ingest_res["unique_images"] == 1

    # Verify reading order: Introduction (left col) precedes Experimental Results (right col)
    state = svc._state("paper_2col")
    blocks = state.list_blocks()
    texts = [b.source_text for b in blocks]
    intro_idx = next(i for i, t in enumerate(texts) if "1. Introduction" in t)
    method_idx = next(i for i, t in enumerate(texts) if "2. Method" in t)
    results_idx = next(i for i, t in enumerate(texts) if "3. Experimental Results" in t)
    assert intro_idx < method_idx < results_idx

    svc.bible_upsert(
        "paper_2col",
        terms=[
            GlossaryTerm(term_id="t_001", en="Context Window", zh="上下文窗口", strict=True),
            GlossaryTerm(term_id="t_002", en="Latency", zh="延迟", strict=True, forbidden=["潜伏期"]),
        ],
        title_zh="面向多栏学术论文的确定性翻译质量门禁",
        approve_checkpoint=True,
    )

    chart_spec = ChartSpec(
        chart_type="bar",
        title="不同上下文窗口下的推理延迟对比",
        x_label="上下文窗口（词元数）",
        y_label="延迟（毫秒 ms）",
        categories=["8K", "32K", "64K", "128K"],
        series=[ChartSeries(label="优化后延迟", values=[12.4, 18.5, 29.0, 44.2])],
    )
    chart_res = svc.chart_redraw("paper_2col", asset_id="img_001", spec=chart_spec)
    assert chart_res["passed"] is True
    assert chart_res["glyph_missing_warnings"] == []
    assert Path(chart_res["localized_png"]).exists()
    assert Path(chart_res["localized_svg"]).exists()

    while True:
        chunk = svc.get_chunk("paper_2col", max_tokens=2000)
        if not chunk.blocks:
            break
        commits = [
            ChunkTranslationInput(
                block_id=b.block_id,
                final_zh=_translate_academic_block(
                    b.source_text, b.protected_text, verbose_tight_box=True
                ),
                mqm_score=95.0,
            )
            for b in chunk.blocks
        ]
        svc.commit_chunk("paper_2col", commits)

    qa = svc.qa_gate("paper_2col")
    assert qa.status == QAStatus.PASS, f"Unexpected QA issues: {qa.issues}"

    rebuilt = svc.rebuild("paper_2col", formats=["overlay_pdf", "bilingual_html"])
    ov = rebuilt["outputs"]["overlay_pdf"]
    assert ov["valid"] is True
    assert ov["page_count"] == 1
    assert ov["tier3_overflow_warnings"] >= 1
    assert Path(ov["overflow_report_path"]).exists()
    ov_json = json.loads(Path(ov["overflow_report_path"]).read_text(encoding="utf-8"))
    assert ov_json["overflow_count"] >= 1

    reader = PdfReader(ov["path"])
    assert len(reader.pages) == 1
    assert len(ov["embedded_fonts"]) >= 1

    diff_res = svc.visual_diff("paper_2col", pages=[1], dpi=120)
    assert diff_res.passed is True
    assert diff_res.glyph_missing_warnings == []
    assert diff_res.pages_rendered[0].overflow_warnings_on_page >= 1

    # Incremental glossary impact tracking
    expected_affected = [b.block_id for b in state.list_blocks() if "latency" in b.source_text.lower()]
    unaffected_ids = [b.block_id for b in state.list_blocks() if b.block_id not in expected_affected]
    unaffected_timestamps = {
        bid: state.get_block(bid).translation.updated_at  # type: ignore[union-attr]
        for bid in unaffected_ids
    }

    time.sleep(0.02)
    svc.bible_upsert(
        "paper_2col",
        terms=[
            GlossaryTerm(
                term_id="t_002",
                en="Latency",
                zh="时延",
                strict=True,
                forbidden=["潜伏期"],
            )
        ],
    )
    impact_rep = svc.impact("paper_2col", changed_terms=["Latency"])
    assert impact_rep.affected_block_ids == expected_affected
    assert impact_rep.marked_stale_count == len(expected_affected)

    for bid, ts_before in unaffected_timestamps.items():
        blk = state.get_block(bid)
        assert blk is not None
        assert blk.translation.status == BlockStatus.APPROVED
        assert blk.translation.updated_at == ts_before

    stale_chunk = svc.get_chunk("paper_2col", max_tokens=2000)
    assert [b.block_id for b in stale_chunk.blocks] == expected_affected

    recommits = []
    for b in stale_chunk.blocks:
        new_zh = _translate_academic_block(
            b.source_text, b.protected_text, verbose_tight_box=False
        ).replace("延迟", "时延")
        recommits.append(ChunkTranslationInput(block_id=b.block_id, final_zh=new_zh, mqm_score=97.0))
    svc.commit_chunk("paper_2col", recommits)

    assert svc.qa_gate("paper_2col").status == QAStatus.PASS
    rebuilt2 = svc.rebuild("paper_2col", formats=["overlay_pdf"])
    assert rebuilt2["outputs"]["overlay_pdf"]["tier3_overflow_warnings"] == 0


@pytest.mark.unit
def test_academic_parser_plugins_registration_and_adapters(tmp_path: Path) -> None:
    parsers = list_pdf_parsers()
    assert "pdf_spatial" in parsers and parsers["pdf_spatial"] is True
    assert "mineru" in parsers
    assert "docling" in parsers

    mineru = MinerUPdfParser()
    content_list = [
        {"type": "text", "text": "1. Quantum Attention", "text_level": 1, "page_idx": 0, "bbox": [50, 60, 500, 90]},
        {"type": "text", "text": "Complexity scales as O(n^2) with sequence length[1].", "page_idx": 0, "bbox": [50, 100, 500, 150]},
        {"type": "equation", "text": "$$E = mc^2$$", "page_idx": 0, "bbox": [120, 160, 420, 200]},
        {"type": "footnote", "text": "1 Detailed derivation in Appendix A.", "page_idx": 0, "bbox": [50, 740, 500, 770]},
    ]
    ir_m = mineru.convert_content_list(
        content_list, source_path=tmp_path / "paper.pdf", book_slug="m_book", images_dir=tmp_path / "imgs"
    )
    assert len(ir_m.all_blocks) == 4
    assert ir_m.all_blocks[1].anchors["{{FORMULA_1}}"] == "O(n^2)"
    assert ir_m.all_blocks[2].kind == BlockKind.FORMULA_BLOCK
    assert ir_m.all_blocks[3].kind == BlockKind.FOOTNOTE

    docling = DoclingPdfParser()
    doc_dict = {
        "texts": [
            {"label": "title", "text": "Neural Publishing Systems", "prov": [{"page_no": 1, "bbox": {"l": 50, "t": 40, "r": 540, "b": 80}}]},
            {"label": "paragraph", "text": "See https://example.org for source code.", "prov": [{"page_no": 1}]},
            {"label": "formula", "text": "\\sum_{i=1}^{n} x_i", "prov": [{"page_no": 1}]},
        ]
    }
    ir_d = docling.convert_docling_dict(doc_dict, source_path=tmp_path / "doc.pdf", book_slug="d_book")
    assert len(ir_d.all_blocks) == 3
    assert ir_d.all_blocks[1].anchors["{{URL_1}}"] == "https://example.org"
    assert ir_d.all_blocks[2].kind == BlockKind.FORMULA_BLOCK
