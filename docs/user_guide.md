# BookForge 使用指南

本指南说明如何使用 BookForge 完成 EPUB 与原生 PDF 书籍的结构化翻译、图内文字本地化、质量门禁校验、出版级排版编译与增量维护。

## 1. 安装与环境准备

### 1.1 本地安装

需要 Python 3.11+，推荐使用 `uv`：

```bash
git clone https://github.com/omoe-Tomoe/BookForge.git
cd BookForge
uv sync --extra dev

uv run bookforge --version
uv run bookforge-mcp --help
```

全局安装：

```bash
uv tool install .
```

### 1.2 可选扩展依赖

| Extra | 安装命令 | 用途 |
| :--- | :--- | :--- |
| `ocr` | `uv pip install ".[ocr]"` | 图内文字像素级本地化（RapidOCR + OpenCV） |
| `academic` | `uv pip install ".[academic]"` | Docling 学术 PDF 解析插件 |
| `weasyprint` | `uv pip install ".[weasyprint]"` | WeasyPrint HTML-to-PDF 备选重排引擎 |
| `babeldoc` | `uv pip install ".[babeldoc]"` | BabelDOC 扩展探测 |
| `dev` | `uv sync --extra dev` | pytest、coverage、ruff、mypy 开发工具链 |

### 1.3 字库配置

`FontRegistry` 自动探测跨平台系统字体目录（Windows `C:\Windows\Fonts`、Linux `/usr/share/fonts`、macOS `/System/Library/Fonts` 与 `/Library/Fonts`），并在 PDF 覆盖层中自动匹配原书衬线/无衬线风格（明朝/宋体原书优先匹配 `STSong` + `STZhongsong` 或 `Noto Serif CJK SC`；黑体原书优先匹配 `Noto Sans CJK SC` 或 `Microsoft YaHei`）。

如需指定自定义字库目录：

```bash
export BOOKFORGE_FONT_DIR=/path/to/your/cjk-fonts
```

## 2. 工作区初始化与目录结构

将书籍翻译工作区放在 BookForge 代码仓库之外，避免受版权保护的原书与成品混入版本库：

```bash
bookforge init --workspace ./my-books

# 同时生成本地 MCP 客户端配置（none|claude|cursor|codex|gemini|all）
bookforge init --workspace ./my-books --client all
```

单本书籍标准目录：

```text
my-books/
  bookforge.config.json
  WORKFLOW.md
  books/<book_slug>/
    .bookforge/state.db                  # SQLite WAL 运行时状态库（真相源）
    manifest.json                        # 探测指标、路线配置与章节进度
    01_ingest/
      book_ir.json                       # Unified Book IR 导出视图
      images/                            # SHA-256 去重后的原书图片
      image_regions.json                 # 图内文字本地化区域清单
    02_bible/
      glossary.json                      # 两级术语表（人工可编辑）
      entities.json                      # 专有名词与实体表
      style_guide.md                     # 中文译风指南
      summaries.json                     # 章节摘要
    03_translation/chapters/             # 分章译文 JSON 视图
    04_qa/
      latest_qa_report.json              # 最近一次 6 项确定性 QA 报告
      human_review_queue.md              # 超过重试上限的人工复核队列
      layout_overflow_warnings.json      # PDF 覆盖层三级溢出告警
    05_output/
      localized_assets/                  # 图内汉化 PNG 与矢量重绘图表
      <book_slug>_publish_zh.pdf         # 出版级像素还原 PDF
      <book_slug>_overlay_zh.pdf         # 标准坐标覆盖层 PDF
      <book_slug>_zh.pdf / _zh.epub      # Typst 重排 PDF / 中文 EPUB
      <book_slug>_bilingual.html         # 双语对照 HTML（含原图 vs 汉化图）
    06_visual_diff/                      # 逐页并排视觉对比 PNG
```

## 3. 全流程操作步骤

### 步骤 1：文档探测（`triage`）

```bash
bookforge triage my_book ./source/book.pdf -w ./my-books
```

自动识别源语种（`en`/`ja`/`zh`）、格式、页数、栏数、扫描率、公式与表格密度，并推荐解析器与重建路线：
- EPUB：`epub_inplace`（原地 DOM 回填）
- 单栏原生 PDF：`reflow_typeset`（Typst 中文重排，可同步导出 PDF、EPUB、双语 HTML）
- 双栏或高密度图文 PDF：`layout_preserving`（像素级坐标回填、保留原版结构）

### 步骤 2：解析入库与必要块修正（`ingest` & `block`）

```bash
bookforge ingest my_book -w ./my-books
# 指定学术解析插件：
bookforge ingest my_book --parser docling -w ./my-books
```

解析阶段自动将公式、URL、代码、脚注角标及 EPUB 行内标签锁定为 `{{...}}` 锚点。重复入库默认按 `block_id + source_hash` 保留既有译文；如需重置可加 `--overwrite-translations`。

若个别复杂版面页面存在误拆块或坐标偏差，使用事务级块编辑命令修正（自动重算 `protected_text`、`anchors`、`source_hash` 与倒排索引）：

```bash
bookforge block inspect my_book --page 19 -w ./my-books --json
bookforge block merge my_book ch04_p019_b004 -s ch04_p019_b010 -w ./my-books
bookforge block patch my_book ch02_p007_b006 --bbox "[56, 320, 480, 390]" -w ./my-books
```

### 步骤 3：翻译圣经与检查点审批（`bible`）

准备两级术语表 `glossary_seed.json`：

```json
[
  {
    "term_id": "t_001",
    "en": "Context Window",
    "zh": "上下文窗口",
    "strict": true,
    "aliases": [],
    "forbidden": ["内容窗口", "语境窗"],
    "keep_en": false,
    "scope": "global",
    "note": "核心术语，全书保持唯一译法"
  },
  {
    "term_id": "t_002",
    "en": "Latency",
    "zh": "延迟",
    "strict": false,
    "aliases": ["时延", "耗时"],
    "forbidden": ["潜伏期"],
    "keep_en": false,
    "scope": "global",
    "note": "正文优先译为“延迟”，图表标签可用“时延”"
  }
]
```

导入并审批检查点：

```bash
bookforge bible upsert my_book --terms ./glossary_seed.json --title-zh "书籍中文标题" -w ./my-books
bookforge bible approve my_book -w ./my-books
```

### 步骤 4：分块翻译与断点续传（`chunk`）

```bash
bookforge chunk next my_book --max-tokens 1800 -w ./my-books --json
```

返回包自动附带译风指南、上一章摘要、前文滑窗译文及命中当前块的术语/实体子集。保留所有 `{{...}}` 锚点后，提交译文 JSON：

```json
[
  {
    "block_id": "ch01_p001_b001",
    "draft_zh": "初稿译文...",
    "final_zh": "正式译文，保留 {{FORMULA_1}} 与 {{FOOTNOTE_1}}。",
    "mqm_score": 96.0
  }
]
```

```bash
bookforge chunk commit my_book --payload ./commit.json -w ./my-books
```

`mqm_score >= 90` 自动标记为 `approved`；低于阈值进入 `needs_revision`，单块连续 2 次不达标将熔断写入 `04_qa/human_review_queue.md`。

### 步骤 5：6 项确定性质量门禁（`qa run`）

```bash
bookforge qa run my_book -w ./my-books
```

逐块硬校验：块完整性、锚点 100% 保真、两级术语表一致性（`strict` 与 `forbidden`）、数值/百分比/货币一致性、未译源语残留（英文/日文假名，豁免括号内原词注）及中文标点规范。存在任意 `ERROR` 返回退出码 `2` 并阻断 `rebuild`。

### 步骤 6：（可选）图内文字本地化与图表矢量重绘

**图内文字本地化（需安装 `.[ocr]`）**：

```bash
# 1) 提取全书图片文字区域与色值 -> 01_ingest/image_regions.json
bookforge image extract my_book -w ./my-books

# 2) 完成 translated_zh 填充后执行缺陷扫描
bookforge image scan my_book -w ./my-books --json

# 3) 应用精修补丁（update_region / split_region / keep_original / add_region）
bookforge image patch my_book -f ./image_patches.json -w ./my-books

# 4) 渲染汉化 PNG 并自动绑定至 SQLite
bookforge image render my_book -w ./my-books

# 5) 对汉化图二次扫描验证零残余假名
bookforge image scan my_book --ocr-residual -w ./my-books --json
```

完整擦除模式选型与疑难版式范式见 [图内文字本地化指南](image_localization_guide.md)。

**数据统计图表矢量重绘（`chart redraw`）**：

```bash
bookforge chart redraw my_book img_001 --spec ./chart_spec.json -w ./my-books
```

`chart_spec.json` 示例：

```json
{
  "chart_type": "bar",
  "title": "不同上下文窗口下的推理延迟对比",
  "x_label": "上下文窗口（词元数）",
  "y_label": "延迟（毫秒 ms）",
  "categories": ["8K", "32K", "64K", "128K"],
  "series": [
    { "label": "优化后延迟", "values": [12.4, 18.5, 29.0, 44.2] }
  ]
}
```

### 步骤 7：成品编译与视觉比对（`rebuild` & `visual diff`）

```bash
# 单栏原生 PDF
bookforge rebuild my_book -f pdf -f epub -f bilingual_html -w ./my-books

# 高密度图解 / 双栏 PDF（像素级无损压缩出版版 + 双语 HTML）
bookforge rebuild my_book -f publish_pdf -f overlay_pdf -f bilingual_html -w ./my-books

# EPUB 原书
bookforge rebuild my_book -f epub -f bilingual_html -w ./my-books
```

生成逐页并排视觉对比 PNG：

```bash
bookforge visual diff my_book -w ./my-books --dpi 150
# 若显式添加了前置封面页，可加 --page-offset N 对齐正文页码
```

核对 `06_visual_diff/` 中的对比图与返回结果：`glyph_missing_warnings` 为空且无 `OVERFLOW` 红框标注即达标。

## 4. 术语修订后的增量维护（`sync` & `impact`）

手动编辑 `02_bible/glossary.json` 或 `style_guide.md` 后：

```bash
bookforge sync my_book --direction import -w ./my-books
bookforge impact my_book --term "Latency" -w ./my-books
bookforge chunk next my_book -w ./my-books --json
```

仅受影响块会被标记为 `stale`，未受影响章节保持 `approved` 状态不变。

## 5. 状态查看与 MCP 接入

```bash
bookforge status my_book -w ./my-books
bookforge-mcp --workspace ./my-books
```

全部 CLI 参数与 20 个 MCP 工具定义见 [CLI 与 MCP 接口手册](cli_and_mcp.md)。
