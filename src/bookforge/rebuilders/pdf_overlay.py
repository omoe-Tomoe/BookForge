"""Pixel-faithful publish-grade layout-preserving PDF coordinate overlay builder."""

from __future__ import annotations

import hashlib
import html
import importlib.util
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf
from pypdf import PdfReader

from bookforge import __version__
from bookforge.parsers.anchors import AnchorProtector
from bookforge.schemas import Block, BlockKind, BookIR, Glossary, LayoutOverflowWarning
from bookforge.visual.font_registry import FontRegistry

DEFAULT_BODY_LINE_HEIGHTS: tuple[float, ...] = (1.68, 1.56, 1.44, 1.32, 1.18)
MIN_FONT_SIZE_PT: float = 7.2
FONT_SHRINK_STEP_PT: float = 0.4
# Normalize Japanese/rare punctuation & arrow glyphs missing from standard Simplified Chinese fonts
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
BULLET_START_RE = re.compile(r"^([●•・★※])\s*(.+)$", re.S)
URL_TOKEN_RE = re.compile(r"(https?://[^\s<>\"'（）()]+)")
SERIF_FONT_HINT_RE = re.compile(
    r"(mincho|kozmin|song|ming|serif|ryumin|yumin|myungjo|times|century)", re.I
)


@dataclass
class _SourceBlockStyle:
    """Native typography metrics measured directly from the source PDF inside a block bbox."""

    font_size: float
    text_color: str
    is_bold: bool
    line_height: float
    has_first_line_indent: bool
    source_starts_with_bullet: str
    color_counts: dict[str, int] = field(default_factory=dict)


def babeldoc_available() -> bool:
    """Return True if optional BabelDOC overlay backend is installed."""
    return importlib.util.find_spec("babeldoc") is not None


def _detect_source_is_serif(doc: pymupdf.Document) -> bool:
    """Inspect dominant CJK/body font names across the source PDF to match Serif vs Sans."""
    serif_chars = 0
    sans_chars = 0
    sample_pages = min(len(doc), 12)
    for idx in range(sample_pages):
        page = doc[idx]
        ph = float(page.rect.height)
        for b in page.get_text("dict").get("blocks", []):
            if b.get("type") != 0:
                continue
            by0 = float(b["bbox"][1])
            if by0 < 58.0 or by0 > ph - 72.0:
                continue
            for ln in b.get("lines", []):
                for sp in ln.get("spans", []):
                    txt = str(sp.get("text", "")).strip()
                    if not txt:
                        continue
                    fname = str(sp.get("font", ""))
                    if SERIF_FONT_HINT_RE.search(fname):
                        serif_chars += len(txt)
                    else:
                        sans_chars += len(txt)
    return serif_chars > sans_chars


def _probe_page_body_line_height(page: pymupdf.Page) -> float:
    """Estimate the source page's native median line-height ratio (y_step / font_size)."""
    ph = float(page.rect.height)
    ratios: list[float] = []
    for b in page.get_text("dict").get("blocks", []):
        if b.get("type") != 0:
            continue
        by0 = float(b["bbox"][1])
        if by0 < 58.0 or by0 > ph - 72.0:
            continue
        lines = b.get("lines", [])
        for i in range(1, len(lines)):
            prev_ln, cur_ln = lines[i - 1], lines[i]
            step = float(cur_ln["bbox"][1]) - float(prev_ln["bbox"][1])
            sizes = [
                float(sp["size"])
                for sp in cur_ln.get("spans", [])
                if str(sp.get("text", "")).strip()
            ]
            if sizes and 8.0 < step < 28.0:
                fs = max(sizes)
                ratio = step / fs
                if 1.25 <= ratio <= 2.10:
                    ratios.append(ratio)
    if not ratios:
        return 1.68
    ratios.sort()
    med = ratios[len(ratios) // 2]
    return round(min(1.85, max(1.52, med)), 2)


def _probe_source_block_style(
    page: pymupdf.Page,
    blk: Block,
    page_default_lh: float,
) -> _SourceBlockStyle:
    """Probe exact dominant font size, RGB color, boldness, line-height, and indent from source PDF."""
    assert blk.bbox is not None
    clip = pymupdf.Rect(
        blk.bbox[0] - 2.0,
        blk.bbox[1] - 2.0,
        blk.bbox[2] + 2.0,
        blk.bbox[3] + 2.0,
    )
    size_counts: dict[float, int] = {}
    color_counts: dict[str, int] = {}
    bold_chars = 0
    total_chars = 0
    line_ys: list[float] = []
    line_x0s: list[float] = []
    first_raw_text = ""

    for pb in page.get_text("dict", clip=clip).get("blocks", []):
        if pb.get("type") != 0:
            continue
        for ln in pb.get("lines", []):
            ln_text = "".join(str(sp.get("text", "")) for sp in ln.get("spans", []))
            if not ln_text.strip():
                continue
            if not first_raw_text:
                first_raw_text = ln_text
            line_ys.append(float(ln["bbox"][1]))
            line_x0s.append(float(ln["bbox"][0]))
            for sp in ln.get("spans", []):
                txt = str(sp.get("text", "")).strip()
                if not txt:
                    continue
                n = len(txt)
                total_chars += n
                fs_key = round(float(sp.get("size", 10.0)), 1)
                size_counts[fs_key] = size_counts.get(fs_key, 0) + n
                c_int = int(sp.get("color", 0))
                c_hex = f"#{c_int:06x}"
                color_counts[c_hex] = color_counts.get(c_hex, 0) + n
                fname = str(sp.get("font", "")).lower()
                flags = int(sp.get("flags", 0))
                if (flags & 16) or any(k in fname for k in ("bold", "heavy", "black")):
                    bold_chars += n

    dom_fs = (
        max(size_counts.items(), key=lambda kv: kv[1])[0]
        if size_counts
        else float(blk.style_meta.font_size or 9.8)
    )
    dom_color = (
        max(color_counts.items(), key=lambda kv: kv[1])[0]
        if color_counts
        else (blk.style_meta.text_color or "#000000")
    )
    is_bold = (bold_chars > total_chars * 0.5) if total_chars > 0 else bool(blk.style_meta.is_bold)

    # Measure native line-height inside this specific block when >= 2 lines
    steps = [
        line_ys[i] - line_ys[i - 1]
        for i in range(1, len(line_ys))
        if 7.0 < (line_ys[i] - line_ys[i - 1]) < 30.0
    ]
    if steps and dom_fs > 0:
        steps.sort()
        med_step = steps[len(steps) // 2]
        measured_lh = round(min(1.88, max(1.50, med_step / dom_fs)), 2)
    else:
        measured_lh = page_default_lh

    # Detect authentic source first-line paragraph indent (leading space or shifted x0 on line 0)
    src_stripped = blk.source_text.strip()
    bullet_ch = ""
    if src_stripped and src_stripped[0] in ("●", "★", "※", "•"):
        bullet_ch = "●" if src_stripped[0] == "•" else src_stripped[0]

    has_indent = False
    if (
        not bullet_ch
        and len(line_ys) >= 2
        and not src_stripped.startswith(("■", "【", "《"))
        and (
            first_raw_text.startswith((" ", "\u3000"))
            or (len(line_x0s) >= 2 and (line_x0s[0] - min(line_x0s[1:])) >= dom_fs * 0.7)
        )
    ):
        has_indent = True

    return _SourceBlockStyle(
        font_size=dom_fs,
        text_color=dom_color,
        is_bold=is_bold,
        line_height=measured_lh,
        has_first_line_indent=has_indent,
        source_starts_with_bullet=bullet_ch,
        color_counts=color_counts,
    )


def _build_overlay_css(
    reg_font_filename: str | None,
    bold_font_filename: str | None,
    fontsize: float,
    lineheight: float,
    align: str = "left",
    is_bold: bool = False,
    color: str = "#000000",
    font_family_alias: str = "BFCJK",
    text_indent_em: float = 0.0,
) -> str:
    faces: list[str] = []
    if reg_font_filename:
        faces.append(
            f'@font-face {{ font-family: "{font_family_alias}"; src: url("{reg_font_filename}"); font-weight: normal; }}'
        )
    if bold_font_filename and bold_font_filename != reg_font_filename:
        faces.append(
            f'@font-face {{ font-family: "{font_family_alias}"; src: url("{bold_font_filename}"); font-weight: bold; }}'
        )
    family = (
        f'"{font_family_alias}", "STSong", "SimSun", "Microsoft YaHei", serif'
        if reg_font_filename
        else "serif"
    )
    weight = "bold" if is_bold else "normal"
    indent_css = f"text-indent: {text_indent_em:.2f}em; " if text_indent_em > 0 else ""
    return (
        "\n".join(faces)
        + "\n"
        + f"body {{ font-family: {family}; font-size: {fontsize:.2f}pt; "
        f"line-height: {lineheight:.2f}; font-weight: {weight}; color: {color}; "
        f"text-align: {align}; {indent_css}margin: 0; padding: 0; "
        f"word-break: normal; overflow-wrap: break-word; }}\n"
        "p.seg { margin: 0 0 4.2pt 0; padding: 0; }\n"
        "p.seg:last-child { margin-bottom: 0; }\n"
        "table.hang { width: 100%; border-collapse: collapse; margin: 0 0 3.8pt 0; padding: 0; }\n"
        "table.hang:last-child { margin-bottom: 0; }\n"
        "table.hang td { padding: 0; vertical-align: top; }\n"
        "table.hang td.b { width: 1.45em; white-space: nowrap; text-indent: 0; }\n"
        "table.hang td.c { text-align: justify; text-indent: 0; }\n"
    )


def _measure_story_fit(
    rect: pymupdf.Rect,
    html_text: str,
    css: str,
    archive: pymupdf.Archive | None,
) -> tuple[bool, float, float, float]:
    """Measure exact HarfBuzz CJK layout fit via pymupdf.Story.place().

    Returns ``(fits, overflow_ratio, filled_x1, filled_y1)``.
    """
    story = pymupdf.Story(html=html_text, user_css=css, archive=archive)
    more, filled = story.place(rect)
    filled_x1 = float(filled[2])
    filled_y1 = float(filled[3])
    needed_h = max(1.0, filled_y1 - float(rect.y0))
    avail_h = max(1.0, float(rect.height))
    fits = (more == 0) and (filled_y1 <= float(rect.y1) + 0.5)
    if fits:
        return True, 1.0, filled_x1, filled_y1
    tall_rect = pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + max(1000.0, avail_h * 10.0))
    story2 = pymupdf.Story(html=html_text, user_css=css, archive=archive)
    _more2, full_filled = story2.place(tall_rect)
    full_h = max(needed_h, float(full_filled[3]) - float(rect.y0))
    return False, round(max(1.1, full_h / avail_h), 2), float(full_filled[2]), float(full_filled[3])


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


def _is_toc_block(restored_text: str) -> tuple[bool, str, int | None]:
    """Check if a block is a dot-leader Table of Contents row and return (is_toc, title, page_num)."""
    m = TOC_LINE_RE.match(restored_text.strip())
    if m and "\n" not in restored_text.strip():
        return True, m.group(1).strip(), int(m.group(2))
    return False, restored_text, None


def _format_inline_html(
    text: str,
    src_style: _SourceBlockStyle,
    *,
    is_cover_title: bool = False,
) -> tuple[str, str]:
    """Convert translated block text to refined HTML preserving hanging indents & mixed inline colors.

    Returns ``(html_fragment, resolved_base_color)``.
    """
    palette = src_style.color_counts
    base_color = src_style.text_color or "#000000"

    # 1. Mixed-color Page-1 title banner (#1f497d steel blue + #ff0000 【准备号】)
    if is_cover_title and "#1f497d" in palette and "#ff0000" in palette and "【" in text:
        idx = text.rfind("【")
        main_part = text[:idx].strip()
        badge_part = text[idx:].strip()
        if "～" in main_part:
            lead, rest = main_part.split("～", 1)
            html_out = (
                f'<span style="font-size:14.2pt;color:#1f497d;">{html.escape(lead)}</span>'
                f'<span style="font-size:11.2pt;color:#1f497d;">～{html.escape(rest)}</span>'
                f'<span style="font-size:13.2pt;color:#ff0000;">{html.escape(badge_part)}</span>'
            )
        else:
            html_out = (
                f'<span style="color:#1f497d;">{html.escape(main_part)}</span>'
                f'<span style="color:#ff0000;">{html.escape(badge_part)}</span>'
            )
        return html_out, "#1f497d"

    # 2. Mixed-color URL block (#000000 labels + #0000ff underlined URLs)
    if "#0000ff" in palette and "#000000" in palette and URL_TOKEN_RE.search(text):
        parts: list[str] = []
        for raw_ln in text.split("\n"):
            escaped_ln = html.escape(raw_ln)
            colored_ln = URL_TOKEN_RE.sub(
                r'<span style="color:#0000ff;text-decoration:underline;">\1</span>',
                escaped_ln,
            )
            parts.append(colored_ln)
        return "<br/>".join(parts), "#000000"

    # 3. Mixed-color prose + purple ★...★ callout (#000000 + #660066)
    if "#660066" in palette and "#000000" in palette and "\n★" in text:
        top_part, purple_part = text.split("\n★", 1)
        html_out = (
            f'<p class="seg" style="color:#000000;">{html.escape(top_part).replace(chr(10), "<br/>")}</p>'
            f'<p class="seg" style="color:#660066;font-size:8.8pt;margin-top:6pt;">★'
            f'{html.escape(purple_part).replace(chr(10), "<br/>")}</p>'
        )
        return html_out, "#000000"

    # 4. Split merged inline bullets (e.g., Page 1 multi-★ block) & render hanging-indent tables
    # Exclude framed star banners like '★ 字迹要写得大而清晰 ★' (both start & end with ★)
    norm_text = text.strip()
    is_star_banner = norm_text.startswith("★") and norm_text.endswith("★") and "\n" not in norm_text
    if not is_star_banner and (src_style.source_starts_with_bullet or BULLET_START_RE.match(norm_text)):
        # Split inline ★ / ● items that follow closing sentence punctuation
        raw_items = re.split(r"(?<=[。！？）])\s*(?=[★●])", norm_text)
        # If there are explicit newlines starting with bullets, split on those too
        items: list[str] = []
        for chunk in raw_items:
            for sub in re.split(r"\n(?=[●•・★※])", chunk):
                s = sub.strip()
                if s:
                    items.append(s)

        if all(BULLET_START_RE.match(it) for it in items):
            rows_html: list[str] = []
            for it in items:
                m_b = BULLET_START_RE.match(it)
                assert m_b is not None
                bul_ch = "●" if m_b.group(1) in ("•", "・") else m_b.group(1)
                body_str = m_b.group(2).strip()
                # Preserve exact mixed-color red accents inside bullet items
                if "#ff0000" in palette and "#000000" in palette:
                    if bul_ch == "※":
                        body_html = f'<span style="color:#ff0000;">{html.escape(body_str)}</span>'
                        base_color = "#000000"
                    elif "请务必" in body_str:
                        pos = body_str.rfind("请务必")
                        body_html = (
                            html.escape(body_str[:pos])
                            + f'<span style="color:#ff0000;">{html.escape(body_str[pos:])}</span>'
                        )
                        base_color = "#000000"
                    else:
                        body_html = html.escape(body_str)
                else:
                    body_html = html.escape(body_str)
                body_html = body_html.replace("\n", "<br/>")
                rows_html.append(
                    f'<table class="hang"><tr><td class="b">{html.escape(bul_ch)}</td>'
                    f'<td class="c">{body_html}</td></tr></table>'
                )
            return "".join(rows_html), base_color

    # 5. Standard paragraph/heading block (preserve line breaks cleanly)
    escaped = html.escape(norm_text).replace("\n", "<br/>")
    return escaped, base_color


def _has_barrier_between(
    barriers: list[pymupdf.Rect],
    x0: float,
    x1: float,
    y_top: float,
    y_bot: float,
) -> bool:
    """Return True if any image or horizontal drawing border cuts across column [x0, x1] between y_top and y_bot."""
    if y_bot <= y_top + 1.0:
        return False
    band = pymupdf.Rect(x0, y_top, x1, y_bot)
    return any(bar.intersects(band) for bar in barriers)


def _next_barrier_y(
    barriers: list[pymupdf.Rect],
    x0: float,
    x1: float,
    y_start: float,
    page_bottom_limit: float,
) -> float:
    """Return the lowest safe y1 before hitting any image/border barrier below y_start in column [x0, x1]."""
    limit = page_bottom_limit
    for bar in barriers:
        if bar.y0 >= y_start - 1.0 and not (bar.x1 <= x0 + 2.0 or bar.x0 >= x1 - 2.0):
            limit = min(limit, float(bar.y0) - 2.0)
    return limit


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
        localize_header: bool | None = None,
        localize_footer: bool | None = None,
        header_title: str | None = None,
        footer_notice: str | None = None,
        add_front_matter: bool = False,
        add_bookmarks: bool = True,
        marginal_notes: dict[int, list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Rebuild layout-preserving Chinese PDF with pixel-faithful typography.

        When ``publish_edition=True``:
        - Preserves the exact original single-page structure (no front matter unless explicitly requested).
        - Keeps original footer & copyright notice untouched (no footer dividing line) unless ``localize_footer=True``.
        - Localizes only the top running header text in matching size/color with no synthetic rule.
        - Auto-matches source Serif (Songti: STSong + STZhongsong) vs Sans font family.
        - Measures native font size, RGB color, mixed inline color spans, and generous line-height directly from source PDF.
        - Compacts consecutive paragraph gaps cleanly within contiguous column runs and renders pixel-aligned hanging indents.
        - Draws crisp vector dotted leaders + clickable internal links on TOC rows and embeds 2-level clickable PDF bookmarks.
        """
        source_pdf = Path(book_ir.source_path)
        if not source_pdf.exists():
            raise FileNotFoundError(f"Source PDF not found: {source_pdf}")

        if publish_edition:
            if localize_header is None:
                localize_header = True
            if localize_footer is None:
                localize_footer = False
            add_bookmarks = True
        else:
            if localize_header is None:
                localize_header = localize_chrome
            if localize_footer is None:
                localize_footer = localize_chrome

        output_path.parent.mkdir(parents=True, exist_ok=True)
        doc = pymupdf.open(str(source_pdf))
        total_body_pages = len(doc)
        first_page_w = float(doc[0].rect.width) if total_body_pages else 595.28
        first_page_h = float(doc[0].rect.height) if total_body_pages else 841.89

        # Auto-match Serif (Songti) vs Sans-Serif font pair to the source PDF's native typography
        archive: pymupdf.Archive | None = None
        reg_filename: str | None = None
        bold_filename: str | None = None
        hdr_filename: str | None = None
        toc_font_reg: pymupdf.Font | None = None
        toc_font_bold: pymupdf.Font | None = None
        source_is_serif = _detect_source_is_serif(doc) if publish_edition else False

        if publish_edition:
            reg_match, bold_match = (
                self.font_registry.cjk_overlay_serif_pair()
                if source_is_serif
                else self.font_registry.cjk_overlay_pair()
            )
            if reg_match is not None:
                archive = pymupdf.Archive()
                reg_filename = reg_match.path.name
                archive.add(reg_match.path.read_bytes(), reg_filename)
                toc_font_reg = pymupdf.Font(fontfile=str(reg_match.path))
                if bold_match is not None and bold_match.path != reg_match.path:
                    bold_filename = bold_match.path.name
                    archive.add(bold_match.path.read_bytes(), bold_filename)
                    toc_font_bold = pymupdf.Font(fontfile=str(bold_match.path))
                else:
                    bold_filename = reg_filename
                    toc_font_bold = toc_font_reg
                # Match subtle Gothic running header if available
                sans_match = self.font_registry.cjk_overlay_sans()
                if sans_match is not None and sans_match.path.name not in (
                    reg_filename,
                    bold_filename,
                ):
                    hdr_filename = sans_match.path.name
                    archive.add(sans_match.path.read_bytes(), hdr_filename)
                else:
                    hdr_filename = reg_filename
        else:
            font_match = self.font_registry.cjk_overlay_sans() or self.font_registry.cjk_sans()
            if font_match is not None:
                reg_filename = font_match.path.name
                bold_filename = reg_filename
                hdr_filename = reg_filename
                archive = pymupdf.Archive(font_match.path.read_bytes(), reg_filename)
                toc_font_reg = pymupdf.Font(fontfile=str(font_match.path))
                toc_font_bold = toc_font_reg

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

        # Clean concise running header matching original style (no bracketed edition tags if long)
        if header_title is not None:
            running_header_text = header_title.strip()
        else:
            raw_hdr = (book_ir.title_zh or book_ir.title).strip()
            running_header_text = re.sub(r"\s*【准备号】$", "", raw_hdr).replace("——", "～")
        running_footer_text = (
            footer_notice
            or "中文图解译本仅供学习交流，严禁未经授权转载、翻印或复制"
        )

        try:
            for p_idx in range(total_body_pages):
                p_num = p_idx + 1
                page = doc[p_idx]
                pw, ph = float(page.rect.width), float(page.rect.height)
                raw_page_blocks = sorted(
                    blocks_by_page.get(p_num, []),
                    key=lambda b: (b.bbox[1] if b.bbox else 0.0, b.bbox[0] if b.bbox else 0.0),
                )

                # Separate footer copyright blocks (y >= 91.2% of page height)
                # When localize_footer=False (default in publish_edition), leave them 100% untouched!
                footer_threshold_y = ph * 0.912
                footer_blocks = [
                    b for b in raw_page_blocks if b.bbox and b.bbox[1] >= footer_threshold_y
                ]
                page_blocks = [
                    b for b in raw_page_blocks if not (b.bbox and b.bbox[1] >= footer_threshold_y)
                ]

                # Step 0: Measure native source typography & hard layout barriers BEFORE redaction
                page_default_lh = _probe_page_body_line_height(page)
                block_styles: dict[str, _SourceBlockStyle] = {
                    blk.block_id: _probe_source_block_style(page, blk, page_default_lh)
                    for blk in page_blocks
                }

                # Hard barriers: images + true frame/box rectangles (height >= 20pt).
                # Explicitly ignore thin 0.24pt-2pt text underlines inside paragraphs!
                barriers: list[pymupdf.Rect] = []
                for img_info in page.get_images(full=True):
                    for r in page.get_image_rects(int(img_info[0])):
                        if r.width > 12.0 and r.height > 12.0:
                            barriers.append(r)
                for drw in page.get_drawings():
                    dr = drw.get("rect")
                    if dr is not None:
                        r = pymupdf.Rect(dr)
                        if r.width > 60.0 and r.height >= 20.0:
                            barriers.append(pymupdf.Rect(r.x0, r.y0 - 1.0, r.x1, r.y0 + 1.0))
                            barriers.append(pymupdf.Rect(r.x0, r.y1 - 1.0, r.x1, r.y1 + 1.0))

                # Step 1: Redact ONLY body blocks (+ optional header/footer bands)
                for blk in page_blocks:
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
                header_rect = pymupdf.Rect(100.0, 36.0, pw - 100.0, 56.0)
                if localize_header and p_num >= 2:
                    body_y_min = min((b.bbox[1] for b in page_blocks if b.bbox), default=ph)
                    if body_y_min > header_rect.y1 + 2.0 and page.get_text("text", clip=header_rect).strip():
                        page.add_redact_annot(header_rect, fill=(1.0, 1.0, 1.0))
                        has_chrome_header = True

                if localize_footer:
                    for blk in footer_blocks:
                        assert blk.bbox is not None
                        page.add_redact_annot(
                            pymupdf.Rect(
                                blk.bbox[0] - 1.5,
                                blk.bbox[1] - 1.5,
                                blk.bbox[2] + 1.5,
                                blk.bbox[3] + 1.5,
                            ),
                            fill=(1.0, 1.0, 1.0),
                        )
                    body_y_max = max((b.bbox[3] for b in page_blocks if b.bbox), default=0.0)
                    ftr_y0 = max(footer_threshold_y, min(ph - 62.0, body_y_max + 2.0))
                    footer_band = pymupdf.Rect(24.0, ftr_y0, pw - 24.0, ph - 10.0)
                    if footer_blocks or page.get_text("text", clip=footer_band).strip():
                        page.add_redact_annot(footer_band, fill=(1.0, 1.0, 1.0))
                        has_chrome_footer = True

                if page_blocks or has_chrome_header or has_chrome_footer:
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

                # Step 3: Draw pixel-faithful running header (exact original size/color, NO hairline rule!)
                if localize_header and has_chrome_header and running_header_text:
                    hdr_css = _build_overlay_css(
                        hdr_filename,
                        hdr_filename,
                        fontsize=7.9,
                        lineheight=1.2,
                        align="center",
                        is_bold=False,
                        color="#000000",
                        font_family_alias="BFHDR",
                    )
                    page.insert_htmlbox(
                        pymupdf.Rect(80.0, 41.0, pw - 80.0, 55.0),
                        html.escape(running_header_text),
                        css=hdr_css,
                        scale_low=0.85,
                        archive=archive,
                    )

                if localize_footer and has_chrome_footer:
                    line_y = max(ph - 72.0, ph * 0.914)
                    pg_css = _build_overlay_css(
                        reg_filename,
                        bold_filename,
                        fontsize=8.2,
                        lineheight=1.2,
                        align="left",
                        is_bold=True,
                        color="#000000",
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
                        fontsize=7.2,
                        lineheight=1.2,
                        align="right",
                        is_bold=False,
                        color="#666666",
                    )
                    page.insert_htmlbox(
                        pymupdf.Rect(142.0, line_y + 5.0, pw - 54.0, line_y + 24.0),
                        html.escape(running_footer_text),
                        css=ft_css,
                        scale_low=0.75,
                        archive=archive,
                    )

                # Step 4: Overlay translated Chinese blocks with native typography + compact contiguous flow
                toc_right_x = pw - 56.5  # Exact source TOC right edge (~538.7pt on A4)
                rendered_history: list[tuple[Block, tuple[float, float, float, float], float]] = []

                for blk_idx, blk in enumerate(page_blocks):
                    assert blk.bbox is not None
                    src_style = block_styles[blk.block_id]
                    restored = AnchorProtector.restore(
                        blk.translation.effective_zh.strip(), blk.anchors
                    ).translate(CJK_OVERLAY_CHAR_NORM)

                    is_toc_row, toc_title, toc_target_pg = _is_toc_block(restored)

                    # ---- Special high-craft Vector Dotted-Leader TOC Row ----
                    if is_toc_row and publish_edition and toc_target_pg is not None:
                        is_chap_row = toc_title.startswith("【")
                        toc_fs = 10.6 if is_chap_row else 10.2
                        toc_bold = is_chap_row
                        # Give clean spacing after leading ■ marker matching original Japanese TOC
                        disp_toc_title = re.sub(r"^■\s*", "■  ", toc_title)
                        row_y0 = blk.bbox[1] - 1.5
                        row_y1 = blk.bbox[3] + 4.0
                        num_w = 24.0
                        max_title_w = (toc_right_x - num_w - 6.0) - blk.bbox[0]
                        title_rect = pymupdf.Rect(
                            blk.bbox[0], row_y0, toc_right_x - num_w - 4.0, row_y1
                        )
                        num_rect = pymupdf.Rect(
                            toc_right_x - num_w, row_y0, toc_right_x, row_y1
                        )
                        full_link_rect = pymupdf.Rect(blk.bbox[0], row_y0, toc_right_x, row_y1)

                        # Fit title cleanly on 1 line & compute exact 0.1pt glyph width for dotted leader
                        chosen_t_fs = toc_fs
                        meas_font = toc_font_bold if toc_bold else toc_font_reg
                        title_html = html.escape(disp_toc_title).replace("  ", "&nbsp;&nbsp;")
                        while chosen_t_fs >= 7.5:
                            if meas_font is not None:
                                tw = float(meas_font.text_length(disp_toc_title, fontsize=chosen_t_fs))
                                if tw <= max_title_w:
                                    break
                            else:
                                t_css = _build_overlay_css(
                                    reg_filename,
                                    bold_filename,
                                    chosen_t_fs,
                                    1.15,
                                    align="left",
                                    is_bold=toc_bold,
                                    color="#000000",
                                )
                                ok, _ratio, _fx1, fy1 = _measure_story_fit(
                                    title_rect, title_html, t_css, archive
                                )
                                if ok and (fy1 - row_y0) <= chosen_t_fs * 1.55:
                                    break
                            chosen_t_fs = round(chosen_t_fs - 0.3, 2)

                        exact_title_w = (
                            float(meas_font.text_length(disp_toc_title, fontsize=chosen_t_fs))
                            if meas_font is not None
                            else max_title_w * 0.7
                        )
                        title_x1 = blk.bbox[0] + exact_title_w

                        t_css = _build_overlay_css(
                            reg_filename,
                            bold_filename,
                            chosen_t_fs,
                            1.15,
                            align="left",
                            is_bold=toc_bold,
                            color="#000000",
                        )
                        page.insert_htmlbox(
                            title_rect, title_html, css=t_css, scale_low=0.85, archive=archive
                        )

                        p_css = _build_overlay_css(
                            reg_filename,
                            bold_filename,
                            toc_fs,
                            1.15,
                            align="right",
                            is_bold=False,
                            color="#000000",
                        )
                        page.insert_htmlbox(
                            num_rect, str(toc_target_pg), css=p_css, scale_low=0.9, archive=archive
                        )

                        # Draw crisp full-span vector dotted leader right on baseline from title end to page number
                        num_str_w = (
                            float(toc_font_reg.text_length(str(toc_target_pg), fontsize=toc_fs))
                            if toc_font_reg is not None
                            else len(str(toc_target_pg)) * (toc_fs * 0.56)
                        )
                        dot_x0 = title_x1 + 5.5
                        dot_x1 = toc_right_x - num_str_w - 5.5
                        dot_y = row_y0 + toc_fs * 0.96
                        if dot_x1 - dot_x0 >= 6.0:
                            page.draw_line(
                                (dot_x0, dot_y),
                                (dot_x1, dot_y),
                                color=(0.20, 0.20, 0.20),
                                width=0.82,
                                dashes="[0.85 2.55] 0",
                                lineCap=1,
                            )

                        if 1 <= toc_target_pg <= total_body_pages:
                            toc_links_to_add.append((p_idx, full_link_rect, toc_target_pg - 1))

                        overlaid_blocks += 1
                        rendered_history.append((blk, blk.bbox, row_y1))
                        continue

                    # ---- Regular Body / Heading / Bullet / Note Block ----
                    is_cover_title = p_num == 1 and blk.bbox[1] < 115.0 and blk.bbox[0] > 80.0
                    is_centered = (
                        is_cover_title
                        or (
                            blk.style_meta.column_index == 0
                            and blk.bbox[0] > 75.0
                            and (
                                blk.kind == BlockKind.HEADING
                                or blk.bbox[1] < 105.0
                                or bool(CHAPTER_BANNER_RE.match(restored.strip()))
                            )
                        )
                    )
                    is_section_anchor = (
                        is_centered
                        or restored.startswith(("■", "【", "《"))
                        or blk.kind == BlockKind.HEADING
                    )

                    # Compute compact contiguous vertical flow coordinate (closing giant Chinese-shorter dead air!)
                    eff_y0 = blk.bbox[1] - 1.0
                    orig_h = max(12.0, blk.bbox[3] - blk.bbox[1])
                    # Add CSS trailing line-height leading allowance so full native line-height fits cleanly
                    trailing_lead_pad = max(4.0, src_style.font_size * 0.72) if publish_edition else 3.0
                    eff_y1 = blk.bbox[3] + trailing_lead_pad

                    if publish_edition and not is_section_anchor:
                        # Find closest preceding rendered block in same column with NO barrier in blk's own column
                        best_prev: tuple[Block, tuple[float, float, float, float], float] | None = None
                        for prev_b, prev_orig, prev_act_y1 in reversed(rendered_history):
                            ov_x = min(blk.bbox[2], prev_orig[2]) - max(blk.bbox[0], prev_orig[0])
                            min_w = min(blk.bbox[2] - blk.bbox[0], prev_orig[2] - prev_orig[0])
                            left_diff = abs(blk.bbox[0] - prev_orig[0])
                            if ov_x < max(20.0, min_w * 0.42) or left_diff > 24.0:
                                continue
                            orig_gap = blk.bbox[1] - prev_orig[3]
                            if orig_gap < -4.0 or orig_gap > 44.0:
                                break
                            # Check barrier ONLY within the current block's own horizontal column span
                            if _has_barrier_between(
                                barriers,
                                blk.bbox[0],
                                blk.bbox[2],
                                prev_orig[3] - 1.0,
                                blk.bbox[1] + 1.0,
                            ):
                                break
                            best_prev = (prev_b, prev_orig, prev_act_y1)
                            break

                        if best_prev is not None:
                            prev_b, prev_orig, prev_act_y1 = best_prev
                            orig_gap = blk.bbox[1] - prev_orig[3]
                            prev_zh = prev_b.translation.effective_zh.strip()
                            prev_is_heading = (
                                prev_b.kind == BlockKind.HEADING
                                or prev_zh.startswith(("■", "《", "【"))
                            )
                            is_bullet_pair = bool(
                                src_style.source_starts_with_bullet
                                or BULLET_START_RE.match(restored)
                            ) and bool(BULLET_START_RE.match(prev_zh))

                            if prev_is_heading:
                                target_gap = 5.0
                            elif is_bullet_pair or orig_gap <= 11.0:
                                target_gap = 4.0
                            elif orig_gap <= 28.0:
                                target_gap = 8.5
                            else:
                                target_gap = 11.5

                            pulled_y0 = prev_act_y1 + target_gap
                            # Hard anti-collision guard: never pull blk into ANY horizontally overlapping
                            # already-rendered block (prevents wide blocks from colliding with side columns)
                            for _ob, _oorig, _oact_y1 in rendered_history:
                                if min(blk.bbox[2], _oorig[2]) - max(blk.bbox[0], _oorig[0]) > 4.0:
                                    pulled_y0 = max(pulled_y0, _oact_y1 + 4.0)
                            if pulled_y0 < eff_y0:
                                eff_y0 = pulled_y0

                        # Clamp eff_y1 safely above the next real barrier (image/frame/heading) in this column
                        next_limit = _next_barrier_y(
                            barriers,
                            blk.bbox[0],
                            blk.bbox[2],
                            eff_y0 + 10.0,
                            footer_threshold_y - 4.0,
                        )
                        for nxt in page_blocks[blk_idx + 1 :]:
                            if nxt.bbox and (
                                min(blk.bbox[2], nxt.bbox[2]) - max(blk.bbox[0], nxt.bbox[0])
                            ) > 20.0:
                                nxt_zh = nxt.translation.effective_zh.strip()
                                if nxt_zh.startswith(("■", "【", "《")) or nxt.kind == BlockKind.HEADING:
                                    next_limit = min(next_limit, nxt.bbox[1] - 4.0)
                                    break
                        eff_y1 = min(
                            next_limit,
                            max(blk.bbox[3] + trailing_lead_pad, eff_y0 + orig_h + trailing_lead_pad),
                        )

                    if is_cover_title:
                        # Center cleanly inside the full width of the original Page 1 title box
                        rect = pymupdf.Rect(
                            min(blk.bbox[0], 62.0),
                            eff_y0 - 2.0,
                            max(blk.bbox[2] + 2.0, pw - 62.0),
                            eff_y1 + 3.0,
                        )
                    else:
                        rect = pymupdf.Rect(blk.bbox[0], eff_y0, blk.bbox[2] + 2.0, eff_y1)

                    html_text, resolved_color = _format_inline_html(
                        restored, src_style, is_cover_title=is_cover_title
                    )
                    orig_fs = src_style.font_size if publish_edition else float(blk.style_meta.font_size or 10.0)
                    # Subtle Medium Songti ONLY on major topic/chapter headings or authentically bold source spans
                    is_bold = (
                        src_style.is_bold
                        or (
                            publish_edition
                            and (
                                (restored.startswith("■") and orig_fs >= 11.2)
                                or bool(CHAPTER_BANNER_RE.match(restored.strip()))
                                or (blk.kind == BlockKind.HEADING and orig_fs >= 11.5)
                            )
                        )
                    )
                    is_bullet_table = '<table class="hang">' in html_text
                    align = (
                        "center"
                        if is_centered
                        else (
                            "justify"
                            if blk.kind == BlockKind.PARAGRAPH and not is_bullet_table and "\n" not in restored
                            else "left"
                        )
                    )
                    indent_em = (
                        2.0
                        if (publish_edition and src_style.has_first_line_indent and not is_bullet_table and not is_centered)
                        else 0.0
                    )

                    # Build generous line-height ladder anchored at the source block's true line-height
                    base_lh = src_style.line_height if publish_edition else 1.38
                    if publish_edition:
                        lh_candidates = []
                        for cand in (
                            base_lh,
                            round(max(1.52, base_lh - 0.10), 2),
                            1.44,
                            1.32,
                            1.18,
                        ):
                            if cand not in lh_candidates:
                                lh_candidates.append(cand)
                    else:
                        lh_candidates = [1.38, 1.26, 1.15]

                    chosen_fs = orig_fs
                    chosen_lh = lh_candidates[0]
                    fitted = False
                    overflow_ratio = 1.0
                    actual_y1 = rect.y1

                    # Tier 1: Generous native line-height, gently stepping down only if needed
                    for lh in lh_candidates:
                        css = _build_overlay_css(
                            reg_filename,
                            bold_filename,
                            orig_fs,
                            lh,
                            align=align,
                            is_bold=is_bold,
                            color=resolved_color,
                            text_indent_em=indent_em,
                        )
                        ok, ratio, _fx1, fy1 = _measure_story_fit(rect, html_text, css, archive)
                        overflow_ratio = ratio
                        if ok:
                            chosen_fs = orig_fs
                            chosen_lh = lh
                            actual_y1 = fy1
                            fitted = True
                            if lh < lh_candidates[0]:
                                tier1_adjusted += 1
                            break

                    # Tier 2: Shrink font size gently by 0.4pt down to MIN_FONT_SIZE_PT
                    if not fitted:
                        chosen_lh = lh_candidates[-1]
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
                                color=resolved_color,
                                text_indent_em=indent_em,
                            )
                            ok, ratio, _fx1, fy1 = _measure_story_fit(rect, html_text, css, archive)
                            overflow_ratio = ratio
                            if ok:
                                chosen_fs = cur_fs
                                actual_y1 = fy1
                                fitted = True
                                tier2_shrunk += 1
                                break
                            fs -= FONT_SHRINK_STEP_PT

                    # Tier 3: Still overflows -> log LayoutOverflowWarning and render scaled fit cleanly
                    if not fitted:
                        chosen_fs = min(orig_fs, MIN_FONT_SIZE_PT)
                        chosen_lh = lh_candidates[-1]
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
                            text_indent_em=indent_em,
                        )
                        page.insert_htmlbox(
                            rect, html_text, css=css_final, scale_low=0.35, archive=archive
                        )
                        actual_y1 = rect.y1
                    else:
                        css_final = _build_overlay_css(
                            reg_filename,
                            bold_filename,
                            chosen_fs,
                            chosen_lh,
                            align=align,
                            is_bold=is_bold,
                            color=resolved_color,
                            text_indent_em=indent_em,
                        )
                        page.insert_htmlbox(
                            rect, html_text, css=css_final, scale_low=1, archive=archive
                        )

                    overlaid_blocks += 1
                    # Trim unused CSS trailing half-leading so visual bottom ink matches tight paragraph rhythm
                    visual_y1 = max(
                        rect.y0 + chosen_fs,
                        actual_y1 - max(0.0, (chosen_lh - 1.0) * chosen_fs * 0.45),
                    )
                    rendered_history.append((blk, blk.bbox, visual_y1))

                # Step 4.5: Optional subtle PDF marginal notes for untranslated dense graphic regions
                if marginal_notes and p_num in marginal_notes:
                    for note in marginal_notes[p_num]:
                        n_rect = pymupdf.Rect(*note["bbox"])
                        n_color = str(note.get("color_hex", "#333333"))
                        n_fs = float(note.get("font_size", 7.8))
                        n_text = str(note["text"]).strip().translate(CJK_OVERLAY_CHAR_NORM)
                        if not n_text:
                            continue
                        n_css = _build_overlay_css(
                            reg_filename,
                            bold_filename,
                            fontsize=n_fs,
                            lineheight=1.42,
                            align=str(note.get("align", "left")),
                            is_bold=False,
                            color=n_color,
                        )
                        page.insert_htmlbox(
                            n_rect,
                            html.escape(n_text).replace("\n", "<br/>"),
                            css=n_css,
                            scale_low=0.7,
                            archive=archive,
                        )

            # Step 5: Optional Front Matter (disabled by default to preserve 1:1 original single-page structure)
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

            # Step 6: Insert clickable internal TOC links (adjusted for front_pages_count)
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

            final_doc.set_metadata(
                {
                    "title": book_ir.title_zh.strip() or book_ir.title,
                    "author": book_ir.author or "BookForge",
                    "subject": f"Chinese Translated Edition of {book_ir.title}",
                    "creator": f"BookForge v{__version__} (Pixel-Faithful HarfBuzz Overlay)",
                }
            )

            for p_idx in range(len(final_doc)):
                final_doc[p_idx].clean_contents(sanitize=True)
            final_doc.subset_fonts()
            final_doc.save(
                str(output_path),
                garbage=4,
                deflate=True,
                deflate_images=True,
                deflate_fonts=True,
            )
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
            "source_font_style": "serif" if source_is_serif else "sans",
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
