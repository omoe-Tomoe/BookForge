# BookForge

> **面向长篇 EPUB 与原生 PDF 的开源书籍翻译工程框架**  
> 将文档解包、锚点锁定、术语一致性校验、断点续传、图内文字像素级本地化、出版级排版编译与视觉比对封装为确定性工具链（CLI + MCP Server + Unified Book IR）。

[![Version](https://img.shields.io/badge/Version-1.5.1-1f4068.svg)](CHANGELOG.md)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)
[![MCP](https://img.shields.io/badge/MCP-20%20Tools-0f766e.svg)](src/bookforge/mcp_server.py)

## 核心特性

BookForge 通过将**内容数据、图内标注与版面编译彻底解耦**，解决整本书籍翻译中的版面破坏、锚点丢失、术语漂移、配图嵌字难替换、缺字豆腐块与文本溢出等工程问题：

- **统一中间表示（Unified Book IR）**：基于 Pydantic v2 将书籍解包为强类型语义块（标题、正文、引用、列表、表格单元格、图注、脚注、代码块、公式块），支持事务级块检视、合并与修正（`bookforge block`）。
- **SQLite WAL 原子状态机与双向视图**：以 `.bookforge/state.db` 为唯一运行时真相源（断点续传、术语倒排索引、MQM 熔断），支持与 `glossary.json`、`style_guide.md`、`human_review_queue.md` 无损双向同步（`bookforge sync`）。
- **EPUB 原地无损重建**：基于 `ebooklib` 与 `lxml` XPath 原地回填译文，保留原书 CSS、行内样式标签与资源，自动注入中文字体回退样式并执行往返合法性校验。
- **多源语种支持（`en → zh-CN` / `ja → zh-CN`）**：自动识别源语种，支持日文假名残留检测（豁免括号内原词注释）、全角数字归一、日文图注/缩进分段与 PDF 书签分章。
- **原生 PDF 空间解析与双轨重建**：
  - **空间解析**：`pdfplumber` 表格 `bbox` 屏蔽、多行脚注与图注聚类、页眉页脚识别、原色提取与共享 XObject SHA-256 去重；支持 `BasePdfParser` 插件扩展至 `MinerU` 或 `Docling`。
  - **重排轨道（`reflow_typeset`）**：基于 Typst 毫秒级编译中文出版版式，同步导出 PDF、EPUB 与双语 HTML（可选 WeasyPrint 备选）。
  - **版面锁定与出版还原轨道（`layout_preserving`：`overlay_pdf` / `publish_pdf`）**：自动匹配原书衬线/无衬线字体（明朝/宋体自动配对 `STSong`+`STZhongsong` / `NotoSerifCJK`）、默认 1:1 保留原书单页结构与原文版权页脚、实测原生行距 + 紧凑段流、悬挂缩进、多色短语还原、矢量虚线可点击目录、双层 PDF 书签、三级溢出降级、原位替换汉化配图、可选留白注释（`marginal_notes`）及**无损流去重压缩**。
- **图内文字像素级本地化（`bookforge image`）**：基于可选 `[ocr]` 扩展（RapidOCR + OpenCV + Pillow），提供 `extract / scan / patch / render` 完整命令行与 MCP 工具，支持 4 种擦除模式（`default` / `solid_bg` / `inpaint_full_box` / `pill_bg`）、竖排/居中对齐、箭头避让与彩色标记保护。
- **6 项确定性质量门禁与增量影响面**：编译前硬阻断缺漏块、锚点损坏、两级术语违规、数值漂移、源语残留与中文半角标点错误；修改术语后通过倒排索引精准定位并仅重译受影响块（`bookforge impact`）。
- **视觉比对与矢量图表重绘**：逐页渲染并排对比 PNG（支持 `--page-offset`）并验证零缺字；内置基于 Matplotlib 的中文矢量图表重绘（`bookforge chart redraw`）。

## 系统架构

```mermaid
flowchart LR
    User["用户 / 开发者 / MCP 客户端"]
    L1["L1 · 交互入口层<br/>bookforge CLI · bookforge-mcp (20 Tools)"]
    L2["L2 · 状态与知识层<br/>SQLite WAL · 倒排索引 · 块手术 · 双向同步"]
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

## 快速开始

### 安装

需要 Python 3.11+，推荐使用 [uv](https://docs.astral.sh/uv/)：

```bash
git clone https://github.com/omoe-Tomoe/BookForge.git
cd BookForge
uv sync --extra dev

# 或全局安装
uv tool install .
```

按需安装可选扩展：

```bash
uv pip install ".[ocr]"         # 图内文字像素级本地化（RapidOCR + OpenCV）
uv pip install ".[academic]"    # Docling 学术 PDF 解析插件
uv pip install ".[weasyprint]"  # WeasyPrint HTML-to-PDF 备选引擎
uv pip install ".[babeldoc]"    # BabelDOC 扩展探测
```

### 标准翻译与编译流程

```bash
# 1) 初始化工作区（可选 --client claude|cursor|codex|gemini|all 生成 MCP 配置）
bookforge init --workspace ./my-books

# 2) 文档探测与空间/DOM 解析入库
bookforge triage demo_book ./input/book.pdf -w ./my-books
bookforge ingest demo_book -w ./my-books

# 3) 导入两级术语表并审批翻译圣经检查点
bookforge bible upsert demo_book --terms ./glossary.json --title-zh "中文书名" --approve -w ./my-books

# 4) 幂等分块拉取与原子提交（支持随时中断续传）
bookforge chunk next demo_book -w ./my-books --json
bookforge chunk commit demo_book --payload ./translations.json -w ./my-books

# 5) （可选）图内文字本地化：提取 -> 扫描 -> 补丁 -> 渲染
bookforge image extract demo_book -w ./my-books
bookforge image scan demo_book -w ./my-books --json
bookforge image patch demo_book -f ./patches.json -w ./my-books
bookforge image render demo_book -w ./my-books

# 6) 6 项确定性质量门禁 -> 成品编译 -> 逐页视觉对比
bookforge qa run demo_book -w ./my-books
bookforge rebuild demo_book -f publish_pdf -f bilingual_html -w ./my-books
bookforge visual diff demo_book -w ./my-books
```

### MCP Server 接入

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

BookForge 提供 20 个与 CLI 100% 对称的 MCP 工具及 2 个只读资源，完整清单见 [CLI 与 MCP 接口手册](docs/cli_and_mcp.md)。

## Docker 运行

```bash
docker build -t bookforge:latest .
docker run --rm -v "$PWD:/workspace" bookforge:latest triage demo_book /workspace/book.pdf -w /workspace
```

## 基准与实测概览

| 样本 | 重建路线 | 规模 | QA 状态 | 关键指标 | 缺字告警 |
| :--- | :--- | :--- | :---: | :--- | ---: |
| 多章含图 EPUB（合成基准） | `epub_inplace` | 3 章 · 19 块 | PASS *(30.3 ms)* | EPUB + 双语 HTML *(79.0 ms)* | **0** |
| 单栏技术 PDF（合成基准） | `reflow_typeset` | 3 页 · 21 块 | PASS *(29.4 ms)* | Typst PDF + EPUB + HTML *(447.2 ms)* | **0** |
| 双栏学术 PDF（合成基准） | `layout_preserving` | 1 页 · 12 块 | PASS *(37.2 ms)* | 坐标回填 + 矢量重绘 *(810.0 ms)* | **0** |
| 日文图解实务手册（真实样本） | `layout_preserving` | 47 页 · 403 块 · 116 汉化图 | PASS *(0 Error)* | 宋体还原 · 82 目录链接 · 85 书签 · 22.05 MB *(0.87x 原书)* | **0** |

完整数据见 [基准测试与实测基线](docs/benchmark.md)。

## 项目文档

完整导航见 [docs/README.md](docs/README.md)：

- **使用与接口**：[使用指南](docs/user_guide.md) · [CLI 与 MCP 接口手册](docs/cli_and_mcp.md) · [图内文字本地化指南](docs/image_localization_guide.md)
- **架构与开发**：[系统架构与数据模型](docs/architecture.md) · [插件与主题开发指南](docs/plugin_development.md) · [开发、版本与发布规范](docs/development_guide.md)
- **复盘、规划与基线**：[实战复盘与改进记录](docs/retrospective_v1_to_v1.5.md) · [后续迭代路线图](docs/roadmap.md) · [基准测试与实测基线](docs/benchmark.md) · [变更日志](CHANGELOG.md)

## 开发与测试

```bash
uv run ruff check src tests benchmarks
uv run mypy src
uv run pytest tests -v --cov=bookforge
uv build
```

## 开源协议

基于 [Apache License 2.0](LICENSE) 协议开源。
