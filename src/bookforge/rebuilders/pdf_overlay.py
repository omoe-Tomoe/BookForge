"""Publish-grade layout-preserving PDF coordinate overlay builder with HarfBuzz CJK & 3-tier fallback."""

from __future__ import annotations

import hashlib
import html
import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pymupdf
from pypdf import PdfReader

from bookforge.parsers.anchors import AnchorProtector
from bookforge.schemas import Block, BlockKind, BookIR, Glossary, LayoutOverflowWarning
from bookforge.visual.font_registry import FontRegistry

TIER1_LINE_HEIGHTS: tuple[float, ...] = (1.38, 1.26, 1.15)
MIN_FONT_SIZE_PT: float = 7.5
FONT_SHRINK_STEP_PT: float = 0.5
# Normalize Japanese/rare punctuation & arrow glyphs missing from standard Simplified Chinese fonts (e.g. Microsoft YaHei)
CJK_OVERLAY_CHAR_NORM = str.maketrans(
    {
        "\u30fb": "·",
        "\uff65": "·",
        "\u21d4": "↔",
        "\u2195": "↑↓",
        **{chr(0x24B6 + i): f"({chr(65 + i)})" for i in range(26)},
        **{chr(0x24D0 + i): f"({chr(97 + i)})" for i in range(26)},
    }
)
TOC_LINE_RE = re.compile(r"^(.+?)\s*(?:……|\.{2,})\s*(\d{1,4})\s*$")
TOPIC_HEADING_RE = re.compile(r"^■\s*(.+)")
CHAPTER_BANNER_RE = re.compile(r"^【(.+?)】$")


def babeldoc_available() -> bool:
    """Return True if optional BabelDOC overlay backend is installed."""
    return importlib.util.find_spec("babeldoc") is not None


def _build_overlay_css(
    reg_font_filename: str | None,
    bold_font_filename: str | None,
    fontsize: float,
    lineheight: float,
    align: str = "left",
    is_bold: bool = False,
    color: str = "#1e293b",
) -> str:
    faces: list[str] = []
    if reg_font_filename:
        faces.append(
            f'@font-face {{ font-family: "BFCJK"; src: url("{reg_font_filename}"); font-weight: normal; }}'
        )
    if bold_font_filename and bold_font_filename != reg_font_filename:
        faces.append(
            f'@font-face {{ font-family: "BFCJK"; src: url("{bold_font_filename}"); font-weight: bold; }}'
        )
    family = (
        '"BFCJK", "Microsoft YaHei", "Noto Sans SC", "SimHei", sans-serif'
        if reg_font_filename
        else "sans-serif"
    )
    weight = "bold" if is_bold else "normal"
    return (
        "\n".join(faces)
        + "\n"
        + f"body {{ font-family: {family}; font-size: {fontsize:.2f}pt; "
        f"line-height: {lineheight:.2f}; font-weight: {weight}; color: {color}; "
        f"text-align: {align}; margin: 0; padding: 0; "
        f"word-break: normal; overflow-wrap: break-word; }}\n"
        "table.toc { width: 100%; border-collapse: collapse; margin: 0; padding: 0; }\n"
        "table.toc td { padding: 0; vertical-align: baseline; }\n"
        "table.toc td.t { white-space: nowrap; padding-right: 4pt; }\n"
        "table.toc td.d { width: 99%; border-bottom: 0.7pt dotted #94a3b8; font-size: 4pt; }\n"
        "table.toc td.p { width: 26pt; white-space: nowrap; text-align: right; padding-left: 4pt; "
        "font-weight: bold; color: #1f4068; }\n"
    )


def _measure_story_fit(
    rect: pymupdf.Rect,
    html_text: str,
    css: str,
    archive: pymupdf.Archive | None,
) -> tuple[bool, float]:
    """Measure exact HarfBuzz CJK layout fit in sub-millisecond time via pymupdf.Story.place()."""
    story = pymupdf.Story(html=html_text, user_css=css, archive=archive)
    more, filled = story.place(rect)
    filled_y1 = float(filled[3])
    needed_h = max(1.0, filled_y1 - float(rect.y0))
    avail_h = max(1.0, float(rect.height))
    fits = (more == 0) and (filled_y1 <= float(rect.y1) + 0.5)
    if fits:
        return True, 1.0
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


def _is_toc_block(blk: Block, restored_text: str) -> tuple[bool, str, int | None]:
    """Check if a block is a dot-leader Table of Contents row and return (is_toc, title, page_num)."""
    m = TOC_LINE_RE.match(restored_text.strip())
    if m and "\n" not in restored_text.strip():
        return True, m.group(1).strip(), int(m.group(2))
    return False, restored_text, None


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
        *,
        publish_edition: bool = False,
        glossary: Glossary | None = None,
        localize_chrome: bool = False,
        header_title: str | None = None,
        footer_notice: str | None = None,
        add_front_matter: bool = False,
        add_bookmarks: bool = True,
    ) -> dict[str, Any]:
        """Rebuild layout-preserving Chinese PDF.

        When ``publish_edition=True``, enables dual-weight YaHei/Noto Regular+Bold fonts,
        dot-leader clickable TOC, localized Chinese running header/footer chrome, editorial
        front-matter cover + terminology quick-reference card, and 2-level clickable PDF bookmarks.
        """
        source_pdf = Path(book_ir.source_path)
        if not source_pdf.exists():
            raise FileNotFoundError(f"Source PDF not found: {source_pdf}")

        if publish_edition:
            localize_chrome = True
            add_front_matter = True
            add_bookmarks = True

        output_path.parent.mkdir(parents=True, exist_ok=True)

        # Dual-weight Regular + Bold font Archive for publish_edition; fast single-face otherwise
        archive: pymupdf.Archive | None = None
        reg_filename: str | None = None
        bold_filename: str | None = None
        if publish_edition:
            reg_match, bold_match = self.font_registry.cjk_overlay_pair()
            if reg_match is not None:
                archive = pymupdf.Archive()
                reg_filename = reg_match.path.name
                archive.add(reg_match.path.read_bytes(), reg_filename)
                if bold_match is not None and bold_match.path != reg_match.path:
                    bold_filename = bold_match.path.name
                    archive.add(bold_match.path.read_bytes(), bold_filename)
                else:
                    bold_filename = reg_filename
        else:
            font_match = self.font_registry.cjk_overlay_sans() or self.font_registry.cjk_sans()
            if font_match is not None:
                reg_filename = font_match.path.name
                bold_filename = reg_filename
                archive = pymupdf.Archive(font_match.path.read_bytes(), reg_filename)

        doc = pymupdf.open(str(source_pdf))
        total_body_pages = len(doc)
        first_page_w = float(doc[0].rect.width) if total_body_pages else 595.28
        first_page_h = float(doc[0].rect.height) if total_body_pages else 841.89

        warnings: list[LayoutOverflowWarning] = []
        overlaid_blocks = 0
        tier1_adjusted = 0
        tier2_shrunk = 0
        localized_images_replaced = 0
        toc_links_to_add: list[tuple[int, pymupdf.Rect, int]] = []

        blocks_by_page: dict[int, list[Block]] = {}
        for blk in book_ir.all_blocks:
            if blk.bbox is None or blk.kind in (BlockKind.CODE_BLOCK, BlockKind.IMAGE_PLACEHOLDER):
                continue
            if not blk.translation.effective_zh.strip():
                continue
            blocks_by_page.setdefault(blk.page, []).append(blk)

        localized_imgs_by_page: dict[
            int, list[tuple[str, tuple[float, float, float, float] | None, Path]]
        ] = {}
        for asset in book_ir.images:
            if asset.localized_path:
                loc_file = book_dir / asset.localized_path
                if loc_file.exists():
                    for p_num in asset.pages:
                        localized_imgs_by_page.setdefault(p_num, []).append(
                            (asset.sha256, asset.bbox, loc_file)
                        )

        # Detect copyright holder from page 1 footer if footer_notice wasn't explicitly specified
        running_header_text = (header_title or book_ir.title_zh or book_ir.title).strip()
        if footer_notice is not None:
            running_footer_text = footer_notice
        else:
            copy_prefix = ""
            if total_body_pages > 0:
                p1_foot = doc[0].get_text(
                    "text", clip=pymupdf.Rect(0, first_page_h * 0.90, first_page_w, first_page_h)
                )
                m_copy = re.search(r"Copyright\s*©?\s*(\d{4})[,\s]+([^,\n]+)", p1_foot, re.I)
                if m_copy:
                    copy_prefix = f"© {m_copy.group(1)} {m_copy.group(2).strip()} · "
            running_footer_text = (
                f"{copy_prefix}中文图解译本仅供学习交流，严禁未经授权转载、翻印或复制"
            )

        try:
            for p_idx in range(total_body_pages):
                p_num = p_idx + 1
                page = doc[p_idx]
                pw, ph = float(page.rect.width), float(page.rect.height)
                raw_page_blocks = blocks_by_page.get(p_num, [])

                # Separate any in-footer copyright blocks so localized chrome replaces them cleanly
                footer_threshold_y = ph * 0.912
                if localize_chrome:
                    footer_blocks = [
                        b for b in raw_page_blocks if b.bbox and b.bbox[1] >= footer_threshold_y
                    ]
                    page_blocks = [
                        b for b in raw_page_blocks if not (b.bbox and b.bbox[1] >= footer_threshold_y)
                    ]
                else:
                    footer_blocks = []
                    page_blocks = raw_page_blocks

                # Compute TOC right margin matching source right margin (~539pt on A4)
                toc_right_x = pw - 56.0

                # Step 1: Redact source text inside block bboxes (+ original running chrome if enabled)
                for blk in page_blocks + footer_blocks:
                    assert blk.bbox is not None
                    erase_rect = pymupdf.Rect(
                        blk.bbox[0] - 1.5,
                        blk.bbox[1] - 1.5,
                        blk.bbox[2] + 1.5,
                        blk.bbox[3] + 1.5,
                    )
                    page.add_redact_annot(erase_rect, fill=(1.0, 1.0, 1.0))

                has_chrome_header = False
                has_chrome_footer = False
                if localize_chrome:
                    body_y_min = min((b.bbox[1] for b in page_blocks if b.bbox), default=ph)
                    body_y_max = max((b.bbox[3] for b in page_blocks if b.bbox), default=0.0)
                    hdr_y1 = min(ph * 0.082, max(20.0, body_y_min - 2.0))
                    header_band = pymupdf.Rect(24.0, 12.0, pw - 24.0, hdr_y1)
                    ftr_y0 = max(footer_threshold_y, min(ph - 62.0, body_y_max + 2.0))
                    footer_band = pymupdf.Rect(24.0, ftr_y0, pw - 24.0, ph - 10.0)
                    if p_num >= 2 and hdr_y1 > 28.0 and page.get_text("text", clip=header_band).strip():
                        page.add_redact_annot(header_band, fill=(1.0, 1.0, 1.0))
                        has_chrome_header = True
                    if footer_blocks or page.get_text("text", clip=footer_band).strip():
                        page.add_redact_annot(footer_band, fill=(1.0, 1.0, 1.0))
                        has_chrome_footer = True

                if page_blocks or footer_blocks or has_chrome_header or has_chrome_footer:
                    page.apply_redactions(
                        images=pymupdf.PDF_REDACT_IMAGE_NONE,
                        graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                    )

                # Step 2: Substitute localized images in-place via PDF XObject xref (fallback: bbox overlay)
                page_loc_imgs = localized_imgs_by_page.get(p_num, [])
                if page_loc_imgs:
                    sha_to_xrefs: dict[str, list[int]] = {}
                    for img_info in page.get_images(full=True):
                        xref = int(img_info[0])
                        try:
                            base_img = doc.extract_image(xref)
                            img_bytes = base_img.get("image") if base_img else None
                            if img_bytes:
                                h = hashlib.sha256(img_bytes).hexdigest()
                                sha_to_xrefs.setdefault(h, []).append(xref)
                        except Exception:
                            continue

                    for asset_sha, img_bbox, loc_path in page_loc_imgs:
                        matched_xrefs = sha_to_xrefs.get(asset_sha, [])
                        if matched_xrefs:
                            for xref in matched_xrefs:
                                page.replace_image(xref, filename=str(loc_path))
                            localized_images_replaced += 1
                        elif img_bbox is not None:
                            img_rect = pymupdf.Rect(*img_bbox)
                            page.draw_rect(img_rect, color=None, fill=(1.0, 1.0, 1.0))
                            page.insert_image(img_rect, filename=str(loc_path), keep_proportion=True)
                            localized_images_replaced += 1

                # Step 3: Draw localized Chinese editorial running header & footer chrome
                if localize_chrome and has_chrome_header and running_header_text:
                    hdr_css = _build_overlay_css(
                        reg_filename,
                        bold_filename,
                        fontsize=7.8,
                        lineheight=1.2,
                        align="center",
                        is_bold=False,
                        color="#64748b",
                    )
                    page.insert_htmlbox(
                        pymupdf.Rect(48.0, 32.0, pw - 48.0, 50.0),
                        html.escape(running_header_text),
                        css=hdr_css,
                        scale_low=0.8,
                        archive=archive,
                    )
                    page.draw_line(
                        (54.0, 53.5), (pw - 54.0, 53.5), color=(0.82, 0.85, 0.89), width=0.45
                    )

                if localize_chrome and has_chrome_footer:
                    line_y = max(ph - 72.0, ph * 0.914)
                    page.draw_line(
                        (54.0, line_y), (pw - 54.0, line_y), color=(0.84, 0.87, 0.91), width=0.45
                    )
                    pg_css = _build_overlay_css(
                        reg_filename,
                        bold_filename,
                        fontsize=8.2,
                        lineheight=1.2,
                        align="left",
                        is_bold=True,
                        color="#334155",
                    )
                    page.insert_htmlbox(
                        pymupdf.Rect(54.0, line_y + 4.5, 136.0, line_y + 22.0),
                        f"{p_num} / {total_body_pages}",
                        css=pg_css,
                        scale_low=0.9,
                        archive=archive,
                    )
                    ft_css = _build_overlay_css(
                        reg_filename,
                        bold_filename,
                        fontsize=7.0,
                        lineheight=1.2,
                        align="right",
                        is_bold=False,
                        color="#64748b",
                    )
                    page.insert_htmlbox(
                        pymupdf.Rect(142.0, line_y + 5.0, pw - 54.0, line_y + 24.0),
                        html.escape(running_footer_text),
                        css=ft_css,
                        scale_low=0.75,
                        archive=archive,
                    )

                # Step 4: Overlay translated Chinese blocks with sub-ms Story dry-run + 3-tier fallback
                for blk in page_blocks:
                    assert blk.bbox is not None
                    restored = AnchorProtector.restore(
                        blk.translation.effective_zh.strip(), blk.anchors
                    ).translate(CJK_OVERLAY_CHAR_NORM)

                    is_toc_row, toc_title, toc_target_pg = _is_toc_block(blk, restored)
                    if is_toc_row and publish_edition:
                        is_chap_row = toc_title.startswith("【")
                        title_html = (
                            f"<b>{html.escape(toc_title)}</b>"
                            if is_chap_row
                            else html.escape(toc_title)
                        )
                        html_text = (
                            f'<table class="toc"><tr>'
                            f'<td class="t">{title_html}</td>'
                            f'<td class="d">&nbsp;</td>'
                            f'<td class="p">{toc_target_pg}</td>'
                            f"</tr></table>"
                        )
                        rect = pymupdf.Rect(
                            blk.bbox[0],
                            blk.bbox[1] - 1.0,
                            max(blk.bbox[2] + 2.0, toc_right_x),
                            blk.bbox[3] + 3.0,
                        )
                        if toc_target_pg is not None and 1 <= toc_target_pg <= total_body_pages:
                            toc_links_to_add.append((p_idx, rect, toc_target_pg - 1))
                    else:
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
                        and (
                            blk.kind == BlockKind.HEADING
                            or blk.bbox[1] < 130.0
                            or bool(CHAPTER_BANNER_RE.match(restored.strip()))
                        )
                    )
                    align = (
                        "center"
                        if is_centered and not is_toc_row
                        else (
                            "justify"
                            if blk.kind == BlockKind.PARAGRAPH and not is_toc_row
                            else "left"
                        )
                    )
                    is_bold = bool(
                        blk.style_meta.is_bold
                        or blk.kind == BlockKind.HEADING
                        or restored.startswith(("■ ", "【", "《"))
                    )
                    if blk.style_meta.text_color:
                        base_color = blk.style_meta.text_color
                    elif publish_edition and is_bold and not is_toc_row:
                        base_color = "#162447"
                    elif publish_edition:
                        base_color = "#1e293b"
                    else:
                        base_color = "#141414"

                    chosen_fs = orig_fs
                    chosen_lh = TIER1_LINE_HEIGHTS[0]
                    fitted = False
                    overflow_ratio = 1.0

                    # Tier 1: Compress line-height (1.38 -> 1.26 -> 1.15) at original font size
                    for lh in TIER1_LINE_HEIGHTS:
                        css = _build_overlay_css(
                            reg_filename,
                            bold_filename,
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
                                reg_filename,
                                bold_filename,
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
                            reg_filename,
                            bold_filename,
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
                            reg_filename,
                            bold_filename,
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

            # Step 5: Optional Editorial Cover + Quick-Reference Glossary Front Matter
            front_pages_count = 0
            final_doc = doc
            if add_front_matter:
                from bookforge.rebuilders.front_matter import compile_publish_front_matter

                front_pdf_path = output_path.with_name(f"{book_ir.book_slug}_front_matter.pdf")
                compile_publish_front_matter(
                    book_ir=book_ir,
                    glossary=glossary,
                    output_pdf=front_pdf_path,
                    page_width_pt=first_page_w,
                    page_height_pt=first_page_h,
                    total_body_pages=total_body_pages,
                    localized_image_count=localized_images_replaced,
                    font_registry=self.font_registry,
                )
                front_doc = pymupdf.open(str(front_pdf_path))
                front_pages_count = len(front_doc)
                merged = pymupdf.open()
                merged.insert_pdf(front_doc)
                merged.insert_pdf(doc)
                front_doc.close()
                doc.close()
                final_doc = merged

            # Step 6: Insert clickable internal TOC links (adjusted for front_pages_count!)
            for src_p_idx, link_rect, dst_p_idx in toc_links_to_add:
                target_page_obj = final_doc[src_p_idx + front_pages_count]
                target_page_obj.insert_link(
                    {
                        "kind": pymupdf.LINK_GOTO,
                        "from": link_rect,
                        "page": dst_p_idx + front_pages_count,
                    }
                )

            # Step 7: Embed 2-level navigable PDF outline bookmarks
            if add_bookmarks:
                outline: list[list[Any]] = []
                if front_pages_count >= 1:
                    outline.append([1, "封面", 1])
                if front_pages_count >= 2:
                    outline.append([1, "核心术语速查表", 2])
                for chap in sorted(book_ir.chapters, key=lambda c: c.order):
                    ch_title = (chap.title_zh.strip() or chap.title).translate(CJK_OVERLAY_CHAR_NORM)
                    ch_page = min(len(final_doc), max(1, chap.page_start + front_pages_count))
                    outline.append([1, ch_title, ch_page])
                    # Add Level-2 bookmarks for ■ topic entries inside non-TOC chapters
                    if chap.order >= 2:
                        for blk in sorted(chap.blocks, key=lambda b: b.order):
                            zh = (blk.translation.effective_zh or "").strip().translate(
                                CJK_OVERLAY_CHAR_NORM
                            )
                            m_topic = TOPIC_HEADING_RE.match(zh)
                            if m_topic and len(zh) <= 75 and "\n" not in zh:
                                outline.append(
                                    [
                                        2,
                                        m_topic.group(1).strip(),
                                        min(len(final_doc), max(1, blk.page + front_pages_count)),
                                    ]
                                )
                if outline:
                    final_doc.set_toc(outline)

            # Update PDF document metadata
            final_doc.set_metadata(
                {
                    "title": book_ir.title_zh.strip() or book_ir.title,
                    "author": book_ir.author or "BookForge",
                    "subject": f"Chinese Translated Edition of {book_ir.title}",
                    "creator": "BookForge v1.0 (HarfBuzz Overlay + Typst Front Matter)",
                }
            )

            # Subset embedded CJK fonts so output PDF stays compact
            final_doc.subset_fonts()
            final_doc.save(str(output_path), garbage=3, deflate=True)
        finally:
            if "final_doc" in locals() and not final_doc.is_closed:
                final_doc.close()
            if not doc.is_closed:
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
            "publish_edition": publish_edition,
            "front_matter_pages": front_pages_count,
            "localized_images_replaced": localized_images_replaced,
            "toc_links_inserted": len(toc_links_to_add),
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
