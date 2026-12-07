"""Publication-grade Typst reflow PDF builder, optional WeasyPrint builder, and IR-to-EPUB exporter."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

import ebooklib
import typst
from ebooklib import epub
from pypdf import PdfReader

from bookforge.parsers.anchors import AnchorProtector
from bookforge.rebuilders.epub_rebuilder import CJK_FALLBACK_CSS, EpubValidationResult
from bookforge.schemas import Block, BlockKind, BookIR
from bookforge.visual.font_registry import FontRegistry
from bookforge.workspace import load_template_text

TYPST_ESCAPE_RE = re.compile(r"([\\#\$*_<>@\[\]`~])")
HTML_INLINE_TAG_RE = re.compile(r"</?(?:em|strong|i|b|a|span|code|sup|sub|u|mark|cite|small)\b[^>]*>")
INLINE_LATEX_RE = re.compile(r"\$(?!\s*\d[\d,]*(?:\.\d+)?(?:\s|$))([^$\n]+?)\$")
CAPTION_PREFIX_RE = re.compile(r"^(?:图|表|Figure|Fig\.|Table)\s*\d", re.IGNORECASE)


def _escape_typst_prose(text: str) -> str:
    """Escape Typst markup metacharacters while formatting inline $...$ formulas cleanly."""
    parts: list[str] = []
    last = 0
    for m in INLINE_LATEX_RE.finditer(text):
        if m.start() > last:
            parts.append(TYPST_ESCAPE_RE.sub(r"\\\1", text[last : m.start()]))
        expr = TYPST_ESCAPE_RE.sub(r"\\\1", m.group(1).strip())
        parts.append(f'#text(style: "italic", font: ("DejaVu Serif", "Noto Serif SC"))[{expr}]')
        last = m.end()
    if last < len(text):
        parts.append(TYPST_ESCAPE_RE.sub(r"\\\1", text[last:]))
    return "".join(parts)


def _escape_typst_string(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _render_block_text(block: Block) -> str:
    raw = block.translation.effective_zh.strip() or block.source_text
    restored = AnchorProtector.restore(raw, block.anchors)
    return HTML_INLINE_TAG_RE.sub("", restored).strip()


def _validate_pdf_with_pypdf(pdf_path: Path) -> dict[str, Any]:
    reader = PdfReader(str(pdf_path))
    fonts: set[str] = set()
    for page in reader.pages:
        resources = page.get("/Resources")
        if resources and "/Font" in resources:
            font_dict = resources["/Font"].get_object()
            for f_ref in font_dict.values():
                f_obj = f_ref.get_object()
                base_font = f_obj.get("/BaseFont")
                if base_font:
                    fonts.add(str(base_font).lstrip("/"))
    return {
        "page_count": len(reader.pages),
        "embedded_fonts": sorted(fonts),
    }


class TypstReflowBuilder:
    """Compiles Unified BookIR into a publication-quality CJK PDF via Typst."""

    def __init__(self, font_registry: FontRegistry | None = None) -> None:
        self.font_registry = font_registry or FontRegistry()

    def render_typst_source(self, book_ir: BookIR, book_dir: Path) -> str:
        theme_src = load_template_text("typst/book_theme.typ")
        cjk_sans = self.font_registry.cjk_sans()
        cjk_serif = self.font_registry.cjk_serif()
        sans_family = cjk_sans.family if cjk_sans else "Noto Sans SC"
        serif_family = cjk_serif.family if cjk_serif else sans_family

        title_zh = book_ir.title_zh.strip() or book_ir.title
        subtitle = book_ir.title if book_ir.title_zh.strip() and book_ir.title_zh != book_ir.title else ""

        img_by_id = {img.asset_id: img for img in book_ir.images}
        img_by_caption_block = {
            img.caption_block_id: img for img in book_ir.images if img.caption_block_id
        }
        rendered_image_ids: set[str] = set()

        lines: list[str] = [
            theme_src,
            "",
            "#show: bookforge_doc.with(",
            f'  title: "{_escape_typst_string(title_zh)}",',
            f'  subtitle: "{_escape_typst_string(subtitle)}",',
            f'  author: "{_escape_typst_string(book_ir.author)}",',
            f'  cjk_font: "{_escape_typst_string(sans_family)}",',
            f'  serif_font: "{_escape_typst_string(serif_family)}",',
            ")",
            "",
            '#outline(title: [目录], indent: 1.5em)',
            "#pagebreak()",
            "",
        ]

        for ch_idx, chap in enumerate(sorted(book_ir.chapters, key=lambda c: c.order)):
            if ch_idx > 0:
                lines.append("#pagebreak()")
            chap_blocks = sorted(chap.blocks, key=lambda b: b.order)
            has_h1 = any(
                b.kind == BlockKind.HEADING and (b.style_meta.heading_level or 1) == 1
                for b in chap_blocks
            )
            if not has_h1:
                ch_heading = chap.title_zh.strip() or chap.title
                lines.append(f"= {_escape_typst_prose(ch_heading)}")
                lines.append("")

            i = 0
            while i < len(chap_blocks):
                blk = chap_blocks[i]

                # Group consecutive TABLE_CELL blocks sharing the same table_id into one Typst #table
                if blk.kind == BlockKind.TABLE_CELL and blk.style_meta.table_id:
                    tid = blk.style_meta.table_id
                    tbl_cells: list[Block] = []
                    while (
                        i < len(chap_blocks)
                        and chap_blocks[i].kind == BlockKind.TABLE_CELL
                        and chap_blocks[i].style_meta.table_id == tid
                    ):
                        tbl_cells.append(chap_blocks[i])
                        i += 1
                    lines.extend(self._emit_typst_table(tbl_cells))
                    lines.append("")
                    continue

                text = _render_block_text(blk)
                if blk.kind == BlockKind.HEADING:
                    lvl = min(4, max(1, blk.style_meta.heading_level or 1))
                    lines.append(f"{'=' * lvl} {_escape_typst_prose(text)}")
                    lines.append("")
                elif blk.kind == BlockKind.CODE_BLOCK:
                    raw_code = blk.source_text.replace("```", "'''")
                    lines.append("```text")
                    lines.append(raw_code)
                    lines.append("```")
                    lines.append("")
                elif blk.kind == BlockKind.QUOTE:
                    lines.append(f"#quote[{_escape_typst_prose(text)}]")
                    lines.append("")
                elif blk.kind == BlockKind.LIST_ITEM:
                    marker = "+" if blk.style_meta.list_ordered else "-"
                    lines.append(f"{marker} {_escape_typst_prose(text)}")
                elif blk.kind == BlockKind.FOOTNOTE:
                    lines.append(
                        f'#block(inset: (top: 4pt, bottom: 4pt, left: 8pt), '
                        f'stroke: (left: 1.5pt + luma(180)))['
                        f'#set text(size: 8.8pt, fill: luma(80)); '
                        f'注：{_escape_typst_prose(text)}]'
                    )
                    lines.append("")
                elif blk.kind == BlockKind.CAPTION:
                    asset = (
                        img_by_id.get(blk.style_meta.image_asset_id)
                        if blk.style_meta.image_asset_id
                        else img_by_caption_block.get(blk.block_id)
                    )
                    if asset is not None:
                        rel_img = asset.localized_path or asset.extracted_path
                        if (book_dir / rel_img).exists():
                            rendered_image_ids.add(asset.asset_id)
                            if CAPTION_PREFIX_RE.match(text):
                                lines.append(
                                    f'#figure(image("/{_escape_typst_string(rel_img)}", width: 78%), '
                                    f'supplement: none, numbering: none, '
                                    f'caption: figure.caption(separator: "")[{_escape_typst_prose(text)}])'
                                )
                            else:
                                lines.append(
                                    f'#figure(image("/{_escape_typst_string(rel_img)}", width: 78%), '
                                    f'caption: [{_escape_typst_prose(text)}])'
                                )
                            lines.append("")
                            i += 1
                            continue
                    lines.append(
                        f"#align(center)[#text(size: 9.2pt, fill: luma(90))[{_escape_typst_prose(text)}]]"
                    )
                    lines.append("")
                elif blk.kind != BlockKind.IMAGE_PLACEHOLDER:
                    lines.append(_escape_typst_prose(text))
                    lines.append("")

                i += 1

            # Emit any chapter images not already paired with a caption block
            for asset in book_ir.images:
                if asset.asset_id in rendered_image_ids:
                    continue
                if any(chap.page_start <= p <= chap.page_end for p in asset.pages):
                    rel_img = asset.localized_path or asset.extracted_path
                    if (book_dir / rel_img).exists():
                        rendered_image_ids.add(asset.asset_id)
                        lines.append(
                            f'#figure(image("/{_escape_typst_string(rel_img)}", width: 75%))'
                        )
                        lines.append("")

        return "\n".join(lines) + "\n"

    @staticmethod
    def _emit_typst_table(cells: list[Block]) -> list[str]:
        max_row = max((c.style_meta.table_row or 0) for c in cells)
        max_col = max((c.style_meta.table_col or 0) for c in cells)
        ncols = max(1, max_col + 1)
        grid: list[list[str]] = [["" for _ in range(ncols)] for _ in range(max_row + 1)]
        for c in cells:
            r = c.style_meta.table_row or 0
            col = c.style_meta.table_col or 0
            grid[r][col] = _render_block_text(c)

        out = [
            "#table(",
            f"  columns: ({', '.join(['1fr'] * ncols)}),",
            "  inset: 7pt,",
            "  align: left,",
            "  stroke: 0.5pt + luma(180),",
            "  fill: (_, y) => if y == 0 { rgb(\"#eef2f7\") } else { white },",
        ]
        for r_idx, row in enumerate(grid):
            formatted = []
            for cell_text in row:
                esc = _escape_typst_prose(cell_text)
                if r_idx == 0:
                    formatted.append(f"[*{esc}*]")
                else:
                    formatted.append(f"[{esc}]")
            out.append("  " + ", ".join(formatted) + ",")
        out.append(")")
        return out

    def rebuild(self, book_ir: BookIR, book_dir: Path, output_path: Path) -> dict[str, Any]:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        typ_path = output_path.with_suffix(".typ")
        typ_source = self.render_typst_source(book_ir, book_dir)
        typ_path.write_text(typ_source, encoding="utf-8")

        typst.compile(
            str(typ_path),
            output=str(output_path),
            root=str(book_dir),
            font_paths=self.font_registry.font_dirs(),
        )
        pdf_check = _validate_pdf_with_pypdf(output_path)
        return {
            "path": str(output_path),
            "typst_source": str(typ_path),
            "engine": "typst",
            "valid": pdf_check["page_count"] > 0,
            **pdf_check,
        }


class WeasyPrintReflowBuilder:
    """Optional HTML-to-PDF reflow fallback powered by WeasyPrint."""

    def rebuild(self, book_ir: BookIR, book_dir: Path, output_path: Path) -> dict[str, Any]:
        try:
            import weasyprint  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "WeasyPrint is not installed. Install optional extra with: "
                "`uv pip install 'bookforge[weasyprint]'` or use the default Typst engine (`--format pdf`)."
            ) from exc

        output_path.parent.mkdir(parents=True, exist_ok=True)
        html_parts = [
            "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'/>",
            f"<style>{CJK_FALLBACK_CSS} @page {{ size: A4; margin: 22mm; }}</style></head><body>",
            f"<h1>{html.escape(book_ir.title_zh or book_ir.title)}</h1>",
        ]
        for chap in sorted(book_ir.chapters, key=lambda c: c.order):
            for blk in sorted(chap.blocks, key=lambda b: b.order):
                txt = html.escape(_render_block_text(blk))
                if blk.kind == BlockKind.HEADING:
                    lvl = min(6, max(1, blk.style_meta.heading_level or 2))
                    html_parts.append(f"<h{lvl}>{txt}</h{lvl}>")
                elif blk.kind == BlockKind.CODE_BLOCK:
                    html_parts.append(f"<pre><code>{html.escape(blk.source_text)}</code></pre>")
                else:
                    html_parts.append(f"<p>{txt}</p>")
        html_parts.append("</body></html>")
        weasyprint.HTML(string="\n".join(html_parts), base_url=str(book_dir)).write_pdf(
            str(output_path)
        )
        pdf_check = _validate_pdf_with_pypdf(output_path)
        return {
            "path": str(output_path),
            "engine": "weasyprint",
            "valid": pdf_check["page_count"] > 0,
            **pdf_check,
        }


def build_epub_from_ir(book_ir: BookIR, book_dir: Path, output_path: Path) -> EpubValidationResult:
    """Export a clean Chinese EPUB directly from Unified BookIR (enables PDF -> EPUB reflow)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    book = epub.EpubBook()
    book.set_identifier(f"bookforge-{book_ir.book_slug}-zh")
    book.set_title(book_ir.title_zh.strip() or book_ir.title)
    book.set_language("zh-CN")
    if book_ir.author:
        book.add_author(book_ir.author)

    css_item = epub.EpubItem(
        uid="style_cjk",
        file_name="Styles/bookforge-cjk.css",
        media_type="text/css",
        content=CJK_FALLBACK_CSS.encode("utf-8"),
    )
    book.add_item(css_item)

    img_href_by_id: dict[str, str] = {}
    for asset in book_ir.images:
        rel = asset.localized_path or asset.extracted_path
        f_path = book_dir / rel
        if not f_path.exists():
            continue
        href = f"Images/{f_path.name}"
        book.add_item(
            epub.EpubImage(
                uid=asset.asset_id,
                file_name=href,
                media_type=asset.mime_type,
                content=f_path.read_bytes(),
            )
        )
        img_href_by_id[asset.asset_id] = href

    chap_items: list[epub.EpubHtml] = []
    toc_links: list[epub.Link] = []
    for chap in sorted(book_ir.chapters, key=lambda c: c.order):
        ch_title = chap.title_zh.strip() or chap.title
        body_parts: list[str] = []
        for blk in sorted(chap.blocks, key=lambda b: b.order):
            txt = html.escape(_render_block_text(blk))
            if blk.kind == BlockKind.HEADING:
                lvl = min(6, max(1, blk.style_meta.heading_level or 1))
                body_parts.append(f"<h{lvl}>{txt}</h{lvl}>")
            elif blk.kind == BlockKind.CODE_BLOCK:
                body_parts.append(f"<pre><code>{html.escape(blk.source_text)}</code></pre>")
            elif blk.kind == BlockKind.QUOTE:
                body_parts.append(f"<blockquote><p>{txt}</p></blockquote>")
            elif blk.kind == BlockKind.CAPTION:
                if blk.style_meta.image_asset_id in img_href_by_id:
                    ihref = img_href_by_id[blk.style_meta.image_asset_id]
                    body_parts.append(
                        f'<figure><img src="../{ihref}" alt="{txt}"/><figcaption>{txt}</figcaption></figure>'
                    )
                else:
                    body_parts.append(f"<p><em>{txt}</em></p>")
            elif blk.kind != BlockKind.IMAGE_PLACEHOLDER:
                body_parts.append(f"<p>{txt}</p>")

        href = f"OEBPS/{chap.chapter_id}.xhtml"
        item = epub.EpubHtml(title=ch_title, file_name=href, lang="zh-CN")
        item.add_link(href="../Styles/bookforge-cjk.css", rel="stylesheet", type="text/css")
        item.content = (
            f'<html xmlns="http://www.w3.org/1999/xhtml" lang="zh-CN">'
            f"<head><title>{html.escape(ch_title)}</title></head>"
            f"<body>{''.join(body_parts)}</body></html>"
        )
        book.add_item(item)
        chap_items.append(item)
        toc_links.append(epub.Link(href, ch_title, chap.chapter_id))

    book.toc = tuple(toc_links)
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", *chap_items]
    epub.write_epub(str(output_path), book)

    reloaded = epub.read_epub(str(output_path))
    docs = list(reloaded.get_items_of_type(ebooklib.ITEM_DOCUMENT))
    imgs = list(reloaded.get_items_of_type(ebooklib.ITEM_IMAGE))
    return EpubValidationResult(
        output_path=str(output_path),
        valid=len(docs) > 0,
        document_count=len(docs),
        image_count=len(imgs),
        toc_entries=len(toc_links),
        replaced_blocks=len(book_ir.all_blocks),
        warnings=[],
    )
