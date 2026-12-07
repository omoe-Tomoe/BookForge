"""Unit tests for Pydantic v2 schemas, SQLite WAL state machine, and BibleStore sync."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from bookforge.schemas import (
    Block,
    BlockKind,
    BlockStatus,
    BookFormat,
    BookIR,
    BookManifest,
    ChapterIR,
    ChapterSummary,
    ChunkTranslationInput,
    Entity,
    EntityKind,
    GlossaryTerm,
    MQMBreakdown,
    ParserBackend,
    RebuildRoute,
)
from bookforge.storage import BibleStore, BookProjectPaths, StateManager


def _sample_book_ir(slug: str = "demo_book") -> BookIR:
    b1 = Block(
        block_id="ch01_p001_b001",
        chapter_id="ch_01",
        page=1,
        order=0,
        kind=BlockKind.HEADING,
        source_text="Chapter 1: Context Window Basics",
        protected_text="Chapter 1: Context Window Basics",
    )
    b2 = Block(
        block_id="ch01_p001_b002",
        chapter_id="ch_01",
        page=1,
        order=1,
        kind=BlockKind.PARAGRAPH,
        source_text="Attention cost scales as O(n^2) with Context Window length[1].",
        protected_text="Attention cost scales as {{FORMULA_1}} with Context Window length{{FOOTNOTE_1}}.",
        anchors={"{{FORMULA_1}}": "O(n^2)", "{{FOOTNOTE_1}}": "[1]"},
    )
    b3 = Block(
        block_id="ch01_p001_b003",
        chapter_id="ch_01",
        page=1,
        order=2,
        kind=BlockKind.PARAGRAPH,
        source_text="Latency drops by 42% after caching.",
        protected_text="Latency drops by 42% after caching.",
    )
    b4 = Block(
        block_id="ch02_p002_b001",
        chapter_id="ch_02",
        page=2,
        order=3,
        kind=BlockKind.PARAGRAPH,
        source_text="A large Context Window improves recall.",
        protected_text="A large Context Window improves recall.",
    )
    return BookIR(
        book_slug=slug,
        title="Demo Book",
        author="Test Author",
        source_format="epub",
        source_path="/tmp/demo.epub",
        chapters=[
            ChapterIR(chapter_id="ch_01", title="Chapter 1", order=0, blocks=[b1, b2, b3]),
            ChapterIR(chapter_id="ch_02", title="Chapter 2", order=1, blocks=[b4]),
        ],
    )


@pytest.mark.unit
def test_sqlite_wal_mode_and_book_ir_roundtrip(tmp_path: Path) -> None:
    paths = BookProjectPaths(tmp_path, "demo_book")
    state = StateManager(paths)
    assert state.get_journal_mode() == "wal"

    manifest = BookManifest(
        book_slug="demo_book",
        title="Demo Book",
        source_path="/tmp/demo.epub",
        workspace_dir=str(tmp_path),
        source_format=BookFormat.EPUB,
        parser_backend=ParserBackend.EPUB_LXML,
        rebuild_route=RebuildRoute.EPUB_INPLACE,
    )
    state.save_manifest(manifest)
    book_ir = _sample_book_ir()
    state.save_book_ir(book_ir)

    loaded = state.load_book_ir()
    assert loaded.book_slug == "demo_book"
    assert len(loaded.chapters) == 2
    assert len(loaded.all_blocks) == 4
    assert loaded.all_blocks[1].anchors == {"{{FORMULA_1}}": "O(n^2)", "{{FOOTNOTE_1}}": "[1]"}


@pytest.mark.unit
def test_chunk_context_filtering_and_idempotent_resume(tmp_path: Path) -> None:
    state = StateManager.from_workspace(tmp_path, "demo_book")
    state.save_book_ir(_sample_book_ir())
    state.set_style_guide("# Style\nKeep terminology crisp.")
    state.upsert_glossary(
        [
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
            GlossaryTerm(
                term_id="t_003",
                en="Quantum Tunneling",
                zh="量子隧穿",
                strict=True,
            ),
        ]
    )
    state.upsert_entities(
        [Entity(entity_id="e_001", name_en="Attention", name_zh="注意力机制", kind=EntityKind.CONCEPT)]
    )

    # First chunk fetches ch_01 blocks with small token cap so we only get first 1-2 blocks
    chunk1 = state.get_next_pending_chunk(chapter_id="ch_01", max_tokens=200)
    assert chunk1.chapter_id == "ch_01"
    assert len(chunk1.blocks) == 3
    matched_ids = {t.term_id for t in chunk1.matched_glossary}
    # Quantum Tunneling is NOT in ch_01, so it must not pollute context!
    assert matched_ids == {"t_001", "t_002"}
    assert [e.entity_id for e in chunk1.matched_entities] == ["e_001"]

    # Commit first two blocks and simulate crash before third block
    state.commit_chunk(
        [
            ChunkTranslationInput(
                block_id="ch01_p001_b001",
                final_zh="第 1 章：上下文窗口基础",
                mqm_score=96.0,
            ),
            ChunkTranslationInput(
                block_id="ch01_p001_b002",
                final_zh="注意力计算开销随上下文窗口长度按 {{FORMULA_1}} 增长{{FOOTNOTE_1}}。",
                mqm_score=95.0,
            ),
        ]
    )
    b1_ts = state.get_block("ch01_p001_b001")
    b2_ts = state.get_block("ch01_p001_b002")
    assert b1_ts is not None and b2_ts is not None
    ts1_before = b1_ts.translation.updated_at
    ts2_before = b2_ts.translation.updated_at

    # Simulate process restart with new StateManager instance
    time.sleep(0.02)
    resumed = StateManager.from_workspace(tmp_path, "demo_book")
    chunk_next = resumed.get_next_pending_chunk(chapter_id="ch_01")
    assert [b.block_id for b in chunk_next.blocks] == ["ch01_p001_b003"]
    assert [c.block_id for c in chunk_next.preceding_context] == [
        "ch01_p001_b001",
        "ch01_p001_b002",
    ]

    resumed.commit_chunk(
        [
            ChunkTranslationInput(
                block_id="ch01_p001_b003",
                final_zh="启用缓存后，延迟降低了 42%。",
                mqm_score=94.0,
            )
        ]
    )
    # Completed blocks' updated_at must remain strictly unchanged!
    assert resumed.get_block("ch01_p001_b001").translation.updated_at == ts1_before  # type: ignore[union-attr]
    assert resumed.get_block("ch01_p001_b002").translation.updated_at == ts2_before  # type: ignore[union-attr]

    # Chapter summary injection into ch_02
    resumed.upsert_chapter_summary(
        ChapterSummary(chapter_id="ch_01", summary_zh="本章介绍上下文窗口和延迟。")
    )
    ch2_chunk = resumed.get_next_pending_chunk()
    assert ch2_chunk.chapter_id == "ch_02"
    assert ch2_chunk.previous_chapter_summary == "本章介绍上下文窗口和延迟。"


@pytest.mark.unit
def test_mqm_retry_circuit_breaker_and_bidirectional_sync(tmp_path: Path) -> None:
    state = StateManager.from_workspace(tmp_path, "demo_book")
    state.save_book_ir(_sample_book_ir())
    state.upsert_glossary(
        [GlossaryTerm(term_id="t_001", en="Context Window", zh="上下文窗口", strict=True)]
    )

    # First low MQM score -> NEEDS_REVISION (retry_count = 1)
    r1 = state.commit_chunk(
        [
            ChunkTranslationInput(
                block_id="ch01_p001_b002",
                final_zh="初次译文。",
                mqm_breakdown=MQMBreakdown(accuracy=80, fluency=82, terminology=80, style=85, notes="Missing detail"),
            )
        ]
    )
    assert r1["needs_revision"] == 1
    assert state.get_block("ch01_p001_b002").translation.status == BlockStatus.NEEDS_REVISION  # type: ignore[union-attr]

    # Second low MQM score -> retry_count = 2 -> circuit breaker escalates to HUMAN_REVIEW
    r2 = state.commit_chunk(
        [
            ChunkTranslationInput(
                block_id="ch01_p001_b002",
                final_zh="二次译文仍不达标。",
                mqm_score=84.0,
            )
        ]
    )
    assert r2["human_review_escalated"] == ["ch01_p001_b002"]
    blk = state.get_block("ch01_p001_b002")
    assert blk is not None
    assert blk.translation.status == BlockStatus.HUMAN_REVIEW
    assert blk.translation.retry_count == 2

    # Export views -> verify human_review_queue.md and glossary.json exist
    store = BibleStore(state)
    exported = store.export_views()
    assert Path(exported["human_review_queue"]).exists()
    md_text = Path(exported["human_review_queue"]).read_text(encoding="utf-8")
    assert "ch01_p001_b002" in md_text

    # Simulate human editing glossary.json and running sync import
    glossary_data = json.loads(state.paths.glossary_path.read_text(encoding="utf-8"))
    glossary_data["terms"][0]["zh"] = "语境窗口"
    state.paths.glossary_path.write_text(
        json.dumps(glossary_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    sync_result = store.import_views()
    assert sync_result["changed_term_ids"] == ["t_001"]
    assert state.get_glossary().terms[0].zh == "语境窗口"

    # Inverted index query finds exact affected blocks (b1, b2, b4) and NOT b3
    affected = state.query_affected_blocks(["Context Window"])
    assert affected == ["ch01_p001_b001", "ch01_p001_b002", "ch02_p002_b001"]
