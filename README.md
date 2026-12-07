# BookForge

> **面向长篇 EPUB 与原生 PDF 的开源书籍翻译工程框架（v1.4.0）**  
> 将文档解包、锚点锁定、术语一致性校验、断点续传、图内文字像素级本地化、出版级排版编译与视觉比对封装为确定性工具链（CLI + MCP Server + Unified Book IR）。

[![Version](https://img.shields.io/badge/Version-1.4.0-1f4068.svg)](CHANGELOG.md)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)
[![MCP](https://img.shields.io/badge/MCP-stdio%20Server-0f766e.svg)](src/bookforge/mcp_server.py)

---

## 为什么选择 BookForge

翻译整本技术书、图解手册或学术论文时，真正的工程难点往往不在单句翻译本身，而在于**版面破坏、公式与脚注丢失、跨章节术语漂移、长文档中断难续传、表格文本混入正文、配图内大量外文标注难以干净替换，以及 PDF 字体气质失真、缺字豆腐块或文本溢出**。

BookForge 通过**内容、图像标注与版面编译彻底解耦**解决这些问题（已在 47 页、403 语义块、116 幅高密度日文图解真实出版物上完成全流程实战交付验证，详见 [实战复盘报告](docs/retrospective_v1_to_v1.4.md)）：

- **统一中间表示（Unified Book IR）**：基于 Pydantic v2 将书籍解包为结构化语义块（标题、正文、引用、列表、表格单元格、图注、脚注、代码块、公式块），译者或外部智能体只读写纯数据块，无需直接修改原始 EPUB/PDF 或排版源码。
- **SQLite WAL 原子状态机与 Git 友好视图**：运行时真相源存储在 `.bookforge/state.db`（支持断点续传、术语倒排索引与原子提交），同时支持与 `glossary.json`、`style_guide.md`、`human_review_queue.md` 等人工可编辑文件双向同步（`bookforge sync`）。
- **EPUB 原地无损重建**：基于 `ebooklib` 与 `lxml` XPath 原地回填译文，保留原书 CSS、行内样式标签（`<em>`、`<strong>`、`<code>`、`<a>`、`<sup>`）、封面、目录与图片资源，自动补充中文字体回退样式并进行往返合法性校验。
- **多源语种支持（`en → zh-CN` / `ja → zh-CN`）**：自动识别英文与日文源文档，支持日文假名残留检测（豁免括号内原词注释）、全角数字归一、日文图注/段落首行全角缩进识别，以及 PDF 书签目录（TOC）自动分章。
- **原生 PDF 空间感知解析与双轨像素级重建**：
  - **空间解析**：`pdfplumber` 表格 `bbox` 屏蔽（防表格渗入正文）、自适应行距多行脚注与多行图注聚类、页眉页脚剔除、正文原色提取与共享 XObject 图片 SHA-256 去重；支持通过 `BasePdfParser` 插件扩展至 `MinerU` 或 `Docling`。
  - **重排轨道（`reflow_typeset`）**：基于 **Typst** 毫秒级编译现代中文出版版式，一键同步导出中文 PDF、EPUB 与双语对照 HTML（可选 WeasyPrint 备选）。
  - **版面锁定与出版还原轨道（`layout_preserving` · `overlay_pdf` / `publish_pdf`）**：自动探测原书衬线/无衬线风格（明朝/宋体原书自动配对 `STSong`+`STZhongsong` / `NotoSerifCJK`）、1:1 保留原书单页结构与原文版权页脚、实测原生舒展行距 + 紧凑连续段流、悬挂缩进、多色短语还原、矢量虚线可点击目录、双层 PDF 书签、三级溢出自适应降级、原位替换汉化配图与可选页面留白注释（`marginal_notes`）。
- **图内文字像素级本地化（`ImageLocalizer` · v1.2–v1.4）**：基于可选 `[ocr]` 扩展（RapidOCR + OpenCV + Pillow），提供 `default` / `solid_bg` / `inpaint_full_box` / `pill_bg` 四种擦除模式、居中对齐、竖排文字、交错 `x0` 避让箭头与彩色标记保护，并在双语 HTML 中自动呈现原图 vs 汉化图并排对比。
- **6 项确定性质量门禁**：在编译前自动阻断缺漏块、锚点损坏、两级术语表违规（`strict` 漏译或命中 `forbidden` 禁用词）、数值/百分比/货币偏移、大段未译源语言（英文/日文假名）残留以及中文正文混入半角标点等问题。
- **视觉对比与矢量图表本地化**：自动将原书与中文译本逐页渲染为并排对比 PNG（支持 `--page-offset`）并检测零缺字告警；内置基于 Matplotlib 的中文矢量图表重绘工具，显式注册静态中文字体与 `DejaVu Sans` 回退链。
- **增量术语修订**：修改单条术语后，通过倒排索引精准定位受影响语义块并仅标记局部待重译，无需全书返工。

---

## 系统架构

```mermaid
flowchart LR
    User["用户 / 开发者 / MCP 客户端"]
    L1["L1 · 交互入口层<br/>bookforge CLI · bookforge-mcp"]
    L2["L2 · 状态与知识层<br/>SQLite WAL · 倒排索引 · 双向同步"]
    L3["L3 · 文档解析层<br/>Triage · EPUB lxml · PDF Spatial · 插件"]
    L4["L4 · 质量门禁层<br/>6 项硬校验 · MQM 熔断 · 影响面追踪"]
    L5["L5 · 重建与视觉层<br/>EPUB · Typst · Publish Overlay · ImageLocalizer · 双语 HTML · 视觉 Diff"]

    User <--> L1
    L1 <--> L2
    L3 -->|"Unified Book IR"| L2
    L2 --> L4
    L4 -->|"校验通过"| L5
    L5 -->|"成品与对比图"| User
```

---

## 快速开始

### 环境要求

- Python **3.11+**
- 推荐安装 [uv](https://docs.astral.sh/uv/)（或使用标准 `pip` / Docker）

### 1. 安装 BookForge

```bash
# 使用 uv 从源码安装（含开发与测试依赖）
git clone https://github.com/omoe-Tomoe/BookForge.git
cd BookForge
uv sync --extra dev

# 或作为全局命令行工具安装
uv tool install .
```

如需启用可选重型插件、图内 OCR 汉化或备选引擎：

```bash
uv pip install ".[ocr]"         # 图内文字像素级本地化（RapidOCR + OpenCV）
uv pip install ".[academic]"    # Docling 学术 PDF 解析插件
uv pip install ".[weasyprint]"  # WeasyPrint HTML-to-PDF 备选引擎
uv pip install ".[babeldoc]"    # BabelDOC 扩展探测
```

### 2. 初始化工作区

```bash
bookforge init --workspace ./my-books
```

若需要同时为本地 MCP 客户端（如 Claude Code、Cursor、Codex CLI、Gemini CLI）生成连接配置文件，可指定 `--client` 参数：

```bash
bookforge init --workspace ./my-books --client claude
# 可选值：none（默认）| claude | cursor | codex | gemini | all
```

### 3. 运行完整翻译与编译流程

```bash
# 1) 自动探测书籍结构与推荐排版路线
bookforge triage demo_book ./input/book.pdf -w ./my-books

# 2) 空间/DOM 解析解包、锁定不可译锚点并写入 SQLite
bookforge ingest demo_book -w ./my-books

# 3) 导入两级术语表、设置中文书名并确认翻译指南检查点
bookforge bible upsert demo_book --terms ./glossary.json --title-zh "中文书名" --approve -w ./my-books

# 4) 幂等拉取待译语义块（自动附带译风指南、前文滑窗与当前块命中的术语子集）
bookforge chunk next demo_book -w ./my-books --json

# 5) 原子提交译文（支持任意中断后断点续传）
bookforge chunk commit demo_book --payload ./translations.json -w ./my-books

# 6) 执行 6 项确定性质量门禁校验
bookforge qa run demo_book -w ./my-books

# 7) 编译目标成品（单栏推荐 pdf/epub/bilingual_html；高密度图解/双栏推荐 publish_pdf/overlay_pdf）
bookforge rebuild demo_book -f publish_pdf -f bilingual_html -w ./my-books

# 8) 生成逐页并排视觉对比 PNG 并检查字库完整性
bookforge visual diff demo_book -w ./my-books
```

### 4. 术语修订后的增量局部更新

编辑 `my-books/books/demo_book/02_bible/glossary.json` 后执行：

```bash
bookforge sync demo_book -w ./my-books
bookforge impact demo_book --term "Context Window" -w ./my-books
bookforge chunk next demo_book -w ./my-books --json   # 仅返回受影响语义块
```

---

## MCP Server 接入（可选）

BookForge 内置标准 stdio 传输的 MCP Server（`bookforge-mcp`），可直接接入支持 MCP 协议的开发工具或桌面客户端：

```json
{
  "mcpServers": {
    "bookforge": {
      "command": "uvx",
      "args": ["bookforge-mcp", "--workspace", "./my-books"]
    }
  }
}
```

命令行启动参数与工具清单详见 [CLI 与 MCP 接口手册](docs/cli_and_mcp.md)。

---

## 核心命令与工具速查

| CLI 命令（`bookforge`） | MCP 工具（`bookforge-mcp`） | 功能说明 |
| :--- | :--- | :--- |
| `init` | `bookforge_init` | 初始化工作区、默认配置与可选 MCP 客户端连接配置 |
| `triage` | `bookforge_triage` | 探测格式、语种、页数、栏数、公式/表格/图片密度并生成 `manifest.json` |
| `ingest` | `bookforge_ingest` | 解析 EPUB/PDF 为 `BookIR`、锁定锚点、SHA-256 图片去重并入库 |
| `chunk next` | `bookforge_get_chunk` | 幂等获取下一批待译块，附带前文上下文与命中术语子集 |
| `chunk commit` | `bookforge_commit_chunk` | 原子写入译文、MQM 评分、2 次重试熔断与倒排索引更新 |
| `bible upsert` / `approve` | `bookforge_bible_upsert` | 维护两级术语表、实体、译风指南、章节摘要与检查点审批 |
| `sync` | `bookforge_sync` | 在人类可编辑 JSON/MD 文件与 SQLite WAL 之间双向同步 |
| `qa run` | `bookforge_qa_gate` | 运行 6 项确定性硬校验，输出结构化缺陷列表与 `PASS`/`BLOCKED` 状态 |
| `impact` | `bookforge_impact` | 基于倒排索引定位术语变更影响的 `block_id` 并标记局部待重译 |
| `rebuild` | `bookforge_rebuild` | QA 通过后确定性编译 `epub` / `pdf` / `overlay_pdf` / `publish_pdf` / `weasyprint_pdf` / `bilingual_html` |
| `visual diff` | `bookforge_visual_diff` | 生成逐页并排对比 PNG（支持 `--page-offset`），标红溢出框并核验零缺字 |
| `chart redraw` | `bookforge_chart_redraw` | 基于 Matplotlib 重绘中文矢量图表（PNG + SVG） |
| `status` | `bookforge_status` | 查看书籍当前阶段、分章进度、QA 状态与人工复核队列规模 |

---

## Docker 运行

镜像预装 Python 3.12、Noto CJK 字库、DejaVu 字体、Poppler 与 Typst，免除本地排版与字库环境配置：

```bash
docker build -t bookforge:latest .
docker run --rm -v "$PWD:/workspace" bookforge:latest triage demo_book /workspace/book.pdf -w /workspace
```

---

## 基准性能与真实书籍实测概览

运行内置基准测试 `uv run python -m benchmarks.run_benchmark` 的合成基线，以及真实复杂日文出版物全流程交付实测数据（详见 [基准测试与实测报告](docs/benchmark.md)）：

| 测试样书 | 重建路线 | 规模 | QA 状态 | 成品能力与关键指标 | 缺字告警 |
| :--- | :--- | :--- | :---: | :--- | ---: |
| 多章含图 EPUB（合成基准） | `epub_inplace` | 3 章 · 19 块 | PASS *(30.3 ms)* | EPUB 原地回填 + 双语 HTML *(79.0 ms)* | **0** |
| 单栏技术 PDF（合成基准） | `reflow_typeset` | 3 页 · 21 块 | PASS *(29.4 ms)* | Typst PDF + EPUB + HTML *(447.2 ms)* | **0** |
| 双栏学术 PDF（合成基准） | `layout_preserving` | 1 页 · 12 块 | PASS *(37.2 ms)* | 坐标回填 + 矢量重绘 *(810.0 ms)* | **0** |
| **《撮ま！準備号》（真实出版物）** | `layout_preserving` | **47 页 · 403 块 · 116 汉化图** | **PASS (0 Error)** | 宋体像素级还原 · 82 目录跳转 · 85 双层书签 · 0 溢出 | **0** |

---

## 项目目录结构

```text
BookForge/
  pyproject.toml                 # 项目元数据、依赖与构建配置（v1.4.0）
  CHANGELOG.md                   # Keep a Changelog 版本演进记录
  Dockerfile                     # 预装 Noto CJK / Poppler / Typst 的容器镜像
  LICENSE                        # Apache-2.0 开源协议
  src/bookforge/
    cli.py                       # Typer CLI 命令行入口
    mcp_server.py                # MCP stdio 服务端入口
    service.py                   # CLI 与 MCP 共享的核心业务编排服务
    workspace.py                 # 工作区初始化与配置生成
    schemas/                     # Pydantic v2 数据模型（BookIR / Bible / Manifest / QA）
    storage/                     # SQLite WAL 状态机、倒排索引与 JSON/MD 双向同步
    parsers/                     # Triage、锚点锁定、EPUB/PDF 解析与 MinerU/Docling 插件
    qa/                          # 6 项确定性硬校验、中文标点规范与术语影响面追踪
    rebuilders/                  # EPUB 回填、Typst 重排、像素级 Overlay/Publish PDF、FrontMatter 与双语 HTML
    visual/                      # ImageLocalizer、VisualDiffRenderer、FontRegistry 与 ChartLocalizer
    templates/                   # 默认工作区说明、译风指南与 Typst 出版主题
  tests/
    fixtures/                    # 内置 EPUB / 单栏 PDF / 双栏 PDF 合成测试样书生成器
    unit/                        # 核心模块单元测试
    e2e/                         # CLI 与 MCP 端到端流水线集成测试
  benchmarks/                    # 可复现端到端性能与质量基准测试
  docs/                          # 完整工程文档、实战复盘、图内本地化指南与长期路线图
```

---

## 项目文档中心

完整导航见 [文档中心总索引（docs/README.md）](docs/README.md)：

- **使用与接口**：[完整使用指南](docs/user_guide.md) · [CLI 与 MCP 接口手册](docs/cli_and_mcp.md) · [图内文字像素级本地化指南](docs/image_localization_guide.md)
- **架构与开发**：[系统架构与数据模型](docs/architecture.md) · [核心开发指导手册](docs/development_guide.md) · [插件与二次开发指南](docs/plugin_development.md)
- **复盘、规划与治理**：[v1.0–v1.4 实战复盘与改进建议报告](docs/retrospective_v1_to_v1.4.md) · [长期工程开发路线图（v1.4→v2.0）](docs/roadmap.md) · [版本管理与长期协作规范](docs/versioning_and_governance.md) · [基准测试与实测报告](docs/benchmark.md) · [CHANGELOG](CHANGELOG.md)

---

## 开发与测试

```bash
uv run ruff check src tests benchmarks   # 代码规范检查
uv run mypy src                          # 静态类型检查
uv run pytest tests -v --cov=bookforge   # 单元测试与端到端测试
uv build                                 # 构建源码包与 Wheel 包
```

## 开源协议

本项目基于 [Apache License 2.0](LICENSE) 协议开源。
