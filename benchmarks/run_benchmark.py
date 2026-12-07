"""Reproducible BookForge benchmark suite across EPUB, single-column PDF, and 2-column academic PDF."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Any

from tests.fixtures.generator import (
    create_sample_academic_2col_pdf,
    create_sample_epub,
    create_sample_tech_pdf,
)
from tests.unit.test_epub_and_mcp import SAMPLE_EPUB_TRANSLATIONS
from tests.unit.test_pdf_overlay_plugins_and_impact import _translate_academic_block
from tests.unit.test_pdf_spatial_and_typst import _translate_tech_block

from bookforge.schemas import ChartSeries, ChartSpec, ChunkTranslationInput, GlossaryTerm, QAStatus
from bookforge.service import BookForgeService


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000.0, 2)


def run_all_benchmarks(output_dir: Path | None = None) -> dict[str, Any]:
    """Run deterministic end-to-end benchmarks and return structured timing & quality metrics."""
    results: dict[str, Any] = {"books": []}

    with tempfile.TemporaryDirectory(prefix="bookforge_bench_") as tmp:
        root = output_dir.resolve() if output_dir else Path(tmp)
        inputs_dir = root / "inputs"
        ws_dir = root / "workspace"
        inputs_dir.mkdir(parents=True, exist_ok=True)

        svc = BookForgeService(ws_dir)
        svc.init(client_preset="none", overwrite=True)

        glossary = [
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
                aliases=["时延", "耗时"],
                forbidden=["潜伏期"],
            ),
        ]

        # 1. Sample Multi-Chapter Illustrated EPUB
        epub_path = create_sample_epub(inputs_dir / "sample_book.epub")
        results["books"].append(
            _bench_book(
                svc=svc,
                slug="bench_epub",
                label="Multi-Chapter Illustrated EPUB (3 chapters, inline tags, table, shared PNG)",
                source_path=epub_path,
                glossary=glossary,
                title_zh="现代书籍翻译工程系统",
                translator=lambda s, p: SAMPLE_EPUB_TRANSLATIONS.get(s, p),
                formats=["epub", "bilingual_html"],
                run_visual=False,
            )
        )

        # 2. Sample Single-Column Native Technical PDF (Typst Reflow + EPUB + Bilingual HTML + Visual Diff)
        tech_pdf = create_sample_tech_pdf(inputs_dir / "sample_tech_book.pdf")
        results["books"].append(
            _bench_book(
                svc=svc,
                slug="bench_tech_pdf",
                label="Single-Column Technical PDF (3 pages, table, multi-line footnote, formulas, shared XObject)",
                source_path=tech_pdf,
                glossary=glossary,
                title_zh="上下文窗口与书籍翻译工程",
                translator=_translate_tech_block,
                formats=["pdf", "epub", "bilingual_html"],
                run_visual=True,
            )
        )

        # 3. Sample Two-Column Academic Paper PDF (Overlay + Localized Chart + Visual Diff + Incremental Impact)
        paper_pdf = create_sample_academic_2col_pdf(inputs_dir / "sample_academic_2col.pdf")
        results["books"].append(
            _bench_book(
                svc=svc,
                slug="bench_academic_2col",
                label="Two-Column Academic Paper PDF (2-col layout, localized chart redraw, coordinate overlay)",
                source_path=paper_pdf,
                glossary=glossary,
                title_zh="面向多栏学术论文的确定性翻译质量门禁",
                translator=lambda s, p: _translate_academic_block(s, p, verbose_tight_box=False),
                formats=["overlay_pdf", "bilingual_html"],
                run_visual=True,
                redraw_chart=True,
                run_impact=True,
            )
        )

    return results


def _bench_book(
    svc: BookForgeService,
    slug: str,
    label: str,
    source_path: Path,
    glossary: list[GlossaryTerm],
    title_zh: str,
    translator: Any,
    formats: list[str],
    run_visual: bool,
    redraw_chart: bool = False,
    run_impact: bool = False,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    manifest = svc.triage(slug, source_path)
    triage_ms = _ms(t0)

    t0 = time.perf_counter()
    ingest_info = svc.ingest(slug)
    ingest_ms = _ms(t0)

    svc.bible_upsert(slug, terms=glossary, title_zh=title_zh, approve_checkpoint=True)

    chart_ms = 0.0
    chart_glyph_warnings = 0
    if redraw_chart:
        t0 = time.perf_counter()
        chart_res = svc.chart_redraw(
            slug,
            asset_id="img_001",
            spec=ChartSpec(
                chart_type="bar",
                title="不同上下文窗口下的推理延迟对比",
                x_label="上下文窗口（词元数）",
                y_label="延迟（毫秒 ms）",
                categories=["8K", "32K", "64K", "128K"],
                series=[ChartSeries(label="优化后延迟", values=[12.4, 18.5, 29.0, 44.2])],
            ),
        )
        chart_ms = _ms(t0)
        chart_glyph_warnings = len(chart_res["glyph_missing_warnings"])

    t0 = time.perf_counter()
    committed_blocks = 0
    while True:
        chunk = svc.get_chunk(slug, max_tokens=1800)
        if not chunk.blocks:
            break
        commits = [
            ChunkTranslationInput(
                block_id=b.block_id,
                final_zh=translator(b.source_text, b.protected_text),
                mqm_score=96.0,
            )
            for b in chunk.blocks
        ]
        svc.commit_chunk(slug, commits)
        committed_blocks += len(commits)
    commit_ms = _ms(t0)

    t0 = time.perf_counter()
    qa = svc.qa_gate(slug)
    qa_ms = _ms(t0)
    assert qa.status == QAStatus.PASS, f"Benchmark QA failed for {slug}: {qa.issues}"

    t0 = time.perf_counter()
    rebuilt = svc.rebuild(slug, formats=formats)
    rebuild_ms = _ms(t0)

    visual_ms = 0.0
    visual_glyph_warnings = 0
    visual_pages = 0
    if run_visual:
        t0 = time.perf_counter()
        vd = svc.visual_diff(slug, dpi=150)
        visual_ms = _ms(t0)
        visual_glyph_warnings = len(vd.glyph_missing_warnings)
        visual_pages = len(vd.pages_rendered)

    impact_ms = 0.0
    impact_blocks = 0
    if run_impact:
        t0 = time.perf_counter()
        imp = svc.impact(slug, changed_terms=["Latency"], mark_stale=False)
        impact_ms = _ms(t0)
        impact_blocks = len(imp.affected_block_ids)

    return {
        "slug": slug,
        "label": label,
        "route": manifest.rebuild_route.value,
        "blocks": ingest_info["total_blocks"],
        "anchors_locked": ingest_info["total_anchors_locked"],
        "unique_images": ingest_info["unique_images"],
        "qa_status": qa.status.value,
        "qa_errors": qa.error_count,
        "mqm_baseline": 96.0,
        "triage_ms": triage_ms,
        "ingest_ms": ingest_ms,
        "commit_ms": commit_ms,
        "qa_ms": qa_ms,
        "rebuild_ms": rebuild_ms,
        "chart_redraw_ms": chart_ms,
        "visual_diff_ms": visual_ms,
        "visual_pages": visual_pages,
        "glyph_missing_warnings": visual_glyph_warnings + chart_glyph_warnings,
        "impact_query_ms": impact_ms,
        "impact_affected_blocks": impact_blocks,
        "outputs": {k: v.get("path") for k, v in rebuilt["outputs"].items()},
    }


if __name__ == "__main__":
    data = run_all_benchmarks()
    print(json.dumps(data, ensure_ascii=False, indent=2))
