"""Lossless DOM-preserving EPUB parser built on ebooklib and lxml."""

from __future__ import annotations

import hashlib
import mimetypes
import posixpath
import re
from pathlib import Path

import ebooklib
from ebooklib import epub
from lxml import etree
from lxml import html as lxml_html

from bookforge.parsers.anchors import AnchorProtector
from bookforge.parsers.base import BaseParser
from bookforge.schemas import (
    Block,
    BlockKind,
    BookIR,
    ChapterIR,
    ImageAsset,
    StyleMeta,
    compute_source_hash,
)

BLOCK_TAGS: dict[str, BlockKind] = {
    "h1": BlockKind.HEADING,
    "h2": BlockKind.HEADING,
    "h3": BlockKind.HEADING,
    "h4": BlockKind.HEADING,
    "h5": BlockKind.HEADING,
    "h6": BlockKind.HEADING,
    "p": BlockKind.PARAGRAPH,
    "li": BlockKind.LIST_ITEM,
    "td": BlockKind.TABLE_CELL,
    "th": BlockKind.TABLE_CELL,
    "figcaption": BlockKind.CAPTION,
    "blockquote": BlockKind.QUOTE,
    "pre": BlockKind.CODE_BLOCK,
}

# Atomic inline tags kept wholly untranslated inside a single anchor placeholder.
ATOMIC_INLINE_TAGS = frozenset({"code", "sup", "sub", "br", "img", "math", "svg", "kbd", "samp"})
# Wrapping inline tags whose inner text IS translatable while exact tag + attributes stay locked.
WRAPPING_INLINE_TAGS = frozenset({"em", "strong", "i", "b", "a", "span", "u", "mark", "cite", "small"})


def local_tag(elem: etree._Element) -> str:
    """Return lowercased local XML tag name without namespace URI."""
    tag = elem.tag
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def compute_dom_xpath(elem: etree._Element) -> str:
    """Compute a stable, human-readable XPath like /html/body/p[4] (namespace-agnostic)."""
    segments: list[str] = []
    cur: etree._Element | None = elem
    while cur is not None:
        tag = local_tag(cur)
        parent = cur.getparent()
        if parent is None:
            segments.append(tag)
        else:
            same_siblings = [
                child for child in parent if isinstance(child.tag, str) and local_tag(child) == tag
            ]
            if len(same_siblings) == 1:
                segments.append(tag)
            else:
                pos = same_siblings.index(cur) + 1
                segments.append(f"{tag}[{pos}]")
        cur = parent
    return "/" + "/".join(reversed(segments))


def resolve_dom_xpath(root: etree._Element, xpath_expr: str) -> etree._Element | None:
    """Resolve a stored local-name XPath (/html/body/p[4]) against an XHTML tree."""
    parts = [p for p in xpath_expr.strip().split("/") if p]
    if not parts:
        return None

    def _parse_step(step: str) -> tuple[str, int]:
        m = re.match(r"^([a-zA-Z0-9_-]+)(?:\[(\d+)\])?$", step)
        if not m:
            raise ValueError(f"Unsupported XPath step: {step}")
        return m.group(1).lower(), int(m.group(2) or 1)

    root_tag, _ = _parse_step(parts[0])
    if local_tag(root) != root_tag:
        return None
    cur: etree._Element = root
    for step in parts[1:]:
        tag, idx = _parse_step(step)
        matches = [c for c in cur if isinstance(c.tag, str) and local_tag(c) == tag]
        if idx < 1 or idx > len(matches):
            return None
        cur = matches[idx - 1]
    return cur


def _as_str(val: str | bytes) -> str:
    return val.decode("utf-8", errors="ignore") if isinstance(val, bytes) else val


def _as_bytes(val: str | bytes) -> bytes:
    return val.encode("utf-8") if isinstance(val, str) else val


def _strip_ns_tag_open(elem: etree._Element) -> str:
    tag = local_tag(elem)
    attrs = " ".join(
        f'{_as_str(k).rsplit("}", 1)[-1]}="{_xml_attr_escape(_as_str(v))}"'
        for k, v in elem.attrib.items()
    )
    return f"<{tag} {attrs}>" if attrs else f"<{tag}>"


def _xml_attr_escape(val: str) -> str:
    return (
        val.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _serialize_atomic_inline(elem: etree._Element) -> str:
    raw = etree.tostring(elem, encoding="unicode", method="xml", with_tail=False)
    # Remove redundant inherited XML namespace declarations on inline fragments.
    raw = re.sub(r'\s+xmlns(?::[a-zA-Z0-9_-]+)?="[^"]*"', "", raw)
    return raw.strip()


def _serialize_block_with_inline_anchors(
    elem: etree._Element,
) -> tuple[str, str, dict[str, str]]:
    """Extract raw source text, inline-anchored text, and inline anchor mapping from an element."""
    anchors: dict[str, str] = {}
    counters: dict[str, int] = {}
    raw_chunks: list[str] = []
    anchored_chunks: list[str] = []

    def _next_key(prefix: str) -> str:
        counters[prefix] = counters.get(prefix, 0) + 1
        return f"{{{{{prefix}_{counters[prefix]}}}}}"

    def _walk(node: etree._Element, is_root: bool = False) -> None:
        if node.text:
            raw_chunks.append(node.text)
            anchored_chunks.append(node.text)
        for child in node:
            if not isinstance(child.tag, str):
                if child.tail:
                    raw_chunks.append(child.tail)
                    anchored_chunks.append(child.tail)
                continue
            ctag = local_tag(child)
            if ctag in ATOMIC_INLINE_TAGS:
                if ctag == "code":
                    key = _next_key("INLINE_CODE")
                elif ctag == "sup":
                    key = _next_key("FOOTNOTE")
                else:
                    key = _next_key("INLINE")
                anchors[key] = _serialize_atomic_inline(child)
                child_text = "".join(_as_str(t) for t in child.itertext())
                raw_chunks.append(child_text)
                anchored_chunks.append(key)
            elif ctag in WRAPPING_INLINE_TAGS:
                counters["INLINE"] = counters.get("INLINE", 0) + 1
                idx = counters["INLINE"]
                open_key = f"{{{{INLINE_{idx}_OPEN}}}}"
                close_key = f"{{{{INLINE_{idx}_CLOSE}}}}"
                anchors[open_key] = _strip_ns_tag_open(child)
                anchors[close_key] = f"</{ctag}>"
                anchored_chunks.append(open_key)
                _walk(child, is_root=False)
                anchored_chunks.append(close_key)
            else:
                _walk(child, is_root=False)

            if child.tail:
                raw_chunks.append(child.tail)
                anchored_chunks.append(child.tail)

    _walk(elem, is_root=True)
    raw_text = re.sub(r"\s+", " ", "".join(raw_chunks)).strip()
    anchored_text = re.sub(r"\s+", " ", "".join(anchored_chunks)).strip()
    return raw_text, anchored_text, anchors


def parse_xhtml_bytes(content: bytes) -> etree._Element:
    """Parse XHTML document bytes while preserving element hierarchy."""
    parser = etree.XMLParser(recover=True, remove_comments=False)
    try:
        root = etree.fromstring(content, parser=parser)
        if root is not None:
            return root
    except etree.XMLSyntaxError:
        pass
    return lxml_html.fromstring(content)


def _has_child_block_element(elem: etree._Element) -> bool:
    for desc in elem.iterdescendants():
        if isinstance(desc.tag, str) and local_tag(desc) in BLOCK_TAGS:
            return True
    return False


class EpubParser(BaseParser):
    """DOM-aware EPUB parser extracting BookIR with exact XPath locators and SHA-256 image dedup."""

    name = "epub_lxml"

    def __init__(self, anchor_protector: AnchorProtector | None = None) -> None:
        self.anchor_protector = anchor_protector or AnchorProtector()

    def parse(self, source_path: Path, book_slug: str, images_dir: Path) -> BookIR:
        images_dir.mkdir(parents=True, exist_ok=True)
        book = epub.read_epub(str(source_path))

        title_meta = book.get_metadata("DC", "title")
        author_meta = book.get_metadata("DC", "creator")
        lang_meta = book.get_metadata("DC", "language")
        title = str(title_meta[0][0]) if title_meta else source_path.stem
        author = str(author_meta[0][0]) if author_meta else ""
        source_lang = str(lang_meta[0][0]) if lang_meta else "en"

        # 1. Extract and SHA-256 deduplicate all image items
        image_by_href: dict[str, ImageAsset] = {}
        image_by_sha: dict[str, ImageAsset] = {}
        img_counter = 0

        for item in book.get_items():
            if not (
                item.get_type() in (ebooklib.ITEM_IMAGE, ebooklib.ITEM_COVER)
                or (getattr(item, "media_type", "") or "").startswith("image/")
            ):
                continue
            raw_bytes = _as_bytes(item.get_content())
            sha = hashlib.sha256(raw_bytes).hexdigest()
            href = item.get_name()
            norm_href = posixpath.normpath(href)
            if sha in image_by_sha:
                image_by_href[norm_href] = image_by_sha[sha]
                continue
            img_counter += 1
            ext = Path(href).suffix.lower() or ".png"
            out_name = f"img_{img_counter:03d}_{sha[:12]}{ext}"
            out_file = images_dir / out_name
            out_file.write_bytes(raw_bytes)
            mime = item.media_type or mimetypes.guess_type(href)[0] or "image/png"
            width, height = _probe_image_dimensions(raw_bytes)
            asset = ImageAsset(
                asset_id=f"img_{img_counter:03d}",
                sha256=sha,
                original_path=href,
                extracted_path=f"01_ingest/images/{out_name}",
                pages=[],
                width=width,
                height=height,
                mime_type=mime,
            )
            image_by_sha[sha] = asset
            image_by_href[norm_href] = asset

        # 2. Traverse spine items in exact reading order
        chapters: list[ChapterIR] = []
        global_order = 0
        chapter_idx = 0

        for spine_entry in book.spine:
            item_id = spine_entry[0] if isinstance(spine_entry, tuple) else spine_entry
            spine_item = book.get_item_with_id(item_id)
            if spine_item is None or spine_item.get_type() != ebooklib.ITEM_DOCUMENT:
                continue
            href = spine_item.get_name()
            lower_href = href.lower()
            if "nav.xhtml" in lower_href or "toc.xhtml" in lower_href:
                continue

            root = parse_xhtml_bytes(_as_bytes(spine_item.get_content()))
            body_nodes = [e for e in root.iter() if isinstance(e.tag, str) and local_tag(e) == "body"]
            body = body_nodes[0] if body_nodes else root

            chapter_idx += 1
            chapter_id = f"ch_{chapter_idx:02d}"
            chapter_title = _extract_chapter_title(body, default=f"Chapter {chapter_idx}")
            blocks: list[Block] = []
            local_block_idx = 0

            # Record image page/chapter references
            base_dir = posixpath.dirname(href)
            for img_el in body.iter():
                if isinstance(img_el.tag, str) and local_tag(img_el) == "img":
                    src = img_el.get("src", "")
                    if src:
                        resolved = posixpath.normpath(posixpath.join(base_dir, src))
                        found_asset = image_by_href.get(resolved) or image_by_href.get(
                            posixpath.normpath(src)
                        )
                        if found_asset is not None and chapter_idx not in found_asset.pages:
                            found_asset.pages.append(chapter_idx)

            # Track table indices per chapter for structured table rebuild
            table_counter = 0
            table_ids: dict[int, tuple[str, int, int]] = {}

            for elem in body.iter():
                if not isinstance(elem.tag, str):
                    continue
                tag = local_tag(elem)
                if tag == "table":
                    table_counter += 1
                    rows = [r for r in elem.iter() if isinstance(r.tag, str) and local_tag(r) == "tr"]
                    max_cols = 0
                    for r in rows:
                        cells = [
                            c
                            for c in r
                            if isinstance(c.tag, str) and local_tag(c) in ("td", "th")
                        ]
                        max_cols = max(max_cols, len(cells))
                    table_ids[id(elem)] = (f"{chapter_id}_tbl_{table_counter:02d}", len(rows), max_cols)
                    continue

                if tag not in BLOCK_TAGS:
                    continue
                if tag in ("li", "blockquote", "td", "th") and _has_child_block_element(elem):
                    continue

                raw_text, inline_anchored_text, inline_anchors = _serialize_block_with_inline_anchors(
                    elem
                )
                if not raw_text:
                    continue

                kind = BLOCK_TAGS[tag]
                if kind == BlockKind.CODE_BLOCK:
                    protected_text = inline_anchored_text
                    anchors = inline_anchors
                else:
                    protected_text, anchors = self.anchor_protector.protect(
                        inline_anchored_text, existing_anchors=inline_anchors
                    )

                local_block_idx += 1
                block_id = f"{chapter_id.replace('_', '')}_p{chapter_idx:03d}_b{local_block_idx:03d}"
                xpath_str = compute_dom_xpath(elem)
                dom_locator = f"{href}#xpath({xpath_str})"

                style_meta = StyleMeta(
                    tag_name=tag,
                    heading_level=int(tag[1]) if tag in ("h1", "h2", "h3", "h4", "h5", "h6") else None,
                    is_monospace=(tag == "pre"),
                    is_header_cell=(tag == "th"),
                )
                if tag in ("td", "th"):
                    _populate_table_meta(elem, style_meta, table_ids)
                if tag == "li":
                    parent = elem.getparent()
                    if parent is not None and local_tag(parent) == "ol":
                        style_meta.list_ordered = True

                block = Block(
                    block_id=block_id,
                    chapter_id=chapter_id,
                    page=chapter_idx,
                    order=global_order,
                    kind=kind,
                    source_text=raw_text,
                    protected_text=protected_text,
                    anchors=anchors,
                    dom_locator=dom_locator,
                    source_hash=compute_source_hash(raw_text),
                    style_meta=style_meta,
                )
                blocks.append(block)
                global_order += 1

            if blocks:
                chapters.append(
                    ChapterIR(
                        chapter_id=chapter_id,
                        title=chapter_title,
                        order=chapter_idx - 1,
                        source_href=href,
                        page_start=chapter_idx,
                        page_end=chapter_idx,
                        blocks=blocks,
                    )
                )

        return BookIR(
            book_slug=book_slug,
            title=title,
            author=author,
            source_lang=source_lang,
            target_lang="zh-CN",
            source_format="epub",
            source_path=str(source_path.resolve()),
            chapters=chapters,
            images=list(image_by_sha.values()),
            metadata={"spine_count": len(chapters)},
        )


def _extract_chapter_title(body: etree._Element, default: str) -> str:
    for tag in ("h1", "h2", "h3"):
        for elem in body.iter():
            if isinstance(elem.tag, str) and local_tag(elem) == tag:
                txt = re.sub(r"\s+", " ", "".join(_as_str(t) for t in elem.itertext())).strip()
                if txt:
                    return txt
    return default


def _populate_table_meta(
    cell: etree._Element,
    style_meta: StyleMeta,
    table_ids: dict[int, tuple[str, int, int]],
) -> None:
    tr = cell.getparent()
    if tr is None or local_tag(tr) != "tr":
        return
    table: etree._Element | None = tr.getparent()
    while table is not None and local_tag(table) != "table":
        table = table.getparent()
    if table is None:
        return
    tinfo = table_ids.get(id(table))
    if tinfo is None:
        return
    tid, total_rows, total_cols = tinfo
    all_rows = [r for r in table.iter() if isinstance(r.tag, str) and local_tag(r) == "tr"]
    row_cells = [c for c in tr if isinstance(c.tag, str) and local_tag(c) in ("td", "th")]
    style_meta.table_id = tid
    style_meta.table_rows = total_rows
    style_meta.table_cols = total_cols
    style_meta.table_row = all_rows.index(tr) if tr in all_rows else 0
    style_meta.table_col = row_cells.index(cell) if cell in row_cells else 0


def _probe_image_dimensions(raw_bytes: bytes) -> tuple[int, int]:
    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(raw_bytes)) as im:
            return int(im.width), int(im.height)
    except Exception:
        return 0, 0
