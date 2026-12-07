# BookForge 插件与二次开发指南（v1.4.0）

BookForge 在保持默认核心依赖轻量的同时，为 PDF 解析器、中文字库配对、Typst 出版版式、图内文字擦除渲染与页面留白注释提供了清晰的扩展点。完整的代码库开发规范与 SOP 请同时参阅 [核心开发指导手册](development_guide.md)。

---

## 1. 开发自定义 PDF 解析插件（`BasePdfParser`）

如需对接 OCR 引擎、古籍竖排识别、手写体识别或专用科研 PDF 解析服务，可继承 `bookforge.parsers.base.BasePdfParser` 并调用 `register_pdf_parser` 注册：

```python
from pathlib import Path

from bookforge.parsers.anchors import AnchorProtector
from bookforge.parsers.base import BasePdfParser, register_pdf_parser
from bookforge.schemas import Block, BlockKind, BookIR, ChapterIR


class CustomOcrPdfParser(BasePdfParser):
    name = "custom_ocr"

    @classmethod
    def is_available(cls) -> bool:
        # 探测外部依赖或二进制是否就绪，避免影响默认安装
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

注册后即可通过 CLI 或 MCP 直接切换解析器：

```bash
bookforge ingest my_book --parser custom_ocr
```

### 内置学术解析适配器

`src/bookforge/parsers/plugins/` 内置两套重型学术 PDF 插件适配器：
- **`mineru`**（`MinerUPdfParser`）：将 MinerU（`mineru` / `magic-pdf`）生成的 `*_content_list.json`（含行间 LaTeX 公式、脚注与图片）转换为 `BookIR`，并对图片执行 SHA-256 去重。
- **`docling`**（`DoclingPdfParser`）：将 Docling 的 `DoclingDocument` 字典转换为 `BookIR`（可通过 `uv pip install ".[academic]"` 安装）。

---

## 2. 自定义中文字库与宋体/黑体出版配对（`FontRegistry`）

设置环境变量 `BOOKFORGE_FONT_DIR` 可优先加载指定目录下的商业或开源中文字体（`.otf` / `.ttf` / `.ttc`）：

```bash
export BOOKFORGE_FONT_DIR=/path/to/studio-fonts
```

`FontRegistry`（[font_registry.py](../src/bookforge/visual/font_registry.py)）统一为各渲染引擎提供字体路径、家族名与 Regular/Bold 出版配对：
- **Typst 排版编译**：`font_dirs()` + `cjk_sans()` / `cjk_serif()`
- **PyMuPDF 覆盖层宋体配对（v1.3 新增）**：`cjk_overlay_serif_pair()` 优先匹配 `STSONG.TTF` + `STZHONGS.TTF` 或 `NotoSerifCJKsc-Regular.otf` + `NotoSerifCJKsc-Bold.otf`，用于像素级还原日文明朝/中文宋体原书
- **PyMuPDF 覆盖层黑体配对**：`cjk_overlay_pair()` 优先匹配静态单字重 `NotoSansCJKsc` / `msyh.ttc`+`msyhbd.ttc` / `Deng.ttf`+`Dengb.ttf`，规避可变字体（`*-VF.ttf`）细字重回退
- **Matplotlib 矢量图表重绘**：`configure_matplotlib()` 通过 `font_manager.addfont()` 显式注册 CJK + `DejaVu Sans` 回退链
- **图内文字本地化 & Visual Diff**：分别为 `ImageLocalizer`（Pillow）与 `VisualDiffRenderer` 提供静态字体文件

---

## 3. 编程调用图内本地化与 PDF 留白注释（v1.4）

在 v1.5 `bookforge image *` 命令行落地前，开发者可直接调用 `ImageLocalizer` 与 `PdfOverlayBuilder` 扩展自定义图像处理流程：

```python
from pathlib import Path
from bookforge.visual.image_localizer import (
    ImageLocalizationManifest,
    ImageLocalizer,
    ImageTextRegion,
)

localizer = ImageLocalizer()
# 1. 自动提取图中日文/英文文本区域
manifest = localizer.extract_regions(
    asset_id="img_002",
    image_path=Path("01_ingest/images/img_002.png"),
    pages=[5],
)

# 2. 对特定单元格/暗底照指定 v1.4 精细擦除模式与对齐方式
for region in manifest.regions:
    if region.source_text.strip() == "キャメラ":
        region.translated_zh = "摄影机"
        region.erase_mode = "solid_bg"
        region.align = "center"

# 3. 渲染本地化图片（自动执行双通道擦除 + 避让渲染）
localizer.apply_translations(manifest, Path("05_output/localized_assets/img_002_zh.png"))
```

对于不适合破坏原画的局部插图，可在 `PdfOverlayBuilder.rebuild()` 中传入 `marginal_notes`（按 1-based 页码映射的留白注释列表），详见 [图内文字本地化指南 §4.5](image_localization_guide.md#45-极度密集不可破坏图形的降级方案marginal_notes)。

---

## 4. 定制 Typst 出版主题与可选封面页

- 默认中文重排出版模板位于 [book_theme.typ](../src/bookforge/templates/typst/book_theme.typ)，编译完成后源码自动保留在 `books/<book_slug>/05_output/<book_slug>_zh.typ`，可直接调整开本尺寸（如 B5、16 开、6×9 in）、页边距、页眉页脚与行距后重新编译。
- 如需在 `publish_pdf` 中启用 2 页出版封面与术语速查卡，可定制 [front_matter.py](../src/bookforge/rebuilders/front_matter.py) 并在调用 `PdfOverlayBuilder().rebuild(..., publish_edition=True, add_front_matter=True)` 时显式开启。

---

## 5. 本地开发与代码规范

```bash
# 安装全部开发与可选 OCR 依赖
uv sync --extra dev
uv pip install ".[ocr]"

# 代码静态检查与格式化校验
uv run ruff check src tests benchmarks

# 严格类型检查
uv run mypy src

# 运行全量单元测试与端到端测试（含覆盖率报告）
uv run pytest tests -v --cov=bookforge --cov-report=term-missing

# 构建分发包
uv build
```
