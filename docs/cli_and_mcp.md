# BookForge CLI 与 MCP 接口参考手册（v1.4.0）

BookForge 提供面向人类与自动化的命令行工具（`bookforge`）以及标准 Model Context Protocol 服务端（`bookforge-mcp`）。两者共同调用 [service.py](../src/bookforge/service.py) 中的 `BookForgeService`。

---

## 1. CLI 命令参考（`bookforge`）

所有子命令均支持：
- `-w, --workspace PATH`：指定工作区根目录（默认为当前目录 `.`）。
- `--json`：输出纯净的机器可读 JSON（便于脚本管道与自动化集成）。

### 1.1 全局选项

```bash
bookforge --version    # 打印当前版本号（v1.4.0）
bookforge --help       # 查看全部子命令帮助
```

### 1.2 工作区与书籍生命周期命令

#### `bookforge init`
初始化工作区目录、默认配置文件 `bookforge.config.json`、`WORKFLOW.md` 及可选 MCP 客户端配置。

```bash
bookforge init [-w PATH] [-c none|claude|cursor|codex|gemini|all] [--overwrite] [--json]
```

#### `bookforge triage <book_slug> <source_path>`
探测 `.epub` 或 `.pdf` 源文件的结构特征，生成 `manifest.json` 并推荐解析器与重建路线。

```bash
bookforge triage my_book ./source/book.pdf -w ./my-books [--json]
```

#### `bookforge ingest <book_slug>`
解包书籍、锁定不可译锚点、去重图片并写入 SQLite WAL 数据库。

```bash
bookforge ingest my_book [-p epub_lxml|pdf_spatial|mineru|docling] [--overwrite-translations] [-w PATH] [--json]
```

#### `bookforge status <book_slug>`
展示书籍当前阶段、各章待译/已译/已批准/过期/人工复核块计数与最近一次 QA 结果。

```bash
bookforge status my_book [-w PATH] [--json]
```

### 1.3 翻译圣经与双向同步命令

#### `bookforge bible upsert <book_slug>`
新增或更新两级术语表、实体表、译风指南、章节摘要或中文书名。

```bash
bookforge bible upsert my_book \
  [--terms JSON_OR_FILE] \
  [--entities JSON_OR_FILE] \
  [--style-guide FILE] \
  [--summary-chapter CH_ID --summary-text TEXT] \
  [--title-zh TITLE] \
  [--approve] \
  [-w PATH] [--json]
```

#### `bookforge bible approve <book_slug>`
批准翻译圣经检查点，将书籍阶段推进至 `bible_ready`。

```bash
bookforge bible approve my_book [-w PATH] [--json]
```

#### `bookforge sync <book_slug>`
在 `02_bible/` 等人工编辑文件与 SQLite 数据库之间执行双向同步。

```bash
bookforge sync my_book [-d import|export] [-w PATH] [--json]
```

### 1.4 分块翻译与原子提交命令

#### `bookforge chunk next <book_slug>`
幂等获取下一批待译（`pending` / `needs_revision` / `stale`）块包，自动装配译风指南、前章摘要、滑窗译文与命中术语子集。

```bash
bookforge chunk next my_book [-c CHAPTER_ID] [-t MAX_TOKENS] [--context-window N] [-w PATH] [--json]
```

#### `bookforge chunk commit <book_slug>`
原子提交一批块的译文与 MQM 评估分数，更新块状态、倒排索引与章节进度。

```bash
bookforge chunk commit my_book -f PAYLOAD_JSON_OR_FILE [--mqm-threshold 90.0] [--max-retries 2] [-w PATH] [--json]
```

`PAYLOAD` JSON 数组项字段：
- `block_id`（必填，string）
- `draft_zh`（可选，string）
- `final_zh`（可选，string）
- `mqm_score`（可选，float，`0–100`）
- `mqm_breakdown`（可选，object：`accuracy`、`fluency`、`terminology`、`style`、`notes`）
- `status`（可选，显式状态覆盖）
- `flags`（可选，string[]）

### 1.5 质量门禁、增量影响面、编译与视觉命令

#### `bookforge qa run <book_slug>`
运行 6 项确定性硬校验。返回码 `0` 表示 `PASS`，返回码 `2` 表示 `BLOCKED`。

```bash
bookforge qa run my_book [-c CHAPTER_ID] [-w PATH] [--json]
```

#### `bookforge impact <book_slug>`
查询术语倒排索引并标记受影响块为 `stale`（传入 `--dry-run` 仅查询不修改状态）。

```bash
bookforge impact my_book -t "Context Window" [-t "t_002"] [--dry-run] [-w PATH] [--json]
```

#### `bookforge rebuild <book_slug>`
先校验 QA 门禁通过，再编译指定格式成品。如 QA 未通过返回码为 `2`（仅调试场景可传 `--force` 强制跳过）。

```bash
bookforge rebuild my_book \
  [-f epub|pdf|overlay_pdf|publish_pdf|weasyprint_pdf|bilingual_html]... \
  [--force] [-w PATH] [--json]
```

格式说明：
- `epub`：EPUB 原书执行原地 DOM 回填；PDF 原书经由 `BookIR` 自动生成中文 EPUB。
- `pdf`：Typst 现代中文重排出版 PDF。
- `overlay_pdf`：标准坐标覆盖回填 PDF（保留原书版面与原文字色、替换汉化图、保留原页脚）。
- **`publish_pdf`**（v1.2–v1.4 新增）：出版级像素还原 PDF（自动匹配原书宋体/黑体、原生舒展行距+紧凑段流、悬挂缩进、矢量虚线可点击目录、双层 PDF 书签大纲、默认 1:1 保留原书单页结构与版权声明）。
- `weasyprint_pdf`：可选 WeasyPrint HTML-to-PDF 备选重排引擎。
- `bilingual_html`：独立响应式双语对照 HTML（含术语面板与原图/汉化图并排展示）。

#### `bookforge visual diff <book_slug>`
渲染原书与译本逐页并排对比 PNG，并核验零缺字告警。若未显式传入 `--translated-pdf`，对 `layout_preserving` 路线按 `*_publish_zh.pdf → *_overlay_zh.pdf → *_zh.pdf` 优先级自动查找。

```bash
bookforge visual diff my_book \
  [-p PAGE]... \
  [--translated-pdf PATH] \
  [--page-offset N] \
  [--dpi 150] \
  [-w PATH] [--json]
```

#### `bookforge chart redraw <book_slug> <asset_id>`
根据 `ChartSpec` JSON 重绘中文矢量图表（PNG + SVG）并关联至目标图片资产。

```bash
bookforge chart redraw my_book img_001 -s CHART_SPEC_JSON_OR_FILE [-w PATH] [--json]
```

---

## 2. MCP Server 参考（`bookforge-mcp`）

### 2.1 启动方式

`bookforge-mcp` 通过标准 `stdio` 传输运行，支持环境变量 `BOOKFORGE_WORKSPACE` 或 `--workspace` 参数设置默认工作区：

```bash
bookforge-mcp --workspace ./my-books
```

### 2.2 工具清单（13 个工具）

所有工具参数均由 Pydantic v2 强类型校验（`params` 对象），返回 UTF-8 格式化 JSON 字符串：

| 工具名 | 只读 | 主要参数（`params.*`） | 返回摘要 |
| :--- | :---: | :--- | :--- |
| `bookforge_init` | 否 | `workspace_dir`, `client_preset`, `overwrite` | 已创建/跳过文件列表 |
| `bookforge_triage` | 否 | `book_slug`, `source_path`, `workspace_dir?` | `BookManifest`（含 `TriageMetrics`） |
| `bookforge_ingest` | 否 | `book_slug`, `parser_plugin?`, `overwrite_translations?`, `workspace_dir?` | 章节数、块总数、锚点数、唯一图片数 |
| `bookforge_get_chunk` | 是 | `book_slug`, `chapter_id?`, `max_tokens?`, `context_window?`, `workspace_dir?` | `ChunkPackage`（块列表 + 滑窗上下文 + 命中术语） |
| `bookforge_commit_chunk` | 否 | `book_slug`, `translations[]`, `mqm_threshold?`, `max_retries?`, `workspace_dir?` | 提交数、通过数、待修订数、熔断块列表 |
| `bookforge_bible_upsert` | 否 | `book_slug`, `terms[]?`, `entities[]?`, `style_guide_md?`, `chapter_summary?`, `title_zh?`, `approve_checkpoint?` | 术语/实体总数、审批状态与导出路径 |
| `bookforge_qa_gate` | 否 | `book_slug`, `chapter_id?`, `workspace_dir?` | `QAReport`（`PASS`/`BLOCKED` 与按块缺陷明细） |
| `bookforge_impact` | 否 | `book_slug`, `changed_terms[]`, `mark_stale?`, `workspace_dir?` | `ImpactReport`（精确受影响 `block_id` 与章节） |
| `bookforge_rebuild` | 否 | `book_slug`, `formats[]?`（支持 `publish_pdf`）, `force?`, `workspace_dir?` | 各目标格式输出路径与往返/页数/字体校验结果 |
| `bookforge_visual_diff` | 否 | `book_slug`, `pages[]?`, `translated_pdf?`, `dpi?`, `workspace_dir?` | `VisualDiffResult`（PNG 绝对路径、溢出计数与缺字告警） |
| `bookforge_status` | 是 | `book_slug`, `workspace_dir?` | 阶段、分章进度、最新 QA 与复核队列大小 |
| `bookforge_sync` | 否 | `book_slug`, `direction` (`import`\|`export`), `workspace_dir?` | 变更术语 ID、导入实体数与译风更新标记 |
| `bookforge_chart_redraw` | 否 | `book_slug`, `asset_id`, `spec` (`ChartSpec`), `workspace_dir?` | PNG/SVG 路径、注册字体链与缺字告警列表 |

### 2.3 只读资源（MCP Resources）

| Resource URI | MIME 类型 | 说明 |
| :--- | :--- | :--- |
| `bookforge://{book_slug}/manifest` | `application/json` | 实时书籍状态、章节进度与 QA 摘要 |
| `bookforge://{book_slug}/review_queue` | `text/markdown` | 当前需人工复核的块清单 Markdown |

---

## 3. v1.4 已知接口差异与 v1.5 对齐预告

> 下列增量能力已在底层引擎（`ImageLocalizer`、`PdfOverlayBuilder`、`StateManager`）落地，计划在 **v1.5.0** 完成 CLI 与 MCP 的 100% 接口补齐（详见 [roadmap.md](roadmap.md)）：
> 1. **图内本地化一等命令**：`bookforge image extract / scan / patch / render` 及对应 MCP 工具（当前通过 Python API 调用 `bookforge.visual.image_localizer.ImageLocalizer`）。
> 2. **语义块手术接口**：`bookforge block inspect / merge / split / patch` 及对应 MCP 工具。
> 3. **MCP `bookforge_visual_diff` 补齐 `translated_page_offset` 参数**（当前 CLI `--page-offset` 已支持，MCP 端将在 v1.5 补齐）。
> 4. **声明式排版配置**：`02_bible/layout_profile.json` 将统一接管 `publish_pdf` 的字体、封面、书签与 `marginal_notes` 参数。
