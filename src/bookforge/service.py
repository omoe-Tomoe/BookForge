"""Unified BookForge application service shared by both Typer CLI and MCP Server."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

from bookforge.parsers import EpubParser, TriageEngine, get_pdf_parser
from bookforge.qa import DeterministicQAGate, ImpactTracker
from bookforge.rebuilders import BilingualHtmlBuilder, EpubRebuilder
from bookforge.schemas import (
    BookFormat,
    BookManifest,
    BookPhase,
    ChapterSummary,
    ChartSpec,
    ChunkPackage,
    ChunkTranslationInput,
    Entity,
    GlossaryTerm,
    ImpactReport,
    ParserBackend,
    QAReport,
    QAStatus,
    RebuildRoute,
    VisualDiffResult,
    utc_now_iso,
)
from bookforge.storage import BibleStore, BookProjectPaths, StateManager
from bookforge.workspace import init_workspace, load_template_text


class QABlockedError(RuntimeError):
    """Raised when rebuild is attempted while deterministic QA gate is BLOCKED."""

    def __init__(self, report: QAReport) -> None:
        self.report = report
        super().__init__(
            f"Rebuild BLOCKED by deterministic QA gate: {report.error_count} error(s), "
            f"{report.warning_count} warning(s). Run `bookforge qa run` and fix all flagged blocks first."
        )


class BookForgeService:
    """High-level orchestration layer for all BookForge workflows."""

    def __init__(self, workspace_dir: str | Path = ".") -> None:
        self.workspace_dir = Path(workspace_dir).resolve()

    def _state(self, book_slug: str) -> StateManager:
        return StateManager(BookProjectPaths(self.workspace_dir, book_slug))

    # 1. init
    def init(self, client_preset: str = "none", overwrite: bool = False) -> dict[str, Any]:
        return init_workspace(
            workspace_dir=self.workspace_dir,
            client_preset=client_preset,
            overwrite=overwrite,
        )

    # 2. triage
    def triage(self, book_slug: str, source_path: str | Path) -> BookManifest:
        src = Path(source_path).resolve()
        engine = TriageEngine()
        metrics = engine.analyze(src)

        state = self._state(book_slug)
        manifest = BookManifest(
            book_slug=book_slug,
            title=src.stem.replace("_", " ").replace("-", " ").strip() or book_slug,
            source_path=str(src),
            workspace_dir=str(self.workspace_dir),
            source_format=metrics.format,
            parser_backend=metrics.recommended_parser,
            rebuild_route=metrics.recommended_route,
            phase=BookPhase.TRIAGED,
            triage=metrics,
        )
        state.save_manifest(manifest)

        # Seed default style guide if not yet created
        if not state.get_style_guide().strip():
            state.set_style_guide(load_template_text("style_guide_default.md"))

        BibleStore(state).export_views(include_chapters=False)
        return manifest

    # 3. ingest
    def ingest(
        self,
        book_slug: str,
        parser_plugin: str | None = None,
        overwrite_translations: bool = False,
    ) -> dict[str, Any]:
        state = self._state(book_slug)
        manifest = state.load_manifest()
        if manifest is None:
            raise FileNotFoundError(
                f"Book '{book_slug}' has not been triaged yet. Run `bookforge triage {book_slug} <source_path>` first."
            )

        src = Path(manifest.source_path)
        images_dir = state.paths.images_dir

        if manifest.source_format == BookFormat.EPUB:
            parser_name = parser_plugin or ParserBackend.EPUB_LXML.value
            book_ir = EpubParser().parse(src, book_slug=book_slug, images_dir=images_dir)
        else:
            # Ensure PDF parsers & optional academic plugins are registered before lookup
            import bookforge.parsers.pdf_spatial
            import bookforge.parsers.plugins  # noqa: F401

            parser_name = parser_plugin or manifest.parser_backend.value
            pdf_parser = get_pdf_parser(parser_name)
            book_ir = pdf_parser.parse(src, book_slug=book_slug, images_dir=images_dir)

        state.save_book_ir(book_ir, overwrite_translations=overwrite_translations)

        manifest.title = book_ir.title or manifest.title
        manifest.author = book_ir.author or manifest.author
        if parser_plugin:
            with contextlib.suppress(ValueError):
                manifest.parser_backend = ParserBackend(parser_plugin)
        if manifest.phase in (BookPhase.INITIALIZED, BookPhase.TRIAGED):
            manifest.phase = BookPhase.INGESTED
        manifest.chapters = state.compute_chapter_progress()
        manifest.updated_at = utc_now_iso()
        state.save_manifest(manifest)

        BibleStore(state).export_views(include_chapters=True)

        total_blocks = len(book_ir.all_blocks)
        total_anchors = sum(len(b.anchors) for b in book_ir.all_blocks)
        return {
            "book_slug": book_slug,
            "parser_used": parser_name,
            "title": book_ir.title,
            "chapters": len(book_ir.chapters),
            "total_blocks": total_blocks,
            "total_anchors_locked": total_anchors,
            "unique_images": len(book_ir.images),
            "book_ir_path": str(state.paths.book_ir_path),
        }

    # 4. get_chunk
    def get_chunk(
        self,
        book_slug: str,
        chapter_id: str | None = None,
        max_tokens: int = 1800,
        context_window: int = 3,
    ) -> ChunkPackage:
        state = self._state(book_slug)
        return state.get_next_pending_chunk(
            chapter_id=chapter_id,
            max_tokens=max_tokens,
            context_window=context_window,
        )

    # 5. commit_chunk
    def commit_chunk(
        self,
        book_slug: str,
        translations: list[ChunkTranslationInput],
        mqm_threshold: float = 90.0,
        max_retries: int = 2,
    ) -> dict[str, Any]:
        state = self._state(book_slug)
        res = state.commit_chunk(
            translations=translations,
            mqm_threshold=mqm_threshold,
            max_retries=max_retries,
        )
        BibleStore(state).export_views(include_chapters=True)
        return res

    # 6. bible_upsert
    def bible_upsert(
        self,
        book_slug: str,
        terms: list[GlossaryTerm] | None = None,
        entities: list[Entity] | None = None,
        style_guide_md: str | None = None,
        chapter_summary: ChapterSummary | None = None,
        title_zh: str | None = None,
        approve_checkpoint: bool | None = None,
    ) -> dict[str, Any]:
        state = self._state(book_slug)
        terms_count = state.upsert_glossary(terms) if terms else 0
        entities_count = state.upsert_entities(entities) if entities else 0
        if style_guide_md is not None:
            state.set_style_guide(style_guide_md)
        if chapter_summary is not None:
            state.upsert_chapter_summary(chapter_summary)
        if title_zh is not None:
            state.update_book_title_zh(title_zh)
        if approve_checkpoint is not None:
            state.set_bible_approved(approve_checkpoint)

        exported = BibleStore(state).export_views(include_chapters=False)
        return {
            "book_slug": book_slug,
            "terms_upserted": terms_count,
            "total_terms": len(state.get_glossary().terms),
            "entities_upserted": entities_count,
            "total_entities": len(state.get_entities()),
            "bible_approved": state.is_bible_approved(),
            "exported_files": exported,
        }

    # sync bidirectional JSON/MD <-> SQLite
    def sync(self, book_slug: str, direction: str = "import") -> dict[str, Any]:
        state = self._state(book_slug)
        store = BibleStore(state)
        if direction == "export":
            return {"direction": "export", "exported": store.export_views(include_chapters=True)}
        result = store.import_views()
        store.export_views(include_chapters=False)
        return {"direction": "import", **result}

    # 7. qa_gate
    def qa_gate(self, book_slug: str, chapter_id: str | None = None) -> QAReport:
        state = self._state(book_slug)
        gate = DeterministicQAGate()
        report = gate.run(state, chapter_id=chapter_id, save_run=True)
        BibleStore(state).export_views(include_chapters=False)
        return report

    # 8. impact
    def impact(
        self,
        book_slug: str,
        changed_terms: list[str],
        mark_stale: bool = True,
    ) -> ImpactReport:
        state = self._state(book_slug)
        tracker = ImpactTracker()
        report = tracker.analyze_and_mark(state, changed_terms=changed_terms, mark_stale=mark_stale)
        BibleStore(state).export_views(include_chapters=True)
        return report

    # 9. rebuild
    def rebuild(
        self,
        book_slug: str,
        formats: list[str] | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        state = self._state(book_slug)
        manifest = state.load_manifest()
        if manifest is None:
            raise FileNotFoundError(f"Book '{book_slug}' manifest not found.")

        # Mandatory deterministic QA gate enforcement before rebuild
        qa_report = DeterministicQAGate().run(state, chapter_id=None, save_run=True)
        BibleStore(state).export_views(include_chapters=False)
        if qa_report.status != QAStatus.PASS and not force:
            raise QABlockedError(qa_report)

        book_ir = state.load_book_ir()
        glossary = state.get_glossary()
        out_dir = state.paths.output_dir
        out_dir.mkdir(parents=True, exist_ok=True)

        if not formats:
            if manifest.rebuild_route == RebuildRoute.EPUB_INPLACE:
                formats = ["epub", "bilingual_html"]
            elif manifest.rebuild_route == RebuildRoute.LAYOUT_PRESERVING:
                formats = ["overlay_pdf", "bilingual_html"]
            else:
                formats = ["pdf", "bilingual_html"]

        outputs: dict[str, Any] = {}
        for fmt in formats:
            key = fmt.strip().lower()
            if key == "epub":
                if manifest.source_format == BookFormat.EPUB:
                    target = out_dir / f"{book_slug}_zh.epub"
                    val = EpubRebuilder().rebuild(book_ir, state.paths.book_dir, target)
                    outputs["epub"] = {
                        "path": val.output_path,
                        "valid": val.valid,
                        "document_count": val.document_count,
                        "image_count": val.image_count,
                        "toc_entries": val.toc_entries,
                        "replaced_blocks": val.replaced_blocks,
                        "warnings": val.warnings,
                    }
                else:
                    from bookforge.rebuilders.typst_builder import build_epub_from_ir

                    target = out_dir / f"{book_slug}_zh.epub"
                    val = build_epub_from_ir(book_ir, state.paths.book_dir, target)
                    outputs["epub"] = {
                        "path": val.output_path,
                        "valid": val.valid,
                        "document_count": val.document_count,
                        "image_count": val.image_count,
                        "toc_entries": val.toc_entries,
                    }
            elif key in ("bilingual_html", "html", "bilingual"):
                target = out_dir / f"{book_slug}_bilingual.html"
                BilingualHtmlBuilder().rebuild(
                    book_ir, target, glossary=glossary, book_dir=state.paths.book_dir
                )
                outputs["bilingual_html"] = {"path": str(target)}
            elif key in ("pdf", "typst_pdf", "reflow_pdf"):
                from bookforge.rebuilders.typst_builder import TypstReflowBuilder

                target = out_dir / f"{book_slug}_zh.pdf"
                res = TypstReflowBuilder().rebuild(book_ir, state.paths.book_dir, target)
                outputs["pdf"] = res
            elif key in ("weasyprint_pdf",):
                from bookforge.rebuilders.typst_builder import WeasyPrintReflowBuilder

                target = out_dir / f"{book_slug}_weasyprint_zh.pdf"
                res = WeasyPrintReflowBuilder().rebuild(book_ir, state.paths.book_dir, target)
                outputs["weasyprint_pdf"] = res
            elif key in ("overlay_pdf", "pdf_overlay"):
                from bookforge.rebuilders.pdf_overlay import PdfOverlayBuilder

                target = out_dir / f"{book_slug}_overlay_zh.pdf"
                res = PdfOverlayBuilder().rebuild(
                    book_ir,
                    state.paths.book_dir,
                    target,
                    overflow_report_path=state.paths.layout_overflow_path,
                    glossary=glossary,
                    localize_header=True,
                    localize_footer=False,
                )
                outputs["overlay_pdf"] = res
            elif key in ("publish_pdf", "overlay_publish_pdf"):
                from bookforge.rebuilders.pdf_overlay import PdfOverlayBuilder

                target = out_dir / f"{book_slug}_publish_zh.pdf"
                res = PdfOverlayBuilder().rebuild(
                    book_ir,
                    state.paths.book_dir,
                    target,
                    overflow_report_path=state.paths.layout_overflow_path,
                    publish_edition=True,
                    glossary=glossary,
                )
                outputs["publish_pdf"] = res
            else:
                raise ValueError(
                    f"Unsupported rebuild format '{fmt}'. Choose from: epub, pdf, overlay_pdf, publish_pdf, weasyprint_pdf, bilingual_html."
                )

        manifest.phase = BookPhase.REBUILT
        manifest.updated_at = utc_now_iso()
        state.save_manifest(manifest)
        BibleStore(state).export_views(include_chapters=False)

        return {
            "book_slug": book_slug,
            "qa_status": qa_report.status.value,
            "outputs": outputs,
        }

    # 10. visual_diff
    def visual_diff(
        self,
        book_slug: str,
        pages: list[int] | None = None,
        translated_pdf: str | Path | None = None,
        dpi: int = 150,
        translated_page_offset: int = 0,
    ) -> VisualDiffResult:
        from bookforge.visual.diff_renderer import VisualDiffRenderer

        state = self._state(book_slug)
        manifest = state.load_manifest()
        if manifest is None:
            raise FileNotFoundError(f"Book '{book_slug}' manifest not found.")

        source_pdf = Path(manifest.source_path)
        if translated_pdf is not None:
            target_pdf = Path(translated_pdf).resolve()
        else:
            candidates = [
                state.paths.output_dir / f"{book_slug}_publish_zh.pdf",
                state.paths.output_dir / f"{book_slug}_overlay_zh.pdf",
                state.paths.output_dir / f"{book_slug}_zh.pdf",
            ]
            if manifest.rebuild_route == RebuildRoute.REFLOW_TYPESET:
                candidates.reverse()
            target_pdf = next((p for p in candidates if p.exists()), candidates[0])

        result = VisualDiffRenderer().render_diff(
            book_slug=book_slug,
            source_pdf=source_pdf,
            translated_pdf=target_pdf,
            output_dir=state.paths.visual_diff_dir,
            pages=pages,
            overflow_warnings_path=state.paths.layout_overflow_path,
            dpi=dpi,
            translated_page_offset=translated_page_offset,
        )
        if result.passed:
            manifest.phase = BookPhase.VISUAL_VERIFIED
            manifest.updated_at = utc_now_iso()
            state.save_manifest(manifest)
            BibleStore(state).export_views(include_chapters=False)
        return result

    # chart localization redraw
    def chart_redraw(
        self,
        book_slug: str,
        asset_id: str,
        spec: ChartSpec,
    ) -> dict[str, Any]:
        from bookforge.visual.chart_localizer import ChartLocalizer

        state = self._state(book_slug)
        out_png = state.paths.localized_assets_dir / f"{asset_id}_zh.png"
        out_svg = state.paths.localized_assets_dir / f"{asset_id}_zh.svg"
        result = ChartLocalizer().redraw(spec=spec, output_png=out_png, output_svg=out_svg)
        rel_png = out_png.relative_to(state.paths.book_dir).as_posix()
        state.update_image_localized_path(asset_id=asset_id, localized_path=rel_png)
        BibleStore(state).export_views(include_chapters=True)
        return {
            "book_slug": book_slug,
            "asset_id": asset_id,
            "localized_png": str(out_png),
            "localized_svg": str(out_svg),
            **result,
        }

    # status summary
    def status(self, book_slug: str) -> dict[str, Any]:
        state = self._state(book_slug)
        manifest = state.load_manifest()
        if manifest is None:
            raise FileNotFoundError(f"Book '{book_slug}' not found in workspace '{self.workspace_dir}'.")
        chapters = state.compute_chapter_progress()
        latest_qa = state.get_latest_qa_run()
        review_queue = state.get_human_review_queue()
        return {
            "book_slug": book_slug,
            "title": manifest.title,
            "title_zh": manifest.title_zh,
            "phase": manifest.phase.value,
            "source_format": manifest.source_format.value,
            "parser_backend": manifest.parser_backend.value,
            "rebuild_route": manifest.rebuild_route.value,
            "bible_approved": state.is_bible_approved(),
            "glossary_terms": len(state.get_glossary().terms),
            "entities": len(state.get_entities()),
            "human_review_queue_size": len(review_queue),
            "latest_qa": (
                {
                    "status": latest_qa.status.value,
                    "errors": latest_qa.error_count,
                    "warnings": latest_qa.warning_count,
                    "checked_at": latest_qa.checked_at,
                }
                if latest_qa
                else None
            ),
            "chapters": [c.model_dump(mode="json") for c in chapters],
        }
