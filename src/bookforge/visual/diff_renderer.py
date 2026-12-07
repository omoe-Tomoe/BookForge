"""Side-by-side visual diff PNG renderer and CJK glyph integrity verifier."""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

from bookforge.schemas import LayoutOverflowWarning, VisualDiffPage, VisualDiffResult
from bookforge.visual.font_registry import FontRegistry

TOFU_CHARS = ("\ufffd", "\u25a1")


def _load_pil_font(font_registry: FontRegistry, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    match = font_registry.cjk_embed_sans() or font_registry.cjk_sans()
    if match is not None:
        try:
            return ImageFont.truetype(str(match.path), size=size)
        except Exception:
            pass
    return ImageFont.load_default()


def _render_pdf_page_to_pil(doc: pymupdf.Document, page_index: int, dpi: int) -> Image.Image:
    page = doc[page_index]
    zoom = dpi / 72.0
    mat = pymupdf.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


class VisualDiffRenderer:
    """Renders source and translated PDF pages side-by-side for multimodal visual auditing."""

    def __init__(self, font_registry: FontRegistry | None = None) -> None:
        self.font_registry = font_registry or FontRegistry()

    def render_single_pages(
        self,
        pdf_path: Path,
        output_dir: Path,
        pages: list[int],
        prefix: str = "front_page",
        dpi: int = 150,
    ) -> list[Path]:
        """Render standalone pages (e.g. editorial cover / glossary front matter) as PNGs."""
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF not found: {pdf_path}")
        output_dir.mkdir(parents=True, exist_ok=True)
        out_paths: list[Path] = []
        doc = pymupdf.open(str(pdf_path))
        try:
            for p_num in sorted(set(pages)):
                if 1 <= p_num <= len(doc):
                    img = _render_pdf_page_to_pil(doc, p_num - 1, dpi=dpi)
                    out_file = output_dir / f"{prefix}_{p_num:03d}.png"
                    img.save(str(out_file), format="PNG")
                    out_paths.append(out_file.resolve())
        finally:
            doc.close()
        return out_paths

    def render_diff(
        self,
        book_slug: str,
        source_pdf: Path,
        translated_pdf: Path,
        output_dir: Path,
        pages: list[int] | None = None,
        overflow_warnings_path: Path | None = None,
        dpi: int = 150,
        translated_page_offset: int = 0,
    ) -> VisualDiffResult:
        if not source_pdf.exists():
            raise FileNotFoundError(f"Source PDF not found: {source_pdf}")
        if not translated_pdf.exists():
            raise FileNotFoundError(f"Translated PDF not found: {translated_pdf}")

        output_dir.mkdir(parents=True, exist_ok=True)
        overflow_by_page: dict[int, list[LayoutOverflowWarning]] = {}
        if overflow_warnings_path and overflow_warnings_path.exists():
            raw = json.loads(overflow_warnings_path.read_text(encoding="utf-8"))
            items = raw.get("warnings", raw) if isinstance(raw, dict) else raw
            for entry in items:
                warn = LayoutOverflowWarning.model_validate(entry)
                overflow_by_page.setdefault(warn.page, []).append(warn)

        src_doc = pymupdf.open(str(source_pdf))
        tgt_doc = pymupdf.open(str(translated_pdf))
        glyph_warnings: list[str] = []
        rendered_pages: list[VisualDiffPage] = []

        header_font = _load_pil_font(self.font_registry, size=20)
        badge_font = _load_pil_font(self.font_registry, size=14)
        zoom = dpi / 72.0

        try:
            aligned_tgt_pages = max(0, len(tgt_doc) - translated_page_offset)
            max_pages = max(len(src_doc), aligned_tgt_pages)
            target_pages = sorted(set(pages)) if pages else list(range(1, max_pages + 1))

            for p_num in target_pages:
                if p_num < 1 or p_num > max_pages:
                    continue

                if p_num <= len(src_doc):
                    left_img = _render_pdf_page_to_pil(src_doc, p_num - 1, dpi=dpi)
                else:
                    left_img = Image.new("RGB", (int(595 * zoom), int(842 * zoom)), (245, 245, 245))

                tgt_p_num = p_num + translated_page_offset
                if 1 <= tgt_p_num <= len(tgt_doc):
                    tgt_page = tgt_doc[tgt_p_num - 1]
                    right_img = _render_pdf_page_to_pil(tgt_doc, tgt_p_num - 1, dpi=dpi)
                    # Check translated page text & fonts for missing glyphs / tofu boxes
                    page_text = tgt_page.get_text("text") or ""
                    for bad_ch in TOFU_CHARS:
                        if bad_ch in page_text:
                            glyph_warnings.append(
                                f"Page {tgt_p_num}: Glyph Missing replacement character {bad_ch!r} detected."
                            )
                    page_fonts = tgt_page.get_fonts(full=True)
                    if page_text.strip() and not page_fonts:
                        glyph_warnings.append(
                            f"Page {tgt_p_num}: No embedded fonts reported for non-empty translated page."
                        )
                else:
                    right_img = Image.new("RGB", (left_img.width, left_img.height), (245, 245, 245))

                # Overlay red warning highlights on right image for any logged layout overflows
                page_overflows = overflow_by_page.get(p_num, [])
                if page_overflows:
                    r_draw = ImageDraw.Draw(right_img)
                    for ov in page_overflows:
                        x0, y0, x1, y1 = [int(coord * zoom) for coord in ov.bbox]
                        r_draw.rectangle([(x0, y0), (x1, y1)], outline=(220, 38, 38), width=3)
                        r_draw.text(
                            (x0 + 4, max(0, y0 - 18)),
                            f"OVERFLOW {ov.block_id} ({ov.overflow_ratio:.2f}x)",
                            fill=(220, 38, 38),
                            font=badge_font,
                        )

                # Compose side-by-side canvas with clean header bar
                header_h = 46
                gap = 16
                canvas_w = left_img.width + right_img.width + gap * 3
                canvas_h = max(left_img.height, right_img.height) + header_h + gap * 2
                canvas = Image.new("RGB", (canvas_w, canvas_h), (236, 240, 245))
                draw = ImageDraw.Draw(canvas)

                # Header bar
                draw.rectangle([(0, 0), (canvas_w, header_h)], fill=(22, 36, 71))
                draw.text(
                    (gap, 11),
                    f"Source Original — Page {p_num} / {len(src_doc)}",
                    fill=(255, 255, 255),
                    font=header_font,
                )
                right_x = left_img.width + gap * 2
                status_tag = f"  [OVERFLOW x{len(page_overflows)}]" if page_overflows else "  [OK]"
                draw.text(
                    (right_x, 11),
                    f"BookForge 中文译本 — Page {tgt_p_num} / {len(tgt_doc)}{status_tag}",
                    fill=(254, 202, 202) if page_overflows else (187, 247, 208),
                    font=header_font,
                )

                # Paste pages with subtle drop borders
                y_offset = header_h + gap
                draw.rectangle(
                    [(gap - 1, y_offset - 1), (gap + left_img.width, y_offset + left_img.height)],
                    outline=(180, 190, 204),
                    width=1,
                )
                canvas.paste(left_img, (gap, y_offset))

                draw.rectangle(
                    [
                        (right_x - 1, y_offset - 1),
                        (right_x + right_img.width, y_offset + right_img.height),
                    ],
                    outline=(180, 190, 204),
                    width=1,
                )
                canvas.paste(right_img, (right_x, y_offset))

                out_file = output_dir / f"page_{p_num:03d}_diff.png"
                canvas.save(str(out_file), format="PNG")
                rendered_pages.append(
                    VisualDiffPage(
                        page=p_num,
                        image_path=str(out_file.resolve()),
                        width=canvas_w,
                        height=canvas_h,
                        overflow_warnings_on_page=len(page_overflows),
                    )
                )
        finally:
            src_doc.close()
            tgt_doc.close()

        return VisualDiffResult(
            book_slug=book_slug,
            source_pdf=str(source_pdf.resolve()),
            translated_pdf=str(translated_pdf.resolve()),
            pages_rendered=rendered_pages,
            glyph_missing_warnings=glyph_warnings,
            passed=len(glyph_warnings) == 0 and len(rendered_pages) > 0,
        )
