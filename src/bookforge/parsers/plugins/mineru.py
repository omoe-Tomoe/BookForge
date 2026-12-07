"""Optional MinerU academic PDF parser plugin conforming to BasePdfParser."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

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


class MinerUPdfParser(BasePdfParser):
    """Plugin adapter translating MinerU (magic-pdf) layout/formula JSON into Unified BookIR."""

    name = "mineru"

    def __init__(self, anchor_protector: AnchorProtector | None = None) -> None:
        self.anchor_protector = anchor_protector or AnchorProtector()

    @classmethod
    def is_available(cls) -> bool:
        return bool(
            shutil.which("magic-pdf")
            or shutil.which("mineru")
            or importlib.util.find_spec("magic_pdf")
            or importlib.util.find_spec("mineru")
        )

    def parse(self, source_path: Path, book_slug: str, images_dir: Path) -> BookIR:
        if not self.is_available():
            raise RuntimeError(
                "MinerU parser plugin is not installed in this environment. "
                "Install MinerU (`pip install mineru`) or use the default lightweight `pdf_spatial` parser."
            )

        images_dir.mkdir(parents=True, exist_ok=True)
        cli_bin = shutil.which("mineru") or shutil.which("magic-pdf")
        if cli_bin is None:
            raise RuntimeError("MinerU CLI binary ('mineru' or 'magic-pdf') not found on PATH.")

        with tempfile.TemporaryDirectory(prefix="bookforge_mineru_") as tmp_dir:
            out_dir = Path(tmp_dir)
            cmd = [cli_bin, "-p", str(source_path), "-o", str(out_dir)]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"MinerU execution failed: {proc.stderr.strip()}")
            content_files = list(out_dir.rglob("*_content_list.json"))
            if not content_files:
                raise RuntimeError("MinerU finished without emitting a '*_content_list.json' file.")
            content_list = json.loads(content_files[0].read_text(encoding="utf-8"))
            return self.convert_content_list(
                content_list=content_list,
                source_path=source_path,
                book_slug=book_slug,
                images_dir=images_dir,
                asset_root=content_files[0].parent,
            )

    def convert_content_list(
        self,
        content_list: list[dict[str, Any]],
        source_path: Path,
        book_slug: str,
        images_dir: Path,
        asset_root: Path | None = None,
    ) -> BookIR:
        """Convert MinerU content_list JSON items directly into Unified BookIR."""
        images_dir.mkdir(parents=True, exist_ok=True)
        chapters: list[ChapterIR] = []
        current_chapter: ChapterIR | None = None
        image_by_sha: dict[str, ImageAsset] = {}
        global_order = 0
        chap_idx = 0
        img_idx = 0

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

        for item in content_list:
            itype = str(item.get("type", "text")).lower()
            p_num = int(item.get("page_idx", 0)) + 1
            raw_bbox = item.get("bbox")
            bbox = (
                (float(raw_bbox[0]), float(raw_bbox[1]), float(raw_bbox[2]), float(raw_bbox[3]))
                if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4
                else None
            )

            if itype == "image":
                img_rel = str(item.get("img_path", ""))
                src_img = (asset_root / img_rel) if (asset_root and img_rel) else Path(img_rel)
                if src_img.exists() and src_img.is_file():
                    raw_bytes = src_img.read_bytes()
                    sha = hashlib.sha256(raw_bytes).hexdigest()
                    if sha not in image_by_sha:
                        img_idx += 1
                        ext = src_img.suffix.lower() or ".png"
                        out_name = f"img_{img_idx:03d}_{sha[:12]}{ext}"
                        (images_dir / out_name).write_bytes(raw_bytes)
                        image_by_sha[sha] = ImageAsset(
                            asset_id=f"img_{img_idx:03d}",
                            sha256=sha,
                            original_path=img_rel,
                            extracted_path=f"01_ingest/images/{out_name}",
                            pages=[p_num],
                            bbox=bbox,
                        )
                    elif p_num not in image_by_sha[sha].pages:
                        image_by_sha[sha].pages.append(p_num)

                captions = item.get("img_caption") or []
                cap_text = " ".join(str(c).strip() for c in captions if str(c).strip())
                if cap_text:
                    ch = _ensure_chapter(source_path.stem, p_num)
                    protected, anchors = self.anchor_protector.protect(cap_text)
                    bid = f"{ch.chapter_id.replace('_', '')}_p{p_num:03d}_b{len(ch.blocks) + 1:03d}"
                    ch.blocks.append(
                        Block(
                            block_id=bid,
                            chapter_id=ch.chapter_id,
                            page=p_num,
                            order=global_order,
                            kind=BlockKind.CAPTION,
                            bbox=bbox,
                            source_text=cap_text,
                            protected_text=protected,
                            anchors=anchors,
                            source_hash=compute_source_hash(cap_text),
                        )
                    )
                    global_order += 1
                continue

            text = str(item.get("text", "")).strip()
            if not text:
                continue

            text_level = item.get("text_level")
            if itype == "equation":
                kind = BlockKind.FORMULA_BLOCK
                protected, anchors = text, {}
                ch = _ensure_chapter(source_path.stem, p_num)
                h_level = None
            elif text_level is not None and int(text_level) >= 1:
                kind = BlockKind.HEADING
                h_level = int(text_level)
                ch = _ensure_chapter(text, p_num, force_new=(h_level == 1 and current_chapter is not None))
                protected, anchors = self.anchor_protector.protect(text)
            elif itype == "footnote":
                kind = BlockKind.FOOTNOTE
                h_level = None
                ch = _ensure_chapter(source_path.stem, p_num)
                protected, anchors = self.anchor_protector.protect(text)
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
            images=list(image_by_sha.values()),
            metadata={"parser": self.name},
        )


register_pdf_parser("mineru", MinerUPdfParser)
