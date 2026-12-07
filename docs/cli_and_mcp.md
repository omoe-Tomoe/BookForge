# BookForge CLI 与 MCP 接口手册

`bookforge` CLI 与 `bookforge-mcp` 服务端共同调用 [service.py](../src/bookforge/service.py) 中的 `BookForgeService`，两者能力 100% 对称。

## 1. CLI 命令参考（`bookforge`）

所有子命令支持 `-w, --workspace PATH`（默认 `.`）与 `--json`（输出机器可读 JSON）。

### 1.1 全局与生命周期

| 命令 | 用法与说明 |
| :--- | :--- |
| `--version` / `--help` | 查看当前版本号或子命令帮助 |
| `init` | `bookforge init [-w PATH] [-c none\|claude\|cursor\|codex\|gemini\|all] [--overwrite] [--json]`<br/>初始化工作区目录、默认配置及可选 MCP 客户端配置 |
| `triage` | `bookforge triage <slug> <source_path> [-w PATH] [--json]`<br/>探测格式、语种、栏数、扫描率、表格/图片密度并生成 `manifest.json` |
| `ingest` | `bookforge ingest <slug> [-p epub_lxml\|pdf_spatial\|mineru\|docling] [--overwrite-translations] [-w PATH] [--json]`<br/>解析入库、锁定不可译锚点并 SHA-256 图片去重 |
| `status` | `bookforge status <slug> [-w PATH] [--json]`<br/>查看当前阶段、分章块统计、最新 QA 结果与人工复核队列规模 |

### 1.2 翻译圣经与双向同步

| 命令 | 用法与说明 |
| :--- | :--- |
| `bible upsert` | `bookforge bible upsert <slug> [--terms FILE_OR_JSON] [--entities FILE_OR_JSON] [--style-guide FILE] [--summary-chapter ID --summary-text TEXT] [--title-zh TITLE] [--approve] [-w PATH] [--json]`<br/>维护两级术语表、实体表、译风指南、章节摘要或中文书名 |
| `bible approve` | `bookforge bible approve <slug> [-w PATH] [--json]`<br/>审批翻译圣经检查点，将阶段推进至 `bible_ready` |
| `sync` | `bookforge sync <slug> [-d import\|export] [-w PATH] [--json]`<br/>在 `02_bible/` 等人工视图与 SQLite WAL 之间双向同步 |

### 1.3 分块翻译与语义块手术

| 命令 | 用法与说明 |
| :--- | :--- |
| `chunk next` | `bookforge chunk next <slug> [-c CHAPTER_ID] [-t MAX_TOKENS] [--context-window N] [-w PATH] [--json]`<br/>幂等获取下一批待译块（附带译风、滑窗上下文与命中术语子集） |
| `chunk commit` | `bookforge chunk commit <slug> -f PAYLOAD [--mqm-threshold 90.0] [--max-retries 2] [-w PATH] [--json]`<br/>原子提交译文与 MQM 评分并更新倒排索引；支持字段：`block_id`、`draft_zh`、`final_zh`、`mqm_score`、`mqm_breakdown`、`status`、`flags` |
| `block inspect` | `bookforge block inspect <slug> [-p PAGE] [-c CHAPTER_ID] [-w PATH] [--json]`<br/>按页或章节查询语义块 ID、坐标、类型、状态与文本 |
| `block merge` | `bookforge block merge <slug> <target_block_id> -s <source_block_id>... [--separator "\n"] [--merged-zh TEXT] [-w PATH] [--json]`<br/>事务性合并误拆块，自动取并集 `bbox` 并重算锚点、`source_hash` 与倒排索引 |
| `block patch` | `bookforge block patch <slug> <block_id> [--source-text TEXT] [--bbox "[x0,y0,x1,y1]"] [--kind KIND] [--final-zh TEXT] [-w PATH] [--json]`<br/>事务性修正单块原文、坐标、类型或译文并维护索引一致性 |

### 1.4 质量门禁、影响面、编译与视觉

| 命令 | 用法与说明 |
| :--- | :--- |
| `qa run` | `bookforge qa run <slug> [-c CHAPTER_ID] [-w PATH] [--json]`<br/>运行 6 项确定性硬校验（退出码 `0` = `PASS`，`2` = `BLOCKED`） |
| `impact` | `bookforge impact <slug> -t TERM [-t TERM]... [--dry-run] [-w PATH] [--json]`<br/>通过倒排索引查询术语变更影响面并标记受影响块为 `stale` |
| `rebuild` | `bookforge rebuild <slug> [-f epub\|pdf\|overlay_pdf\|publish_pdf\|weasyprint_pdf\|bilingual_html]... [--force] [-w PATH] [--json]`<br/>QA 通过后确定性编译指定格式成品（QA 未通过返回退出码 `2`） |
| `visual diff` | `bookforge visual diff <slug> [-p PAGE]... [--translated-pdf PATH] [--page-offset N] [--dpi 150] [-w PATH] [--json]`<br/>渲染原书与译本逐页并排对比 PNG 并核验零缺字告警 |
| `chart redraw` | `bookforge chart redraw <slug> <asset_id> -s CHART_SPEC [-w PATH] [--json]`<br/>基于 `ChartSpec` 重绘中文矢量图表（PNG + SVG）并绑定资产 |

### 1.5 图内文字本地化（需安装 `.[ocr]`）

| 命令 | 用法与说明 |
| :--- | :--- |
| `image extract` | `bookforge image extract <slug> [-a ASSET_ID]... [-o PATH] [-w PATH] [--json]`<br/>运行 RapidOCR 提取图片文字区域与前景/背景色，保存至 `01_ingest/image_regions.json` |
| `image scan` | `bookforge image scan <slug> [-r REGIONS_PATH] [--ocr-residual] [-w PATH] [--json]`<br/>扫描 `complex_bg`、`staggered_x0`、`region_overlap`、`wide_line_gap` 及可选汉化图残余假名（`residual_kana`） |
| `image patch` | `bookforge image patch <slug> -f PATCH_PAYLOAD [-r REGIONS_PATH] [-w PATH] [--json]`<br/>应用强校验区域补丁（`update_region` / `split_region` / `keep_original` / `add_region`） |
| `image render` | `bookforge image render <slug> [-r REGIONS_PATH] [-a ASSET_ID]... [-w PATH] [--json]`<br/>批量渲染汉化 PNG 至 `05_output/localized_assets/` 并回写 SQLite `localized_path` |

## 2. MCP Server 参考（`bookforge-mcp`）

### 2.1 启动方式

通过标准 `stdio` 传输运行，可用 `BOOKFORGE_WORKSPACE` 环境变量或 `--workspace` 参数设置默认工作区：

```bash
bookforge-mcp --workspace ./my-books
```

### 2.2 工具清单（20 个工具）

所有工具参数均由 Pydantic v2 严格校验（`params` 对象，`extra="forbid"`），返回 UTF-8 JSON 字符串：

| 工具名 | 只读 | 主要参数（`params.*`） | 返回摘要 |
| :--- | :---: | :--- | :--- |
| `bookforge_init` | 否 | `workspace_dir`, `client_preset`, `overwrite` | 已创建/跳过文件列表 |
| `bookforge_triage` | 否 | `book_slug`, `source_path`, `workspace_dir?` | `BookManifest`（含 `TriageMetrics`） |
| `bookforge_ingest` | 否 | `book_slug`, `parser_plugin?`, `overwrite_translations?`, `workspace_dir?` | 章节数、块总数、锚点数、唯一图片数 |
| `bookforge_get_chunk` | 是 | `book_slug`, `chapter_id?`, `max_tokens?`, `context_window?`, `workspace_dir?` | `ChunkPackage`（块列表 + 上下文 + 命中术语） |
| `bookforge_commit_chunk` | 否 | `book_slug`, `translations[]`, `mqm_threshold?`, `max_retries?`, `workspace_dir?` | 提交/通过/待修订/熔断块统计 |
| `bookforge_bible_upsert` | 否 | `book_slug`, `terms[]?`, `entities[]?`, `style_guide_md?`, `chapter_summary?`, `title_zh?`, `approve_checkpoint?` | 术语/实体总数与审批状态 |
| `bookforge_sync` | 否 | `book_slug`, `direction` (`import`\|`export`), `workspace_dir?` | 双向同步变更摘要 |
| `bookforge_block_inspect` | 是 | `book_slug`, `page?`, `chapter_id?`, `workspace_dir?` | 过滤后的语义块列表 |
| `bookforge_block_merge` | 否 | `book_slug`, `target_block_id`, `source_block_ids[]`, `separator?`, `merged_zh?`, `workspace_dir?` | 合并后目标块与被移除块 ID |
| `bookforge_block_patch` | 否 | `book_slug`, `block_id`, `source_text?`, `bbox?`, `kind?`, `final_zh?`, `workspace_dir?` | 更新后的语义块 |
| `bookforge_qa_gate` | 否 | `book_slug`, `chapter_id?`, `workspace_dir?` | `QAReport`（`PASS`/`BLOCKED` 与按块缺陷） |
| `bookforge_impact` | 否 | `book_slug`, `changed_terms[]`, `mark_stale?`, `workspace_dir?` | `ImpactReport`（受影响 `block_id` 与章节） |
| `bookforge_rebuild` | 否 | `book_slug`, `formats[]?`（含 `publish_pdf`）, `force?`, `workspace_dir?` | 各成品路径、页数与嵌入字体校验 |
| `bookforge_visual_diff` | 否 | `book_slug`, `pages[]?`, `translated_pdf?`, `translated_page_offset?`, `dpi?`, `workspace_dir?` | `VisualDiffResult`（PNG 路径、溢出与缺字告警） |
| `bookforge_chart_redraw` | 否 | `book_slug`, `asset_id`, `spec` (`ChartSpec`), `workspace_dir?` | PNG/SVG 路径与注册字体链 |
| `bookforge_image_extract` | 否 | `book_slug`, `asset_ids[]?`, `output_path?`, `workspace_dir?` | 提取图片数、区域总数与清单路径 |
| `bookforge_image_scan` | 是 | `book_slug`, `regions_path?`, `run_ocr_residual?`, `workspace_dir?` | 缺陷分布统计与逐图问题明细 |
| `bookforge_image_patch` | 否 | `book_slug`, `patches` (`asset_id -> actions[]`), `regions_path?`, `workspace_dir?` | 修改图片数与应用操作数 |
| `bookforge_image_render` | 否 | `book_slug`, `regions_path?`, `asset_ids[]?`, `workspace_dir?` | 渲染数量与已绑定资产列表 |
| `bookforge_status` | 是 | `book_slug`, `workspace_dir?` | 阶段、分章进度、最新 QA 与复核队列 |

### 2.3 只读资源（MCP Resources）

| Resource URI | MIME 类型 | 说明 |
| :--- | :--- | :--- |
| `bookforge://{book_slug}/manifest` | `application/json` | 实时书籍状态、章节进度与 QA 摘要 |
| `bookforge://{book_slug}/review_queue` | `text/markdown` | 人工复核队列 Markdown 视图 |
