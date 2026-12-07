"""Unit and integration tests for EPUB loop, CLI, MCP Server, and QABlockedError enforcement."""

from __future__ import annotations

import json
from pathlib import Path

import ebooklib
import pytest
from ebooklib import epub
from tests.fixtures.generator import create_sample_epub
from typer.testing import CliRunner

from bookforge.cli import app as cli_app
from bookforge.mcp_server import create_mcp_server
from bookforge.schemas import ChunkTranslationInput, GlossaryTerm, QAStatus
from bookforge.service import BookForgeService, QABlockedError

SAMPLE_EPUB_TRANSLATIONS: dict[str, str] = {
    "Chapter 1: Foundations of Context Window Design": "第 1 章：上下文窗口设计基础",
    "In modern language models, Context Window memory scales at O(n^2) with sequence length1.": (
        "在现代语言模型中，{{INLINE_1_OPEN}}上下文窗口{{INLINE_1_CLOSE}}的显存占用随序列长度按 {{INLINE_CODE_1}} 增长{{FOOTNOTE_1}}。"
    ),
    "Caching cuts inference Latency by 42% and reduces serving cost from $120 to $69.60 per million requests. See https://example.org/bookforge for benchmarks.": (
        "缓存可将推理延迟降低 42%，并将每百万次请求的服务成本从 $120 降至 $69.60。基准测试详见 {{URL_1}}。"
    ),
    "Deterministic verification guarantees zero structural drift across long books.": (
        "确定性校验可确保长篇书籍翻译过程中不发生任何结构漂移。"
    ),
    "Figure 1.1: Context Window scaling behavior across four sequence budgets.": (
        "图 1.1：四种序列预算下的上下文窗口扩展表现。"
    ),
    "Chapter 2: Latency and Throughput Benchmarks": "第 2 章：延迟与吞吐量基准测试",
    "We evaluated Latency across three production clusters in 2026.": (
        "我们在 2026 年于三个生产集群上评估了{{INLINE_1_OPEN}}延迟{{INLINE_1_CLOSE}}表现。"
    ),
    "Baseline throughput reached 1,250 tokens per second.": "基线吞吐量达到每秒 1,250 个词元。",
    "Optimized Context Window routing improved throughput by 35%.": (
        "优化后的上下文窗口路由将吞吐量提升了 35%。"
    ),
    "Metric": "指标",
    "Value": "数值",
    "Context Window": "上下文窗口",
    "128,000": "128,000",
    "Latency": "延迟",
    "18.5 ms": "18.5 ms",
    "Chapter 3: Production Rollout": "第 3 章：生产环境上线",
    "Teams inspect every release with deterministic quality gates before shipping.": (
        "团队在每次发布上线前都会通过{{INLINE_1_OPEN}}确定性质量门禁{{INLINE_1_CLOSE}}进行全面核验。"
    ),
    "Figure 3.1: Reused diagram confirming zero duplicate image assets.": (
        "图 3.1：复用插图以验证零重复图片资源提取。"
    ),
}


@pytest.mark.unit
def test_epub_full_loop_qa_blocking_and_roundtrip(tmp_path: Path) -> None:
    epub_path = create_sample_epub(tmp_path / "inputs" / "sample_book.epub")
    svc = BookForgeService(tmp_path / "ws")

    init_res = svc.init(client_preset="all")
    assert (tmp_path / "ws" / "WORKFLOW.md").exists()
    assert (tmp_path / "ws" / ".mcp.json").exists()
    assert (tmp_path / "ws" / ".cursor" / "mcp.json").exists()
    assert len(init_res["created_files"]) >= 5

    manifest = svc.triage("sample_epub", epub_path)
    assert manifest.triage is not None
    assert manifest.triage.chapter_count == 3
    assert manifest.triage.unique_image_count == 2  # cover + 1 shared diagram

    ingest_res = svc.ingest("sample_epub")
    assert ingest_res["chapters"] == 3
    assert ingest_res["unique_images"] == 2
    assert ingest_res["total_anchors_locked"] >= 6

    # Upsert two-tier glossary & approve checkpoint
    svc.bible_upsert(
        "sample_epub",
        terms=[
            GlossaryTerm(
                term_id="t_001",
                en="Context Window",
                zh="上下文窗口",
                strict=True,
                forbidden=["内容窗口"],
            ),
            GlossaryTerm(
                term_id="t_002",
                en="Latency",
                zh="延迟",
                strict=False,
                aliases=["时延"],
                forbidden=["潜伏期"],
            ),
        ],
        title_zh="现代书籍翻译工程系统",
        approve_checkpoint=True,
    )

    # Attempting rebuild before translation MUST be blocked by QA gate
    with pytest.raises(QABlockedError):
        svc.rebuild("sample_epub")

    # Iterate through chunks and translate every block
    while True:
        chunk = svc.get_chunk("sample_epub", max_tokens=500)
        if not chunk.blocks:
            break
        commits = []
        for blk in chunk.blocks:
            zh = SAMPLE_EPUB_TRANSLATIONS.get(blk.source_text, blk.protected_text)
            commits.append(
                ChunkTranslationInput(block_id=blk.block_id, final_zh=zh, mqm_score=96.0)
            )
        svc.commit_chunk("sample_epub", commits)

    qa = svc.qa_gate("sample_epub")
    assert qa.status == QAStatus.PASS, f"Unexpected QA issues: {qa.issues}"

    rebuilt = svc.rebuild("sample_epub", formats=["epub", "bilingual_html"])
    assert rebuilt["outputs"]["epub"]["valid"] is True
    assert rebuilt["outputs"]["epub"]["replaced_blocks"] >= 15

    # Verify round-trip EPUB contains Chinese text, preserved inline <code> & <sup>, CSS, TOC & images
    out_epub = Path(rebuilt["outputs"]["epub"]["path"])
    reloaded = epub.read_epub(str(out_epub))
    assert reloaded.get_metadata("DC", "language")[0][0] == "zh-CN"
    # Inspect raw stored chapter XHTML inside the EPUB container (what real readers load)
    docs = {
        item.get_name(): (
            item.content.decode("utf-8") if isinstance(item.content, bytes) else str(item.content)
        )
        for item in reloaded.get_items_of_type(ebooklib.ITEM_DOCUMENT)
    }
    ch1_html = docs["OEBPS/ch01.xhtml"]
    assert "<em>上下文窗口</em>" in ch1_html
    assert "<code>O(n^2)</code>" in ch1_html
    assert "<sup>1</sup>" in ch1_html
    assert 'lang="zh-CN"' in ch1_html
    assert "bookforge-cjk.css" in ch1_html
    assert "main.css" in ch1_html
    reloaded_imgs = [
        it
        for it in reloaded.get_items()
        if it.get_type() in (ebooklib.ITEM_IMAGE, ebooklib.ITEM_COVER)
        or (getattr(it, "media_type", "") or "").startswith("image/")
    ]
    assert len(reloaded_imgs) == 2
    assert Path(rebuilt["outputs"]["bilingual_html"]["path"]).exists()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cli_and_mcp_server_tool_registration(tmp_path: Path) -> None:
    runner = CliRunner()
    epub_path = create_sample_epub(tmp_path / "sample.epub")
    ws = tmp_path / "cli_ws"

    res_init = runner.invoke(cli_app, ["init", "-w", str(ws), "--client", "claude", "--json"])
    assert res_init.exit_code == 0, res_init.output
    assert json.loads(res_init.output)["client_preset"] == "claude"

    res_triage = runner.invoke(
        cli_app, ["triage", "cli_book", str(epub_path), "-w", str(ws), "--json"]
    )
    assert res_triage.exit_code == 0, res_triage.output
    assert json.loads(res_triage.output)["source_format"] == "epub"

    res_ingest = runner.invoke(cli_app, ["ingest", "cli_book", "-w", str(ws), "--json"])
    assert res_ingest.exit_code == 0, res_ingest.output
    assert json.loads(res_ingest.output)["chapters"] == 3

    # Verify MCP server exposes core workflow tools and executes calls cleanly
    mcp = create_mcp_server(default_workspace=ws)
    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    required = {
        "bookforge_init",
        "bookforge_triage",
        "bookforge_ingest",
        "bookforge_get_chunk",
        "bookforge_commit_chunk",
        "bookforge_bible_upsert",
        "bookforge_qa_gate",
        "bookforge_impact",
        "bookforge_rebuild",
        "bookforge_visual_diff",
        "bookforge_status",
        "bookforge_sync",
        "bookforge_chart_redraw",
        "bookforge_image_extract",
        "bookforge_image_scan",
        "bookforge_image_patch",
        "bookforge_image_render",
        "bookforge_block_inspect",
        "bookforge_block_merge",
        "bookforge_block_patch",
    }
    assert required == tool_names

    # Exercise an actual MCP tool call via call_tool
    result = await mcp.call_tool("bookforge_status", {"params": {"book_slug": "cli_book"}})
    payload_text = result[0].text if isinstance(result, list) else str(result)
    assert "cli_book" in payload_text
