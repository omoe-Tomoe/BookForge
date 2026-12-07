"""In-place DOM-preserving EPUB rebuilder with round-trip verification."""

from __future__ import annotations

import html
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path

import ebooklib
from ebooklib import epub
from lxml import etree

from bookforge.parsers.anchors import AnchorProtector
from bookforge.parsers.epub_parser import local_tag, parse_xhtml_bytes, resolve_dom_xpath
from bookforge.schemas import Block, BookIR, ImageAsset

CJK_FALLBACK_CSS = """\
/* BookForge CJK Typography Fallback */
html, body {
  font-family: "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
               "PingFang SC", "Microsoft YaHei", "Hiragino Sans GB", sans-serif;
  line-height: 1.75;
  text-align: justify;
  word-break: normal;
  overflow-wrap: break-word;
}
h1, h2, h3, h4, h5, h6 {
  font-family: "Noto Serif CJK SC", "Noto Serif SC", "Source Han Serif SC",
               "Songti SC", "SimSun", "Microsoft YaHei", serif;
  line-height: 1.35;
}
code, pre {
  font-family: "JetBrains Mono", "DejaVu Sans Mono", "Cascadia Mono", monospace;
}
"""

XHTML_NS = "http://www.w3.org/1999/xhtml"
INLINE_ANCHOR_PLACEHOLDER_RE = re.compile(r"(\{\{[A-Z0-9_]+\}\})")


@dataclass
class EpubValidationResult:
    """Result of round-trip EPUB verification via ebooklib."""

    output_path: str
    valid: bool
    document_count: int
    image_count: int
    toc_entries: int
    replaced_blocks: int
    warnings: list[str]


def _render_translated_fragment_xml(block: Block, translated_text: str) -> etree._Element:
    """Safely restore inline HTML tags + escape prose into a valid XML wrapper node."""
    parts = INLINE_ANCHOR_PLACEHOLDER_RE.split(translated_text)
    xml_pieces: list[str] = ["<bf_root>"]
    for part in parts:
        if not part:
            continue
        if part in block.anchors:
            token = block.anchors[part]
            if part.startswith("{{INLINE") or part.startswith("{{FOOTNOTE"):
                # Stored inline markup (e.g. <em>, </em>, <code>...</code>, <sup>1</sup>)
                if token.startswith("<") and token.endswith(">"):
                    xml_pieces.append(token)
                else:
                    xml_pieces.append(html.escape(token, quote=False))
            else:
                xml_pieces.append(html.escape(token, quote=False))
        else:
            xml_pieces.append(html.escape(part, quote=False))
    xml_pieces.append("</bf_root>")
    xml_str = "".join(xml_pieces)

    parser = etree.XMLParser(recover=True)
    wrapper = etree.fromstring(xml_str.encode("utf-8"), parser=parser)
    if wrapper is None:
        # Fallback to plain escaped text if anything unexpected occurs
        fallback = etree.Element("bf_root")
        fallback.text = AnchorProtector.restore(translated_text, block.anchors)
        return fallback
    return wrapper


def _apply_namespace(elem: etree._Element, ns: str | None) -> None:
    if not ns:
        return
    for node in elem.iter():
        if isinstance(node.tag, str) and "}" not in node.tag:
            node.tag = f"{{{ns}}}{node.tag}"


def _replace_element_content(target_elem: etree._Element, block: Block, translated_text: str) -> None:
    ns: str | None = None
    if isinstance(target_elem.tag, str) and target_elem.tag.startswith("{"):
        ns = target_elem.tag[1:].split("}", 1)[0]

    wrapper = _render_translated_fragment_xml(block, translated_text)
    for child in list(target_elem):
        target_elem.remove(child)
    target_elem.text = wrapper.text
    for child in list(wrapper):
        wrapper.remove(child)
        _apply_namespace(child, ns)
        target_elem.append(child)


class EpubRebuilder:
    """Rebuilds translated Chinese EPUB by modifying XHTML DOM nodes in-place."""

    def rebuild(
        self,
        book_ir: BookIR,
        book_dir: Path,
        output_path: Path,
    ) -> EpubValidationResult:
        source_epub = Path(book_ir.source_path)
        if not source_epub.exists():
            raise FileNotFoundError(f"Original EPUB source not found: {source_epub}")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        book = epub.read_epub(str(source_epub))

        # Update language and optional Chinese title metadata (replace rather than append)
        dc_ns = ebooklib.epub.NAMESPACES["DC"]
        if dc_ns in book.metadata:
            book.metadata[dc_ns]["language"] = [("zh-CN", {})]
        else:
            book.set_language("zh-CN")
        book.language = "zh-CN"
        if book_ir.title_zh.strip():
            if dc_ns in book.metadata:
                book.metadata[dc_ns]["title"] = [(book_ir.title_zh.strip(), {})]
            else:
                book.set_title(book_ir.title_zh.strip())

        # Group blocks by source XHTML href
        blocks_by_href: dict[str, list[tuple[str, Block]]] = {}
        for block in book_ir.all_blocks:
            if not block.dom_locator or "#xpath(" not in block.dom_locator:
                continue
            href, rest = block.dom_locator.split("#xpath(", 1)
            xpath_expr = rest[:-1] if rest.endswith(")") else rest
            blocks_by_href.setdefault(posixpath.normpath(href), []).append((xpath_expr, block))

        # Add CJK fallback stylesheet
        css_href = "Styles/bookforge-cjk.css"
        css_item = epub.EpubItem(
            uid="bookforge_cjk_css",
            file_name=css_href,
            media_type="text/css",
            content=CJK_FALLBACK_CSS.encode("utf-8"),
        )
        book.add_item(css_item)

        # Substitute localized images in-place if available
        localized_by_orig: dict[str, ImageAsset] = {
            posixpath.normpath(img.original_path): img
            for img in book_ir.images
            if img.original_path and img.localized_path
        }
        for item in book.get_items():
            if not (
                item.get_type() in (ebooklib.ITEM_IMAGE, ebooklib.ITEM_COVER)
                or (getattr(item, "media_type", "") or "").startswith("image/")
            ):
                continue
            norm_name = posixpath.normpath(item.get_name())
            loc_asset = localized_by_orig.get(norm_name)
            if loc_asset and loc_asset.localized_path:
                loc_file = book_dir / loc_asset.localized_path
                if loc_file.exists():
                    item.set_content(loc_file.read_bytes())

        replaced_blocks = 0
        warnings: list[str] = []

        for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
            norm_href = posixpath.normpath(item.get_name())
            href_blocks = blocks_by_href.get(norm_href)
            if not href_blocks:
                continue

            raw_content = (
                item.content
                if isinstance(getattr(item, "content", None), bytes) and item.content.strip()
                else item.get_content()
            )
            raw_bytes = raw_content.encode("utf-8") if isinstance(raw_content, str) else raw_content
            root = parse_xhtml_bytes(raw_bytes)
            root.set("lang", "zh-CN")
            root.set("{http://www.w3.org/XML/1998/namespace}lang", "zh-CN")
            if isinstance(item, epub.EpubHtml):
                item.lang = "zh-CN"

            # Preserve existing <head><link .../> stylesheets onto ebooklib item.links
            existing_hrefs: set[str] = set()
            if isinstance(item, epub.EpubHtml):
                for existing_lnk in item.links:
                    if existing_lnk.get("href"):
                        existing_hrefs.add(existing_lnk["href"])
                for el in root.iter():
                    if isinstance(el.tag, str) and local_tag(el) == "link":
                        href_attr = el.get("href")
                        if href_attr and href_attr not in existing_hrefs:
                            item.add_link(
                                href=href_attr,
                                rel=el.get("rel", "stylesheet"),
                                type=el.get("type", "text/css"),
                            )
                            existing_hrefs.add(href_attr)

            # Inject CJK stylesheet link into <head> and register on ebooklib item
            self._inject_css_link(root, item.get_name(), css_href)
            if isinstance(item, epub.EpubHtml):
                rel_css = posixpath.relpath(css_href, posixpath.dirname(item.get_name()) or ".")
                if rel_css not in existing_hrefs:
                    item.add_link(href=rel_css, rel="stylesheet", type="text/css")

            for xpath_expr, block in href_blocks:
                translated = block.translation.effective_zh.strip()
                if not translated:
                    continue
                target_elem = resolve_dom_xpath(root, xpath_expr)
                if target_elem is None:
                    warnings.append(
                        f"Could not resolve dom_locator '{block.dom_locator}' for block '{block.block_id}'."
                    )
                    continue
                _replace_element_content(target_elem, block, translated)
                replaced_blocks += 1

            serialized = etree.tostring(
                root,
                encoding="utf-8",
                xml_declaration=True,
                pretty_print=False,
            )
            item.set_content(serialized)

        epub.write_epub(str(output_path), book)
        return self.validate_roundtrip(output_path, replaced_blocks=replaced_blocks, warnings=warnings)

    @staticmethod
    def _inject_css_link(root: etree._Element, item_href: str, css_href: str) -> None:
        head = None
        for el in root:
            if isinstance(el.tag, str) and local_tag(el) == "head":
                head = el
                break
        if head is None:
            return
        rel_href = posixpath.relpath(css_href, posixpath.dirname(item_href) or ".")
        ns = root.tag[1:].split("}", 1)[0] if isinstance(root.tag, str) and root.tag.startswith("{") else None
        link_tag = f"{{{ns}}}link" if ns else "link"
        link = etree.SubElement(head, link_tag)
        link.set("rel", "stylesheet")
        link.set("type", "text/css")
        link.set("href", rel_href)

    @staticmethod
    def validate_roundtrip(
        epub_path: Path,
        replaced_blocks: int = 0,
        warnings: list[str] | None = None,
    ) -> EpubValidationResult:
        """Round-trip read the rebuilt EPUB with ebooklib to verify structural validity."""
        check_warnings = list(warnings or [])
        reloaded = epub.read_epub(str(epub_path))
        docs = list(reloaded.get_items_of_type(ebooklib.ITEM_DOCUMENT))
        imgs = [
            it
            for it in reloaded.get_items()
            if it.get_type() in (ebooklib.ITEM_IMAGE, ebooklib.ITEM_COVER)
            or (getattr(it, "media_type", "") or "").startswith("image/")
        ]
        toc_entries = _count_toc_entries(reloaded.toc)
        valid = len(docs) > 0
        if not valid:
            check_warnings.append("Rebuilt EPUB contains zero document items.")
        return EpubValidationResult(
            output_path=str(epub_path),
            valid=valid,
            document_count=len(docs),
            image_count=len(imgs),
            toc_entries=toc_entries,
            replaced_blocks=replaced_blocks,
            warnings=check_warnings,
        )


def _count_toc_entries(toc: object) -> int:
    if isinstance(toc, (list, tuple)):
        total = 0
        for entry in toc:
            if isinstance(entry, tuple) and len(entry) == 2:
                total += 1 + _count_toc_entries(entry[1])
            else:
                total += 1
        return total
    return 1 if toc else 0
