"""End-to-end integration tests exercising CLI and MCP pipelines across EPUB and PDF."""

from __future__ import annotations

import json
import time
from pathlib import Path

import ebooklib
import pytest
from ebooklib import epub
from pypdf import PdfReader
from tests.fixtures.generator import (
    create_sample_academic_2col_pdf,
    create_sample_epub,
    create_sample_tech_pdf,
)
from typer.testing import CliRunner

from bookforge.cli import app as cli_app
from bookforge.mcp_server import create_mcp_server
from bookforge.schemas import BlockStatus


def _extract_mcp_json(result: object) -> dict:
    """Extract JSON dict returned by MCPServer.call_tool across MCP SDK v1/v2 formats."""
    if isinstance(result, tuple) and result:
        first = result[0]
        if isinstance(first, list) and first and hasattr(first[0], "text"):
            return json.loads(first[0].text)
        if isinstance(result[-1], dict) and "result" in result[-1]:
            return json.loads(result[-1]["result"])
    if isinstance(result, list) and result and hasattr(result[0], "text"):
        return json.loads(result[0].text)
    if hasattr(result, "content") and result.content:
        return json.loads(result.content[0].text)
    raise AssertionError(f"Unrecognized MCP call_tool result shape: {result!r}")


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_mcp_end_to_end_epub_fault_block_resume_and_impact(tmp_path: Path) -> None:
    """Full end-to-end translation workflow driven through MCP tools."""
    ws = tmp_path / "mcp_ws"
    epub_path = create_sample_epub(tmp_path / "sample_book.epub")
    mcp = create_mcp_server(default_workspace=ws)

    # 1. Init workspace
    r_init = _extract_mcp_json(
        await mcp.call_tool(
            "bookforge_init",
            {"params": {"workspace_dir": str(ws), "client_preset": "all"}},
        )
    )
    assert Path(r_init["workspace_dir"]) == ws.resolve()
    assert (ws / "WORKFLOW.md").exists()

    # 2. Triage
    r_triage = _extract_mcp_json(
        await mcp.call_tool(
            "bookforge_triage",
            {"params": {"book_slug": "sample_epub", "source_path": str(epub_path)}},
        )
    )
    assert r_triage["source_format"] == "epub"
    assert r_triage["rebuild_route"] == "epub_inplace"

    # 3. Ingest
    r_ingest = _extract_mcp_json(
        await mcp.call_tool("bookforge_ingest", {"params": {"book_slug": "sample_epub"}})
    )
    assert r_ingest["chapters"] == 3
    assert r_ingest["unique_images"] == 2

    # 4. Build Translation Bible & approve checkpoint
    r_bible = _extract_mcp_json(
        await mcp.call_tool(
            "bookforge_bible_upsert",
            {
                "params": {
                    "book_slug": "sample_epub",
                    "title_zh": "现代书籍翻译工程系统",
                    "approve_checkpoint": True,
                    "terms": [
                        {
                            "term_id": "t_001",
                            "en": "Context Window",
                            "zh": "上下文窗口",
                            "strict": True,
                            "forbidden": ["内容窗口"],
                        },
                        {
                            "term_id": "t_002",
                            "en": "Latency",
                            "zh": "延迟",
                            "strict": True,
                            "forbidden": ["潜伏期"],
                        },
                    ],
                }
            },
        )
    )
    assert r_bible["bible_approved"] is True
    assert r_bible["total_terms"] == 2

    # 5. Translate chapter 1, simulate restart, verify idempotent resume
    from tests.unit.test_epub_and_mcp import SAMPLE_EPUB_TRANSLATIONS

    ch1_pkg = _extract_mcp_json(
        await mcp.call_tool(
            "bookforge_get_chunk",
            {"params": {"book_slug": "sample_epub", "chapter_id": "ch_01"}},
        )
    )
    assert len(ch1_pkg["blocks"]) > 0
    ch1_commits = [
        {
            "block_id": b["block_id"],
            "final_zh": SAMPLE_EPUB_TRANSLATIONS.get(b["source_text"], b["protected_text"]),
            "mqm_score": 96.0,
        }
        for b in ch1_pkg["blocks"]
    ]
    await mcp.call_tool(
        "bookforge_commit_chunk",
        {"params": {"book_slug": "sample_epub", "translations": ch1_commits}},
    )

    from bookforge.storage import StateManager

    st = StateManager.from_workspace(ws, "sample_epub")
    ch1_timestamps = {b.block_id: b.translation.updated_at for b in st.list_blocks("ch_01")}

    time.sleep(0.02)
    mcp_restarted = create_mcp_server(default_workspace=ws)

    injected_block_id = ""
    while True:
        pkg = _extract_mcp_json(
            await mcp_restarted.call_tool(
                "bookforge_get_chunk", {"params": {"book_slug": "sample_epub"}}
            )
        )
        if not pkg["blocks"]:
            break
        commits = []
        for b in pkg["blocks"]:
            zh = SAMPLE_EPUB_TRANSLATIONS.get(b["source_text"], b["protected_text"])
            if not injected_block_id and "Latency" in b["source_text"]:
                zh = zh.replace("延迟", "潜伏期")
                injected_block_id = b["block_id"]
            commits.append({"block_id": b["block_id"], "final_zh": zh, "mqm_score": 95.0})
        await mcp_restarted.call_tool(
            "bookforge_commit_chunk",
            {"params": {"book_slug": "sample_epub", "translations": commits}},
        )

    for bid, ts in ch1_timestamps.items():
        blk = st.get_block(bid)
        assert blk is not None and blk.translation.updated_at == ts

    # 6. QA gate blocks rebuild due to injected forbidden term
    qa_bad = _extract_mcp_json(
        await mcp_restarted.call_tool(
            "bookforge_qa_gate", {"params": {"book_slug": "sample_epub"}}
        )
    )
    assert qa_bad["status"] == "BLOCKED"
    assert any(i["block_id"] == injected_block_id for i in qa_bad["issues"])

    rb_blocked = _extract_mcp_json(
        await mcp_restarted.call_tool(
            "bookforge_rebuild", {"params": {"book_slug": "sample_epub"}}
        )
    )
    assert rb_blocked.get("status") == "BLOCKED"

    # 7. Fix defect -> QA PASS -> Rebuild EPUB + Bilingual HTML
    bad_blk = st.get_block(injected_block_id)
    assert bad_blk is not None
    await mcp_restarted.call_tool(
        "bookforge_commit_chunk",
        {
            "params": {
                "book_slug": "sample_epub",
                "translations": [
                    {
                        "block_id": injected_block_id,
                        "final_zh": SAMPLE_EPUB_TRANSLATIONS[bad_blk.source_text],
                        "mqm_score": 97.0,
                    }
                ],
            }
        },
    )
    qa_ok = _extract_mcp_json(
        await mcp_restarted.call_tool(
            "bookforge_qa_gate", {"params": {"book_slug": "sample_epub"}}
        )
    )
    assert qa_ok["status"] == "PASS"

    rb_ok = _extract_mcp_json(
        await mcp_restarted.call_tool(
            "bookforge_rebuild",
            {"params": {"book_slug": "sample_epub", "formats": ["epub", "bilingual_html"]}},
        )
    )
    out_epub = Path(rb_ok["outputs"]["epub"]["path"])
    assert out_epub.exists()
    reloaded = epub.read_epub(str(out_epub))
    assert len(list(reloaded.get_items_of_type(ebooklib.ITEM_DOCUMENT))) >= 3

    # 8. Incremental term impact test via MCP
    impact_res = _extract_mcp_json(
        await mcp_restarted.call_tool(
            "bookforge_impact",
            {"params": {"book_slug": "sample_epub", "changed_terms": ["Context Window"]}},
        )
    )
    expected = [b.block_id for b in st.list_blocks() if "context window" in b.source_text.lower()]
    assert impact_res["affected_block_ids"] == expected
    assert st.get_block(expected[0]).translation.status == BlockStatus.STALE  # type: ignore[union-attr]


@pytest.mark.e2e
@pytest.mark.visual
def test_cli_end_to_end_pdf_reflow_and_2col_overlay_visual_matrix(tmp_path: Path) -> None:
    """Verify full CLI pipeline end-to-end on single-column Typst PDF and 2-column overlay PDF."""
    runner = CliRunner()
    ws = tmp_path / "cli_e2e_ws"
    tech_pdf = create_sample_tech_pdf(tmp_path / "tech.pdf")
    paper_pdf = create_sample_academic_2col_pdf(tmp_path / "paper_2col.pdf")

    assert runner.invoke(cli_app, ["init", "-w", str(ws), "--client", "all", "--json"]).exit_code == 0

    from tests.unit.test_pdf_spatial_and_typst import _translate_tech_block

    assert runner.invoke(cli_app, ["triage", "tech", str(tech_pdf), "-w", str(ws), "--json"]).exit_code == 0
    assert runner.invoke(cli_app, ["ingest", "tech", "-w", str(ws), "--json"]).exit_code == 0
    terms_json = json.dumps(
        [
            {"term_id": "t_001", "en": "Context Window", "zh": "上下文窗口", "strict": True},
            {"term_id": "t_002", "en": "Latency", "zh": "延迟", "strict": False, "aliases": ["时延"]},
        ]
    )
    assert (
        runner.invoke(
            cli_app,
            ["bible", "upsert", "tech", "--terms", terms_json, "--title-zh", "技术样书译本", "--approve", "-w", str(ws), "--json"],
        ).exit_code
        == 0
    )

    while True:
        r_chk = runner.invoke(cli_app, ["chunk", "next", "tech", "-w", str(ws), "--json"])
        assert r_chk.exit_code == 0, r_chk.output
        pkg = json.loads(r_chk.output)
        if not pkg["blocks"]:
            break
        commits = [
            {
                "block_id": b["block_id"],
                "final_zh": _translate_tech_block(b["source_text"], b["protected_text"]),
                "mqm_score": 96.0,
            }
            for b in pkg["blocks"]
        ]
        payload_file = tmp_path / "commit_tech.json"
        payload_file.write_text(json.dumps(commits, ensure_ascii=False), encoding="utf-8")
        assert (
            runner.invoke(
                cli_app, ["chunk", "commit", "tech", "-f", str(payload_file), "-w", str(ws), "--json"]
            ).exit_code
            == 0
        )

    assert runner.invoke(cli_app, ["qa", "run", "tech", "-w", str(ws), "--json"]).exit_code == 0
    r_rb = runner.invoke(
        cli_app, ["rebuild", "tech", "-f", "pdf", "-f", "bilingual_html", "-w", str(ws), "--json"]
    )
    assert r_rb.exit_code == 0, r_rb.output
    rb_data = json.loads(r_rb.output)
    assert PdfReader(rb_data["outputs"]["pdf"]["path"]).pages

    r_vd = runner.invoke(cli_app, ["visual", "diff", "tech", "-w", str(ws), "--json"])
    assert r_vd.exit_code == 0, r_vd.output
    vd_data = json.loads(r_vd.output)
    assert vd_data["passed"] is True
    assert vd_data["glyph_missing_warnings"] == []

    from tests.unit.test_pdf_overlay_plugins_and_impact import _translate_academic_block

    assert runner.invoke(cli_app, ["triage", "paper", str(paper_pdf), "-w", str(ws), "--json"]).exit_code == 0
    assert runner.invoke(cli_app, ["ingest", "paper", "-w", str(ws), "--json"]).exit_code == 0
    assert (
        runner.invoke(
            cli_app,
            ["bible", "upsert", "paper", "--terms", terms_json, "--approve", "-w", str(ws), "--json"],
        ).exit_code
        == 0
    )

    while True:
        r_chk = runner.invoke(cli_app, ["chunk", "next", "paper", "-w", str(ws), "--json"])
        pkg = json.loads(r_chk.output)
        if not pkg["blocks"]:
            break
        commits = [
            {
                "block_id": b["block_id"],
                "final_zh": _translate_academic_block(b["source_text"], b["protected_text"]),
                "mqm_score": 96.0,
            }
            for b in pkg["blocks"]
        ]
        payload_file = tmp_path / "commit_paper.json"
        payload_file.write_text(json.dumps(commits, ensure_ascii=False), encoding="utf-8")
        assert (
            runner.invoke(
                cli_app, ["chunk", "commit", "paper", "-f", str(payload_file), "-w", str(ws), "--json"]
            ).exit_code
            == 0
        )

    assert runner.invoke(cli_app, ["qa", "run", "paper", "-w", str(ws), "--json"]).exit_code == 0
    r_rb2 = runner.invoke(
        cli_app, ["rebuild", "paper", "-f", "overlay_pdf", "-w", str(ws), "--json"]
    )
    assert r_rb2.exit_code == 0, r_rb2.output
    assert json.loads(r_rb2.output)["outputs"]["overlay_pdf"]["tier3_overflow_warnings"] == 0

    r_vd2 = runner.invoke(cli_app, ["visual", "diff", "paper", "-w", str(ws), "--json"])
    assert r_vd2.exit_code == 0, r_vd2.output
    assert json.loads(r_vd2.output)["passed"] is True
