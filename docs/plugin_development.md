# BookForge 插件与主题开发指南

BookForge 为 PDF 解析器、字库配对、Typst 出版主题与图内本地化提供了独立扩展点。代码库结构与开发规范见 [开发、版本与发布规范](development_guide.md)。

## 1. 自定义 PDF 解析插件（`BasePdfParser`）

继承 `bookforge.parsers.base.BasePdfParser` 并调用 `register_pdf_parser` 注册后，即可通过 `--parser` 切换解析后端：

```python
from pathlib import Path

from bookforge.parsers.anchors import AnchorProtector
from bookforge.parsers.base import BasePdfParser, register_pdf_parser
from bookforge.schemas import Block, BlockKind, BookIR, ChapterIR


class CustomOcrPdfParser(BasePdfParser):
    name = "custom_ocr"

    @classmethod
    def is_available(cls) -> bool:
        return True

    def parse(self, source_path: Path, book_slug: str, images_dir: Path) -> BookIR:
        protector = AnchorProtector()
        images_dir.mkdir(parents=True, exist_ok=True)

        source_text = "Sample OCR paragraph with complexity O(n^2)."
        protected, anchors = protector.protect(source_text)

        return BookIR(
            book_slug=book_slug,
            title=source_path.stem,
            source_format="pdf",
            source_path=str(source_path.resolve()),
            chapters=[
                ChapterIR(
                    chapter_id="ch_01",
                    title="Chapter 1",
                    order=0,
                    blocks=[
                        Block(
                            block_id="ch01_p001_b001",
                            chapter_id="ch_01",
                            page=1,
                            order=0,
                            kind=BlockKind.PARAGRAPH,
                            source_text=source_text,
                            protected_text=protected,
                            anchors=anchors,
                        )
                    ],
                )
            ],
        )


register_pdf_parser("custom_ocr", CustomOcrPdfParser)
```

```bash
bookforge ingest my_book --parser custom_ocr
```

内置学术解析适配器位于 `src/bookforge/parsers/plugins/`：
- `mineru`（`MinerUPdfParser`）：解析 MinerU 输出的 `*_content_list.json` 为 `BookIR`。
- `docling`（`DoclingPdfParser`）：解析 Docling 的 `DoclingDocument`（通过 `uv pip install ".[academic]"` 安装）。

## 2. 自定义中文字库（`FontRegistry`）

通过 `BOOKFORGE_FONT_DIR` 优先加载指定目录下的 `.otf` / `.ttf` / `.ttc` 字库：

```bash
export BOOKFORGE_FONT_DIR=/path/to/studio-fonts
```

`FontRegistry`（[font_registry.py](../src/bookforge/visual/font_registry.py)）统一服务于以下引擎：
- **Typst 重排**：`font_dirs()` + `cjk_sans()` / `cjk_serif()`
- **PDF 覆盖层宋体配对**：`cjk_overlay_serif_pair()`（优先 `STSong`+`STZhongsong` 或 `Noto Serif CJK SC`）
- **PDF 覆盖层黑体配对**：`cjk_overlay_pair()`（优先静态单字重字体，避免 `*-VF.ttf` 可变字体细字重回退）
- **Matplotlib 图表重绘**：`configure_matplotlib()` 注册 CJK + `DejaVu Sans` 回退链
- **图内本地化与 Visual Diff**：向 Pillow 提供静态中文字体文件

## 3. 编程调用图内本地化与留白注释

除 `bookforge image extract / scan / patch / render` CLI 与 MCP 工具外，也可直接调用底层模块扩展自定义图像处理流程：

```python
from pathlib import Path
from bookforge.visual import ImageLocalizer, apply_region_patches, scan_manifest_defects

localizer = ImageLocalizer()
manifest = localizer.extract_regions(
    asset_id="img_002",
    image_path=Path("01_ingest/images/img_002.png"),
    pages=[5],
)
report = scan_manifest_defects(manifest)
apply_region_patches(
    [manifest],
    {
        "img_002": [
            {
                "op": "update_region",
                "region_id": manifest.regions[0].region_id,
                "translated_zh": "摄影机",
                "erase_mode": "solid_bg",
                "align": "center",
            }
        ]
    },
)
localizer.apply_translations(manifest, Path("05_output/localized_assets/img_002_zh.png"))
```

对于需完整保留原画的区域，可在 `PdfOverlayBuilder.rebuild()` 中传入 `marginal_notes` 在页面留白处添加对照注释，详见 [图内文字本地化指南](image_localization_guide.md)。

## 4. 定制 Typst 出版主题与可选封面页

- 默认中文重排模板位于 [book_theme.typ](../src/bookforge/templates/typst/book_theme.typ)。编译后的源码会保存在 `05_output/<book_slug>_zh.typ`，可直接调整开本、页边距、页眉页脚与行距后重新编译。
- 可选 2 页出版封面与术语卡位于 [front_matter.py](../src/bookforge/rebuilders/front_matter.py)，可在调用 `PdfOverlayBuilder().rebuild(..., publish_edition=True, add_front_matter=True)` 时显式开启。
