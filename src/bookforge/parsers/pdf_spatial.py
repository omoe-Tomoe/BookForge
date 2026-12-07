"""Spatial-aware native PDF parser solving table bleed, multi-line footnotes, and XObject dedup."""

from __future__ import annotations

import hashlib
import re
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pdfplumber
import pymupdf

from bookforge.parsers.anchors import AnchorProtector
from bookforge.parsers.base import BasePdfParser, register_pdf_parser
from bookforge.schemas import (
    Block,
    BlockKind,
    BookIR,
    ChapterIR,
    ImageAsset,
    StyleMeta,
    compute_source_hash,
)

CAPTION_RE = re.compile(r"^(?:Figure|Fig\.|Table|Tbl\.|図|表|▲)\s*\d*", re.IGNORECASE)
FOOTNOTE_START_RE = re.compile(r"^(?:\[\d{1,3}\]|\d{1,2}\s+[A-Z*†‡]|\*\s+)")
CHAPTER_HEADING_RE = re.compile(r"^(?:Chapter|Part|Section)\s+\d+", re.IGNORECASE)
PAGE_NUM_RE = re.compile(r"^(?:Page\s+)?\d{1,4}(?:\s*/\s*\d{1,4})?$", re.IGNORECASE)
BLOCK_START_MARKER_RE = re.compile(r"^[◆■★●▼▽◇□【]")
CJK_NO_SPACE_RE = re.compile(r"[\u3000-\u30ff\u4e00-\u9fff\uff00-\uffef]")
MONO_FONT_HINTS = ("cour", "mono", "consolas", "menlo", "code", "inconsolata", "dejavusansmono")


def _int_color_to_hex(color_val: Any) -> str | None:
    if not isinstance(color_val, int):
        return None
    r = (color_val >> 16) & 0xFF
    g = (color_val >> 8) & 0xFF
    b = color_val & 0xFF
    if r < 35 and g < 35 and b < 35:
        return None
    return f"#{r:02x}{g:02x}{b:02x}"


@dataclass
class _PdfLine:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    font_size: float
    font_name: str
    is_bold: bool
    is_italic: bool
    is_mono: bool
    text_color: str | None = None
    starts_with_indent: bool = False
    column_index: int = 0

    @property
    def height(self) -> float:
        return max(1.0, self.y1 - self.y0)

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) * 0.5

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) * 0.5


def _bbox_contains_point(
    bbox: tuple[float, float, float, float], x: float, y: float, pad: float = 2.0
) -> bool:
    return (bbox[0] - pad) <= x <= (bbox[2] + pad) and (bbox[1] - pad) <= y <= (bbox[3] + pad)


def _normalize_chrome_text(text: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", text).strip()).lower()


def _detect_running_chrome(
    pages_lines: dict[int, list[_PdfLine]], page_heights: dict[int, float]
) -> set[str]:
    """Identify repeated running headers/footers appearing in top/bottom margins across >= 2 pages."""
    freq: dict[str, set[int]] = {}
    for page_num, lines in pages_lines.items():
        ph = page_heights[page_num]
        for ln in lines:
            if ln.y1 <= ph * 0.10 or ln.y0 >= ph * 0.88:
                norm = _normalize_chrome_text(ln.text)
                if norm:
                    freq.setdefault(norm, set()).add(page_num)
    return {norm for norm, pages in freq.items() if len(pages) >= 2}


def _find_footnote_rule_y(page: pymupdf.Page) -> float | None:
    """Detect horizontal footnote separator rule in the bottom 40% of a page."""
    ph = float(page.rect.height)
    pw = float(page.rect.width)
    candidates: list[float] = []
    try:
        drawings = page.get_drawings()
    except Exception:
        return None
    for d in drawings:
        rect = d.get("rect")
        if rect is None:
            continue
        w = float(rect.width)
        h = float(rect.height)
        y = float(rect.y0)
        if y >= ph * 0.58 and y <= ph * 0.92 and h <= 2.5 and w >= pw * 0.12 and w <= pw * 0.85:
            candidates.append(y)
    return min(candidates) if candidates else None


class PdfSpatialParser(BasePdfParser):
    """Spatial-aware PDF parser with table bbox masking, footnote clustering, and SHA-256 image dedup."""

    name = "pdf_spatial"

    def __init__(
        self,
        anchor_protector: AnchorProtector | None = None,
        line_gap_factor: float = 1.45,
    ) -> None:
        self.anchor_protector = anchor_protector or AnchorProtector()
        self.line_gap_factor = line_gap_factor

    def parse(self, source_path: Path, book_slug: str, images_dir: Path) -> BookIR:
        images_dir.mkdir(parents=True, exist_ok=True)
        doc = pymupdf.open(str(source_path))
        meta = doc.metadata or {}
        title = (meta.get("title") or "").strip() or source_path.stem.replace("_", " ").strip()
        author = (meta.get("author") or "").strip()
        raw_toc = doc.get_toc() or []
        toc_chapters_by_page: dict[int, str] = {}
        for entry in raw_toc:
            if len(entry) >= 3 and int(entry[0]) == 1 and int(entry[2]) >= 1:
                p_start = int(entry[2])
                if p_start not in toc_chapters_by_page:
                    toc_chapters_by_page[p_start] = str(entry[1]).strip()

        # 1. Extract tables & their exact bboxes with pdfplumber FIRST so body stream masks them strictly
        page_table_bboxes: dict[int, list[tuple[float, float, float, float]]] = {}
        page_table_cells: dict[int, list[dict[str, Any]]] = {}
        with pdfplumber.open(str(source_path)) as plumber_pdf:
            for p_idx, p_page in enumerate(plumber_pdf.pages, start=1):
                bboxes: list[tuple[float, float, float, float]] = []
                cells_out: list[dict[str, Any]] = []
                try:
                    found_tables = p_page.find_tables()
                except Exception:
                    found_tables = []
                for t_idx, tbl in enumerate(found_tables, start=1):
                    tb = tuple(float(v) for v in tbl.bbox)
                    bboxes.append((tb[0], tb[1], tb[2], tb[3]))
                    extracted = tbl.extract() or []
                    num_rows = len(extracted)
                    num_cols = max((len(r) for r in extracted), default=0)
                    row_objs = getattr(tbl, "rows", [])
                    for r_idx, row_vals in enumerate(extracted):
                        row_cells = row_objs[r_idx].cells if r_idx < len(row_objs) else []
                        for c_idx, cell_val in enumerate(row_vals):
                            txt = re.sub(r"\s+", " ", (cell_val or "")).strip()
                            if not txt:
                                continue
                            cb = row_cells[c_idx] if c_idx < len(row_cells) and row_cells[c_idx] else tb
                            cells_out.append(
                                {
                                    "table_id": f"p{p_idx:03d}_tbl_{t_idx:02d}",
                                    "row": r_idx,
                                    "col": c_idx,
                                    "rows": num_rows,
                                    "cols": num_cols,
                                    "text": txt,
                                    "bbox": (float(cb[0]), float(cb[1]), float(cb[2]), float(cb[3])),
                                }
                            )
                page_table_bboxes[p_idx] = bboxes
                page_table_cells[p_idx] = cells_out

        # 2. Extract raw lines per page & SHA-256 deduplicated rendered images via PyMuPDF
        raw_lines_by_page: dict[int, list[_PdfLine]] = {}
        page_dims: dict[int, tuple[float, float]] = {}
        footnote_rule_y: dict[int, float | None] = {}
        image_by_sha: dict[str, ImageAsset] = {}
        img_counter = 0

        try:
            for page_idx in range(len(doc)):
                p_num = page_idx + 1
                page = doc[page_idx]
                pw, ph = float(page.rect.width), float(page.rect.height)
                page_dims[p_num] = (pw, ph)
                footnote_rule_y[p_num] = _find_footnote_rule_y(page)

                # Extract rendered images and deduplicate by SHA-256
                for im_info in page.get_image_info(xrefs=True):
                    xref = im_info.get("xref")
                    ibbox = im_info.get("bbox")
                    if not xref or not ibbox:
                        continue
                    x0, y0, x1, y1 = (
                        float(ibbox[0]),
                        float(ibbox[1]),
                        float(ibbox[2]),
                        float(ibbox[3]),
                    )
                    # Verify image is actually visibly rendered within page bounds (skip tiny inline badge icons)
                    if (x1 - x0) < 32.0 or (y1 - y0) < 32.0:
                        continue
                    if x1 <= 0 or y1 <= 0 or x0 >= pw or y0 >= ph:
                        continue
                    try:
                        img_dict = doc.extract_image(xref)
                    except Exception:
                        continue
                    raw_bytes = img_dict.get("image")
                    if not raw_bytes:
                        continue
                    sha = hashlib.sha256(raw_bytes).hexdigest()
                    if sha in image_by_sha:
                        if p_num not in image_by_sha[sha].pages:
                            image_by_sha[sha].pages.append(p_num)
                        continue
                    img_counter += 1
                    ext = str(img_dict.get("ext", "png")).lower()
                    out_name = f"img_{img_counter:03d}_{sha[:12]}.{ext}"
                    (images_dir / out_name).write_bytes(raw_bytes)
                    image_by_sha[sha] = ImageAsset(
                        asset_id=f"img_{img_counter:03d}",
                        sha256=sha,
                        original_path=f"xref:{xref}",
                        extracted_path=f"01_ingest/images/{out_name}",
                        pages=[p_num],
                        width=int(img_dict.get("width", 0)),
                        height=int(img_dict.get("height", 0)),
                        bbox=(round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)),
                        mime_type=f"image/{'jpeg' if ext in ('jpg', 'jpeg') else ext}",
                    )

                # Extract text lines excluding anything inside table bboxes
                t_bboxes = page_table_bboxes.get(p_num, [])
                page_lines: list[_PdfLine] = []
                text_dict = page.get_text("dict")
                for b in text_dict.get("blocks", []):
                    if b.get("type") != 0:
                        continue
                    for ln in b.get("lines", []):
                        spans = [s for s in ln.get("spans", []) if str(s.get("text", "")).strip()]
                        if not spans:
                            continue
                        lx0 = min(float(s["bbox"][0]) for s in spans)
                        ly0 = min(float(s["bbox"][1]) for s in spans)
                        lx1 = max(float(s["bbox"][2]) for s in spans)
                        ly1 = max(float(s["bbox"][3]) for s in spans)
                        cx, cy = (lx0 + lx1) * 0.5, (ly0 + ly1) * 0.5
                        if any(_bbox_contains_point(tb, cx, cy, pad=2.0) for tb in t_bboxes):
                            continue

                        raw_line_text = "".join(str(s.get("text", "")) for s in spans)
                        starts_with_indent = raw_line_text.startswith("\u3000")
                        line_text = re.sub(r"[ \t\r\n]+", " ", raw_line_text).strip()
                        if not line_text:
                            continue

                        # Dominant span typography
                        dom_span = max(spans, key=lambda s: len(str(s.get("text", ""))))
                        font_name = str(dom_span.get("font", ""))
                        font_size = round(float(dom_span.get("size", 10.0)), 2)
                        text_color = _int_color_to_hex(dom_span.get("color"))
                        flags = int(dom_span.get("flags", 0))
                        is_bold = (
                            bool(flags & 16)
                            or ("bold" in font_name.lower())
                            or ("hebo" in font_name.lower())
                        )
                        is_italic = (
                            bool(flags & 2)
                            or ("ital" in font_name.lower())
                            or ("obli" in font_name.lower())
                            or ("heit" in font_name.lower())
                        )
                        is_mono = bool(flags & 8) or any(
                            h in font_name.lower() for h in MONO_FONT_HINTS
                        )

                        page_lines.append(
                            _PdfLine(
                                page=p_num,
                                x0=lx0,
                                y0=ly0,
                                x1=lx1,
                                y1=ly1,
                                text=line_text,
                                font_size=font_size,
                                font_name=font_name,
                                is_bold=is_bold,
                                is_italic=is_italic,
                                is_mono=is_mono,
                                text_color=text_color,
                                starts_with_indent=starts_with_indent,
                            )
                        )
                raw_lines_by_page[p_num] = page_lines
        finally:
            doc.close()

        # 3. Filter running headers & footers
        page_heights = {p: dim[1] for p, dim in page_dims.items()}
        repeated_chrome = _detect_running_chrome(raw_lines_by_page, page_heights)

        # Estimate global body font size across document
        all_sizes = [
            ln.font_size
            for p_lines in raw_lines_by_page.values()
            for ln in p_lines
            if len(ln.text) >= 15
        ]
        doc_body_fs = statistics.median(all_sizes) if all_sizes else 10.5

        # 4. Assemble structured blocks per page & partition into chapters
        chapters: list[ChapterIR] = []
        current_chapter: ChapterIR | None = None
        global_order = 0
        chap_counter = 0

        def _start_chapter(ch_title: str, page_num: int) -> ChapterIR:
            nonlocal chap_counter
            chap_counter += 1
            ch = ChapterIR(
                chapter_id=f"ch_{chap_counter:02d}",
                title=ch_title,
                order=chap_counter - 1,
                page_start=page_num,
                page_end=page_num,
                blocks=[],
            )
            chapters.append(ch)
            return ch

        for p_num in sorted(raw_lines_by_page.keys()):
            pw, ph = page_dims[p_num]
            filtered_lines = [
                ln
                for ln in raw_lines_by_page[p_num]
                if not (
                    (ln.y1 <= ph * 0.10 or ln.y0 >= ph * 0.88)
                    and (
                        _normalize_chrome_text(ln.text) in repeated_chrome
                        or PAGE_NUM_RE.match(ln.text)
                    )
                )
            ]

            page_blocks_raw = self._build_page_blocks(
                page_num=p_num,
                lines=filtered_lines,
                table_cells=page_table_cells.get(p_num, []),
                page_width=pw,
                page_height=ph,
                body_fs=doc_body_fs,
                footnote_y=footnote_rule_y.get(p_num),
            )

            # Determine if this page starts a new chapter (prefer embedded PDF TOC if present)
            toc_title = toc_chapters_by_page.get(p_num)
            first_heading = next(
                (
                    b
                    for b in page_blocks_raw
                    if b["kind"] == BlockKind.HEADING
                    and (
                        CHAPTER_HEADING_RE.match(b["text"])
                        or (b["font_size"] >= doc_body_fs * 1.45)
                    )
                ),
                None,
            )
            if toc_title is not None:
                current_chapter = _start_chapter(toc_title, p_num)
            elif current_chapter is None:
                ch_title = first_heading["text"] if first_heading else title
                current_chapter = _start_chapter(ch_title, p_num)
            elif (
                not toc_chapters_by_page
                and first_heading is not None
                and CHAPTER_HEADING_RE.match(first_heading["text"])
            ):
                current_chapter = _start_chapter(first_heading["text"], p_num)
            else:
                current_chapter.page_end = p_num

            for local_idx, item in enumerate(page_blocks_raw, start=1):
                kind: BlockKind = item["kind"]
                raw_text: str = item["text"]
                anchors: dict[str, str]
                if kind == BlockKind.CODE_BLOCK:
                    protected_text, anchors = raw_text, {}
                else:
                    protected_text, anchors = self.anchor_protector.protect(raw_text)

                block_id = (
                    f"{current_chapter.chapter_id.replace('_', '')}_p{p_num:03d}_b{local_idx:03d}"
                )
                style_meta = StyleMeta(
                    font_name=item.get("font_name"),
                    font_size=item.get("font_size"),
                    line_height=item.get("line_height"),
                    text_color=item.get("text_color"),
                    is_bold=bool(item.get("is_bold", False)),
                    is_italic=bool(item.get("is_italic", False)),
                    is_monospace=bool(item.get("is_mono", False)),
                    column_index=int(item.get("column_index", 0)),
                    heading_level=item.get("heading_level"),
                    table_id=item.get("table_id"),
                    table_row=item.get("table_row"),
                    table_col=item.get("table_col"),
                    table_rows=item.get("table_rows"),
                    table_cols=item.get("table_cols"),
                    is_header_cell=bool(item.get("is_header_cell", False)),
                    page_width=pw,
                    page_height=ph,
                )
                blk = Block(
                    block_id=block_id,
                    chapter_id=current_chapter.chapter_id,
                    page=p_num,
                    order=global_order,
                    kind=kind,
                    bbox=item["bbox"],
                    source_text=raw_text,
                    protected_text=protected_text,
                    anchors=anchors,
                    source_hash=compute_source_hash(raw_text),
                    style_meta=style_meta,
                )
                current_chapter.blocks.append(blk)
                global_order += 1

        # Link nearby figure captions to deduplicated ImageAssets when on same page
        for asset in image_by_sha.values():
            if asset.pages and asset.bbox:
                first_page = asset.pages[0]
                for ch in chapters:
                    for blk in ch.blocks:
                        if (
                            blk.page == first_page
                            and blk.kind == BlockKind.CAPTION
                            and blk.bbox
                            and abs(blk.bbox[1] - asset.bbox[3]) <= 45.0
                        ):
                            asset.caption_block_id = blk.block_id
                            blk.style_meta.image_asset_id = asset.asset_id
                            break

        # Drop empty chapters created from image-only TOC divider pages if they have no blocks
        non_empty_chapters = [ch for ch in chapters if ch.blocks]
        if non_empty_chapters:
            for idx, ch in enumerate(non_empty_chapters):
                ch.order = idx
            chapters = non_empty_chapters

        sample_blob = "\n".join(b.source_text for ch in chapters[:3] for b in ch.blocks[:15])
        from bookforge.parsers.triage import _detect_simple_lang

        detected_lang = _detect_simple_lang(sample_blob) if sample_blob else "en"

        return BookIR(
            book_slug=book_slug,
            title=title,
            author=author,
            source_lang=detected_lang,
            target_lang="zh-CN",
            source_format="pdf",
            source_path=str(source_path.resolve()),
            chapters=chapters,
            images=list(image_by_sha.values()),
            metadata={"page_count": len(page_dims), "parser": self.name},
        )

    def _build_page_blocks(
        self,
        page_num: int,
        lines: list[_PdfLine],
        table_cells: list[dict[str, Any]],
        page_width: float,
        page_height: float,
        body_fs: float,
        footnote_y: float | None,
    ) -> list[dict[str, Any]]:
        # 1. Partition footnote lines vs main body lines
        footnote_lines: list[_PdfLine] = []
        body_lines: list[_PdfLine] = []
        for ln in lines:
            is_fn = False
            if (footnote_y is not None and ln.y0 >= footnote_y - 2.0) or (ln.y0 >= page_height * 0.76 and ln.font_size <= body_fs * 0.88):
                is_fn = True
            if is_fn:
                footnote_lines.append(ln)
            else:
                body_lines.append(ln)

        # 2. Detect 2-column vs 1-column geometry on body lines
        mid_x = page_width * 0.5
        gutter_l = page_width * 0.46
        gutter_r = page_width * 0.54
        left_only = [ln for ln in body_lines if ln.x1 <= gutter_r and ln.x0 < mid_x]
        right_only = [ln for ln in body_lines if ln.x0 >= gutter_l and ln.x1 > mid_x]
        is_two_col = len(left_only) >= 3 and len(right_only) >= 3

        ordered_groups: list[tuple[int, list[_PdfLine]]] = []
        if is_two_col:
            col_top_y = min(ln.y0 for ln in (*left_only, *right_only))
            top_span: list[_PdfLine] = []
            left_col: list[_PdfLine] = []
            right_col: list[_PdfLine] = []
            bottom_span: list[_PdfLine] = []
            for ln in body_lines:
                if ln.x1 <= gutter_r and ln.x0 < mid_x:
                    ln.column_index = 1
                    left_col.append(ln)
                elif ln.x0 >= gutter_l and ln.x1 > mid_x:
                    ln.column_index = 2
                    right_col.append(ln)
                elif ln.y1 <= col_top_y + 12.0:
                    ln.column_index = 0
                    top_span.append(ln)
                else:
                    ln.column_index = 0
                    bottom_span.append(ln)
            ordered_groups = [
                (0, sorted(top_span, key=lambda ln: (ln.y0, ln.x0))),
                (1, sorted(left_col, key=lambda ln: (ln.y0, ln.x0))),
                (2, sorted(right_col, key=lambda ln: (ln.y0, ln.x0))),
                (0, sorted(bottom_span, key=lambda ln: (ln.y0, ln.x0))),
            ]
        else:
            ordered_groups = [(0, sorted(body_lines, key=lambda ln: (ln.y0, ln.x0)))]

        body_line_heights = [ln.height for ln in body_lines if abs(ln.font_size - body_fs) <= 1.5]
        median_lh = statistics.median(body_line_heights) if body_line_heights else body_fs * 1.25

        blocks_out: list[dict[str, Any]] = []
        for col_idx, group_lines in ordered_groups:
            blocks_out.extend(
                self._cluster_lines(
                    group_lines,
                    body_fs=body_fs,
                    median_lh=median_lh,
                    column_index=col_idx,
                    is_footnote_zone=False,
                )
            )

        # Interleave table cells in reading order based on table top y-coordinate
        if table_cells:
            table_blocks = [
                {
                    "kind": BlockKind.TABLE_CELL,
                    "text": c["text"],
                    "bbox": c["bbox"],
                    "font_name": None,
                    "font_size": round(body_fs * 0.95, 2),
                    "line_height": 1.25,
                    "is_bold": c["row"] == 0,
                    "is_italic": False,
                    "is_mono": False,
                    "column_index": 0,
                    "table_id": c["table_id"],
                    "table_row": c["row"],
                    "table_col": c["col"],
                    "table_rows": c["rows"],
                    "table_cols": c["cols"],
                    "is_header_cell": c["row"] == 0,
                    "_sort_key": (0, c["bbox"][1], c["row"], c["col"]),
                }
                for c in table_cells
            ]
            if not is_two_col:
                for b in blocks_out:
                    b["_sort_key"] = (0, b["bbox"][1], b["bbox"][0], 0)
                blocks_out.extend(table_blocks)
                blocks_out.sort(key=lambda item: item["_sort_key"])
            else:
                blocks_out.extend(table_blocks)

        # Cluster footnote zone separately with adaptive line height (prevents multi-line truncation!)
        if footnote_lines:
            fn_sorted = sorted(footnote_lines, key=lambda ln: (ln.y0, ln.x0))
            fn_lh = statistics.median([ln.height for ln in fn_sorted]) if fn_sorted else body_fs
            blocks_out.extend(
                self._cluster_lines(
                    fn_sorted,
                    body_fs=body_fs,
                    median_lh=fn_lh,
                    column_index=0,
                    is_footnote_zone=True,
                )
            )

        for b in blocks_out:
            b.pop("_sort_key", None)
        return blocks_out

    def _classify_line(self, ln: _PdfLine, body_fs: float, is_footnote_zone: bool) -> BlockKind:
        if is_footnote_zone:
            return BlockKind.FOOTNOTE
        if ln.is_mono:
            return BlockKind.CODE_BLOCK
        if CAPTION_RE.match(ln.text) and (ln.is_italic or ln.font_size <= body_fs * 0.96):
            return BlockKind.CAPTION
        if ln.font_size >= body_fs * 1.15:
            return BlockKind.HEADING
        if ln.is_bold and len(ln.text) <= 90 and not ln.text.endswith("."):
            return BlockKind.HEADING
        return BlockKind.PARAGRAPH

    def _cluster_lines(
        self,
        lines: list[_PdfLine],
        body_fs: float,
        median_lh: float,
        column_index: int,
        is_footnote_zone: bool,
    ) -> list[dict[str, Any]]:
        if not lines:
            return []

        # Compute adaptive intra-paragraph baseline step from consecutive same-size lines
        # (handles both tight Latin 1.25x leading and wide Japanese Word/DTP 1.85x grid leading)
        raw_steps = [
            lines[i].y0 - lines[i - 1].y0
            for i in range(1, len(lines))
            if abs(lines[i].font_size - lines[i - 1].font_size) <= 1.2
            and median_lh * 0.85 <= (lines[i].y0 - lines[i - 1].y0) <= median_lh * 2.15
        ]
        typical_step = (
            statistics.median(raw_steps) if len(raw_steps) >= 2 else median_lh * self.line_gap_factor
        )
        adaptive_step_limit = max(median_lh * self.line_gap_factor, typical_step * 1.22)
        adaptive_gap_limit = max(median_lh * 0.9, (typical_step - median_lh) * 1.25 + 2.5)

        clusters: list[tuple[BlockKind, list[_PdfLine]]] = []
        for ln in lines:
            kind = self._classify_line(ln, body_fs=body_fs, is_footnote_zone=is_footnote_zone)
            if not clusters:
                clusters.append((kind, [ln]))
                continue

            prev_kind, prev_lines = clusters[-1]
            prev_ln = prev_lines[-1]
            v_gap = ln.y0 - prev_ln.y1
            ref_lh = max(
                prev_ln.height, ln.height, median_lh if not is_footnote_zone else prev_ln.height
            )
            gap_threshold = max(ref_lh * (self.line_gap_factor - 0.65), adaptive_gap_limit)
            baseline_step = ln.y0 - prev_ln.y0
            max_baseline_step = max(ref_lh * self.line_gap_factor, adaptive_step_limit)

            same_kind = kind == prev_kind
            if is_footnote_zone:
                # Start new footnote ONLY on explicit new marker if gap isn't negative
                starts_new_fn = bool(FOOTNOTE_START_RE.match(ln.text)) and v_gap >= -1.0
                should_merge = (not starts_new_fn) and (
                    baseline_step <= max_baseline_step * 1.15 or v_gap <= gap_threshold
                )
            elif kind == BlockKind.CODE_BLOCK and prev_kind == BlockKind.CODE_BLOCK:
                should_merge = baseline_step <= max_baseline_step * 1.3
            elif kind == BlockKind.HEADING and prev_kind == BlockKind.HEADING:
                should_merge = (
                    abs(ln.font_size - prev_ln.font_size) <= 1.0
                    and baseline_step <= max_baseline_step
                    and not bool(BLOCK_START_MARKER_RE.match(ln.text))
                )
            elif prev_kind == BlockKind.CAPTION and kind in (
                BlockKind.CAPTION,
                BlockKind.PARAGRAPH,
            ):
                should_merge = (
                    abs(ln.font_size - prev_ln.font_size) <= 0.8
                    and baseline_step <= max_baseline_step
                    and v_gap <= gap_threshold
                    and not CAPTION_RE.match(ln.text)
                )
            elif same_kind:
                starts_new_para = (
                    ln.starts_with_indent
                    or bool(BLOCK_START_MARKER_RE.match(ln.text))
                    or (ln.text_color != prev_ln.text_color)
                )
                should_merge = (
                    not starts_new_para
                    and abs(ln.font_size - prev_ln.font_size) <= 1.2
                    and baseline_step <= max_baseline_step
                    and v_gap <= gap_threshold
                    and not CAPTION_RE.match(ln.text)
                )
            else:
                should_merge = False

            if should_merge:
                prev_lines.append(ln)
            else:
                clusters.append((kind, [ln]))

        results: list[dict[str, Any]] = []
        for kind, grp in clusters:
            x0 = round(min(ln.x0 for ln in grp), 2)
            y0 = round(min(ln.y0 for ln in grp), 2)
            x1 = round(max(ln.x1 for ln in grp), 2)
            y1 = round(max(ln.y1 for ln in grp), 2)
            if kind == BlockKind.CODE_BLOCK:
                merged_text = "\n".join(ln.text for ln in grp)
            else:
                merged_text = _join_wrapped_lines([ln.text for ln in grp])
            first = grp[0]
            heading_level = None
            if kind == BlockKind.HEADING:
                heading_level = 1 if first.font_size >= body_fs * 1.45 else 2
            results.append(
                {
                    "kind": kind,
                    "text": merged_text,
                    "bbox": (x0, y0, x1, y1),
                    "font_name": first.font_name,
                    "font_size": first.font_size,
                    "line_height": 1.35,
                    "text_color": first.text_color,
                    "is_bold": first.is_bold,
                    "is_italic": first.is_italic,
                    "is_mono": first.is_mono,
                    "column_index": column_index,
                    "heading_level": heading_level,
                }
            )
        return results


def _join_wrapped_lines(line_texts: list[str]) -> str:
    if not line_texts:
        return ""
    out = line_texts[0]
    for nxt in line_texts[1:]:
        if not nxt:
            continue
        if out.endswith("-") and nxt[0].islower():
            out = out[:-1] + nxt
        elif CJK_NO_SPACE_RE.search(out[-1]) or CJK_NO_SPACE_RE.search(nxt[0]):
            out = out + nxt
        else:
            out = f"{out} {nxt}"
    return re.sub(r"[ \t]+", " ", out).strip()


register_pdf_parser("pdf_spatial", PdfSpatialParser)
