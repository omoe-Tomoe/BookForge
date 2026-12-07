"""Automated document triage engine for format probing and pipeline routing."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import ebooklib
import pdfplumber
import pymupdf
from ebooklib import epub

from bookforge.parsers.base import list_pdf_parsers
from bookforge.schemas import BookFormat, ParserBackend, RebuildRoute, TriageMetrics

MATH_HINT_RE = re.compile(
    r"(\$\$|\$[^$\n]{2,}\$|[OΘΩ]\([^)]+\)|[∑∫√≈≠≤≥∞α-ωΑ-Ω]|\\(?:frac|sum|int|alpha|beta|theta))"
)
FOOTNOTE_HINT_RE = re.compile(r"(\[\d{1,3}\]|^\s*\d{1,2}\s+[A-Z])", re.MULTILINE)


class TriageEngine:
    """Inspects EPUB and native PDF documents to recommend parser and rebuild route."""

    def analyze(self, source_path: Path) -> TriageMetrics:
        source_path = source_path.resolve()
        if not source_path.exists():
            raise FileNotFoundError(f"Source file not found: {source_path}")
        suffix = source_path.suffix.lower()
        if suffix == ".epub":
            return self._analyze_epub(source_path)
        if suffix == ".pdf":
            return self._analyze_pdf(source_path)
        raise ValueError(
            f"Unsupported book format '{suffix}'. BookForge supports '.epub' and '.pdf'."
        )

    def _analyze_epub(self, source_path: Path) -> TriageMetrics:
        book = epub.read_epub(str(source_path))
        lang_meta = book.get_metadata("DC", "language")
        detected_lang = str(lang_meta[0][0]) if lang_meta else "en"

        chapters = 0
        has_footnotes = False
        formula_hits = 0
        table_count = 0

        for spine_entry in book.spine:
            item_id = spine_entry[0] if isinstance(spine_entry, tuple) else spine_entry
            item = book.get_item_with_id(item_id)
            if item is None or item.get_type() != ebooklib.ITEM_DOCUMENT:
                continue
            href = item.get_name().lower()
            if "nav.xhtml" in href or "toc.xhtml" in href:
                continue
            chapters += 1
            raw_doc = item.get_content()
            text = raw_doc.decode("utf-8", errors="ignore") if isinstance(raw_doc, bytes) else raw_doc
            if "<sup" in text or 'epub:type="noteref"' in text or FOOTNOTE_HINT_RE.search(text):
                has_footnotes = True
            formula_hits += len(MATH_HINT_RE.findall(text))
            table_count += text.lower().count("<table")

        raw_images = 0
        unique_hashes: set[str] = set()
        for item in book.get_items():
            if item.get_type() in (ebooklib.ITEM_IMAGE, ebooklib.ITEM_COVER) or (
                getattr(item, "media_type", "") or ""
            ).startswith("image/"):
                raw_images += 1
                raw_img = item.get_content()
                img_bytes = raw_img.encode("utf-8") if isinstance(raw_img, str) else raw_img
                unique_hashes.add(hashlib.sha256(img_bytes).hexdigest())

        return TriageMetrics(
            format=BookFormat.EPUB,
            page_count=chapters,
            chapter_count=chapters,
            avg_columns=1.0,
            is_scanned=False,
            scan_ratio=0.0,
            formula_density=round(formula_hits / max(1, chapters), 2),
            table_count=table_count,
            image_count=raw_images,
            unique_image_count=len(unique_hashes),
            has_footnotes=has_footnotes,
            detected_language=detected_lang,
            recommended_parser=ParserBackend.EPUB_LXML,
            recommended_route=RebuildRoute.EPUB_INPLACE,
            reasons=[
                "EPUB source detected; lossless in-place XHTML DOM parser & rebuilder selected."
            ],
        )

    def _analyze_pdf(self, source_path: Path) -> TriageMetrics:
        doc = pymupdf.open(str(source_path))
        page_count = len(doc)
        scanned_pages = 0
        col_estimates: list[float] = []
        formula_hits = 0
        raw_image_refs = 0
        unique_img_hashes: set[str] = set()
        has_footnotes = False
        sample_text_parts: list[str] = []

        try:
            for page_idx in range(page_count):
                page = doc[page_idx]
                text = page.get_text("text") or ""
                if len(sample_text_parts) < 5:
                    sample_text_parts.append(text[:1500])
                imgs = page.get_image_info(xrefs=True)
                rendered_imgs = [
                    im
                    for im in imgs
                    if im.get("bbox")
                    and (im["bbox"][2] - im["bbox"][0]) > 8
                    and (im["bbox"][3] - im["bbox"][1]) > 8
                ]
                raw_image_refs += len(rendered_imgs)
                for im in rendered_imgs:
                    xref = im.get("xref")
                    if xref:
                        try:
                            extracted = doc.extract_image(xref)
                            if extracted and extracted.get("image"):
                                unique_img_hashes.add(
                                    hashlib.sha256(extracted["image"]).hexdigest()
                                )
                        except Exception:
                            pass

                if len(text.strip()) < 30 and len(rendered_imgs) > 0:
                    scanned_pages += 1

                formula_hits += len(MATH_HINT_RE.findall(text))
                if FOOTNOTE_HINT_RE.search(text):
                    has_footnotes = True
                col_estimates.append(self._estimate_page_columns(page))
        finally:
            doc.close()

        table_count = 0
        with pdfplumber.open(str(source_path)) as plumber_pdf:
            for p in plumber_pdf.pages:
                try:
                    tables = p.find_tables()
                    table_count += len(tables)
                except Exception:
                    continue

        avg_columns = round(sum(col_estimates) / max(1, len(col_estimates)), 2)
        scan_ratio = round(scanned_pages / max(1, page_count), 3)
        is_scanned = scan_ratio >= 0.5
        formula_density = round(formula_hits / max(1, page_count), 2)

        reasons: list[str] = []
        available_plugins = list_pdf_parsers()
        recommended_parser = ParserBackend.PDF_SPATIAL
        if formula_density >= 8.0 and available_plugins.get("mineru"):
            recommended_parser = ParserBackend.MINERU
            reasons.append(
                f"High formula density ({formula_density}/page) and MinerU plugin installed."
            )
        elif formula_density >= 8.0 and available_plugins.get("docling"):
            recommended_parser = ParserBackend.DOCLING
            reasons.append(
                f"High formula density ({formula_density}/page) and Docling plugin installed."
            )
        else:
            reasons.append(
                "Using lightweight spatial PDF parser (table bbox masking, footnote clustering, SHA-256 image dedup)."
            )
            if formula_density >= 8.0:
                reasons.append(
                    "Note: High formula density detected; optional `bookforge[academic]` plugins (MinerU/Docling) can be enabled."
                )

        imgs_per_page = len(unique_img_hashes) / max(1, page_count)
        if avg_columns >= 1.55:
            recommended_route = RebuildRoute.LAYOUT_PRESERVING
            reasons.append(
                f"Multi-column layout detected (avg {avg_columns} columns); recommending layout_preserving overlay route."
            )
        elif imgs_per_page >= 1.5 and avg_columns >= 1.15:
            recommended_route = RebuildRoute.LAYOUT_PRESERVING
            reasons.append(
                f"Diagram-dense mixed-column handbook detected ({imgs_per_page:.1f} unique images/page, avg {avg_columns} columns); recommending layout_preserving overlay route."
            )
        else:
            recommended_route = RebuildRoute.REFLOW_TYPESET
            reasons.append(
                f"Single-column flow detected (avg {avg_columns} columns); recommending Typst reflow_typeset route."
            )

        if is_scanned:
            reasons.append(
                f"Warning: {scan_ratio * 100:.0f}% pages appear image-scanned; external OCR plugin recommended."
            )

        detected_lang = _detect_simple_lang("\n".join(sample_text_parts))
        return TriageMetrics(
            format=BookFormat.PDF,
            page_count=page_count,
            chapter_count=max(1, page_count),
            avg_columns=avg_columns,
            is_scanned=is_scanned,
            scan_ratio=scan_ratio,
            formula_density=formula_density,
            table_count=table_count,
            image_count=raw_image_refs,
            unique_image_count=len(unique_img_hashes),
            has_footnotes=has_footnotes,
            detected_language=detected_lang,
            recommended_parser=recommended_parser,
            recommended_route=recommended_route,
            reasons=reasons,
        )

    @staticmethod
    def _estimate_page_columns(page: pymupdf.Page) -> float:
        """Detect 2-column vs 1-column pages by checking vertical center gutter clearance."""
        width = float(page.rect.width)
        height = float(page.rect.height)
        if width <= 0 or height <= 0:
            return 1.0

        mid_x = width * 0.5
        gutter_left = width * 0.45
        gutter_right = width * 0.55

        blocks = page.get_text("blocks")
        left_blocks = 0
        right_blocks = 0
        spanning_blocks = 0

        for blk in blocks:
            x0, y0, x1, y1, text, *_ = blk
            if not str(text).strip():
                continue
            # Ignore running header/footer bands
            if y1 < height * 0.12 or y0 > height * 0.90:
                continue
            bw = x1 - x0
            if bw < 20:
                continue
            if x1 <= gutter_right and x0 < mid_x:
                left_blocks += 1
            elif x0 >= gutter_left and x1 > mid_x:
                right_blocks += 1
            elif x0 < gutter_left and x1 > gutter_right:
                spanning_blocks += 1

        if left_blocks >= 2 and right_blocks >= 2 and (left_blocks + right_blocks) > spanning_blocks:
            return 2.0
        return 1.0


def _detect_simple_lang(sample: str) -> str:
    if not sample.strip():
        return "unknown"
    kana = len(re.findall(r"[\u3040-\u30ff]", sample))
    if kana >= 5:
        return "ja"
    cjk = len(re.findall(r"[\u4e00-\u9fff]", sample))
    latin = len(re.findall(r"[A-Za-z]", sample))
    return "zh" if cjk > latin else "en"
