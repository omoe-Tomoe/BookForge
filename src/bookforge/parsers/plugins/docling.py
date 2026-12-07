"""Optional Docling academic PDF parser plugin conforming to BasePdfParser."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from bookforge.parsers.anchors import AnchorProtector
from bookforge.parsers.base import BasePdfParser, register_pdf_parser
from bookforge.schemas import (
    Block,
    BlockKind,
    BookIR,
    ChapterIR,
    StyleMeta,
    compute_source_hash,
)


class DoclingPdfParser(BasePdfParser):
    """Plugin adapter converting Docling structured documents into Unified BookIR."""

    name = "docling"

    def __init__(self, anchor_protector: AnchorProtector | None = None) -> None:
        self.anchor_protector = anchor_protector or AnchorProtector()

    @classmethod
    def is_available(cls) -> bool:
        return importlib.util.find_spec("docling") is not None

    def parse(self, source_path: Path, book_slug: str, images_dir: Path) -> BookIR:
        if not self.is_available():
            raise RuntimeError(
                "Docling parser plugin is not installed. Install with: "
                "`uv pip install 'bookforge[academic]'` or use the default `pdf_spatial` parser."
            )

        from docling.document_converter import DocumentConverter  # type: ignore[import-not-found]

        images_dir.mkdir(parents=True, exist_ok=True)
        converter = DocumentConverter()
        result = converter.convert(str(source_path))
        doc_dict = result.document.export_to_dict()
        return self.convert_docling_dict(
            doc_dict=doc_dict,
            source_path=source_path,
            book_slug=book_slug,
        )

    def convert_docling_dict(
        self,
        doc_dict: dict[str, Any],
        source_path: Path,
        book_slug: str,
    ) -> BookIR:
        """Convert a Docling exported JSON dict into Unified BookIR."""
        chapters: list[ChapterIR] = []
        current_chapter: ChapterIR | None = None
        global_order = 0
        chap_idx = 0

        def _ensure_chapter(title: str, page_num: int, force_new: bool = False) -> ChapterIR:
            nonlocal current_chapter, chap_idx
            if current_chapter is None or force_new:
                chap_idx += 1
                current_chapter = ChapterIR(
                    chapter_id=f"ch_{chap_idx:02d}",
                    title=title,
                    order=chap_idx - 1,
                    page_start=page_num,
                    page_end=page_num,
                    blocks=[],
                )
                chapters.append(current_chapter)
            else:
                current_chapter.page_end = max(current_chapter.page_end, page_num)
            return current_chapter

        for item in doc_dict.get("texts", []):
            text = str(item.get("text", "")).strip()
            if not text:
                continue
            label = str(item.get("label", "paragraph")).lower()
            prov_list = item.get("prov") or []
            p_num = int(prov_list[0].get("page_no", 1)) if prov_list else 1
            bbox = None
            if prov_list and isinstance(prov_list[0].get("bbox"), dict):
                bb = prov_list[0]["bbox"]
                bbox = (
                    float(bb.get("l", 0.0)),
                    float(bb.get("t", 0.0)),
                    float(bb.get("r", 0.0)),
                    float(bb.get("b", 0.0)),
                )

            if label in ("section_header", "title"):
                kind = BlockKind.HEADING
                h_level = 1 if label == "title" else 2
                ch = _ensure_chapter(text, p_num, force_new=(h_level == 1 and current_chapter is not None))
                protected, anchors = self.anchor_protector.protect(text)
            elif label == "formula":
                kind = BlockKind.FORMULA_BLOCK
                h_level = None
                ch = _ensure_chapter(source_path.stem, p_num)
                protected, anchors = text, {}
            elif label == "footnote":
                kind = BlockKind.FOOTNOTE
                h_level = None
                ch = _ensure_chapter(source_path.stem, p_num)
                protected, anchors = self.anchor_protector.protect(text)
            elif label == "caption":
                kind = BlockKind.CAPTION
                h_level = None
                ch = _ensure_chapter(source_path.stem, p_num)
                protected, anchors = self.anchor_protector.protect(text)
            elif label == "code":
                kind = BlockKind.CODE_BLOCK
                h_level = None
                ch = _ensure_chapter(source_path.stem, p_num)
                protected, anchors = text, {}
            else:
                kind = BlockKind.PARAGRAPH
                h_level = None
                ch = _ensure_chapter(source_path.stem, p_num)
                protected, anchors = self.anchor_protector.protect(text)

            bid = f"{ch.chapter_id.replace('_', '')}_p{p_num:03d}_b{len(ch.blocks) + 1:03d}"
            ch.blocks.append(
                Block(
                    block_id=bid,
                    chapter_id=ch.chapter_id,
                    page=p_num,
                    order=global_order,
                    kind=kind,
                    bbox=bbox,
                    source_text=text,
                    protected_text=protected,
                    anchors=anchors,
                    source_hash=compute_source_hash(text),
                    style_meta=StyleMeta(heading_level=h_level),
                )
            )
            global_order += 1

        return BookIR(
            book_slug=book_slug,
            title=chapters[0].title if chapters else source_path.stem,
            source_format="pdf",
            source_path=str(source_path.resolve()),
            chapters=chapters,
            images=[],
            metadata={"parser": self.name},
        )


register_pdf_parser("docling", DoclingPdfParser)
