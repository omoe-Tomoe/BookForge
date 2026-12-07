"""SQLite WAL atomic state manager, inverted term index, and chunk scheduler."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from bookforge.schemas import (
    Block,
    BlockKind,
    BlockStatus,
    BookIR,
    BookManifest,
    BookPhase,
    ChapterIR,
    ChapterProgress,
    ChapterSummary,
    ChunkContextBlock,
    ChunkPackage,
    ChunkTranslationInput,
    Entity,
    EntityKind,
    Glossary,
    GlossaryTerm,
    HumanReviewItem,
    ImageAsset,
    LocalizationStrategy,
    MQMBreakdown,
    QAReport,
    StyleMeta,
    TranslationState,
    utc_now_iso,
)
from bookforge.storage.paths import BookProjectPaths

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS book_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chapters (
    chapter_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    title_zh TEXT NOT NULL DEFAULT '',
    ord INTEGER NOT NULL,
    source_href TEXT,
    page_start INTEGER NOT NULL DEFAULT 1,
    page_end INTEGER NOT NULL DEFAULT 1,
    summary_zh TEXT NOT NULL DEFAULT '',
    key_points_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blocks (
    block_id TEXT PRIMARY KEY,
    chapter_id TEXT NOT NULL,
    page INTEGER NOT NULL DEFAULT 1,
    ord INTEGER NOT NULL,
    kind TEXT NOT NULL,
    bbox_json TEXT,
    source_text TEXT NOT NULL,
    protected_text TEXT NOT NULL,
    anchors_json TEXT NOT NULL DEFAULT '{}',
    dom_locator TEXT,
    source_hash TEXT NOT NULL,
    style_meta_json TEXT NOT NULL DEFAULT '{}',
    draft_zh TEXT NOT NULL DEFAULT '',
    final_zh TEXT NOT NULL DEFAULT '',
    mqm_score REAL,
    mqm_breakdown_json TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    flags_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL,
    FOREIGN KEY (chapter_id) REFERENCES chapters(chapter_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_blocks_chapter_ord ON blocks (chapter_id, ord);
CREATE INDEX IF NOT EXISTS idx_blocks_status_ord ON blocks (status, ord);

CREATE TABLE IF NOT EXISTS images (
    asset_id TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    original_path TEXT,
    extracted_path TEXT NOT NULL,
    localized_path TEXT,
    pages_json TEXT NOT NULL DEFAULT '[]',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    bbox_json TEXT,
    caption_block_id TEXT,
    mime_type TEXT NOT NULL DEFAULT 'image/png',
    localization_strategy TEXT NOT NULL DEFAULT 'keep_original'
);

CREATE TABLE IF NOT EXISTS glossary (
    term_id TEXT PRIMARY KEY,
    en TEXT NOT NULL,
    zh TEXT NOT NULL,
    strict INTEGER NOT NULL DEFAULT 1,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    forbidden_json TEXT NOT NULL DEFAULT '[]',
    keep_en INTEGER NOT NULL DEFAULT 0,
    scope TEXT NOT NULL DEFAULT 'global',
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entities (
    entity_id TEXT PRIMARY KEY,
    name_en TEXT NOT NULL,
    name_zh TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'concept',
    aliases_json TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS term_block_index (
    term_id TEXT NOT NULL,
    term_en TEXT NOT NULL,
    block_id TEXT NOT NULL,
    match_field TEXT NOT NULL,
    PRIMARY KEY (term_id, block_id, match_field)
);

CREATE INDEX IF NOT EXISTS idx_tbi_term_id ON term_block_index (term_id);
CREATE INDEX IF NOT EXISTS idx_tbi_term_en ON term_block_index (term_en);
CREATE INDEX IF NOT EXISTS idx_tbi_block_id ON term_block_index (block_id);

CREATE TABLE IF NOT EXISTS qa_runs (
    run_id TEXT PRIMARY KEY,
    chapter_id TEXT,
    status TEXT NOT NULL,
    total_blocks INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    warning_count INTEGER NOT NULL DEFAULT 0,
    report_json TEXT NOT NULL,
    checked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS human_review_queue (
    block_id TEXT PRIMARY KEY,
    chapter_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    mqm_score REAL,
    retry_count INTEGER NOT NULL DEFAULT 0,
    source_text TEXT NOT NULL,
    current_zh TEXT NOT NULL,
    issues_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
"""


def compile_english_term_pattern(term_en: str) -> re.Pattern[str]:
    """Build a case-insensitive boundary-aware regex for an English term."""
    escaped = re.escape(term_en.strip())
    # Use ASCII word boundaries where the term starts/ends with alphanumeric characters.
    prefix = r"(?<![A-Za-z0-9_])" if term_en and re.match(r"[A-Za-z0-9_]", term_en[0]) else ""
    suffix = r"(?![A-Za-z0-9_])" if term_en and re.match(r"[A-Za-z0-9_]", term_en[-1]) else ""
    return re.compile(f"{prefix}{escaped}{suffix}", re.IGNORECASE)


def estimate_tokens(text: str) -> int:
    """Fast deterministic token count estimator (handles English & CJK)."""
    if not text:
        return 0
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]", text))
    other_chars = max(0, len(text) - cjk_chars)
    return max(1, cjk_chars + other_chars // 4)


class StateManager:
    """SQLite WAL state engine for a single BookForge book project."""

    def __init__(self, paths: BookProjectPaths) -> None:
        self.paths = paths
        self.paths.ensure_dirs()
        self._init_db()

    @classmethod
    def from_workspace(cls, workspace_dir: str | Path, book_slug: str) -> StateManager:
        return cls(BookProjectPaths(Path(workspace_dir).resolve(), book_slug))

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.paths.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def get_journal_mode(self) -> str:
        with self._connect() as conn:
            row = conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]).lower() if row else ""

    # ------------------------------------------------------------------
    # Book metadata & Manifest
    # ------------------------------------------------------------------
    def _set_meta(self, conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute(
            "INSERT INTO book_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def _get_meta(self, conn: sqlite3.Connection, key: str) -> str | None:
        row = conn.execute("SELECT value FROM book_meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def save_manifest(self, manifest: BookManifest) -> None:
        manifest.updated_at = utc_now_iso()
        with self._connect() as conn:
            self._set_meta(conn, "manifest_json", manifest.model_dump_json())

    def load_manifest(self) -> BookManifest | None:
        with self._connect() as conn:
            raw = self._get_meta(conn, "manifest_json")
        if not raw:
            return None
        return BookManifest.model_validate_json(raw)

    def set_style_guide(self, markdown: str) -> None:
        with self._connect() as conn:
            self._set_meta(conn, "style_guide_md", markdown)

    def get_style_guide(self) -> str:
        with self._connect() as conn:
            return self._get_meta(conn, "style_guide_md") or ""

    def set_bible_approved(self, approved: bool) -> None:
        manifest = self.load_manifest()
        with self._connect() as conn:
            self._set_meta(conn, "bible_approved", "1" if approved else "0")
            if manifest is not None:
                manifest.bible_approved = approved
                if approved and manifest.phase in (BookPhase.INGESTED, BookPhase.TRIAGED):
                    manifest.phase = BookPhase.BIBLE_READY
                manifest.updated_at = utc_now_iso()
                self._set_meta(conn, "manifest_json", manifest.model_dump_json())

    def is_bible_approved(self) -> bool:
        with self._connect() as conn:
            return self._get_meta(conn, "bible_approved") == "1"

    # ------------------------------------------------------------------
    # BookIR persistence (idempotent re-ingest support)
    # ------------------------------------------------------------------
    def save_book_ir(self, book_ir: BookIR, overwrite_translations: bool = False) -> None:
        """Persist parsed BookIR into SQLite, preserving matching translations by default."""
        now = utc_now_iso()
        with self._connect() as conn:
            existing_translations: dict[str, tuple[str, sqlite3.Row]] = {}
            if not overwrite_translations:
                for row in conn.execute(
                    "SELECT block_id, source_hash, draft_zh, final_zh, mqm_score, "
                    "mqm_breakdown_json, retry_count, status, flags_json, updated_at FROM blocks"
                ).fetchall():
                    existing_translations[str(row["block_id"])] = (str(row["source_hash"]), row)

            self._set_meta(
                conn,
                "book_ir_header_json",
                json.dumps(
                    {
                        "schema_version": book_ir.schema_version,
                        "book_slug": book_ir.book_slug,
                        "title": book_ir.title,
                        "title_zh": book_ir.title_zh,
                        "author": book_ir.author,
                        "source_lang": book_ir.source_lang,
                        "target_lang": book_ir.target_lang,
                        "source_format": book_ir.source_format,
                        "source_path": book_ir.source_path,
                        "metadata": book_ir.metadata,
                    },
                    ensure_ascii=False,
                ),
            )

            conn.execute("DELETE FROM blocks")
            conn.execute("DELETE FROM chapters")
            conn.execute("DELETE FROM images")

            for chapter in book_ir.chapters:
                conn.execute(
                    """
                    INSERT INTO chapters
                    (chapter_id, title, title_zh, ord, source_href, page_start, page_end,
                     summary_zh, key_points_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chapter.chapter_id,
                        chapter.title,
                        chapter.title_zh,
                        chapter.order,
                        chapter.source_href,
                        chapter.page_start,
                        chapter.page_end,
                        chapter.summary_zh,
                        "[]",
                        now,
                    ),
                )
                for block in chapter.blocks:
                    prev = existing_translations.get(block.block_id)
                    if prev is not None and prev[0] == block.source_hash:
                        row = prev[1]
                        draft_zh = str(row["draft_zh"])
                        final_zh = str(row["final_zh"])
                        mqm_score = row["mqm_score"]
                        mqm_breakdown_json = row["mqm_breakdown_json"]
                        retry_count = int(row["retry_count"])
                        status = str(row["status"])
                        flags_json = str(row["flags_json"])
                        updated_at = str(row["updated_at"])
                    else:
                        tr = block.translation
                        draft_zh = tr.draft_zh
                        final_zh = tr.final_zh
                        mqm_score = tr.mqm_score
                        mqm_breakdown_json = (
                            tr.mqm_breakdown.model_dump_json() if tr.mqm_breakdown else None
                        )
                        retry_count = tr.retry_count
                        status = tr.status.value
                        flags_json = json.dumps(tr.flags, ensure_ascii=False)
                        updated_at = tr.updated_at

                    conn.execute(
                        """
                        INSERT INTO blocks
                        (block_id, chapter_id, page, ord, kind, bbox_json, source_text,
                         protected_text, anchors_json, dom_locator, source_hash, style_meta_json,
                         draft_zh, final_zh, mqm_score, mqm_breakdown_json, retry_count,
                         status, flags_json, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            block.block_id,
                            block.chapter_id,
                            block.page,
                            block.order,
                            block.kind.value,
                            json.dumps(list(block.bbox)) if block.bbox is not None else None,
                            block.source_text,
                            block.protected_text,
                            json.dumps(block.anchors, ensure_ascii=False),
                            block.dom_locator,
                            block.source_hash,
                            block.style_meta.model_dump_json(),
                            draft_zh,
                            final_zh,
                            mqm_score,
                            mqm_breakdown_json,
                            retry_count,
                            status,
                            flags_json,
                            updated_at,
                        ),
                    )

            for image in book_ir.images:
                conn.execute(
                    """
                    INSERT INTO images
                    (asset_id, sha256, original_path, extracted_path, localized_path,
                     pages_json, width, height, bbox_json, caption_block_id, mime_type,
                     localization_strategy)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        image.asset_id,
                        image.sha256,
                        image.original_path,
                        image.extracted_path,
                        image.localized_path,
                        json.dumps(sorted(set(image.pages))),
                        image.width,
                        image.height,
                        json.dumps(list(image.bbox)) if image.bbox is not None else None,
                        image.caption_block_id,
                        image.mime_type,
                        image.localization_strategy.value,
                    ),
                )

            self._rebuild_term_index_conn(conn)

    def _row_to_block(self, row: sqlite3.Row) -> Block:
        bbox_raw = json.loads(row["bbox_json"]) if row["bbox_json"] else None
        bbox = (
            (float(bbox_raw[0]), float(bbox_raw[1]), float(bbox_raw[2]), float(bbox_raw[3]))
            if bbox_raw is not None
            else None
        )
        mqm_breakdown = (
            MQMBreakdown.model_validate_json(row["mqm_breakdown_json"])
            if row["mqm_breakdown_json"]
            else None
        )
        return Block(
            block_id=str(row["block_id"]),
            chapter_id=str(row["chapter_id"]),
            page=int(row["page"]),
            order=int(row["ord"]),
            kind=BlockKind(str(row["kind"])),
            bbox=bbox,
            source_text=str(row["source_text"]),
            protected_text=str(row["protected_text"]),
            anchors=json.loads(row["anchors_json"]),
            dom_locator=row["dom_locator"],
            source_hash=str(row["source_hash"]),
            style_meta=StyleMeta.model_validate_json(row["style_meta_json"]),
            translation=TranslationState(
                draft_zh=str(row["draft_zh"]),
                final_zh=str(row["final_zh"]),
                mqm_score=float(row["mqm_score"]) if row["mqm_score"] is not None else None,
                mqm_breakdown=mqm_breakdown,
                retry_count=int(row["retry_count"]),
                status=BlockStatus(str(row["status"])),
                flags=json.loads(row["flags_json"]),
                updated_at=str(row["updated_at"]),
            ),
        )

    def _row_to_image(self, row: sqlite3.Row) -> ImageAsset:
        bbox_raw = json.loads(row["bbox_json"]) if row["bbox_json"] else None
        bbox = (
            (float(bbox_raw[0]), float(bbox_raw[1]), float(bbox_raw[2]), float(bbox_raw[3]))
            if bbox_raw is not None
            else None
        )
        return ImageAsset(
            asset_id=str(row["asset_id"]),
            sha256=str(row["sha256"]),
            original_path=row["original_path"],
            extracted_path=str(row["extracted_path"]),
            localized_path=row["localized_path"],
            pages=[int(p) for p in json.loads(row["pages_json"])],
            width=int(row["width"]),
            height=int(row["height"]),
            bbox=bbox,
            caption_block_id=row["caption_block_id"],
            mime_type=str(row["mime_type"]),
            localization_strategy=LocalizationStrategy(str(row["localization_strategy"])),
        )

    def load_book_ir(self) -> BookIR:
        with self._connect() as conn:
            header_raw = self._get_meta(conn, "book_ir_header_json")
            if not header_raw:
                raise FileNotFoundError(
                    f"Book '{self.paths.book_slug}' has not been ingested yet. Run `bookforge ingest` first."
                )
            header = json.loads(header_raw)
            chapter_rows = conn.execute("SELECT * FROM chapters ORDER BY ord ASC").fetchall()
            block_rows = conn.execute("SELECT * FROM blocks ORDER BY ord ASC").fetchall()
            image_rows = conn.execute("SELECT * FROM images ORDER BY asset_id ASC").fetchall()

        blocks_by_chapter: dict[str, list[Block]] = {}
        for row in block_rows:
            blk = self._row_to_block(row)
            blocks_by_chapter.setdefault(blk.chapter_id, []).append(blk)

        chapters: list[ChapterIR] = []
        for crow in chapter_rows:
            cid = str(crow["chapter_id"])
            chapters.append(
                ChapterIR(
                    chapter_id=cid,
                    title=str(crow["title"]),
                    title_zh=str(crow["title_zh"]),
                    order=int(crow["ord"]),
                    source_href=crow["source_href"],
                    page_start=int(crow["page_start"]),
                    page_end=int(crow["page_end"]),
                    summary_zh=str(crow["summary_zh"]),
                    blocks=blocks_by_chapter.get(cid, []),
                )
            )

        images = [self._row_to_image(r) for r in image_rows]
        return BookIR(
            schema_version=header.get("schema_version", "1.0"),
            book_slug=header["book_slug"],
            title=header.get("title", "Untitled Book"),
            title_zh=header.get("title_zh", ""),
            author=header.get("author", ""),
            source_lang=header.get("source_lang", "en"),
            target_lang=header.get("target_lang", "zh-CN"),
            source_format=header["source_format"],
            source_path=header["source_path"],
            chapters=chapters,
            images=images,
            metadata=header.get("metadata", {}),
        )

    def update_image_localized_path(
        self,
        asset_id: str,
        localized_path: str,
        strategy: LocalizationStrategy = LocalizationStrategy.VECTOR_REDRAW,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE images SET localized_path = ?, localization_strategy = ? WHERE asset_id = ?",
                (localized_path, strategy.value, asset_id),
            )

    def update_book_title_zh(self, title_zh: str) -> None:
        with self._connect() as conn:
            header_raw = self._get_meta(conn, "book_ir_header_json")
            if header_raw:
                header = json.loads(header_raw)
                header["title_zh"] = title_zh
                self._set_meta(conn, "book_ir_header_json", json.dumps(header, ensure_ascii=False))
            manifest_raw = self._get_meta(conn, "manifest_json")
            if manifest_raw:
                manifest = BookManifest.model_validate_json(manifest_raw)
                manifest.title_zh = title_zh
                manifest.updated_at = utc_now_iso()
                self._set_meta(conn, "manifest_json", manifest.model_dump_json())

    def list_blocks(
        self,
        chapter_id: str | None = None,
        statuses: list[BlockStatus] | None = None,
    ) -> list[Block]:
        query = "SELECT * FROM blocks WHERE 1=1"
        params: list[Any] = []
        if chapter_id is not None:
            query += " AND chapter_id = ?"
            params.append(chapter_id)
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            query += f" AND status IN ({placeholders})"
            params.extend(s.value for s in statuses)
        query += " ORDER BY ord ASC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._row_to_block(r) for r in rows]

    def get_block(self, block_id: str) -> Block | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM blocks WHERE block_id = ?", (block_id,)).fetchone()
        return self._row_to_block(row) if row else None

    # ------------------------------------------------------------------
    # Translation Bible (Glossary, Entities, Chapter Summaries)
    # ------------------------------------------------------------------
    def upsert_glossary(self, terms: list[GlossaryTerm]) -> int:
        now = utc_now_iso()
        with self._connect() as conn:
            for term in terms:
                conn.execute(
                    """
                    INSERT INTO glossary
                    (term_id, en, zh, strict, aliases_json, forbidden_json,
                     keep_en, scope, note, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(term_id) DO UPDATE SET
                        en = excluded.en,
                        zh = excluded.zh,
                        strict = excluded.strict,
                        aliases_json = excluded.aliases_json,
                        forbidden_json = excluded.forbidden_json,
                        keep_en = excluded.keep_en,
                        scope = excluded.scope,
                        note = excluded.note,
                        updated_at = excluded.updated_at
                    """,
                    (
                        term.term_id,
                        term.en,
                        term.zh,
                        1 if term.strict else 0,
                        json.dumps(term.aliases, ensure_ascii=False),
                        json.dumps(term.forbidden, ensure_ascii=False),
                        1 if term.keep_en else 0,
                        term.scope,
                        term.note,
                        now,
                    ),
                )
            self._rebuild_term_index_conn(conn)
        return len(terms)

    def replace_glossary(self, terms: list[GlossaryTerm]) -> list[str]:
        """Replace full glossary from synced JSON and return list of changed term_ids."""
        old_terms = {t.term_id: t for t in self.get_glossary().terms}
        new_terms = {t.term_id: t for t in terms}
        changed: list[str] = []
        for tid, old_t in old_terms.items():
            new_t = new_terms.get(tid)
            if new_t is None or new_t.model_dump() != old_t.model_dump():
                changed.append(tid)
        for tid in new_terms:
            if tid not in old_terms:
                changed.append(tid)

        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute("DELETE FROM glossary")
            for term in terms:
                conn.execute(
                    """
                    INSERT INTO glossary
                    (term_id, en, zh, strict, aliases_json, forbidden_json,
                     keep_en, scope, note, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        term.term_id,
                        term.en,
                        term.zh,
                        1 if term.strict else 0,
                        json.dumps(term.aliases, ensure_ascii=False),
                        json.dumps(term.forbidden, ensure_ascii=False),
                        1 if term.keep_en else 0,
                        term.scope,
                        term.note,
                        now,
                    ),
                )
            self._rebuild_term_index_conn(conn)
        return sorted(set(changed))

    def get_glossary(self) -> Glossary:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM glossary ORDER BY term_id ASC").fetchall()
        terms = [
            GlossaryTerm(
                term_id=str(r["term_id"]),
                en=str(r["en"]),
                zh=str(r["zh"]),
                strict=bool(r["strict"]),
                aliases=json.loads(r["aliases_json"]),
                forbidden=json.loads(r["forbidden_json"]),
                keep_en=bool(r["keep_en"]),
                scope=str(r["scope"]),
                note=str(r["note"]),
            )
            for r in rows
        ]
        return Glossary(version="1.0", terms=terms)

    def upsert_entities(self, entities: list[Entity]) -> int:
        now = utc_now_iso()
        with self._connect() as conn:
            for ent in entities:
                conn.execute(
                    """
                    INSERT INTO entities
                    (entity_id, name_en, name_zh, kind, aliases_json, note, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(entity_id) DO UPDATE SET
                        name_en = excluded.name_en,
                        name_zh = excluded.name_zh,
                        kind = excluded.kind,
                        aliases_json = excluded.aliases_json,
                        note = excluded.note,
                        updated_at = excluded.updated_at
                    """,
                    (
                        ent.entity_id,
                        ent.name_en,
                        ent.name_zh,
                        ent.kind.value,
                        json.dumps(ent.aliases, ensure_ascii=False),
                        ent.note,
                        now,
                    ),
                )
        return len(entities)

    def get_entities(self) -> list[Entity]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM entities ORDER BY entity_id ASC").fetchall()
        return [
            Entity(
                entity_id=str(r["entity_id"]),
                name_en=str(r["name_en"]),
                name_zh=str(r["name_zh"]),
                kind=EntityKind(str(r["kind"])),
                aliases=json.loads(r["aliases_json"]),
                note=str(r["note"]),
            )
            for r in rows
        ]

    def upsert_chapter_summary(self, summary: ChapterSummary, title_zh: str | None = None) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            if title_zh is not None:
                conn.execute(
                    "UPDATE chapters SET summary_zh = ?, key_points_json = ?, title_zh = ?, updated_at = ? "
                    "WHERE chapter_id = ?",
                    (
                        summary.summary_zh,
                        json.dumps(summary.key_points, ensure_ascii=False),
                        title_zh,
                        now,
                        summary.chapter_id,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE chapters SET summary_zh = ?, key_points_json = ?, updated_at = ? "
                    "WHERE chapter_id = ?",
                    (
                        summary.summary_zh,
                        json.dumps(summary.key_points, ensure_ascii=False),
                        now,
                        summary.chapter_id,
                    ),
                )

    def get_summaries(self) -> list[ChapterSummary]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT chapter_id, summary_zh, key_points_json, updated_at FROM chapters ORDER BY ord ASC"
            ).fetchall()
        return [
            ChapterSummary(
                chapter_id=str(r["chapter_id"]),
                summary_zh=str(r["summary_zh"]),
                key_points=json.loads(r["key_points_json"]),
                updated_at=str(r["updated_at"]),
            )
            for r in rows
            if str(r["summary_zh"]).strip()
        ]

    # ------------------------------------------------------------------
    # Term-Block Inverted Index
    # ------------------------------------------------------------------
    def _index_block_terms(
        self,
        conn: sqlite3.Connection,
        block_id: str,
        chapter_id: str,
        source_text: str,
        target_zh: str,
        compiled_terms: list[tuple[GlossaryTerm, re.Pattern[str]]],
    ) -> None:
        conn.execute("DELETE FROM term_block_index WHERE block_id = ?", (block_id,))
        inserts: list[tuple[str, str, str, str]] = []
        for term, pattern in compiled_terms:
            if term.scope != "global" and term.scope != chapter_id:
                continue
            if pattern.search(source_text):
                inserts.append((term.term_id, term.en, block_id, "source"))
            if target_zh:
                zh_candidates = [term.zh, *term.aliases, *term.forbidden]
                if any(cand and cand in target_zh for cand in zh_candidates):
                    inserts.append((term.term_id, term.en, block_id, "target"))
        if inserts:
            conn.executemany(
                "INSERT OR IGNORE INTO term_block_index (term_id, term_en, block_id, match_field) "
                "VALUES (?, ?, ?, ?)",
                inserts,
            )

    def _rebuild_term_index_conn(self, conn: sqlite3.Connection) -> None:
        term_rows = conn.execute("SELECT * FROM glossary").fetchall()
        compiled: list[tuple[GlossaryTerm, re.Pattern[str]]] = []
        for r in term_rows:
            term = GlossaryTerm(
                term_id=str(r["term_id"]),
                en=str(r["en"]),
                zh=str(r["zh"]),
                strict=bool(r["strict"]),
                aliases=json.loads(r["aliases_json"]),
                forbidden=json.loads(r["forbidden_json"]),
                keep_en=bool(r["keep_en"]),
                scope=str(r["scope"]),
                note=str(r["note"]),
            )
            compiled.append((term, compile_english_term_pattern(term.en)))

        conn.execute("DELETE FROM term_block_index")
        if not compiled:
            return
        block_rows = conn.execute(
            "SELECT block_id, chapter_id, source_text, draft_zh, final_zh FROM blocks"
        ).fetchall()
        for b in block_rows:
            target = str(b["final_zh"]) or str(b["draft_zh"])
            self._index_block_terms(
                conn,
                str(b["block_id"]),
                str(b["chapter_id"]),
                str(b["source_text"]),
                target,
                compiled,
            )

    def rebuild_term_index(self) -> None:
        with self._connect() as conn:
            self._rebuild_term_index_conn(conn)

    def query_affected_blocks(self, changed_terms: list[str]) -> list[str]:
        """Return ordered unique block_ids matching any term_id or English term name."""
        if not changed_terms:
            return []
        normalized = [t.strip().lower() for t in changed_terms if t.strip()]
        if not normalized:
            return []
        placeholders = ",".join("?" for _ in normalized)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT DISTINCT b.block_id, b.ord
                FROM term_block_index tbi
                JOIN blocks b ON b.block_id = tbi.block_id
                WHERE LOWER(tbi.term_id) IN ({placeholders})
                   OR LOWER(tbi.term_en) IN ({placeholders})
                ORDER BY b.ord ASC
                """,
                [*normalized, *normalized],
            ).fetchall()
        return [str(r["block_id"]) for r in rows]

    def mark_blocks_stale(self, block_ids: list[str]) -> int:
        """Mark only the specified blocks as stale without touching unaffected blocks."""
        if not block_ids:
            return 0
        now = utc_now_iso()
        with self._connect() as conn:
            placeholders = ",".join("?" for _ in block_ids)
            cur = conn.execute(
                f"UPDATE blocks SET status = ?, updated_at = ? WHERE block_id IN ({placeholders})",
                [BlockStatus.STALE.value, now, *block_ids],
            )
            return int(cur.rowcount)

    # ------------------------------------------------------------------
    # Chunk Scheduler & Atomic Commit
    # ------------------------------------------------------------------
    def get_next_pending_chunk(
        self,
        chapter_id: str | None = None,
        max_tokens: int = 1800,
        context_window: int = 3,
        include_statuses: list[BlockStatus] | None = None,
    ) -> ChunkPackage:
        """Idempotently fetch next pending/stale/needs_revision chunk with minimal high-SNR context."""
        target_statuses = include_statuses or [
            BlockStatus.PENDING,
            BlockStatus.NEEDS_REVISION,
            BlockStatus.STALE,
        ]
        status_vals = [s.value for s in target_statuses]
        placeholders = ",".join("?" for _ in status_vals)

        with self._connect() as conn:
            if chapter_id is None:
                first_row = conn.execute(
                    f"SELECT chapter_id FROM blocks WHERE status IN ({placeholders}) "
                    "ORDER BY ord ASC LIMIT 1",
                    status_vals,
                ).fetchone()
                if first_row is None:
                    return ChunkPackage(
                        book_slug=self.paths.book_slug,
                        chapter_id=None,
                        has_more=False,
                        remaining_pending_blocks=0,
                        style_guide_md=self._get_meta(conn, "style_guide_md") or "",
                    )
                active_chapter_id = str(first_row["chapter_id"])
            else:
                active_chapter_id = chapter_id

            pending_rows = conn.execute(
                f"SELECT * FROM blocks WHERE chapter_id = ? AND status IN ({placeholders}) "
                "ORDER BY ord ASC",
                [active_chapter_id, *status_vals],
            ).fetchall()

            total_remaining_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM blocks WHERE status IN ({placeholders})",
                status_vals,
            ).fetchone()
            total_remaining = int(total_remaining_row["cnt"]) if total_remaining_row else 0

            if not pending_rows:
                return ChunkPackage(
                    book_slug=self.paths.book_slug,
                    chapter_id=active_chapter_id,
                    has_more=total_remaining > 0,
                    remaining_pending_blocks=total_remaining,
                    style_guide_md=self._get_meta(conn, "style_guide_md") or "",
                )

            selected_blocks: list[Block] = []
            token_budget = max(200, max_tokens)
            used_tokens = 0
            for row in pending_rows:
                blk = self._row_to_block(row)
                blk_tokens = estimate_tokens(blk.protected_text)
                if selected_blocks and used_tokens + blk_tokens > token_budget:
                    break
                selected_blocks.append(blk)
                used_tokens += blk_tokens

            first_ord = selected_blocks[0].order
            preceding_rows = conn.execute(
                """
                SELECT block_id, source_text, draft_zh, final_zh
                FROM blocks
                WHERE chapter_id = ?
                  AND ord < ?
                  AND (final_zh != '' OR draft_zh != '')
                ORDER BY ord DESC
                LIMIT ?
                """,
                (active_chapter_id, first_ord, context_window),
            ).fetchall()
            preceding_context = [
                ChunkContextBlock(
                    block_id=str(r["block_id"]),
                    source_text=str(r["source_text"]),
                    translated_zh=str(r["final_zh"]) or str(r["draft_zh"]),
                )
                for r in reversed(preceding_rows)
            ]

            chap_row = conn.execute(
                "SELECT ord FROM chapters WHERE chapter_id = ?", (active_chapter_id,)
            ).fetchone()
            prev_summary = ""
            if chap_row is not None:
                prev_chap = conn.execute(
                    "SELECT summary_zh FROM chapters WHERE ord < ? AND summary_zh != '' "
                    "ORDER BY ord DESC LIMIT 1",
                    (int(chap_row["ord"]),),
                ).fetchone()
                if prev_chap is not None:
                    prev_summary = str(prev_chap["summary_zh"])

            style_guide = self._get_meta(conn, "style_guide_md") or ""

        # Filter glossary & entities strictly to terms matching this chunk's source text.
        chunk_source_blob = "\n".join(b.source_text for b in selected_blocks)
        glossary = self.get_glossary()
        matched_glossary = [
            term
            for term in glossary.terms
            if (term.scope == "global" or term.scope == active_chapter_id)
            and compile_english_term_pattern(term.en).search(chunk_source_blob)
        ]
        entities = self.get_entities()
        matched_entities = [
            ent
            for ent in entities
            if compile_english_term_pattern(ent.name_en).search(chunk_source_blob)
        ]

        return ChunkPackage(
            book_slug=self.paths.book_slug,
            chapter_id=active_chapter_id,
            has_more=total_remaining > len(selected_blocks),
            remaining_pending_blocks=total_remaining,
            estimated_tokens=used_tokens,
            style_guide_md=style_guide,
            previous_chapter_summary=prev_summary,
            preceding_context=preceding_context,
            matched_glossary=matched_glossary,
            matched_entities=matched_entities,
            blocks=selected_blocks,
        )

    def commit_chunk(
        self,
        translations: list[ChunkTranslationInput],
        mqm_threshold: float = 90.0,
        max_retries: int = 2,
    ) -> dict[str, Any]:
        """Atomically commit translated blocks, updating status, retry fuse, and inverted index."""
        if not translations:
            return {
                "committed": 0,
                "approved": 0,
                "needs_revision": 0,
                "human_review_escalated": [],
                "missing_block_ids": [],
            }

        now = utc_now_iso()
        glossary_terms = self.get_glossary().terms
        compiled_terms = [(t, compile_english_term_pattern(t.en)) for t in glossary_terms]

        committed = 0
        approved = 0
        needs_revision = 0
        escalated: list[str] = []
        missing: list[str] = []

        with self._connect() as conn:
            for item in translations:
                row = conn.execute(
                    "SELECT * FROM blocks WHERE block_id = ?", (item.block_id,)
                ).fetchone()
                if row is None:
                    missing.append(item.block_id)
                    continue

                draft_zh = item.draft_zh if item.draft_zh is not None else str(row["draft_zh"])
                final_zh = item.final_zh if item.final_zh is not None else str(row["final_zh"])
                if not draft_zh and final_zh:
                    draft_zh = final_zh
                retry_count = int(row["retry_count"])
                flags = item.flags if item.flags is not None else json.loads(row["flags_json"])
                mqm_score = item.mqm_score
                if mqm_score is None and item.mqm_breakdown is not None:
                    mqm_score = item.mqm_breakdown.weighted_score
                mqm_breakdown_json = (
                    item.mqm_breakdown.model_dump_json()
                    if item.mqm_breakdown is not None
                    else row["mqm_breakdown_json"]
                )

                new_status: BlockStatus
                if item.status is not None:
                    new_status = item.status
                elif mqm_score is not None:
                    if mqm_score >= mqm_threshold:
                        new_status = BlockStatus.APPROVED
                        approved += 1
                        conn.execute(
                            "DELETE FROM human_review_queue WHERE block_id = ?",
                            (item.block_id,),
                        )
                    else:
                        retry_count += 1
                        if retry_count >= max_retries:
                            new_status = BlockStatus.HUMAN_REVIEW
                            escalated.append(item.block_id)
                            reason = (
                                f"MQM score {mqm_score:.1f} below threshold {mqm_threshold:.1f} "
                                f"after {retry_count} retries (circuit breaker triggered)."
                            )
                            notes = (
                                [item.mqm_breakdown.notes]
                                if item.mqm_breakdown and item.mqm_breakdown.notes
                                else flags
                            )
                            conn.execute(
                                """
                                INSERT INTO human_review_queue
                                (block_id, chapter_id, reason, mqm_score, retry_count,
                                 source_text, current_zh, issues_json, created_at)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                ON CONFLICT(block_id) DO UPDATE SET
                                    reason = excluded.reason,
                                    mqm_score = excluded.mqm_score,
                                    retry_count = excluded.retry_count,
                                    current_zh = excluded.current_zh,
                                    issues_json = excluded.issues_json,
                                    created_at = excluded.created_at
                                """,
                                (
                                    item.block_id,
                                    str(row["chapter_id"]),
                                    reason,
                                    mqm_score,
                                    retry_count,
                                    str(row["source_text"]),
                                    final_zh or draft_zh,
                                    json.dumps(notes, ensure_ascii=False),
                                    now,
                                ),
                            )
                        else:
                            new_status = BlockStatus.NEEDS_REVISION
                            needs_revision += 1
                elif final_zh.strip():
                    new_status = BlockStatus.REVIEWED
                elif draft_zh.strip():
                    new_status = BlockStatus.DRAFTED
                else:
                    new_status = BlockStatus(str(row["status"]))

                if new_status == BlockStatus.APPROVED:
                    conn.execute(
                        "DELETE FROM human_review_queue WHERE block_id = ?", (item.block_id,)
                    )

                conn.execute(
                    """
                    UPDATE blocks
                    SET draft_zh = ?, final_zh = ?, mqm_score = ?, mqm_breakdown_json = ?,
                        retry_count = ?, status = ?, flags_json = ?, updated_at = ?
                    WHERE block_id = ?
                    """,
                    (
                        draft_zh,
                        final_zh,
                        mqm_score if mqm_score is not None else row["mqm_score"],
                        mqm_breakdown_json,
                        retry_count,
                        new_status.value,
                        json.dumps(flags, ensure_ascii=False),
                        now,
                        item.block_id,
                    ),
                )

                self._index_block_terms(
                    conn,
                    item.block_id,
                    str(row["chapter_id"]),
                    str(row["source_text"]),
                    final_zh or draft_zh,
                    compiled_terms,
                )
                committed += 1

            # Update manifest phase & chapter progress atomically.
            manifest_raw = self._get_meta(conn, "manifest_json")
            if manifest_raw and committed > 0:
                manifest = BookManifest.model_validate_json(manifest_raw)
                if manifest.phase in (
                    BookPhase.INGESTED,
                    BookPhase.BIBLE_READY,
                    BookPhase.TRIAGED,
                ):
                    manifest.phase = BookPhase.TRANSLATING
                manifest.chapters = self._compute_chapter_progress_conn(conn)
                manifest.updated_at = now
                self._set_meta(conn, "manifest_json", manifest.model_dump_json())

        return {
            "committed": committed,
            "approved": approved,
            "needs_revision": needs_revision,
            "human_review_escalated": escalated,
            "missing_block_ids": missing,
        }

    # ------------------------------------------------------------------
    # QA Runs, Human Review Queue, and Chapter Progress
    # ------------------------------------------------------------------
    def save_qa_run(self, report: QAReport) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO qa_runs
                (run_id, chapter_id, status, total_blocks, error_count, warning_count,
                 report_json, checked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report.run_id,
                    report.chapter_id,
                    report.status.value,
                    report.total_blocks_checked,
                    report.error_count,
                    report.warning_count,
                    report.model_dump_json(),
                    report.checked_at,
                ),
            )
            manifest_raw = self._get_meta(conn, "manifest_json")
            if manifest_raw and report.chapter_id is None and report.status.value == "PASS":
                manifest = BookManifest.model_validate_json(manifest_raw)
                manifest.phase = BookPhase.QA_PASSED
                manifest.updated_at = utc_now_iso()
                self._set_meta(conn, "manifest_json", manifest.model_dump_json())

    def get_latest_qa_run(self, chapter_id: str | None = None) -> QAReport | None:
        with self._connect() as conn:
            if chapter_id is None:
                row = conn.execute(
                    "SELECT report_json FROM qa_runs WHERE chapter_id IS NULL "
                    "ORDER BY checked_at DESC LIMIT 1"
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT report_json FROM qa_runs WHERE chapter_id = ? "
                    "ORDER BY checked_at DESC LIMIT 1",
                    (chapter_id,),
                ).fetchone()
        return QAReport.model_validate_json(row["report_json"]) if row else None

    def get_human_review_queue(self) -> list[HumanReviewItem]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM human_review_queue ORDER BY created_at ASC"
            ).fetchall()
        return [
            HumanReviewItem(
                block_id=str(r["block_id"]),
                chapter_id=str(r["chapter_id"]),
                reason=str(r["reason"]),
                mqm_score=float(r["mqm_score"]) if r["mqm_score"] is not None else None,
                retry_count=int(r["retry_count"]),
                source_text=str(r["source_text"]),
                current_zh=str(r["current_zh"]),
                issues=json.loads(r["issues_json"]),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    def _compute_chapter_progress_conn(self, conn: sqlite3.Connection) -> list[ChapterProgress]:
        chapters = conn.execute(
            "SELECT chapter_id, title FROM chapters ORDER BY ord ASC"
        ).fetchall()
        results: list[ChapterProgress] = []
        for ch in chapters:
            cid = str(ch["chapter_id"])
            counts_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM blocks WHERE chapter_id = ? GROUP BY status",
                (cid,),
            ).fetchall()
            counts = {str(r["status"]): int(r["cnt"]) for r in counts_rows}
            total = sum(counts.values())
            pending = counts.get(BlockStatus.PENDING.value, 0) + counts.get(
                BlockStatus.NEEDS_REVISION.value, 0
            )
            drafted = counts.get(BlockStatus.DRAFTED.value, 0)
            reviewed = counts.get(BlockStatus.REVIEWED.value, 0)
            approved = counts.get(BlockStatus.APPROVED.value, 0)
            stale = counts.get(BlockStatus.STALE.value, 0)
            human_rev = counts.get(BlockStatus.HUMAN_REVIEW.value, 0)
            if total == 0:
                status = "empty"
            elif approved == total:
                status = "approved"
            elif pending == 0 and stale == 0 and human_rev == 0:
                status = "translated"
            elif pending == total:
                status = "pending"
            else:
                status = "in_progress"
            results.append(
                ChapterProgress(
                    chapter_id=cid,
                    title=str(ch["title"]),
                    total_blocks=total,
                    pending_blocks=pending,
                    drafted_blocks=drafted,
                    reviewed_blocks=reviewed,
                    approved_blocks=approved,
                    stale_blocks=stale,
                    human_review_blocks=human_rev,
                    status=status,
                )
            )
        return results

    def compute_chapter_progress(self) -> list[ChapterProgress]:
        with self._connect() as conn:
            return self._compute_chapter_progress_conn(conn)

    # ------------------------------------------------------------------
    # Transactional Block Inspection & Structural Editing
    # ------------------------------------------------------------------
    def inspect_blocks(
        self,
        *,
        page: int | None = None,
        chapter_id: str | None = None,
    ) -> list[Block]:
        clauses: list[str] = []
        params: list[Any] = []
        if page is not None:
            clauses.append("page = ?")
            params.append(page)
        if chapter_id is not None:
            clauses.append("chapter_id = ?")
            params.append(chapter_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM blocks {where} ORDER BY ord ASC",
                params,
            ).fetchall()
        return [self._row_to_block(r) for r in rows]

    def _compile_glossary_conn(
        self, conn: sqlite3.Connection
    ) -> list[tuple[GlossaryTerm, re.Pattern[str]]]:
        term_rows = conn.execute("SELECT * FROM glossary").fetchall()
        compiled: list[tuple[GlossaryTerm, re.Pattern[str]]] = []
        for r in term_rows:
            term = GlossaryTerm(
                term_id=str(r["term_id"]),
                en=str(r["en"]),
                zh=str(r["zh"]),
                strict=bool(r["strict"]),
                aliases=json.loads(r["aliases_json"]),
                forbidden=json.loads(r["forbidden_json"]),
                keep_en=bool(r["keep_en"]),
                scope=str(r["scope"]),
                note=str(r["note"]),
            )
            compiled.append((term, compile_english_term_pattern(term.en)))
        return compiled

    def patch_block(
        self,
        block_id: str,
        *,
        source_text: str | None = None,
        bbox: tuple[float, float, float, float] | None = None,
        kind: BlockKind | None = None,
        final_zh: str | None = None,
    ) -> Block:
        from bookforge.parsers.anchors import AnchorProtector
        from bookforge.schemas import compute_source_hash

        with self._connect() as conn:
            row = conn.execute("SELECT * FROM blocks WHERE block_id = ?", (block_id,)).fetchone()
            if row is None:
                raise KeyError(f"Block '{block_id}' not found.")
            blk = self._row_to_block(row)

            new_source = source_text if source_text is not None else blk.source_text
            if source_text is not None:
                protected, anchors = AnchorProtector().protect(new_source)
                new_hash = compute_source_hash(new_source)
            else:
                protected, anchors, new_hash = blk.protected_text, blk.anchors, blk.source_hash

            new_bbox = bbox if bbox is not None else blk.bbox
            new_kind = kind if kind is not None else blk.kind
            new_final_zh = final_zh if final_zh is not None else blk.translation.final_zh
            new_draft_zh = final_zh if final_zh is not None else blk.translation.draft_zh
            new_status = blk.translation.status
            if source_text is not None and final_zh is None and new_status == BlockStatus.APPROVED:
                new_status = BlockStatus.STALE

            now = utc_now_iso()
            conn.execute(
                """
                UPDATE blocks
                SET kind = ?, bbox_json = ?, source_text = ?, protected_text = ?,
                    anchors_json = ?, source_hash = ?, draft_zh = ?, final_zh = ?,
                    status = ?, updated_at = ?
                WHERE block_id = ?
                """,
                (
                    new_kind.value,
                    json.dumps(list(new_bbox)) if new_bbox is not None else None,
                    new_source,
                    protected,
                    json.dumps(anchors, ensure_ascii=False),
                    new_hash,
                    new_draft_zh,
                    new_final_zh,
                    new_status.value,
                    now,
                    block_id,
                ),
            )
            compiled = self._compile_glossary_conn(conn)
            self._index_block_terms(
                conn,
                block_id=block_id,
                chapter_id=blk.chapter_id,
                source_text=new_source,
                target_zh=new_final_zh or new_draft_zh,
                compiled_terms=compiled,
            )
            updated_row = conn.execute(
                "SELECT * FROM blocks WHERE block_id = ?", (block_id,)
            ).fetchone()
            assert updated_row is not None
            return self._row_to_block(updated_row)

    def merge_blocks(
        self,
        target_block_id: str,
        source_block_ids: list[str],
        *,
        separator: str = "\n",
        merged_zh: str | None = None,
    ) -> dict[str, Any]:
        from bookforge.parsers.anchors import AnchorProtector
        from bookforge.schemas import compute_source_hash

        src_ids = [sid for sid in source_block_ids if sid != target_block_id]
        if not src_ids:
            raise ValueError("source_block_ids must contain at least one distinct block_id.")

        with self._connect() as conn:
            t_row = conn.execute(
                "SELECT * FROM blocks WHERE block_id = ?", (target_block_id,)
            ).fetchone()
            if t_row is None:
                raise KeyError(f"Target block '{target_block_id}' not found.")
            target = self._row_to_block(t_row)

            absorbed: list[Block] = []
            for sid in src_ids:
                s_row = conn.execute("SELECT * FROM blocks WHERE block_id = ?", (sid,)).fetchone()
                if s_row is None:
                    raise KeyError(f"Source block '{sid}' not found.")
                absorbed.append(self._row_to_block(s_row))

            ordered = sorted([target, *absorbed], key=lambda b: b.order)
            new_source = separator.join(b.source_text for b in ordered if b.source_text)
            protected, anchors = AnchorProtector().protect(new_source)
            new_hash = compute_source_hash(new_source)

            bboxes = [b.bbox for b in ordered if b.bbox is not None]
            new_bbox: tuple[float, float, float, float] | None = None
            if bboxes:
                new_bbox = (
                    min(bb[0] for bb in bboxes),
                    min(bb[1] for bb in bboxes),
                    max(bb[2] for bb in bboxes),
                    max(bb[3] for bb in bboxes),
                )

            if merged_zh is not None:
                new_final_zh = merged_zh
                new_draft_zh = merged_zh
                new_status = target.translation.status
            else:
                parts_zh = [b.translation.effective_zh for b in ordered if b.translation.effective_zh]
                new_final_zh = separator.join(parts_zh)
                new_draft_zh = new_final_zh
                new_status = BlockStatus.STALE if new_final_zh else BlockStatus.PENDING

            now = utc_now_iso()
            conn.execute(
                """
                UPDATE blocks
                SET bbox_json = ?, source_text = ?, protected_text = ?,
                    anchors_json = ?, source_hash = ?, draft_zh = ?, final_zh = ?,
                    status = ?, updated_at = ?
                WHERE block_id = ?
                """,
                (
                    json.dumps(list(new_bbox)) if new_bbox is not None else None,
                    new_source,
                    protected,
                    json.dumps(anchors, ensure_ascii=False),
                    new_hash,
                    new_draft_zh,
                    new_final_zh,
                    new_status.value,
                    now,
                    target_block_id,
                ),
            )
            for sid in src_ids:
                conn.execute("DELETE FROM term_block_index WHERE block_id = ?", (sid,))
                conn.execute("DELETE FROM human_review_queue WHERE block_id = ?", (sid,))
                conn.execute("DELETE FROM blocks WHERE block_id = ?", (sid,))

            compiled = self._compile_glossary_conn(conn)
            self._index_block_terms(
                conn,
                block_id=target_block_id,
                chapter_id=target.chapter_id,
                source_text=new_source,
                target_zh=new_final_zh,
                compiled_terms=compiled,
            )
            updated_row = conn.execute(
                "SELECT * FROM blocks WHERE block_id = ?", (target_block_id,)
            ).fetchone()
            assert updated_row is not None
            merged_blk = self._row_to_block(updated_row)

        return {
            "target_block": merged_blk.model_dump(mode="json"),
            "removed_block_ids": src_ids,
        }
