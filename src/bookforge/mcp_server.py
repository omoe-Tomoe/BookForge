"""BookForge MCP Server exposing deterministic book translation tools & resources over stdio."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from bookforge.schemas import (
    ChapterSummary,
    ChartSpec,
    ChunkTranslationInput,
    Entity,
    GlossaryTerm,
)
from bookforge.service import BookForgeService, QABlockedError

try:
    from mcp.server.mcpserver import MCPServer as _BaseMCPServer
except ImportError:  # pragma: no cover - mcp < 2.0 fallback
    from mcp.server.fastmcp import FastMCP as _BaseMCPServer  # type: ignore[attr-defined,no-redef]


def _annotations(title: str, *, read_only: bool = False) -> ToolAnnotations:
    """Build ToolAnnotations compatible with MCP SDK v2 snake_case and v1 camelCase."""
    return ToolAnnotations.model_validate(
        {
            "title": title,
            "readOnlyHint": read_only,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    )


DEFAULT_WORKSPACE = os.environ.get("BOOKFORGE_WORKSPACE", ".")


# ------------------------------------------------------------------
# Strict Pydantic v2 Input Models for MCP Tool Discovery & Validation
# ------------------------------------------------------------------
class InitInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    workspace_dir: str = Field(default=".", description="Workspace root directory to initialize.")
    client_preset: str = Field(
        default="none",
        description="Optional MCP client config preset: 'none', 'claude', 'cursor', 'codex', 'gemini', or 'all'.",
    )
    overwrite: bool = Field(default=False, description="Overwrite existing generated config files.")


class TriageInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1, description="Unique identifier slug for the book.")
    source_path: str = Field(..., min_length=1, description="Path to source .epub or .pdf file.")
    workspace_dir: str | None = Field(default=None, description="Optional workspace directory override.")


class IngestInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1, description="Book slug previously triaged.")
    parser_plugin: str | None = Field(
        default=None,
        description="Optional parser plugin override ('epub_lxml', 'pdf_spatial', 'mineru', 'docling').",
    )
    overwrite_translations: bool = Field(
        default=False,
        description="If true, discard existing translations during re-ingest.",
    )
    workspace_dir: str | None = Field(default=None)


class GetChunkInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1, description="Book slug.")
    chapter_id: str | None = Field(default=None, description="Optional chapter_id filter (e.g. 'ch_01').")
    max_tokens: int = Field(default=1800, ge=200, le=12000, description="Soft token budget per chunk.")
    context_window: int = Field(default=3, ge=0, le=10, description="Number of preceding translated blocks.")
    workspace_dir: str | None = Field(default=None)


class CommitChunkInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1, description="Book slug.")
    translations: list[ChunkTranslationInput] = Field(
        ..., min_length=1, description="List of block translations to commit atomically."
    )
    mqm_threshold: float = Field(default=90.0, ge=0.0, le=100.0)
    max_retries: int = Field(default=2, ge=1, le=5)
    workspace_dir: str | None = Field(default=None)


class BibleUpsertInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    terms: list[GlossaryTerm] = Field(default_factory=list, description="Glossary terms to upsert.")
    entities: list[Entity] = Field(default_factory=list, description="Named entities to upsert.")
    style_guide_md: str | None = Field(default=None, description="Updated Markdown style guide.")
    chapter_summary: ChapterSummary | None = Field(default=None, description="Chapter summary to save.")
    title_zh: str | None = Field(default=None, description="Translated Chinese book title.")
    approve_checkpoint: bool | None = Field(
        default=None, description="Set True when human approves Translation Bible checkpoint."
    )
    workspace_dir: str | None = Field(default=None)


class QAGateInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    chapter_id: str | None = Field(default=None, description="Optional chapter filter.")
    workspace_dir: str | None = Field(default=None)


class ImpactInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    changed_terms: list[str] = Field(
        ..., min_length=1, description="List of modified term_ids or English term strings."
    )
    mark_stale: bool = Field(default=True, description="Mark impacted blocks as stale for retranslation.")
    workspace_dir: str | None = Field(default=None)


class RebuildInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    formats: list[str] | None = Field(
        default=None,
        description="Output formats: 'epub', 'pdf', 'overlay_pdf', 'publish_pdf', 'weasyprint_pdf', 'bilingual_html'.",
    )
    force: bool = Field(default=False, description="Bypass QA gate (debugging only; keep False in production).")
    workspace_dir: str | None = Field(default=None)


class VisualDiffInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    pages: list[int] | None = Field(default=None, description="1-based page numbers to render (default all).")
    translated_pdf: str | None = Field(default=None, description="Optional explicit translated PDF path.")
    translated_page_offset: int = Field(
        default=0, ge=0, description="Front-matter page offset in translated PDF."
    )
    dpi: int = Field(default=150, ge=72, le=300)
    workspace_dir: str | None = Field(default=None)


class StatusInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    workspace_dir: str | None = Field(default=None)


class SyncInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    direction: str = Field(default="import", pattern="^(import|export)$")
    workspace_dir: str | None = Field(default=None)


class ChartRedrawInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    asset_id: str = Field(..., min_length=1)
    spec: ChartSpec
    workspace_dir: str | None = Field(default=None)


class ImageExtractInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    asset_ids: list[str] | None = Field(default=None, description="Optional asset_id subset to extract.")
    output_path: str | None = Field(default=None, description="Optional custom manifest output path.")
    workspace_dir: str | None = Field(default=None)


class ImageScanInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    regions_path: str | None = Field(default=None, description="Optional image regions manifest path.")
    run_ocr_residual: bool = Field(default=False, description="Run RapidOCR residual kana scan.")
    workspace_dir: str | None = Field(default=None)


class ImagePatchInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    patches: dict[str, list[dict[str, Any]]] = Field(
        ..., description="Mapping of asset_id -> list of patch actions."
    )
    regions_path: str | None = Field(default=None, description="Optional image regions manifest path.")
    workspace_dir: str | None = Field(default=None)


class ImageRenderInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    regions_path: str | None = Field(default=None, description="Optional image regions manifest path.")
    asset_ids: list[str] | None = Field(default=None, description="Optional asset_id subset to render.")
    workspace_dir: str | None = Field(default=None)


class BlockInspectInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    page: int | None = Field(default=None, ge=1)
    chapter_id: str | None = Field(default=None)
    workspace_dir: str | None = Field(default=None)


class BlockMergeInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    target_block_id: str = Field(..., min_length=1)
    source_block_ids: list[str] = Field(..., min_length=1)
    separator: str = Field(default="\n")
    merged_zh: str | None = Field(default=None)
    workspace_dir: str | None = Field(default=None)


class BlockPatchInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    book_slug: str = Field(..., min_length=1)
    block_id: str = Field(..., min_length=1)
    source_text: str | None = Field(default=None)
    bbox: tuple[float, float, float, float] | None = Field(default=None)
    kind: str | None = Field(default=None)
    final_zh: str | None = Field(default=None)
    workspace_dir: str | None = Field(default=None)


def _json_str(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def create_mcp_server(default_workspace: str | Path | None = None) -> _BaseMCPServer:
    """Create and configure the BookForge MCP Server instance."""
    ws_root = Path(default_workspace or DEFAULT_WORKSPACE).resolve()
    mcp = _BaseMCPServer(
        "bookforge_mcp",
        instructions=(
            "BookForge MCP Server for structured EPUB and native PDF book translation workflows, "
            "SQLite WAL state persistence, deterministic QA validation, rebuilding, and visual diffing."
        ),
    )

    def _svc(override: str | None) -> BookForgeService:
        return BookForgeService(Path(override).resolve() if override else ws_root)

    @mcp.tool(
        name="bookforge_init",
        annotations=_annotations("Initialize BookForge Workspace"),
    )
    def bookforge_init(params: InitInput) -> str:
        """Initialize a BookForge workspace with config, workflow guide, and optional MCP client configs."""
        try:
            res = BookForgeService(params.workspace_dir).init(
                client_preset=params.client_preset, overwrite=params.overwrite
            )
            return _json_str(res)
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_triage",
        annotations=_annotations("Triage Source Book"),
    )
    def bookforge_triage(params: TriageInput) -> str:
        """Probe book format, columns, formulas, tables, images, and generate manifest.json."""
        try:
            manifest = _svc(params.workspace_dir).triage(
                book_slug=params.book_slug, source_path=params.source_path
            )
            return _json_str(manifest.model_dump(mode="json"))
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_ingest",
        annotations=_annotations("Ingest Book into Unified Book IR"),
    )
    def bookforge_ingest(params: IngestInput) -> str:
        """Execute spatial/DOM unpack, anchor locking, SHA-256 image dedup, and SQLite ingestion."""
        try:
            res = _svc(params.workspace_dir).ingest(
                book_slug=params.book_slug,
                parser_plugin=params.parser_plugin,
                overwrite_translations=params.overwrite_translations,
            )
            return _json_str(res)
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_get_chunk",
        annotations=_annotations("Get Next Pending Translation Chunk", read_only=True),
    )
    def bookforge_get_chunk(params: GetChunkInput) -> str:
        """Idempotently fetch next pending/stale semantic blocks with style guide, sliding window, and matched glossary."""
        try:
            pkg = _svc(params.workspace_dir).get_chunk(
                book_slug=params.book_slug,
                chapter_id=params.chapter_id,
                max_tokens=params.max_tokens,
                context_window=params.context_window,
            )
            return _json_str(pkg.model_dump(mode="json"))
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_commit_chunk",
        annotations=_annotations("Commit Translated Chunk"),
    )
    def bookforge_commit_chunk(params: CommitChunkInput) -> str:
        """Atomically persist block translations, MQM scores, retry fuse, and term inverted index."""
        try:
            res = _svc(params.workspace_dir).commit_chunk(
                book_slug=params.book_slug,
                translations=params.translations,
                mqm_threshold=params.mqm_threshold,
                max_retries=params.max_retries,
            )
            return _json_str(res)
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_bible_upsert",
        annotations=_annotations("Upsert Translation Bible"),
    )
    def bookforge_bible_upsert(params: BibleUpsertInput) -> str:
        """Upsert two-tier glossary terms, entities, style guide, or chapter summary and export views."""
        try:
            res = _svc(params.workspace_dir).bible_upsert(
                book_slug=params.book_slug,
                terms=params.terms or None,
                entities=params.entities or None,
                style_guide_md=params.style_guide_md,
                chapter_summary=params.chapter_summary,
                title_zh=params.title_zh,
                approve_checkpoint=params.approve_checkpoint,
            )
            return _json_str(res)
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_qa_gate",
        annotations=_annotations("Run Deterministic QA Gate"),
    )
    def bookforge_qa_gate(params: QAGateInput) -> str:
        """Run all 6 deterministic hard QA checks and return structured block_id defects and PASS/BLOCKED status."""
        try:
            report = _svc(params.workspace_dir).qa_gate(
                book_slug=params.book_slug, chapter_id=params.chapter_id
            )
            return _json_str(report.model_dump(mode="json"))
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_impact",
        annotations=_annotations("Compute Glossary Change Impact"),
    )
    def bookforge_impact(params: ImpactInput) -> str:
        """Query inverted index for exact block_ids impacted by changed terms and mark them stale."""
        try:
            report = _svc(params.workspace_dir).impact(
                book_slug=params.book_slug,
                changed_terms=params.changed_terms,
                mark_stale=params.mark_stale,
            )
            return _json_str(report.model_dump(mode="json"))
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_rebuild",
        annotations=_annotations("Rebuild Translated Book Artifacts"),
    )
    def bookforge_rebuild(params: RebuildInput) -> str:
        """Verify QA gate passes and deterministically compile EPUB, Typst PDF, Overlay PDF, or Bilingual HTML."""
        try:
            res = _svc(params.workspace_dir).rebuild(
                book_slug=params.book_slug,
                formats=params.formats,
                force=params.force,
            )
            return _json_str(res)
        except QABlockedError as exc:
            return _json_str(
                {
                    "status": "BLOCKED",
                    "error": str(exc),
                    "qa_report": exc.report.model_dump(mode="json"),
                }
            )
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_visual_diff",
        annotations=_annotations("Render Side-by-Side Visual Diff"),
    )
    def bookforge_visual_diff(params: VisualDiffInput) -> str:
        """Render source and translated pages side-by-side as PNGs and verify zero glyph warnings."""
        try:
            res = _svc(params.workspace_dir).visual_diff(
                book_slug=params.book_slug,
                pages=params.pages,
                translated_pdf=params.translated_pdf,
                dpi=params.dpi,
                translated_page_offset=params.translated_page_offset,
            )
            return _json_str(res.model_dump(mode="json"))
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_status",
        annotations=_annotations("Get Book Translation Status", read_only=True),
    )
    def bookforge_status(params: StatusInput) -> str:
        """Return chapter-level translation progress, phase, QA state, and human review queue size."""
        try:
            return _json_str(_svc(params.workspace_dir).status(params.book_slug))
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_sync",
        annotations=_annotations("Sync JSON/MD Views with SQLite"),
    )
    def bookforge_sync(params: SyncInput) -> str:
        """Bidirectionally synchronize human-edited glossary/entities/style_guide files with SQLite WAL."""
        try:
            return _json_str(
                _svc(params.workspace_dir).sync(
                    book_slug=params.book_slug, direction=params.direction
                )
            )
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_chart_redraw",
        annotations=_annotations("Redraw Localized Vector Chart"),
    )
    def bookforge_chart_redraw(params: ChartRedrawInput) -> str:
        """Render localized Chinese Matplotlib chart with explicit Noto CJK + DejaVu Sans fonts."""
        try:
            return _json_str(
                _svc(params.workspace_dir).chart_redraw(
                    book_slug=params.book_slug,
                    asset_id=params.asset_id,
                    spec=params.spec,
                )
            )
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_image_extract",
        annotations=_annotations("Extract Image Text Regions"),
    )
    def bookforge_image_extract(params: ImageExtractInput) -> str:
        """Extract OCR text regions and ink/background colors from book image assets."""
        try:
            return _json_str(
                _svc(params.workspace_dir).image_extract(
                    book_slug=params.book_slug,
                    asset_ids=params.asset_ids,
                    output_path=params.output_path,
                )
            )
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_image_scan",
        annotations=_annotations("Scan Image Localization Defects", read_only=True),
    )
    def bookforge_image_scan(params: ImageScanInput) -> str:
        """Scan image localization manifest for overlaps, staggered lines, complex backgrounds, and residual kana."""
        try:
            return _json_str(
                _svc(params.workspace_dir).image_scan(
                    book_slug=params.book_slug,
                    regions_path=params.regions_path,
                    run_ocr_residual=params.run_ocr_residual,
                )
            )
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_image_patch",
        annotations=_annotations("Patch Image Localization Manifest"),
    )
    def bookforge_image_patch(params: ImagePatchInput) -> str:
        """Apply validated surgical patches (update_region|split_region|keep_original|add_region) to image manifest."""
        try:
            return _json_str(
                _svc(params.workspace_dir).image_patch(
                    book_slug=params.book_slug,
                    patches=params.patches,
                    regions_path=params.regions_path,
                )
            )
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_image_render",
        annotations=_annotations("Render Localized Image Assets"),
    )
    def bookforge_image_render(params: ImageRenderInput) -> str:
        """Render localized Chinese PNGs from manifest and register localized_path in SQLite."""
        try:
            return _json_str(
                _svc(params.workspace_dir).image_render(
                    book_slug=params.book_slug,
                    regions_path=params.regions_path,
                    asset_ids=params.asset_ids,
                )
            )
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_block_inspect",
        annotations=_annotations("Inspect Semantic Blocks", read_only=True),
    )
    def bookforge_block_inspect(params: BlockInspectInput) -> str:
        """Inspect semantic blocks filtered by page or chapter."""
        try:
            return _json_str(
                _svc(params.workspace_dir).block_inspect(
                    book_slug=params.book_slug,
                    page=params.page,
                    chapter_id=params.chapter_id,
                )
            )
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_block_merge",
        annotations=_annotations("Merge Split Semantic Blocks"),
    )
    def bookforge_block_merge(params: BlockMergeInput) -> str:
        """Transactionally merge split blocks and recompute bbox, anchors, source_hash, and term index."""
        try:
            return _json_str(
                _svc(params.workspace_dir).block_merge(
                    book_slug=params.book_slug,
                    target_block_id=params.target_block_id,
                    source_block_ids=params.source_block_ids,
                    separator=params.separator,
                    merged_zh=params.merged_zh,
                )
            )
        except Exception as exc:
            return _json_str({"error": str(exc)})

    @mcp.tool(
        name="bookforge_block_patch",
        annotations=_annotations("Patch Semantic Block"),
    )
    def bookforge_block_patch(params: BlockPatchInput) -> str:
        """Transactionally update a semantic block's source text, bbox, kind, or translation."""
        try:
            return _json_str(
                _svc(params.workspace_dir).block_patch(
                    book_slug=params.book_slug,
                    block_id=params.block_id,
                    source_text=params.source_text,
                    bbox=params.bbox,
                    kind=params.kind,
                    final_zh=params.final_zh,
                )
            )
        except Exception as exc:
            return _json_str({"error": str(exc)})

    # Read-only MCP resources for zero-friction context inspection
    @mcp.resource("bookforge://{book_slug}/manifest", mime_type="application/json")
    def read_manifest_resource(book_slug: str) -> str:
        """Read-only JSON view of the book manifest and progress."""
        return _json_str(_svc(None).status(book_slug))

    @mcp.resource("bookforge://{book_slug}/review_queue", mime_type="text/markdown")
    def read_review_queue_resource(book_slug: str) -> str:
        """Read-only Markdown human review queue."""
        from bookforge.storage import render_human_review_markdown

        state = _svc(None)._state(book_slug)
        return render_human_review_markdown(book_slug, state.get_human_review_queue())

    return mcp


def main() -> None:
    """CLI entrypoint for `bookforge-mcp` stdio transport."""
    parser = argparse.ArgumentParser(description="BookForge MCP Server (stdio)")
    parser.add_argument(
        "--workspace",
        "-w",
        default=DEFAULT_WORKSPACE,
        help="Default BookForge workspace directory.",
    )
    args = parser.parse_args()
    server = create_mcp_server(default_workspace=args.workspace)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
