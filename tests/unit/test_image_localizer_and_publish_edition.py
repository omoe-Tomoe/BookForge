"""Unit tests for OCR image localization, editorial front matter, and publish-grade PDF overlay."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pymupdf
import pytest
from PIL import Image, ImageDraw

from bookforge.rebuilders.front_matter import compile_publish_front_matter
from bookforge.rebuilders.pdf_overlay import PdfOverlayBuilder
from bookforge.schemas import (
    Block,
    BlockKind,
    BlockStatus,
    BookFormat,
    BookIR,
    ChapterIR,
    Glossary,
    GlossaryTerm,
    StyleMeta,
    TranslationState,
)
from bookforge.visual.diff_renderer import VisualDiffRenderer
from bookforge.visual.image_localizer import (
    ImageLocalizationManifest,
    ImageLocalizer,
    ImageTextRegion,
    _cluster_ocr_lines,
)


@pytest.mark.unit
def test_image_localizer_clustering_and_arrow_preserving_render(tmp_path: Path) -> None:
    """Verify Japanese line clustering avoids merging standalone symbols and renders clean CJK."""
    blank_arr = np.full((120, 200, 3), 255, dtype=np.uint8)
    raw_lines = [
        {
            "bbox": (10, 10, 120, 32),
            "text": "画面サイズ",
            "score": 0.98,
            "fg_rgb": (20, 20, 20),
            "bg_rgb": (255, 255, 255),
            "bg_is_clean": True,
            "orientation": "horizontal",
        },
        {
            "bbox": (12, 36, 118, 56),
            "text": "の指定例",
            "score": 0.97,
            "fg_rgb": (25, 25, 25),
            "bg_rgb": (255, 255, 255),
            "bg_is_clean": True,
            "orientation": "horizontal",
        },
        # Standalone non-Japanese mark near the text must NOT merge with Japanese caption
        {
            "bbox": (45, 62, 75, 88),
            "text": "O",
            "score": 0.90,
            "fg_rgb": (220, 30, 30),
            "bg_rgb": (255, 255, 255),
            "bg_is_clean": True,
            "orientation": "horizontal",
        },
    ]
    clustered = _cluster_ocr_lines(blank_arr, raw_lines)
    assert len(clustered) == 2
    assert clustered[0].source_text == "画面サイズ\nの指定例"
    assert clustered[1].source_text == "O"
    assert clustered[1].keep_original is True

    # Create a synthetic white technical diagram with a long red arrow and a dark label box
    src_img_path = tmp_path / "diag.png"
    img = Image.new("RGB", (400, 240), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.line([(40, 180), (360, 180)], fill=(220, 30, 30), width=4)  # long horizontal red arrow
    draw.rectangle([(60, 40), (220, 75)], fill=(20, 20, 20))  # synthetic text blob
    img.save(src_img_path)

    manifest = ImageLocalizationManifest(
        asset_id="img_test",
        source_image=str(src_img_path),
        width=400,
        height=240,
        regions=[
            ImageTextRegion(
                region_id="r0",
                bbox=(60, 40, 220, 75),
                source_text="画面サイズ",
                translated_zh="画面尺寸",
                confidence=0.99,
                fg_rgb=(20, 40, 180),
                bg_rgb=(255, 255, 255),
                orientation="horizontal",
                keep_original=False,
            )
        ],
    )
    out_img_path = tmp_path / "diag_zh.png"
    localizer = ImageLocalizer()
    res = localizer.apply_translations(manifest, out_img_path)
    assert res == out_img_path
    assert out_img_path.exists()

    # Verify the long red arrow at y=180 remained intact AND blue CJK pixels were rendered in box
    out_arr = np.array(Image.open(out_img_path).convert("RGB"))
    arrow_px = out_arr[180, 200]
    assert arrow_px[0] > 180 and arrow_px[1] < 80
    box_patch = out_arr[40:75, 60:220]
    blue_ink = int(np.sum((box_patch[:, :, 2] > 140) & (box_patch[:, :, 0] < 80)))
    assert blue_ink > 50


@pytest.mark.unit
def test_publish_front_matter_and_publish_overlay_pdf(tmp_path: Path) -> None:
    """Verify editorial 2-page front matter, publish PDF overlay, bookmarks, links, and offset diff."""
    src_pdf = tmp_path / "sample_ja.pdf"
    doc = pymupdf.open()
    for p_idx in range(2):
        page = doc.new_page(width=595.2, height=841.8)
        if p_idx == 0:
            page.insert_text((260, 90), "Table of Contents", fontsize=14)
            page.insert_text((70, 150), "Chapter 1 ...... 2", fontsize=10)
            page.insert_text((56, 790), "1 / 2   Copyright 2011 Test Author", fontsize=8)
        else:
            page.insert_text((220, 46), "Running Header Original", fontsize=9)
            page.insert_text((60, 110), "■ Chapter 1 Heading", fontsize=13)
            page.insert_text((60, 150), "Body paragraph content for testing.", fontsize=10)
            page.insert_text((56, 790), "2 / 2   Copyright 2011 Test Author", fontsize=8)
    doc.save(str(src_pdf))
    doc.close()

    glossary = Glossary(
        terms=[
            GlossaryTerm(
                term_id="t1",
                en="撮影",
                zh="摄影",
                aliases=["后期合成"],
                strict=True,
                note="动画后期摄影与合成工序",
            ),
            GlossaryTerm(
                term_id="t2",
                en="タイムシート",
                zh="律表",
                aliases=["摄影表"],
                strict=True,
                note="记录帧数与运镜指令的表格",
            ),
        ],
    )
    book_ir = BookIR(
        book_slug="pub_test",
        title="Sample Japanese Book",
        title_zh="动画摄影手册——测试出版版",
        author="测试作者",
        source_lang="ja",
        target_lang="zh-CN",
        source_format=BookFormat.PDF,
        source_path=str(src_pdf),
        chapters=[
            ChapterIR(
                chapter_id="ch01",
                order=1,
                title="目次",
                title_zh="目录",
                page_start=1,
                page_end=1,
                blocks=[
                    Block(
                        block_id="ch01_p001_b001",
                        chapter_id="ch01",
                        order=1,
                        kind=BlockKind.HEADING,
                        source_text="Table of Contents",
                        protected_text="Table of Contents",
                        page=1,
                        bbox=(240.0, 76.0, 360.0, 100.0),
                        style_meta=StyleMeta(font_size=14.0, is_bold=True),
                        translation=TranslationState(
                            draft_zh="目录", final_zh="目录", status=BlockStatus.APPROVED
                        ),
                    ),
                    Block(
                        block_id="ch01_p001_b002",
                        chapter_id="ch01",
                        order=2,
                        kind=BlockKind.PARAGRAPH,
                        source_text="Chapter 1 ...... 2",
                        protected_text="Chapter 1 ...... 2",
                        page=1,
                        bbox=(68.0, 138.0, 536.0, 156.0),
                        style_meta=StyleMeta(font_size=10.0),
                        translation=TranslationState(
                            draft_zh="【基本篇】…… 2",
                            final_zh="【基本篇】…… 2",
                            status=BlockStatus.APPROVED,
                        ),
                    ),
                ],
            ),
            ChapterIR(
                chapter_id="ch02",
                order=2,
                title="基本編",
                title_zh="基本篇",
                page_start=2,
                page_end=2,
                blocks=[
                    Block(
                        block_id="ch02_p002_b001",
                        chapter_id="ch02",
                        order=1,
                        kind=BlockKind.HEADING,
                        source_text="■ Chapter 1 Heading",
                        protected_text="■ Chapter 1 Heading",
                        page=2,
                        bbox=(58.0, 96.0, 320.0, 118.0),
                        style_meta=StyleMeta(font_size=13.0, is_bold=True),
                        translation=TranslationState(
                            draft_zh="■ 律表基础",
                            final_zh="■ 律表基础",
                            status=BlockStatus.APPROVED,
                        ),
                    ),
                    Block(
                        block_id="ch02_p002_b002",
                        chapter_id="ch02",
                        order=2,
                        kind=BlockKind.PARAGRAPH,
                        source_text="Body paragraph content for testing.",
                        protected_text="Body paragraph content for testing.",
                        page=2,
                        bbox=(58.0, 136.0, 480.0, 165.0),
                        style_meta=StyleMeta(font_size=10.0),
                        translation=TranslationState(
                            draft_zh="这是用于测试出版级排版与书签的正文段落。",
                            final_zh="这是用于测试出版级排版与书签的正文段落。",
                            status=BlockStatus.APPROVED,
                        ),
                    ),
                ],
            ),
        ],
    )

    front_pdf = tmp_path / "front.pdf"
    compile_publish_front_matter(book_ir, glossary, front_pdf, total_body_pages=2)
    with pymupdf.open(str(front_pdf)) as fdoc:
        assert len(fdoc) == 2

    out_pdf = tmp_path / "pub_test_publish_zh.pdf"
    res = PdfOverlayBuilder().rebuild(
        book_ir=book_ir,
        book_dir=tmp_path,
        output_path=out_pdf,
        publish_edition=True,
        glossary=glossary,
    )
    assert res["valid"] is True
    assert res["front_matter_pages"] == 0
    assert res["page_count"] == 2
    assert res["toc_links_inserted"] == 1
    assert res["tier3_overflow_warnings"] == 0

    with pymupdf.open(str(out_pdf)) as pdoc:
        toc = pdoc.get_toc()
        assert len(toc) >= 3  # Ch1, Ch2, + Level-2 ■ topic
        assert any(level == 2 and "律表基础" in title for level, title, _ in toc)
        # Verify TOC internal link on PDF page 1 (index 0) points to PDF page 2 (index 1)
        links = pdoc[0].get_links()
        assert any(lnk.get("page") == 1 for lnk in links)
        # Verify original footer copyright remained untouched
        assert "Copyright 2011 Test Author" in pdoc[0].get_text("text")

    # Verify optional add_front_matter=True + VisualDiffRenderer(translated_page_offset=2) still works
    out_fm_pdf = tmp_path / "pub_test_with_fm_zh.pdf"
    res_fm = PdfOverlayBuilder().rebuild(
        book_ir=book_ir,
        book_dir=tmp_path,
        output_path=out_fm_pdf,
        publish_edition=True,
        add_front_matter=True,
        glossary=glossary,
    )
    assert res_fm["front_matter_pages"] == 2
    assert res_fm["page_count"] == 4

    diff_res = VisualDiffRenderer().render_diff(
        book_slug="pub_test",
        source_pdf=src_pdf,
        translated_pdf=out_fm_pdf,
        output_dir=tmp_path / "diffs",
        dpi=96,
        translated_page_offset=2,
    )
    assert diff_res.passed is True
    assert len(diff_res.pages_rendered) == 2


@pytest.mark.unit
def test_version_sync_and_generic_front_matter_without_author(tmp_path: Path) -> None:
    """Ensure pyproject.toml and __version__ stay in sync and front matter has no book-specific fallback."""
    import tomllib

    from bookforge import __version__

    pyproject_path = Path(__file__).resolve().parents[2] / "pyproject.toml"
    pyproject_data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    assert pyproject_data["project"]["version"] == __version__

    src_pdf = tmp_path / "empty_author.pdf"
    doc = pymupdf.open()
    doc.new_page(width=595.2, height=841.8).insert_text((72, 100), "Hello", fontsize=12)
    doc.save(str(src_pdf))
    doc.close()

    book_ir = BookIR(
        book_slug="generic_test",
        title="Generic Book",
        title_zh="通用测试书籍",
        author="",
        source_lang="en",
        target_lang="zh-CN",
        source_format=BookFormat.PDF,
        source_path=str(src_pdf),
        chapters=[],
    )
    front_pdf = tmp_path / "generic_front.pdf"
    compile_publish_front_matter(book_ir, None, front_pdf, total_body_pages=1)
    with pymupdf.open(str(front_pdf)) as fdoc:
        assert len(fdoc) == 1
        cover_text = fdoc[0].get_text("text")
        assert "原著：" not in cover_text
        assert "Junko Miyakawa" not in cover_text


@pytest.mark.unit
def test_image_scan_patch_render_and_block_surgery_cli(tmp_path: Path) -> None:
    """Verify image scan/patch/render and transactional block inspect/merge/patch via CLI & service."""
    import json

    from tests.fixtures.generator import create_sample_tech_pdf
    from typer.testing import CliRunner

    from bookforge.cli import app as cli_app
    from bookforge.visual.image_localizer import save_manifests

    runner = CliRunner()
    ws = tmp_path / "ws"
    src_pdf = create_sample_tech_pdf(tmp_path / "doc.pdf")

    assert runner.invoke(cli_app, ["init", "-w", str(ws), "--json"]).exit_code == 0
    assert runner.invoke(cli_app, ["triage", "demo", str(src_pdf), "-w", str(ws), "--json"]).exit_code == 0
    assert runner.invoke(cli_app, ["ingest", "demo", "-w", str(ws), "--json"]).exit_code == 0

    # Block inspect / patch / merge via CLI
    res_insp = runner.invoke(cli_app, ["block", "inspect", "demo", "-p", "1", "-w", str(ws), "--json"])
    assert res_insp.exit_code == 0, res_insp.output
    blocks_p1 = json.loads(res_insp.output)["blocks"]
    assert len(blocks_p1) >= 2
    b0_id, b1_id = blocks_p1[0]["block_id"], blocks_p1[1]["block_id"]

    res_patch = runner.invoke(
        cli_app,
        [
            "block",
            "patch",
            "demo",
            b0_id,
            "--source-text",
            "Updated heading with $O(n^2)$",
            "--bbox",
            "[50, 60, 400, 90]",
            "-w",
            str(ws),
            "--json",
        ],
    )
    assert res_patch.exit_code == 0, res_patch.output
    patched_blk = json.loads(res_patch.output)["block"]
    assert "{{FORMULA_1}}" in patched_blk["protected_text"]
    assert patched_blk["bbox"] == [50.0, 60.0, 400.0, 90.0]

    res_merge = runner.invoke(
        cli_app,
        [
            "block",
            "merge",
            "demo",
            b0_id,
            "-s",
            b1_id,
            "--merged-zh",
            "合并后的测试译文 {{FORMULA_1}}。",
            "-w",
            str(ws),
            "--json",
        ],
    )
    assert res_merge.exit_code == 0, res_merge.output
    merged_res = json.loads(res_merge.output)
    assert merged_res["removed_block_ids"] == [b1_id]
    assert "{{FORMULA_1}}" in merged_res["target_block"]["protected_text"]

    # Image scan / patch / render via CLI
    book_dir = ws / "books" / "demo"
    sample_img = book_dir / "01_ingest" / "images" / "img_test.png"
    sample_img.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (300, 180), (255, 255, 255)).save(sample_img)

    # Register synthetic image row if none exists, or pick first extracted image
    from bookforge.storage import BookProjectPaths, StateManager

    state = StateManager(BookProjectPaths(ws, "demo"))
    book_ir = state.load_book_ir()
    target_asset_id = book_ir.images[0].asset_id
    target_img_path = book_dir / book_ir.images[0].extracted_path

    regions_file = book_dir / "01_ingest" / "image_regions.json"
    save_manifests(
        [
            ImageLocalizationManifest(
                asset_id=target_asset_id,
                source_image=str(target_img_path),
                pages=[1],
                width=300,
                height=180,
                regions=[
                    ImageTextRegion(
                        region_id="r_001",
                        bbox=(10, 10, 150, 70),
                        line_bboxes=[(10, 10, 120, 30), (50, 45, 150, 70)],
                        source_text="キャメラ\n指示",
                        translated_zh="摄影机\n指示",
                        bg_is_clean=False,
                    ),
                    ImageTextRegion(
                        region_id="r_002",
                        bbox=(80, 20, 180, 65),
                        source_text="重複",
                        translated_zh="重叠区",
                    ),
                ],
            )
        ],
        regions_file,
    )

    res_scan = runner.invoke(cli_app, ["image", "scan", "demo", "-w", str(ws), "--json"])
    assert res_scan.exit_code == 0, res_scan.output
    scan_data = json.loads(res_scan.output)
    assert scan_data["flagged_assets"] == 1
    assert scan_data["flag_counts"]["complex_bg"] >= 1
    assert scan_data["flag_counts"]["staggered_x0"] >= 1
    assert scan_data["flag_counts"]["region_overlap"] >= 1

    patch_payload = {
        target_asset_id: [
            {"op": "keep_original", "region_id": "r_002"},
            {
                "op": "split_region",
                "region_id": "r_001",
                "sub_regions": [
                    {
                        "region_id": "r_001a",
                        "bbox": [10, 10, 120, 32],
                        "source_text": "キャメラ",
                        "translated_zh": "摄影机",
                        "erase_mode": "solid_bg",
                        "align": "center",
                    },
                    {
                        "region_id": "r_001b",
                        "bbox": [50, 45, 150, 70],
                        "source_text": "指示",
                        "translated_zh": "指示",
                        "erase_mode": "pill_bg",
                    },
                ],
            },
            {
                "op": "update_region",
                "region_id": "r_001a",
                "translated_zh": "摄影机表头",
            },
            {
                "op": "add_region",
                "region": {
                    "region_id": "r_003",
                    "bbox": [10, 100, 140, 130],
                    "source_text": "補足",
                    "translated_zh": "补充标注",
                    "erase_mode": "solid_bg",
                },
            },
        ]
    }
    patch_file = tmp_path / "patch.json"
    patch_file.write_text(json.dumps(patch_payload, ensure_ascii=False), encoding="utf-8")

    res_img_patch = runner.invoke(
        cli_app, ["image", "patch", "demo", "-f", str(patch_file), "-w", str(ws), "--json"]
    )
    assert res_img_patch.exit_code == 0, res_img_patch.output
    assert json.loads(res_img_patch.output)["applied_actions"] == 4

    res_render = runner.invoke(cli_app, ["image", "render", "demo", "-w", str(ws), "--json"])
    assert res_render.exit_code == 0, res_render.output
    render_data = json.loads(res_render.output)
    assert render_data["rendered_count"] == 1
    assert (book_dir / "05_output" / "localized_assets" / f"{target_asset_id}_zh.png").exists()


