"""Canonical directory layout for a BookForge workspace and book project."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BookProjectPaths:
    """Resolved paths for a single book project inside a workspace."""

    workspace_dir: Path
    book_slug: str

    @property
    def book_dir(self) -> Path:
        return self.workspace_dir / "books" / self.book_slug

    @property
    def state_dir(self) -> Path:
        return self.book_dir / ".bookforge"

    @property
    def db_path(self) -> Path:
        return self.state_dir / "state.db"

    @property
    def manifest_path(self) -> Path:
        return self.book_dir / "manifest.json"

    @property
    def ingest_dir(self) -> Path:
        return self.book_dir / "01_ingest"

    @property
    def book_ir_path(self) -> Path:
        return self.ingest_dir / "book_ir.json"

    @property
    def images_dir(self) -> Path:
        return self.ingest_dir / "images"

    @property
    def image_regions_path(self) -> Path:
        return self.ingest_dir / "image_regions.json"

    @property
    def bible_dir(self) -> Path:
        return self.book_dir / "02_bible"

    @property
    def glossary_path(self) -> Path:
        return self.bible_dir / "glossary.json"

    @property
    def entities_path(self) -> Path:
        return self.bible_dir / "entities.json"

    @property
    def style_guide_path(self) -> Path:
        return self.bible_dir / "style_guide.md"

    @property
    def summaries_path(self) -> Path:
        return self.bible_dir / "summaries.json"

    @property
    def translation_dir(self) -> Path:
        return self.book_dir / "03_translation"

    @property
    def chapters_dir(self) -> Path:
        return self.translation_dir / "chapters"

    @property
    def qa_dir(self) -> Path:
        return self.book_dir / "04_qa"

    @property
    def latest_qa_report_path(self) -> Path:
        return self.qa_dir / "latest_qa_report.json"

    @property
    def human_review_queue_path(self) -> Path:
        return self.qa_dir / "human_review_queue.md"

    @property
    def layout_overflow_path(self) -> Path:
        return self.qa_dir / "layout_overflow_warnings.json"

    @property
    def output_dir(self) -> Path:
        return self.book_dir / "05_output"

    @property
    def localized_assets_dir(self) -> Path:
        return self.output_dir / "localized_assets"

    @property
    def visual_diff_dir(self) -> Path:
        return self.book_dir / "06_visual_diff"

    def ensure_dirs(self) -> None:
        """Create all required book project directories idempotently."""
        for directory in (
            self.book_dir,
            self.state_dir,
            self.ingest_dir,
            self.images_dir,
            self.bible_dir,
            self.translation_dir,
            self.chapters_dir,
            self.qa_dir,
            self.output_dir,
            self.localized_assets_dir,
            self.visual_diff_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
