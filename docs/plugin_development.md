# BookForge 插件与二次开发指南

BookForge 在保持默认核心依赖轻量的同时，为 PDF 解析器、字体配置与 Typst 出版版式提供了清晰的扩展点。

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

## 2. 自定义中文字库（`FontRegistry`）

设置环境变量 `BOOKFORGE_FONT_DIR` 可优先加载指定目录下的商业或开源中文字体（`.otf` / `.ttf` / `.ttc`）：

```bash
export BOOKFORGE_FONT_DIR=/path/to/studio-fonts
```

`FontRegistry` 会统一为以下组件提供字体路径与家族名：
- Typst 排版编译（`font_paths`）
- PyMuPDF HarfBuzz 坐标回填与字体子集化（优先选择静态单字重字体以避免可变字体细字重回退）
- Matplotlib 矢量图表本地化重绘（通过 `font_manager.addfont()` 显式注册 CJK + `DejaVu Sans` 回退链）
- Visual Diff 对比图标题栏渲染

---

## 3. 定制 Typst 出版主题

默认中文出版模板位于 [book_theme.typ](../src/bookforge/templates/typst/book_theme.typ)。

编译完成后，源码会自动保留在 `books/<book_slug>/05_output/<book_slug>_zh.typ`。你可以直接调整模板中的开本尺寸（如 B5、16 开、6×9 in）、页边距、页眉页脚、标题配色或行距，重新编译即可产出定制化印前 PDF。

---

## 4. 本地开发与代码规范

```bash
# 安装全部开发依赖
uv sync --extra dev

# 代码静态检查与格式化校验
uv run ruff check src tests benchmarks

# 严格类型检查
uv run mypy src

# 运行全量单元测试与端到端测试（含覆盖率报告）
uv run pytest tests -v --cov=bookforge --cov-report=term-missing

# 构建分发包
uv build
```
