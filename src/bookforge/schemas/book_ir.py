"""Unified Book Intermediate Representation (BookIR) schemas."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp with microsecond precision."""
    return datetime.now(UTC).isoformat()


def compute_source_hash(text: str) -> str:
    """Return a stable 12-hex-character SHA-256 prefix for source text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


class BlockKind(StrEnum):
    """Semantic classification of a translatable content unit."""

    TITLE = "title"
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    QUOTE = "quote"
    CAPTION = "caption"
    FOOTNOTE = "footnote"
    LIST_ITEM = "list_item"
    TABLE_CELL = "table_cell"
    CODE_BLOCK = "code_block"
    FORMULA_BLOCK = "formula_block"
    IMAGE_PLACEHOLDER = "image_placeholder"


class BlockStatus(StrEnum):
    """State machine status for a single block."""

    PENDING = "pending"
    DRAFTED = "drafted"
    REVIEWED = "reviewed"
    APPROVED = "approved"
    NEEDS_REVISION = "needs_revision"
    HUMAN_REVIEW = "human_review"
    STALE = "stale"


class MQMBreakdown(BaseModel):
    """Four-dimensional Multidimensional Quality Metrics (MQM) evaluation."""

    model_config = ConfigDict(extra="forbid")

    accuracy: float = Field(default=100.0, ge=0.0, le=100.0)
    fluency: float = Field(default=100.0, ge=0.0, le=100.0)
    terminology: float = Field(default=100.0, ge=0.0, le=100.0)
    style: float = Field(default=100.0, ge=0.0, le=100.0)
    notes: str = Field(default="")

    @property
    def weighted_score(self) -> float:
        """Compute balanced MQM composite score."""
        return round(
            self.accuracy * 0.35
            + self.fluency * 0.25
            + self.terminology * 0.25
            + self.style * 0.15,
            2,
        )


class TranslationState(BaseModel):
    """Translation lifecycle state embedded in each Block."""

    model_config = ConfigDict(extra="forbid")

    draft_zh: str = Field(default="", description="Initial faithful Chinese draft.")
    final_zh: str = Field(default="", description="Refined publication-ready Chinese text.")
    mqm_score: float | None = Field(default=None, ge=0.0, le=100.0)
    mqm_breakdown: MQMBreakdown | None = Field(default=None)
    retry_count: int = Field(default=0, ge=0)
    status: BlockStatus = Field(default=BlockStatus.PENDING)
    flags: list[str] = Field(default_factory=list)
    updated_at: str = Field(default_factory=utc_now_iso)

    @property
    def effective_zh(self) -> str:
        """Return final translation if available, otherwise draft."""
        return self.final_zh if self.final_zh.strip() else self.draft_zh


class StyleMeta(BaseModel):
    """Layout, typography, and structural metadata preserved across rebuild."""

    model_config = ConfigDict(extra="allow")

    font_name: str | None = None
    font_size: float | None = None
    line_height: float | None = None
    text_color: str | None = None
    is_bold: bool = False
    is_italic: bool = False
    is_monospace: bool = False
    column_index: int = 0
    heading_level: int | None = None
    table_id: str | None = None
    table_row: int | None = None
    table_col: int | None = None
    table_rows: int | None = None
    table_cols: int | None = None
    is_header_cell: bool = False
    image_asset_id: str | None = None
    list_ordered: bool = False
    tag_name: str | None = None
    page_width: float | None = None
    page_height: float | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class Block(BaseModel):
    """Atomic semantic unit decoupled from source/target layout."""

    model_config = ConfigDict(extra="forbid")

    block_id: str = Field(..., min_length=1, description="Unique block ID, e.g. ch01_p003_b004.")
    chapter_id: str = Field(..., min_length=1, description="Owning chapter ID, e.g. ch_01.")
    page: int = Field(default=1, ge=1, description="1-based page number (PDF) or spine index (EPUB).")
    order: int = Field(default=0, ge=0, description="Global reading-order sequence index.")
    kind: BlockKind = Field(default=BlockKind.PARAGRAPH)
    bbox: tuple[float, float, float, float] | None = Field(
        default=None,
        description="PDF bounding box [x0, y0, x1, y1] in points.",
    )
    source_text: str = Field(..., description="Raw extracted source text.")
    protected_text: str = Field(..., description="Source text with untranslatable anchors locked.")
    anchors: dict[str, str] = Field(
        default_factory=dict,
        description="Mapping from anchor placeholder (e.g. {{FORMULA_1}}) to exact original token.",
    )
    dom_locator: str | None = Field(
        default=None,
        description="EPUB XHTML locator, e.g. OEBPS/ch01.xhtml#xpath(/html/body/p[4]).",
    )
    source_hash: str = Field(default="", description="12-char SHA-256 digest of source_text.")
    style_meta: StyleMeta = Field(default_factory=StyleMeta)
    translation: TranslationState = Field(default_factory=TranslationState)

    def model_post_init(self, __context: Any) -> None:
        if not self.source_hash:
            self.source_hash = compute_source_hash(self.source_text)


class LocalizationStrategy(StrEnum):
    """Image localization handling policy."""

    KEEP_ORIGINAL = "keep_original"
    VECTOR_REDRAW = "vector_redraw"
    OCR_INPAINT = "ocr_inpaint"
    CAPTION_BILINGUAL = "caption_bilingual"


class ImageAsset(BaseModel):
    """Deduplicated image asset extracted from source document."""

    model_config = ConfigDict(extra="forbid")

    asset_id: str = Field(..., min_length=1)
    sha256: str = Field(..., min_length=16)
    original_path: str | None = Field(default=None, description="Original href inside EPUB or PDF xref.")
    extracted_path: str = Field(..., description="Relative path under book project directory.")
    localized_path: str | None = Field(default=None, description="Relative path to Chinese localized asset.")
    pages: list[int] = Field(default_factory=list, description="Sorted unique 1-based pages referencing asset.")
    width: int = Field(default=0, ge=0)
    height: int = Field(default=0, ge=0)
    bbox: tuple[float, float, float, float] | None = None
    caption_block_id: str | None = None
    mime_type: str = Field(default="image/png")
    localization_strategy: LocalizationStrategy = Field(default=LocalizationStrategy.KEEP_ORIGINAL)


class ChapterIR(BaseModel):
    """Structured chapter containing ordered semantic blocks."""

    model_config = ConfigDict(extra="forbid")

    chapter_id: str = Field(..., min_length=1)
    title: str = Field(default="Untitled")
    title_zh: str = Field(default="")
    order: int = Field(default=0, ge=0)
    source_href: str | None = Field(default=None, description="Source XHTML href for EPUB chapters.")
    page_start: int = Field(default=1, ge=1)
    page_end: int = Field(default=1, ge=1)
    summary_zh: str = Field(default="")
    blocks: list[Block] = Field(default_factory=list)


class BookIR(BaseModel):
    """Top-level Unified Book Intermediate Representation."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default="1.0")
    book_slug: str = Field(..., min_length=1)
    title: str = Field(default="Untitled Book")
    title_zh: str = Field(default="")
    author: str = Field(default="")
    source_lang: str = Field(default="en")
    target_lang: str = Field(default="zh-CN")
    source_format: str = Field(..., description="'epub' or 'pdf'")
    source_path: str = Field(..., description="Absolute or workspace-relative source file path.")
    chapters: list[ChapterIR] = Field(default_factory=list)
    images: list[ImageAsset] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def all_blocks(self) -> list[Block]:
        """Return all blocks across chapters in reading order."""
        result: list[Block] = []
        for chapter in sorted(self.chapters, key=lambda c: c.order):
            result.extend(sorted(chapter.blocks, key=lambda b: b.order))
        return result
