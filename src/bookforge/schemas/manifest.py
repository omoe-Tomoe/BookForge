"""Project manifest, triage metrics, and book-level state machine schemas."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from bookforge.schemas.book_ir import utc_now_iso


class BookFormat(StrEnum):
    """Supported input book formats."""

    EPUB = "epub"
    PDF = "pdf"


class RebuildRoute(StrEnum):
    """Deterministic rebuild output route."""

    EPUB_INPLACE = "epub_inplace"
    REFLOW_TYPESET = "reflow_typeset"
    LAYOUT_PRESERVING = "layout_preserving"


class ParserBackend(StrEnum):
    """Available document parser backends."""

    EPUB_LXML = "epub_lxml"
    PDF_SPATIAL = "pdf_spatial"
    MINERU = "mineru"
    DOCLING = "docling"


class BookPhase(StrEnum):
    """High-level book translation workflow phases."""

    INITIALIZED = "initialized"
    TRIAGED = "triaged"
    INGESTED = "ingested"
    BIBLE_READY = "bible_ready"
    TRANSLATING = "translating"
    QA_PASSED = "qa_passed"
    REBUILT = "rebuilt"
    VISUAL_VERIFIED = "visual_verified"


class TriageMetrics(BaseModel):
    """Automated structural probe of an input book."""

    model_config = ConfigDict(extra="forbid")

    format: BookFormat
    page_count: int = Field(default=0, ge=0)
    chapter_count: int = Field(default=0, ge=0)
    avg_columns: float = Field(default=1.0, ge=1.0)
    is_scanned: bool = Field(default=False)
    scan_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    formula_density: float = Field(default=0.0, ge=0.0)
    table_count: int = Field(default=0, ge=0)
    image_count: int = Field(default=0, ge=0)
    unique_image_count: int = Field(default=0, ge=0)
    has_footnotes: bool = Field(default=False)
    detected_language: str = Field(default="en")
    recommended_parser: ParserBackend
    recommended_route: RebuildRoute
    reasons: list[str] = Field(default_factory=list)


class ChapterProgress(BaseModel):
    """Aggregated translation state for a single chapter."""

    model_config = ConfigDict(extra="forbid")

    chapter_id: str
    title: str = ""
    total_blocks: int = 0
    pending_blocks: int = 0
    drafted_blocks: int = 0
    reviewed_blocks: int = 0
    approved_blocks: int = 0
    stale_blocks: int = 0
    human_review_blocks: int = 0
    status: str = "pending"


class BookManifest(BaseModel):
    """Human- and Git-friendly book project manifest."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default="1.0")
    book_slug: str = Field(..., min_length=1)
    title: str = Field(default="Untitled Book")
    title_zh: str = Field(default="")
    author: str = Field(default="")
    source_path: str
    workspace_dir: str
    source_format: BookFormat
    parser_backend: ParserBackend
    rebuild_route: RebuildRoute
    phase: BookPhase = Field(default=BookPhase.TRIAGED)
    bible_approved: bool = Field(default=False)
    triage: TriageMetrics | None = None
    chapters: list[ChapterProgress] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
