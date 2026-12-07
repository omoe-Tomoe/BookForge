"""Layout-preserving PDF coordinate overlay builder with HarfBuzz CJK wrapping & 3-tier fallback."""

from __future__ import annotations

import html
import importlib.util
import json
from pathlib import Path
from typing import Any

import pymupdf
from pypdf import PdfReader

from bookforge.parsers.anchors import AnchorProtector
from bookforge.schemas import Block, BlockKind, BookIR, LayoutOverflowWarning
from bookforge.visual.font_registry import FontRegistry

TIER1_LINE_HEIGHTS: tuple[float, ...] = (1.35, 1.25, 1.15)
MIN_FONT_SIZE_PT: float = 7.5
FONT_SHRINK_STEP_PT: float = 0.5
# Normalize Japanese/rare punctuation glyphs missing from standard Simplified Chinese fonts (e.g. SimHei)
CJK_OVERLAY_CHAR_NORM = str.maketrans({"\u30fb": "·", "\uff65": "·"})


def babeldoc_available() -> bool:
    """Return True if optional BabelDOC overlay backend is installed."""
    return importlib.util.find_spec("babeldoc") is not None


def _build_overlay_css(
    font_filename: str | None,
    fontsize: float,
    lineheight: float,
    align: str = "left",
    is_bold: bool = False,
    color: str = "#141414",
) -> str:
    font_face = (
        f'@font-face {{ font-family: "BFCJK"; src: url("{font_filename}"); }}'
        if font_filename
        else ""
    )
    family = '"BFCJK", "Noto Sans SC", "Microsoft YaHei", sans-serif' if font_filename else "sans-serif"
    weight = "bold" if is_bold else "normal"
    return (
        f"{font_face}\n"
        f"body {{ font-family: {family}; font-size: {fontsize:.2f}pt; "
        f"line-height: {lineheight:.2f}; font-weight: {weight}; color: {color}; "
        f"text-align: {align}; margin: 0; padding: 0; "
        f"word-break: normal; overflow-wrap: break-word; }}"
    )


def _measure_story_fit(
    rect: pymupdf.Rect,
    html_text: str,
    css: str,
    archive: pymupdf.Archive | None,
) -> tuple[bool, float]:
    """Measure exact HarfBuzz CJK layout fit in sub-millisecond time via pymupdf.Story.place().

    Returns ``(fits, overflow_ratio)``.
    """
    story = pymupdf.Story(html=html_text, user_css=css, archive=archive)
    more, filled = story.place(rect)
    filled_y1 = float(filled[3])
    needed_h = max(1.0, filled_y1 - float(rect.y0))
    avail_h = max(1.0, float(rect.height))
    fits = (more == 0) and (filled_y1 <= float(rect.y1) + 0.5)
    if fits:
        return True, 1.0
    # Estimate true needed height by measuring in a tall column of identical width
    tall_rect = pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + max(1000.0, avail_h * 10.0))
    story2 = pymupdf.Story(html=html_text, user_css=css, archive=archive)
    _more2, full_filled = story2.place(tall_rect)
    full_h = max(needed_h, float(full_filled[3]) - float(rect.y0))
    return False, round(max(1.1, full_h / avail_h), 2)


def _collect_fonts_from_resources(resources: Any, out: set[str], seen_ids: set[int]) -> None:
    """Recursively collect embedded /BaseFont names from page and nested Form XObject resources."""
    if not resources:
        return
    obj = resources.get_object() if hasattr(resources, "get_object") else resources
    obj_id = id(obj)
    if obj_id in seen_ids or not hasattr(obj, "get"):
        return
    seen_ids.add(obj_id)

    font_dict = obj.get("/Font")
    if font_dict:
        fobj = font_dict.get_object() if hasattr(font_dict, "get_object") else font_dict
        for fref in fobj.values():
            f_entry = fref.get_object() if hasattr(fref, "get_object") else fref
            bf = f_entry.get("/BaseFont") if hasattr(f_entry, "get") else None
            if bf:
                out.add(str(bf).lstrip("/"))

    xobj_dict = obj.get("/XObject")
    if xobj_dict:
        xobj = xobj_dict.get_object() if hasattr(xobj_dict, "get_object") else xobj_dict
        for xref in xobj.values():
            x_entry = xref.get_object() if hasattr(xref, "get_object") else xref
            if hasattr(x_entry, "get") and x_entry.get("/Resources"):
                _collect_fonts_from_resources(x_entry.get("/Resources"), out, seen_ids)


class PdfOverlayBuilder:
    """Erases source text within original bboxes and overlays Chinese text with 3-tier fallback."""

    def __init__(self, font_registry: FontRegistry | None = None) -> None:
        self.font_registry = font_registry or FontRegistry()

    def rebuild(
        self,
        book_ir: BookIR,
        book_dir: Path,
        output_path: Path,
        overflow_report_path: Path | None = None,
    ) -> dict[str, Any]:
        source_pdf = Path(book_ir.source_path)
        if not source_pdf.exists():
            raise FileNotFoundError(f"Source PDF not found: {source_pdf}")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        font_match = self.font_registry.cjk_overlay_sans() or self.font_registry.cjk_sans()
        font_filename = font_match.path.name if font_match else None
        # Mount ONLY the single selected CJK font in memory
        archive = (
            pymupdf.Archive(font_match.path.read_bytes(), font_filename)
            if (font_match and font_filename)
            else None
        )

        doc = pymupdf.open(str(source_pdf))
        warnings: list[LayoutOverflowWarning] = []
        overlaid_blocks = 0
        tier1_adjusted = 0
        tier2_shrunk = 0

        blocks_by_page: dict[int, list[Block]] = {}
        for blk in book_ir.all_blocks:
            if blk.bbox is None or blk.kind in (BlockKind.CODE_BLOCK, BlockKind.IMAGE_PLACEHOLDER):
                continue
            if not blk.translation.effective_zh.strip():
                continue
            blocks_by_page.setdefault(blk.page, []).append(blk)

        localized_imgs_by_page: dict[int, list[tuple[tuple[float, float, float, float], Path]]] = {}
        for asset in book_ir.images:
            if asset.localized_path and asset.bbox:
                loc_file = book_dir / asset.localized_path
                if loc_file.exists():
                    for p_num in asset.pages:
                        localized_imgs_by_page.setdefault(p_num, []).append((asset.bbox, loc_file))

        try:
            for p_idx in range(len(doc)):
                p_num = p_idx + 1
                page = doc[p_idx]
                page_blocks = blocks_by_page.get(p_num, [])

                # Step 1: Redact ONLY source text inside block bboxes (preserve images & vector graphics)
                for blk in page_blocks:
                    assert blk.bbox is not None
                    erase_rect = pymupdf.Rect(
                        blk.bbox[0] - 1.5,
                        blk.bbox[1] - 1.5,
                        blk.bbox[2] + 1.5,
                        blk.bbox[3] + 1.5,
                    )
                    page.add_redact_annot(erase_rect, fill=(1.0, 1.0, 1.0))
                if page_blocks:
                    page.apply_redactions(
                        images=pymupdf.PDF_REDACT_IMAGE_NONE,
                        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                    )

                # Step 2: Substitute any localized vector charts into original image bboxes
                for img_bbox, loc_path in localized_imgs_by_page.get(p_num, []):
                    img_rect = pymupdf.Rect(*img_bbox)
                    page.draw_rect(img_rect, color=(1, 1, 1), fill=(1, 1, 1))
                    page.insert_image(img_rect, filename=str(loc_path), keep_proportion=True)

                # Step 3: Overlay translated Chinese text with sub-ms Story dry-run + 3-tier fallback
                for blk in page_blocks:
                    assert blk.bbox is not None
                    restored = AnchorProtector.restore(
                        blk.translation.effective_zh.strip(), blk.anchors
                    ).translate(CJK_OVERLAY_CHAR_NORM)
                    html_text = html.escape(restored).replace("\n", "<br/>")
                    rect = pymupdf.Rect(
                        blk.bbox[0],
                        blk.bbox[1] - 1.0,
                        blk.bbox[2] + 2.0,
                        blk.bbox[3] + 3.0,
                    )
                    orig_fs = float(blk.style_meta.font_size or 10.0)
                    is_centered = (
                        blk.style_meta.column_index == 0
                        and blk.bbox[0] > 70.0
                        and (blk.kind == BlockKind.HEADING or blk.bbox[1] < 130.0)
                    )
                    align = (
                        "center"
                        if is_centered
                        else ("justify" if blk.kind == BlockKind.PARAGRAPH else "left")
                    )
                    is_bold = bool(blk.style_meta.is_bold or blk.kind == BlockKind.HEADING)
                    base_color = blk.style_meta.text_color or "#141414"

                    chosen_fs = orig_fs
                    chosen_lh = TIER1_LINE_HEIGHTS[0]
                    fitted = False
                    overflow_ratio = 1.0

                    # Tier 1: Compress line-height (1.35 -> 1.25 -> 1.15) at original font size
                    for lh in TIER1_LINE_HEIGHTS:
                        css = _build_overlay_css(
                            font_filename,
                            orig_fs,
                            lh,
                            align=align,
                            is_bold=is_bold,
                            color=base_color,
                        )
                        ok, ratio = _measure_story_fit(rect, html_text, css, archive)
                        overflow_ratio = ratio
                        if ok:
                            chosen_fs = orig_fs
                            chosen_lh = lh
                            fitted = True
                            if lh < TIER1_LINE_HEIGHTS[0]:
                                tier1_adjusted += 1
                            break

                    # Tier 2: Shrink font size step by 0.5pt down to 7.5pt minimum at line-height 1.15
                    if not fitted:
                        chosen_lh = TIER1_LINE_HEIGHTS[-1]
                        fs = orig_fs - FONT_SHRINK_STEP_PT
                        while fs >= MIN_FONT_SIZE_PT - 1e-6:
                            cur_fs = round(max(MIN_FONT_SIZE_PT, fs), 2)
                            css = _build_overlay_css(
                                font_filename,
                                cur_fs,
                                chosen_lh,
                                align=align,
                                is_bold=is_bold,
                                color=base_color,
                            )
                            ok, ratio = _measure_story_fit(rect, html_text, css, archive)
                            overflow_ratio = ratio
                            if ok:
                                chosen_fs = cur_fs
                                fitted = True
                                tier2_shrunk += 1
                                break
                            fs -= FONT_SHRINK_STEP_PT

                    # Tier 3: Still overflows -> log LayoutOverflowWarning and render scaled fit cleanly
                    if not fitted:
                        chosen_fs = min(orig_fs, MIN_FONT_SIZE_PT)
                        chosen_lh = TIER1_LINE_HEIGHTS[-1]
                        warnings.append(
                            LayoutOverflowWarning(
                                block_id=blk.block_id,
                                page=p_num,
                                bbox=blk.bbox,
                                original_font_size=orig_fs,
                                final_font_size=chosen_fs,
                                final_line_height=chosen_lh,
                                overflow_ratio=overflow_ratio,
                            )
                        )
                        css_final = _build_overlay_css(
                            font_filename,
                            chosen_fs,
                            chosen_lh,
                            align=align,
                            is_bold=is_bold,
                            color="#8c1414",
                        )
                        page.insert_htmlbox(
                            rect, html_text, css=css_final, scale_low=0.35, archive=archive
                        )
                    else:
                        css_final = _build_overlay_css(
                            font_filename,
                            chosen_fs,
                            chosen_lh,
                            align=align,
                            is_bold=is_bold,
                            color=base_color,
                        )
                        page.insert_htmlbox(
                            rect, html_text, css=css_final, scale_low=1, archive=archive
                        )

                    overlaid_blocks += 1

            # Subset embedded CJK fonts so output PDF stays compact (~50-200 KB instead of ~20 MB)
            doc.subset_fonts()
            doc.save(str(output_path), garbage=3, deflate=True)
        finally:
            doc.close()

        if overflow_report_path is not None:
            overflow_report_path.parent.mkdir(parents=True, exist_ok=True)
            overflow_report_path.write_text(
                json.dumps(
                    {
                        "book_slug": book_ir.book_slug,
                        "overflow_count": len(warnings),
                        "warnings": [w.model_dump(mode="json") for w in warnings],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

        reader = PdfReader(str(output_path))
        fonts: set[str] = set()
        seen_ids: set[int] = set()
        for pdf_page in reader.pages:
            _collect_fonts_from_resources(pdf_page.get("/Resources"), fonts, seen_ids)

        return {
            "path": str(output_path),
            "engine": "pymupdf_htmlbox_overlay",
            "babeldoc_available": babeldoc_available(),
            "valid": len(reader.pages) > 0,
            "page_count": len(reader.pages),
            "embedded_fonts": sorted(fonts),
            "overlaid_blocks": overlaid_blocks,
            "tier1_lineheight_adjusted": tier1_adjusted,
            "tier2_fontsize_shrunk": tier2_shrunk,
            "tier3_overflow_warnings": len(warnings),
            "overflow_report_path": str(overflow_report_path) if overflow_report_path else None,
        }
