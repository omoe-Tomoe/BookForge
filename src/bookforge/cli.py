"""Typer CLI entrypoint for BookForge."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table

from bookforge import __version__
from bookforge.schemas import (
    ChapterSummary,
    ChartSpec,
    ChunkTranslationInput,
    Entity,
    GlossaryTerm,
    QAStatus,
)
from bookforge.service import BookForgeService, QABlockedError

app = typer.Typer(
    name="bookforge",
    help="BookForge: Open-source book translation engineering framework for EPUB and native PDF.",
    no_args_is_help=True,
    add_completion=False,
)
chunk_app = typer.Typer(help="Idempotent chunk retrieval and atomic translation commit.")
bible_app = typer.Typer(help="Manage Translation Bible (two-tier glossary, entities, style guide).")
qa_app = typer.Typer(help="Run 6 deterministic hard QA gates.")
visual_app = typer.Typer(help="Render side-by-side visual diffs and verify CJK glyphs.")
chart_app = typer.Typer(help="Vector chart localization redraw workflow.")
image_app = typer.Typer(help="Pixel-accurate OCR image text localization workflow.")
block_app = typer.Typer(help="Inspect and edit semantic blocks transactionally.")

app.add_typer(chunk_app, name="chunk")
app.add_typer(bible_app, name="bible")
app.add_typer(qa_app, name="qa")
app.add_typer(visual_app, name="visual")
app.add_typer(chart_app, name="chart")
app.add_typer(image_app, name="image")
app.add_typer(block_app, name="block")

console = Console()


def _emit(payload: Any, as_json: bool = False, title: str | None = None) -> None:
    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    if title:
        console.rule(f"[bold cyan]{title}[/bold cyan]")
    console.print_json(json.dumps(payload, ensure_ascii=False))


def _load_json_arg(raw: str) -> Any:
    candidate = Path(raw)
    if candidate.exists() and candidate.is_file():
        return json.loads(candidate.read_text(encoding="utf-8"))
    return json.loads(raw)


@app.callback(invoke_without_command=True)
def main_callback(
    version: Annotated[
        bool,
        typer.Option("--version", "-v", help="Show BookForge version and exit."),
    ] = False,
) -> None:
    if version:
        typer.echo(f"bookforge {__version__}")
        raise typer.Exit()


@app.command("init")
def cmd_init(
    workspace_dir: Annotated[
        Path, typer.Option("--workspace", "-w", help="Target workspace directory.")
    ] = Path("."),
    client: Annotated[
        str,
        typer.Option(
            "--client",
            "-c",
            help="Optional MCP client config preset: none|claude|cursor|codex|gemini|all.",
        ),
    ] = "none",
    overwrite: Annotated[bool, typer.Option("--overwrite", help="Overwrite existing files.")] = False,
    json_out: Annotated[bool, typer.Option("--json", help="Emit raw JSON.")] = False,
) -> None:
    """Initialize a BookForge workspace with configuration, workflow guide, and optional MCP configs."""
    svc = BookForgeService(workspace_dir)
    res = svc.init(client_preset=client, overwrite=overwrite)
    _emit(res, as_json=json_out, title="BookForge Workspace Initialized")


@app.command("triage")
def cmd_triage(
    book_slug: Annotated[str, typer.Argument(help="Unique slug identifier for the book.")],
    source_path: Annotated[Path, typer.Argument(help="Path to source .epub or .pdf file.")],
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Probe format, pages, columns, formulas, tables, images, and recommend routing."""
    svc = BookForgeService(workspace_dir)
    manifest = svc.triage(book_slug=book_slug, source_path=source_path)
    _emit(manifest.model_dump(mode="json"), as_json=json_out, title=f"Triage: {book_slug}")


@app.command("ingest")
def cmd_ingest(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    parser_plugin: Annotated[
        str | None,
        typer.Option("--parser", "-p", help="Override parser backend (epub_lxml|pdf_spatial|mineru|docling)."),
    ] = None,
    overwrite_translations: Annotated[
        bool, typer.Option("--overwrite-translations", help="Discard existing translations on re-ingest.")
    ] = False,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Parse book into Unified Book IR, lock anchors, deduplicate images, and populate SQLite."""
    svc = BookForgeService(workspace_dir)
    res = svc.ingest(
        book_slug=book_slug,
        parser_plugin=parser_plugin,
        overwrite_translations=overwrite_translations,
    )
    _emit(res, as_json=json_out, title=f"Ingested: {book_slug}")


@chunk_app.command("next")
def cmd_chunk_next(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    chapter_id: Annotated[str | None, typer.Option("--chapter", "-c")] = None,
    max_tokens: Annotated[int, typer.Option("--max-tokens", "-t")] = 1800,
    context_window: Annotated[int, typer.Option("--context-window")] = 3,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Fetch the next pending/stale chunk with style guide, sliding window, and matched glossary."""
    svc = BookForgeService(workspace_dir)
    pkg = svc.get_chunk(
        book_slug=book_slug,
        chapter_id=chapter_id,
        max_tokens=max_tokens,
        context_window=context_window,
    )
    _emit(pkg.model_dump(mode="json"), as_json=json_out, title=f"Next Chunk: {book_slug}")


@chunk_app.command("commit")
def cmd_chunk_commit(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    payload: Annotated[
        str,
        typer.Option(
            "--payload",
            "-f",
            help="JSON string or path to JSON file containing a list of block translations.",
        ),
    ],
    mqm_threshold: Annotated[float, typer.Option("--mqm-threshold")] = 90.0,
    max_retries: Annotated[int, typer.Option("--max-retries")] = 2,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Atomically commit block translations, MQM scores, and update inverted term index."""
    raw = _load_json_arg(payload)
    items = raw.get("translations", raw) if isinstance(raw, dict) else raw
    translations = [ChunkTranslationInput.model_validate(item) for item in items]
    svc = BookForgeService(workspace_dir)
    res = svc.commit_chunk(
        book_slug=book_slug,
        translations=translations,
        mqm_threshold=mqm_threshold,
        max_retries=max_retries,
    )
    _emit(res, as_json=json_out, title=f"Committed Chunk: {book_slug}")


@bible_app.command("upsert")
def cmd_bible_upsert(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    terms_json: Annotated[
        str | None, typer.Option("--terms", help="JSON string or file path for glossary terms.")
    ] = None,
    entities_json: Annotated[
        str | None, typer.Option("--entities", help="JSON string or file path for entities.")
    ] = None,
    style_guide_file: Annotated[
        Path | None, typer.Option("--style-guide", help="Path to style_guide.md.")
    ] = None,
    summary_chapter: Annotated[str | None, typer.Option("--summary-chapter")] = None,
    summary_text: Annotated[str | None, typer.Option("--summary-text")] = None,
    title_zh: Annotated[str | None, typer.Option("--title-zh")] = None,
    approve: Annotated[bool, typer.Option("--approve", help="Mark Translation Bible checkpoint approved.")] = False,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Upsert two-tier glossary terms, entities, style guide, or chapter summary."""
    terms: list[GlossaryTerm] | None = None
    if terms_json:
        raw_t = _load_json_arg(terms_json)
        t_list = raw_t.get("terms", raw_t) if isinstance(raw_t, dict) else raw_t
        terms = [GlossaryTerm.model_validate(t) for t in t_list]

    entities: list[Entity] | None = None
    if entities_json:
        raw_e = _load_json_arg(entities_json)
        e_list = raw_e.get("entities", raw_e) if isinstance(raw_e, dict) else raw_e
        entities = [Entity.model_validate(e) for e in e_list]

    style_md = style_guide_file.read_text(encoding="utf-8") if style_guide_file else None
    chap_summary = (
        ChapterSummary(chapter_id=summary_chapter, summary_zh=summary_text)
        if summary_chapter and summary_text is not None
        else None
    )

    svc = BookForgeService(workspace_dir)
    res = svc.bible_upsert(
        book_slug=book_slug,
        terms=terms,
        entities=entities,
        style_guide_md=style_md,
        chapter_summary=chap_summary,
        title_zh=title_zh,
        approve_checkpoint=True if approve else None,
    )
    _emit(res, as_json=json_out, title=f"Bible Updated: {book_slug}")


@bible_app.command("approve")
def cmd_bible_approve(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Approve the Translation Bible human checkpoint so translation can begin."""
    svc = BookForgeService(workspace_dir)
    res = svc.bible_upsert(book_slug=book_slug, approve_checkpoint=True)
    _emit(res, as_json=json_out, title=f"Bible Checkpoint Approved: {book_slug}")


@app.command("sync")
def cmd_sync(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    direction: Annotated[
        str, typer.Option("--direction", "-d", help="import (files -> SQLite) or export (SQLite -> files).")
    ] = "import",
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Bidirectionally sync human-edited JSON/MD views with SQLite WAL."""
    svc = BookForgeService(workspace_dir)
    res = svc.sync(book_slug=book_slug, direction=direction)
    _emit(res, as_json=json_out, title=f"Sync ({direction}): {book_slug}")


@qa_app.command("run")
def cmd_qa_run(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    chapter_id: Annotated[str | None, typer.Option("--chapter", "-c")] = None,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Execute all 6 deterministic hard QA checks."""
    svc = BookForgeService(workspace_dir)
    report = svc.qa_gate(book_slug=book_slug, chapter_id=chapter_id)
    _emit(report.model_dump(mode="json"), as_json=json_out, title=f"QA Gate: {report.status.value}")
    if report.status != QAStatus.PASS:
        raise typer.Exit(code=2)


@app.command("impact")
def cmd_impact(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    terms: Annotated[
        list[str],
        typer.Option("--term", "-t", help="Changed term_id or English term (repeatable)."),
    ],
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Report affected blocks without marking stale.")] = False,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Query inverted index for blocks impacted by glossary changes and mark them stale."""
    svc = BookForgeService(workspace_dir)
    report = svc.impact(book_slug=book_slug, changed_terms=terms, mark_stale=not dry_run)
    _emit(report.model_dump(mode="json"), as_json=json_out, title=f"Glossary Impact: {book_slug}")


@app.command("rebuild")
def cmd_rebuild(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    formats: Annotated[
        list[str] | None,
        typer.Option(
            "--format",
            "-f",
            help="Output format (epub|pdf|overlay_pdf|publish_pdf|weasyprint_pdf|bilingual_html).",
        ),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Override QA gate (debugging only).")] = False,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Deterministically compile translated output after verifying QA gate passes."""
    svc = BookForgeService(workspace_dir)
    try:
        res = svc.rebuild(book_slug=book_slug, formats=formats, force=force)
    except QABlockedError as exc:
        _emit(
            {"error": str(exc), "qa_report": exc.report.model_dump(mode="json")},
            as_json=json_out,
            title="Rebuild BLOCKED",
        )
        raise typer.Exit(code=2) from None
    _emit(res, as_json=json_out, title=f"Rebuilt: {book_slug}")


@visual_app.command("diff")
def cmd_visual_diff(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    pages: Annotated[
        list[int] | None,
        typer.Option("--page", "-p", help="1-based page number to render (repeatable; default all)."),
    ] = None,
    translated_pdf: Annotated[
        Path | None, typer.Option("--translated-pdf", help="Explicit translated PDF path.")
    ] = None,
    page_offset: Annotated[
        int, typer.Option("--page-offset", help="Front-matter page offset in translated PDF.")
    ] = 0,
    dpi: Annotated[int, typer.Option("--dpi")] = 150,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Render side-by-side source vs translated comparison PNGs and check glyph warnings."""
    svc = BookForgeService(workspace_dir)
    res = svc.visual_diff(
        book_slug=book_slug,
        pages=pages,
        translated_pdf=translated_pdf,
        dpi=dpi,
        translated_page_offset=page_offset,
    )
    _emit(res.model_dump(mode="json"), as_json=json_out, title=f"Visual Diff: {book_slug}")


@chart_app.command("redraw")
def cmd_chart_redraw(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    asset_id: Annotated[str, typer.Argument(help="Target ImageAsset ID to localize.")],
    spec_payload: Annotated[
        str, typer.Option("--spec", "-s", help="JSON string or file path describing ChartSpec.")
    ],
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Redraw a localized Chinese vector chart with explicit Noto CJK + DejaVu Sans font chain."""
    spec = ChartSpec.model_validate(_load_json_arg(spec_payload))
    svc = BookForgeService(workspace_dir)
    res = svc.chart_redraw(book_slug=book_slug, asset_id=asset_id, spec=spec)
    _emit(res, as_json=json_out, title=f"Chart Localized: {asset_id}")


@image_app.command("extract")
def cmd_image_extract(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    asset_ids: Annotated[
        list[str] | None, typer.Option("--asset", "-a", help="Specific asset_id to extract (repeatable).")
    ] = None,
    output_path: Annotated[
        Path | None, typer.Option("--output", "-o", help="Custom output manifest JSON path.")
    ] = None,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Extract OCR text regions and ink/background colors from book image assets."""
    svc = BookForgeService(workspace_dir)
    res = svc.image_extract(book_slug=book_slug, asset_ids=asset_ids, output_path=output_path)
    _emit(res, as_json=json_out, title=f"Image Regions Extracted: {book_slug}")


@image_app.command("scan")
def cmd_image_scan(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    regions_path: Annotated[
        Path | None, typer.Option("--regions", "-r", help="Path to image regions manifest JSON.")
    ] = None,
    ocr_residual: Annotated[
        bool, typer.Option("--ocr-residual", help="Run RapidOCR residual source-kana scan on localized PNGs.")
    ] = False,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Scan image localization regions for overlaps, staggered lines, complex backgrounds, and residual kana."""
    svc = BookForgeService(workspace_dir)
    res = svc.image_scan(
        book_slug=book_slug, regions_path=regions_path, run_ocr_residual=ocr_residual
    )
    _emit(res, as_json=json_out, title=f"Image Defect Scan: {book_slug}")


@image_app.command("patch")
def cmd_image_patch(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    patch_payload: Annotated[
        str,
        typer.Option(
            "--payload",
            "-f",
            help="JSON string or file path mapping asset_id -> list of patch actions.",
        ),
    ],
    regions_path: Annotated[
        Path | None, typer.Option("--regions", "-r", help="Path to image regions manifest JSON.")
    ] = None,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Apply validated surgical region patches (update_region|split_region|keep_original|add_region)."""
    raw = _load_json_arg(patch_payload)
    patches = raw.get("patches", raw) if isinstance(raw, dict) else raw
    svc = BookForgeService(workspace_dir)
    res = svc.image_patch(book_slug=book_slug, patches=patches, regions_path=regions_path)
    _emit(res, as_json=json_out, title=f"Image Manifest Patched: {book_slug}")


@image_app.command("render")
def cmd_image_render(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    regions_path: Annotated[
        Path | None, typer.Option("--regions", "-r", help="Path to image regions manifest JSON.")
    ] = None,
    asset_ids: Annotated[
        list[str] | None, typer.Option("--asset", "-a", help="Specific asset_id to render (repeatable).")
    ] = None,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Render localized Chinese PNG assets from manifest and register them in SQLite."""
    svc = BookForgeService(workspace_dir)
    res = svc.image_render(book_slug=book_slug, regions_path=regions_path, asset_ids=asset_ids)
    _emit(res, as_json=json_out, title=f"Localized Images Rendered: {book_slug}")


@block_app.command("inspect")
def cmd_block_inspect(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    page: Annotated[int | None, typer.Option("--page", "-p", help="Filter by 1-based page number.")] = None,
    chapter_id: Annotated[str | None, typer.Option("--chapter", "-c", help="Filter by chapter_id.")] = None,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Inspect semantic blocks by page or chapter."""
    svc = BookForgeService(workspace_dir)
    res = svc.block_inspect(book_slug=book_slug, page=page, chapter_id=chapter_id)
    _emit(res, as_json=json_out, title=f"Blocks: {book_slug}")


@block_app.command("merge")
def cmd_block_merge(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    target_block_id: Annotated[str, typer.Argument(help="Block ID to keep as the merged target.")],
    source_block_ids: Annotated[
        list[str], typer.Option("--source", "-s", help="Block ID to absorb into target (repeatable).")
    ],
    separator: Annotated[str, typer.Option("--separator", help="Separator for joining text.")] = "\n",
    merged_zh: Annotated[str | None, typer.Option("--merged-zh", help="Optional merged Chinese text.")] = None,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Transactionally merge split blocks, recomputing bbox, anchors, source_hash, and term index."""
    svc = BookForgeService(workspace_dir)
    res = svc.block_merge(
        book_slug=book_slug,
        target_block_id=target_block_id,
        source_block_ids=source_block_ids,
        separator=separator,
        merged_zh=merged_zh,
    )
    _emit(res, as_json=json_out, title=f"Block Merged: {target_block_id}")


@block_app.command("patch")
def cmd_block_patch(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    block_id: Annotated[str, typer.Argument(help="Block ID to patch.")],
    source_text: Annotated[str | None, typer.Option("--source-text", help="Updated source text.")] = None,
    bbox_json: Annotated[str | None, typer.Option("--bbox", help="JSON array [x0, y0, x1, y1].")] = None,
    kind: Annotated[str | None, typer.Option("--kind", help="Updated BlockKind value.")] = None,
    final_zh: Annotated[str | None, typer.Option("--final-zh", help="Updated Chinese translation.")] = None,
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Transactionally patch a block's source text, bbox, kind, or translation."""
    parsed_bbox: tuple[float, float, float, float] | None = None
    if bbox_json is not None:
        raw_bb = json.loads(bbox_json)
        if not isinstance(raw_bb, list) or len(raw_bb) != 4:
            raise typer.BadParameter("--bbox must be a JSON array of 4 numbers [x0, y0, x1, y1].")
        parsed_bbox = (float(raw_bb[0]), float(raw_bb[1]), float(raw_bb[2]), float(raw_bb[3]))
    svc = BookForgeService(workspace_dir)
    res = svc.block_patch(
        book_slug=book_slug,
        block_id=block_id,
        source_text=source_text,
        bbox=parsed_bbox,
        kind=kind,
        final_zh=final_zh,
    )
    _emit(res, as_json=json_out, title=f"Block Patched: {block_id}")


@app.command("status")
def cmd_status(
    book_slug: Annotated[str, typer.Argument(help="Book slug.")],
    workspace_dir: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    json_out: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Display book phase, chapter translation progress, QA gate state, and review queue."""
    svc = BookForgeService(workspace_dir)
    info = svc.status(book_slug=book_slug)
    if json_out:
        _emit(info, as_json=True)
        return

    console.rule(f"[bold cyan]BookForge Status — {book_slug}[/bold cyan]")
    console.print(
        f"Title: [bold]{info['title']}[/bold] | Phase: [green]{info['phase']}[/green] | "
        f"Route: [yellow]{info['rebuild_route']}[/yellow] | "
        f"Bible Approved: {info['bible_approved']}"
    )
    table = Table(title="Chapter Progress")
    table.add_column("Chapter", style="cyan")
    table.add_column("Total", justify="right")
    table.add_column("Pending", justify="right")
    table.add_column("Drafted", justify="right")
    table.add_column("Reviewed", justify="right")
    table.add_column("Approved", justify="right", style="green")
    table.add_column("Stale", justify="right", style="yellow")
    table.add_column("Human Review", justify="right", style="red")
    table.add_column("Status")
    for ch in info["chapters"]:
        table.add_row(
            ch["chapter_id"],
            str(ch["total_blocks"]),
            str(ch["pending_blocks"]),
            str(ch["drafted_blocks"]),
            str(ch["reviewed_blocks"]),
            str(ch["approved_blocks"]),
            str(ch["stale_blocks"]),
            str(ch["human_review_blocks"]),
            ch["status"],
        )
    console.print(table)


if __name__ == "__main__":
    app()
