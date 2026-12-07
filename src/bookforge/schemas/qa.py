"""QA gate, chunk I/O, impact tracking, layout overflow, visual diff, and chart specs."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from bookforge.schemas.bible import Entity, GlossaryTerm
from bookforge.schemas.book_ir import Block, BlockStatus, MQMBreakdown, utc_now_iso


class QASeverity(StrEnum):
    """Severity level of a QA finding."""

    ERROR = "error"
    WARNING = "warning"


class QACategory(StrEnum):
    """Deterministic and review QA check categories."""

    BLOCK_INTEGRITY = "block_integrity"
    ANCHOR_FIDELITY = "anchor_fidelity"
    GLOSSARY_STRICT = "glossary_strict"
    GLOSSARY_FORBIDDEN = "glossary_forbidden"
    GLOSSARY_SOFT = "glossary_soft"
    NUMERIC_CONSISTENCY = "numeric_consistency"
    UNTRANSLATED_RESIDUAL = "untranslated_residual"
    CJK_PUNCTUATION = "cjk_punctuation"
    LAYOUT_OVERFLOW = "layout_overflow"
    MQM_THRESHOLD = "mqm_threshold"


class QAStatus(StrEnum):
    """Overall gate status."""

    PASS = "PASS"
    BLOCKED = "BLOCKED"


class QAIssue(BaseModel):
    """Single structured QA defect linked to a block_id."""

    model_config = ConfigDict(extra="forbid")

    block_id: str
    chapter_id: str
    category: QACategory
    severity: QASeverity
    message: str
    source_excerpt: str = ""
    target_excerpt: str = ""
    suggestion: str = ""


class QAReport(BaseModel):
    """Result of executing the 6 deterministic hard QA gates."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    book_slug: str
    chapter_id: str | None = None
    status: QAStatus
    total_blocks_checked: int = 0
    error_count: int = 0
    warning_count: int = 0
    issues: list[QAIssue] = Field(default_factory=list)
    checked_at: str = Field(default_factory=utc_now_iso)


class HumanReviewItem(BaseModel):
    """Block escalated to human review after exceeding retry budget."""

    model_config = ConfigDict(extra="forbid")

    block_id: str
    chapter_id: str
    reason: str
    mqm_score: float | None = None
    retry_count: int = 0
    source_text: str = ""
    current_zh: str = ""
    issues: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)


class ImpactReport(BaseModel):
    """Precise impact set produced by glossary term changes via inverted index."""

    model_config = ConfigDict(extra="forbid")

    book_slug: str
    changed_terms: list[str] = Field(default_factory=list)
    affected_block_ids: list[str] = Field(default_factory=list)
    affected_chapters: list[str] = Field(default_factory=list)
    marked_stale_count: int = 0


class LayoutOverflowWarning(BaseModel):
    """Overflow metadata recorded when Tier 1 & Tier 2 PDF overlay fallback is exhausted."""

    model_config = ConfigDict(extra="forbid")

    block_id: str
    page: int
    bbox: tuple[float, float, float, float]
    original_font_size: float
    final_font_size: float
    final_line_height: float
    overflow_ratio: float
    suggestion: str = "Condense Chinese translation or switch page/book to reflow_typeset route."


class ChunkTranslationInput(BaseModel):
    """Single block translation submission payload."""

    model_config = ConfigDict(extra="forbid")

    block_id: str = Field(..., min_length=1)
    draft_zh: str | None = None
    final_zh: str | None = None
    mqm_score: float | None = Field(default=None, ge=0.0, le=100.0)
    mqm_breakdown: MQMBreakdown | None = None
    status: BlockStatus | None = None
    flags: list[str] | None = None


class ChunkContextBlock(BaseModel):
    """Previously translated block supplied as sliding-window context."""

    model_config = ConfigDict(extra="forbid")

    block_id: str
    source_text: str
    translated_zh: str


class ChunkPackage(BaseModel):
    """High-signal, low-token context bundle returned by get_next_pending_chunk."""

    model_config = ConfigDict(extra="forbid")

    book_slug: str
    chapter_id: str | None = None
    has_more: bool = False
    remaining_pending_blocks: int = 0
    estimated_tokens: int = 0
    style_guide_md: str = ""
    previous_chapter_summary: str = ""
    preceding_context: list[ChunkContextBlock] = Field(default_factory=list)
    matched_glossary: list[GlossaryTerm] = Field(default_factory=list)
    matched_entities: list[Entity] = Field(default_factory=list)
    blocks: list[Block] = Field(default_factory=list)


class VisualDiffPage(BaseModel):
    """Rendered side-by-side comparison artifact for one page."""

    model_config = ConfigDict(extra="forbid")

    page: int
    image_path: str
    width: int
    height: int
    overflow_warnings_on_page: int = 0


class VisualDiffResult(BaseModel):
    """Summary of visual diff rendering and glyph verification."""

    model_config = ConfigDict(extra="forbid")

    book_slug: str
    source_pdf: str
    translated_pdf: str
    pages_rendered: list[VisualDiffPage] = Field(default_factory=list)
    glyph_missing_warnings: list[str] = Field(default_factory=list)
    passed: bool = True


class ChartSeries(BaseModel):
    """Single data series for vector chart localization redraw."""

    model_config = ConfigDict(extra="forbid")

    label: str
    values: list[float]
    color: str | None = None


class ChartSpec(BaseModel):
    """Structured specification for localized Matplotlib vector chart redraw."""

    model_config = ConfigDict(extra="forbid")

    chart_type: str = Field(default="bar", pattern="^(bar|line|grouped_bar)$")
    title: str
    x_label: str = ""
    y_label: str = ""
    categories: list[str] = Field(default_factory=list)
    series: list[ChartSeries] = Field(default_factory=list)
    annotations: list[dict[str, Any]] = Field(default_factory=list)
    dpi: int = Field(default=200, ge=72, le=600)
    width_inches: float = Field(default=7.5, gt=1.0, le=20.0)
    height_inches: float = Field(default=4.5, gt=1.0, le=20.0)
