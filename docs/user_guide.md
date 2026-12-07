# BookForge 完整使用指南（v1.4.0）

本指南面向翻译团队、技术出版作者与软件开发者，详细介绍如何使用 BookForge 完成 EPUB 与原生 PDF 书籍的结构化翻译、图内文字像素级本地化、质量校验、出版级排版编译与持续维护。

---

## 1. 安装与环境准备

### 1.1 本地安装

BookForge 需要 **Python 3.11+**，推荐使用 `uv` 进行依赖管理：

```bash
# 克隆仓库并创建虚拟环境
git clone https://github.com/omoe-Tomoe/BookForge.git
cd BookForge
uv sync --extra dev

# 验证命令行入口（v1.4.0）
uv run bookforge --version
uv run bookforge-mcp --help
```

全局安装（任意目录直接运行 `bookforge` 与 `bookforge-mcp`）：

```bash
uv tool install .
```

### 1.2 可选扩展依赖

核心安装默认轻量，涵盖 EPUB 解析重建、PDF 空间解析、Typst 重排、PyMuPDF 像素级坐标回填、双语 HTML、Matplotlib 矢量图表重绘与视觉 Diff。按需安装扩展：

| Extra 名称 | 安装命令 | 用途 |
| :--- | :--- | :--- |
| **`ocr`** | `uv pip install ".[ocr]"` | **v1.2+ 新增**：启用 `ImageLocalizer`（RapidOCR + OpenCV），支持对 PDF/EPUB 配图内的日文/英文标注进行像素级汉化 |
| `academic` | `uv pip install ".[academic]"` | 启用 Docling 高密度公式/科研论文 PDF 解析插件 |
| `weasyprint` | `uv pip install ".[weasyprint]"` | 启用 WeasyPrint HTML-to-PDF 备选重排引擎 |
| `babeldoc` | `uv pip install ".[babeldoc]"` | 启用 BabelDOC 覆盖层探测支持 |
| `dev` | `uv sync --extra dev` | 安装 pytest、coverage、ruff、mypy 开发工具链 |

### 1.3 字库说明

BookForge 通过 `FontRegistry` 自动探测跨平台中文字体（Windows `C:\Windows\Fonts`、Linux `/usr/share/fonts`、macOS `/System/Library/Fonts` 与 `/Library/Fonts`），并在 PDF 覆盖层中**自动匹配原书衬线/无衬线风格**：
- 原书为明朝/宋体（如日文 `KozMinPr6N-Regular`）：优先选用 `STSong` + `STZhongsong` 或 `Noto Serif CJK SC`；
- 原书为黑体/无衬线：优先选用 `Noto Sans CJK SC` 或 `Microsoft YaHei` Regular + Bold。

也可通过环境变量指定自定义字体目录：

```bash
export BOOKFORGE_FONT_DIR=/path/to/your/cjk-fonts
```

---

## 2. 初始化工作区与目录结构

创建独立工作区以管理多本书籍项目（**建议将书籍工作区放在开源代码仓库之外**，避免版权素材混入 Git）：

```bash
bookforge init --workspace ./my-books
```

若希望同时生成本地 MCP 客户端配置（`.mcp.json`、`.cursor/mcp.json`、`.codex/bookforge.toml`、`.gemini/settings.json`），可通过 `--client` 指定：

```bash
bookforge init --workspace ./my-books --client all
```

每本书籍在工作区中的标准目录如下：

```text
my-books/
  bookforge.config.json                    # 工作区全局默认配置
  WORKFLOW.md                              # 快速工作流备忘
  books/<book_slug>/
    .bookforge/state.db                    # SQLite WAL 运行时状态库（唯一真相源）
    manifest.json                          # 书籍探测报告、路线配置与章节进度
    01_ingest/
      book_ir.json                         # 完整 Unified Book IR 导出视图
      images/                              # SHA-256 去重后的原书图片资源
      image_regions_zh_polished.json       # （可选）图内文字像素级本地化清单
    02_bible/
      glossary.json                        # 人工可编辑两级术语表
      entities.json                        # 专有名词与实体对照表
      style_guide.md                       # 中文出版译风指南
      summaries.json                       # 章节摘要（用于跨章上下文衔接）
    03_translation/chapters/               # 按章导出的翻译 JSON 视图
    04_qa/
      latest_qa_report.json                # 最近一次确定性 QA 校验报告
      human_review_queue.md                # 超过重试上限的人工复核清单
      layout_overflow_warnings.json        # PDF 覆盖层三级溢出告警清单
    05_output/
      localized_assets/                    # 图内汉化 PNG 与矢量重绘图表（PNG/SVG）
      <book_slug>_publish_zh.pdf           # 出版级像素还原 PDF（含目录跳转与双层书签）
      <book_slug>_overlay_zh.pdf           # 标准坐标覆盖层 PDF
      <book_slug>_zh.pdf / _zh.epub        # Typst 重排 PDF / 中文 EPUB
      <book_slug>_bilingual.html           # 独立双语对照 HTML（含原图 vs 汉化图）
    06_visual_diff/                        # 逐页并排视觉对比 PNG
```

---

## 3. 全流程分步操作

### 步骤 1：文档探测与路线选择（`triage`）

```bash
bookforge triage my_book ./source/book.pdf -w ./my-books
```

`triage` 会自动分析书籍格式、页数/章数、平均栏数、扫描页比例、公式密度、表格数量、图片去重数量与脚注分布，并自动推荐路线：
- **EPUB 文件**：默认采用 `epub_inplace`（原地 DOM 回填）。
- **单栏原生 PDF**：默认推荐 `reflow_typeset`（Typst 现代中文重排，可同时导出 PDF、EPUB 与双语 HTML）。
- **双栏学术 PDF 或高密度插图混排手册**：默认推荐 `layout_preserving`（原版坐标擦除回填、原书字色/字体气质还原与三级溢出降级）。
- **源语种自动探测**：自动识别英文（`en`）、日文（`ja`）与中文（`zh`）源文本。

### 步骤 2：空间/DOM 解析与锚点锁定（`ingest`）

```bash
bookforge ingest my_book -w ./my-books

# 如需指定可选学术解析插件（如已安装 Docling 或 MinerU）
bookforge ingest my_book --parser docling -w ./my-books
```

解析阶段会自动锁定以下不可译元素为编号锚点占位符（例如 `{{FORMULA_1}}`、`{{FOOTNOTE_1}}`、`{{URL_1}}`、`{{CODE_1}}`、`{{INLINE_1_OPEN}}`）：
- LaTeX 行内/行间公式及复杂度记号（如 `O(n^2)`、`$E = mc^2$`）
- URL、邮箱与行内代码片段
- 脚注角标与 EPUB 行内 HTML 标签（`<code>`、`<sup>`、`<em>`、`<strong>`、`<a>` 等）

重复执行 `ingest` 时，默认按 `block_id + source_hash` 保留已有译文；如需清空旧译文，可附加 `--overwrite-translations`。

### 步骤 3：构建翻译圣经与检查点审批（`bible`）

在开始正文翻译前，先建立两级术语表、实体表与译风指南：

`glossary_seed.json` 示例：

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
    "note": "优先译为“延迟”，图表标签可视语境使用“时延”"
  }
]
```

导入并审批检查点：

```bash
bookforge bible upsert my_book \
  --terms ./glossary_seed.json \
  --title-zh "书籍中文标题" \
  --workspace ./my-books

# 人工检查 02_bible/glossary.json 与 style_guide.md 后确认检查点
bookforge bible approve my_book -w ./my-books
```

### 步骤 4：分块拉取、翻译提交与断点续传（`chunk`）

拉取下一批待译（`pending` / `needs_revision` / `stale`）语义块：

```bash
bookforge chunk next my_book --max-tokens 1800 -w ./my-books --json
```

返回包中自动装配：
- 当前书籍 `style_guide.md`
- 上一章中文摘要（`previous_chapter_summary`）
- 同章前 2–3 段已译文（`preceding_context`）
- 经边界正则精准匹配当前块原文的术语子集与实体子集（`matched_glossary`、`matched_entities`）

翻译时需原样保留所有 `{{...}}` 锚点，然后准备提交 JSON 文件（如 `commit.json`）：

```json
[
  {
    "block_id": "ch01_p001_b001",
    "draft_zh": "初稿译文...",
    "final_zh": "润色后的正式译文，完整保留 {{FORMULA_1}} 与 {{FOOTNOTE_1}}。",
    "mqm_score": 96.0
  }
]
```

提交至状态机：

```bash
bookforge chunk commit my_book --payload ./commit.json -w ./my-books
```

**断点续传与 MQM 熔断规则**：
- 已完成块不会被重复拉取，也不会修改其 `updated_at` 时间戳，支持任意时刻中断重启。
- 提交 `mqm_score`（或四维 `mqm_breakdown`：准确性 35%、流畅度 25%、术语一致性 25%、文风贴合度 15%）后：
  - `>= 90`：自动标记为 `approved`。
  - `< 90`：自动进入 `needs_revision` 并递增重试计数；单块连续 2 次不达标将触发熔断，转入 `human_review` 并写入 `04_qa/human_review_queue.md` 等待人工处理。

### 步骤 5：运行 6 项确定性质量门禁（`qa run`）

```bash
bookforge qa run my_book -w ./my-books
```

门禁逐块校验 6 类硬指标：
1. **块完整性**：无空译文、无重复 `block_id`、阅读顺序单调递增。
2. **锚点 100% 保真**：所有 `{{...}}` 占位符数量与原文完全一致，无伪造或损坏占位符。
3. **两级术语表一致性**：`strict` 术语漏译或命中 `forbidden` 禁用词触发 `ERROR` 阻断；`soft` 术语偏离给出 `WARNING` 提示。
4. **数值/百分比/货币一致性**：精确保留数字、百分比与币种数值（自动归一化全角数字 `０–９`，并兼容“万”“亿”与中文数字一至十）。
5. **未译源语言残留检测**：针对英文源拦截连续 5 个及以上未译英文正文词或全段漏译；针对日文源拦截正文残留平假名（自动豁免括号内的术语原词注释如 `（...）`）。
6. **中文排版标点规范**：拦截混入中文正文的半角 `, ; : ! ?` 标点（自动豁免数字千分位如 `1,000`、时间 `10:30`、URL 与代码片段）。

只要存在任意 `ERROR`，返回码为 `2` 并阻止后续 `rebuild` 构建。

### 步骤 6：（可选）图内文字像素级本地化与图表重绘

对于含大量嵌字示意图/律表的书籍，可在编译前完成图内汉化并注册至 SQLite `images.localized_path`：
- **数据统计类图表**：使用内置矢量重绘命令 `bookforge chart redraw`（见第 4 节）。
- **技术示意图 / 律表 / 界面截图**：使用 `ImageLocalizer`（需安装 `.[ocr]`）执行 OCR 提取、术语一致翻译、4 种擦除模式选型（`default` / `solid_bg` / `inpaint_full_box` / `pill_bg`）与多模态逐图精修，完整流程见 [图内文字像素级本地化工程指南](image_localization_guide.md)。

### 步骤 7：成品编译与多模态视觉核验（`rebuild` & `visual diff`）

```bash
# 单栏 PDF：同时编译中文 Typst PDF、EPUB 与双语对照 HTML
bookforge rebuild my_book -f pdf -f epub -f bilingual_html -w ./my-books

# 高密度图解/双栏 PDF：出版级像素还原 PDF（自动宋体配对 + 汉化图替换 + 矢量目录跳转 + 双层书签）
bookforge rebuild my_book -f publish_pdf -f overlay_pdf -f bilingual_html -w ./my-books

# EPUB 原书：原地 DOM 回填 + 双语对照 HTML
bookforge rebuild my_book -f epub -f bilingual_html -w ./my-books
```

针对 PDF 成品，运行逐页并排视觉对比：

```bash
# 默认 1:1 单页结构对比（自动优先选择 *_publish_zh.pdf）
bookforge visual diff my_book -w ./my-books --dpi 150

# 若显式启用了 2 页前置封面/术语卡，通过 --page-offset 对齐正文页码
bookforge visual diff my_book --page-offset 2 -w ./my-books --dpi 150
```

在 `06_visual_diff/` 目录查看生成的 `page_001_diff.png` 等对比图，核验：
- `glyph_missing_warnings` 为空（零缺字/豆腐块）。
- 原书单页结构、页脚版权、字体风格、行距段距及全部汉化配图细节还原到位。
- 如出现红框 `OVERFLOW` 标注，可根据 `04_qa/layout_overflow_warnings.json` 精简对应块译文后快速重编译。

---

## 4. 图表矢量重绘（`chart redraw`）

对于数据柱状图、分组柱状图或折线图，可通过结构化 JSON 规格直接重绘高清中文 PNG 与 SVG 并自动绑定到对应图片资源：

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

重绘完成后重新执行 `bookforge rebuild`，中文图表将自动替换到 EPUB、Typst PDF、Overlay PDF、Publish PDF 与双语 HTML 的对应位置。

---

## 5. 术语变更后的增量维护（`sync` & `impact`）

当你在编辑器中手动修改 `books/my_book/02_bible/glossary.json` 或 `style_guide.md` 后：

```bash
# 1) 将文件修改吸收回 SQLite 并重建倒排索引
bookforge sync my_book --direction import -w ./my-books

# 2) 基于倒排索引计算精确受影响的 block_id 并标记为 stale
bookforge impact my_book --term "Latency" -w ./my-books

# 3) 仅拉取并重译受影响的语义块，随后重跑 QA 与编译
bookforge chunk next my_book -w ./my-books --json
```

未受影响的章节与语义块将保持 `approved` 状态与原有时间戳不变。

---

## 6. 进度查看与 MCP 客户端集成

随时查看项目状态面板：

```bash
bookforge status my_book -w ./my-books
```

如需在支持 MCP 的客户端（Claude Code、Cursor、Codex CLI、Gemini CLI 等）中调用 BookForge，运行 `bookforge init -w ./my-books --client <target>` 生成配置文件，或手动启动 `bookforge-mcp --workspace ./my-books`。完整参数见 [CLI 与 MCP 接口手册](cli_and_mcp.md)。
