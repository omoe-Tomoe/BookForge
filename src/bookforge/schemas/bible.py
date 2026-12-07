"""Translation Bible schemas: two-tier glossary, entities, and chapter summaries."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from bookforge.schemas.book_ir import utc_now_iso


class GlossaryTerm(BaseModel):
    """Single entry in the two-tier glossary."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    term_id: str = Field(..., min_length=1, description="Stable term identifier, e.g. t_001.")
    en: str = Field(..., min_length=1, description="Source English term.")
    zh: str = Field(..., description="Preferred Chinese translation (may equal en if keep_en=True).")
    strict: bool = Field(
        default=True,
        description="Strict terms cause QA ERROR if omitted; soft terms emit QA WARNING.",
    )
    aliases: list[str] = Field(
        default_factory=list,
        description="Acceptable alternative Chinese renderings (mainly for soft terms).",
    )
    forbidden: list[str] = Field(
        default_factory=list,
        description="Prohibited translations that always trigger QA ERROR.",
    )
    keep_en: bool = Field(
        default=False,
        description="If true, English term should remain untranslated in Chinese prose.",
    )
    scope: str = Field(
        default="global",
        description="'global' or a specific chapter_id (e.g. 'ch_02').",
    )
    note: str = Field(default="", description="Editorial rationale and usage guidance.")


class Glossary(BaseModel):
    """Versioned collection of two-tier glossary terms."""

    model_config = ConfigDict(extra="forbid")

    version: str = Field(default="1.0")
    terms: list[GlossaryTerm] = Field(default_factory=list)


class EntityKind(StrEnum):
    """Category of recurring named entity."""

    PERSON = "person"
    ORGANIZATION = "organization"
    PLACE = "place"
    PRODUCT = "product"
    CONCEPT = "concept"
    WORK = "work"
    OTHER = "other"


class Entity(BaseModel):
    """Named entity tracked for consistent translation across the book."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    entity_id: str = Field(..., min_length=1)
    name_en: str = Field(..., min_length=1)
    name_zh: str = Field(..., min_length=1)
    kind: EntityKind = Field(default=EntityKind.CONCEPT)
    aliases: list[str] = Field(default_factory=list)
    note: str = Field(default="")


class ChapterSummary(BaseModel):
    """Compact Chinese chapter summary injected into downstream chunks."""

    model_config = ConfigDict(extra="forbid")

    chapter_id: str = Field(..., min_length=1)
    summary_zh: str = Field(default="")
    key_points: list[str] = Field(default_factory=list)
    updated_at: str = Field(default_factory=utc_now_iso)


class TranslationBible(BaseModel):
    """Complete pre-translation knowledge bundle for a book."""

    model_config = ConfigDict(extra="forbid")

    book_slug: str = Field(..., min_length=1)
    style_guide_md: str = Field(default="")
    glossary: Glossary = Field(default_factory=Glossary)
    entities: list[Entity] = Field(default_factory=list)
    summaries: list[ChapterSummary] = Field(default_factory=list)
    checkpoint_approved: bool = Field(default=False)
