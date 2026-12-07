# BookForge 核心开发与后续跟进指导手册（Development & Maintainer Playbook）

> **面向读者**：BookForge 核心维护者、开源社区贡献者以及参与后续功能开发（v1.5–v2.0）的 AI Coding Agent。  
> 本文提供代码库架构地图、模块依赖规则、各类高频需求的标准实现 SOP、跨平台踩坑备忘以及多 Agent 协作实战规范。

---

## 1. 代码库模块地图与依赖流向

```text
src/bookforge/
├── __init__.py                  # 单一运行期版本号 __version__
├── workspace.py                 # 工作区初始化、目录脚手架与 MCP 客户端配置生成
├── service.py                   # 【核心编排层】CLI 与 MCP 唯一共享的业务门面 BookForgeService
├── cli.py                       # 【L1】Typer + Rich 命令行入口（薄包装，严禁写业务逻辑）
├── mcp_server.py                # 【L1】MCP stdio 服务端（严格 Pydantic Input，薄包装）
├── schemas/                     # 【契约层 · 零内部依赖】Pydantic v2 数据模型
│   ├── book_ir.py               # Block / BlockKind / StyleMeta / ImageAsset / ChapterIR / BookIR
│   ├── bible.py                 # GlossaryTerm / Glossary / Entity / ChapterSummary
│   ├── manifest.py              # BookManifest / TriageMetrics / BookPhase / RebuildRoute
│   └── qa.py                    # QAReport / QAIssue / ImpactReport / LayoutOverflowWarning / ChartSpec
├── storage/                     # 【L2】SQLite WAL 状态机与双向视图同步
│   ├── paths.py                 # 单书标准目录路径集中定义（BookProjectPaths）
│   ├── database.py              # StateManager（9 张表、倒排索引、幂等分块、MQM 熔断）
│   └── sync.py                  # BibleStore（JSON/MD 与 SQLite 无损双向同步）
├── parsers/                     # 【L3】探测、锚点与解包
│   ├── triage.py                # TriageEngine（语种/栏数/公式/表格/扫描率探测与分流）
│   ├── anchors.py               # AnchorProtector（公式/脚注/URL/代码/行内标签双向锚点）
│   ├── base.py                  # BasePdfParser 抽象基类与插件注册表
│   ├── epub_parser.py           # ebooklib + lxml XPath 无损解包
│   ├── pdf_spatial.py           # PyMuPDF + pdfplumber 空间感知解析
│   └── plugins/                 # 可选重型解析适配器（docling.py / mineru.py）
├── qa/                          # 【L4】确定性质量门禁与影响面追踪
│   ├── deterministic_gate.py    # 6 项确定性硬校验（v1.6 将扩展至 8 项）
│   ├── typography.py            # 中文排版标点规范检查
│   └── impact_tracker.py        # 术语变更影响面计算（依赖 term_block_index）
├── rebuilders/                  # 【L5】确定性编译重建
│   ├── epub_rebuilder.py        # EPUB 原地 DOM 回填 + 往返校验
│   ├── typst_builder.py         # Typst 中文重排 PDF + IR->EPUB + WeasyPrint 备选
│   ├── front_matter.py          # 可选 2 页 Typst 封面与术语速查卡生成器
│   ├── pdf_overlay.py           # PyMuPDF HarfBuzz 像素级坐标回填、宋体配对、矢量目录与书签
│   └── bilingual.py             # 独立双语对照 HTML（含原图 vs 汉化图并排展示）
├── visual/                      # 【L5】视觉与字库工具链
│   ├── font_registry.py         # 跨平台 CJK 字体探测（黑体/宋体配对 + 静态字体优先）
│   ├── image_localizer.py       # RapidOCR + OpenCV + Pillow 图内文字 4 模式像素级本地化
│   ├── chart_localizer.py       # Matplotlib 矢量图表本地化重绘
│   └── diff_renderer.py         # 逐页并排视觉 Diff PNG 渲染与缺字核验
└── templates/                   # 默认工作区指南、译风模板与 Typst 中文出版主题
```

### 1.1 模块依赖红线（严禁违反）
1. **单向分层**：`schemas` 不得依赖任何上层模块；`storage` 仅依赖 `schemas`；`parsers`/`qa`/`rebuilders`/`visual` 不得反向依赖 `cli`、`mcp_server` 或 `service`。
2. **薄入口原则**：`cli.py` 与 `mcp_server.py` 仅做参数解析、模型校验与输出格式化，**所有业务编排必须落在 `service.py`**，防止 CLI 与 MCP 行为漂移。
3. **可选依赖延迟导入**：`rapidocr`、`cv2`、`docling`、`weasyprint`、`matplotlib`、`typst` 必须在具体函数或方法内部按需导入，严禁放在包顶层 `__init__.py` 中导致轻量安装导入报错。

---

## 2. 开发环境搭建与日常验证命令

### 2.1 初始化环境
```bash
git clone https://github.com/omoe-Tomoe/BookForge.git
cd BookForge
uv sync --extra dev

# 如涉及图内文字本地化开发，追加安装 ocr 扩展
uv pip install ".[ocr]"
```

### 2.2 提交前必跑质量闸门
- **Linux / macOS**：
  ```bash
  uv run ruff check src tests benchmarks
  uv run mypy src
  uv run pytest tests -v --cov=bookforge
  ```
- **Windows PowerShell 5.1**（注意：PowerShell 5.1 不支持 `&&`，需使用 `;` 并检查 `$LASTEXITCODE`）：
  ```powershell
  .\.venv\Scripts\ruff.exe check src tests benchmarks; if ($LASTEXITCODE -eq 0) { .\.venv\Scripts\mypy.exe src }; if ($LASTEXITCODE -eq 0) { .\.venv\Scripts\python.exe -m pytest tests -v }
  ```

---

## 3. 常见二次开发与迭代任务标准 SOP

### 3.1 SOP-1：新增一项对称的 CLI + MCP 能力（如 v1.5 `bookforge image *` 或 `bookforge block *`）
1. **定义数据契约**：在 `src/bookforge/schemas/` 对应文件补充 Pydantic v2 请求/响应模型（启用 `ConfigDict(extra="forbid")`），并在 `schemas/__init__.py` 导出。
2. **实现领域能力**：在 `visual/`、`storage/` 或 `rebuilders/` 编写无副作用或事务安全的纯领域方法。
3. **接入服务门面**：在 `src/bookforge/service.py` 的 `BookForgeService` 新增统一方法，处理工作区路径定位、`StateManager` 事务与 `BibleStore.export_views()`。
4. **对称暴露入口**：
   - 在 `src/bookforge/cli.py` 新增子命令（支持 `-w/--workspace` 与 `--json`）；
   - 在 `src/bookforge/mcp_server.py` 新增严格 `*Input(BaseModel)`、`@mcp.tool(...)` 与只读/写入 `ToolAnnotations`。
5. **补齐测试与文档**：
   - 在 `tests/unit/` 覆盖正常与异常路径，并在 `test_epub_and_mcp.py` 校验新 MCP 工具已正确注册；
   - 同步更新 `docs/cli_and_mcp.md`、`docs/user_guide.md` 与 `CHANGELOG.md`。

### 3.2 SOP-2：扩展 `BookIR` Schema 与 SQLite 持久化（向后兼容迁移）
1. 在 `src/bookforge/schemas/book_ir.py` 为新字段提供**安全默认值**（如 `inline_color_spans: list[...] = Field(default_factory=list)`），保证旧版 `book_ir.json` 可无缝反序列化。
2. 在 `src/bookforge/storage/database.py` 的 `_init_schema()` 中：
   - 对新表使用 `CREATE TABLE IF NOT EXISTS ...`；
   - 对既有表新增列使用 `PRAGMA table_info(<table>)` 探测后条件执行 `ALTER TABLE <table> ADD COLUMN ...`，确保旧工作区 `.bookforge/state.db` 零损升级。
3. 在 `tests/unit/test_storage_and_schemas.py` 补充旧库升级与往返序列化测试。

### 3.3 SOP-3：新增确定性 QA 检查项（如 v1.6 Gate-7 / Gate-8）
1. 在 `src/bookforge/schemas/qa.py` 的 `QACategory` 枚举中追加新缺陷类别（如 `IMAGE_RESIDUAL_SOURCE`、`OUTPUT_PDF_INTEGRITY`）。
2. 在 `src/bookforge/qa/deterministic_gate.py` 中编写独立的 `_check_<name>()` 方法，返回 `list[QAIssue]`，严格区分阻断性 `ERROR` 与提示性 `WARNING`。
3. 在 `tests/unit/test_anchors_and_qa.py` 的故障注入参数化测试中增加对应正/反例，确认命中缺陷时 `QAReport.status == QAStatus.BLOCKED`。

### 3.4 SOP-4：优化 `PdfOverlayBuilder` 或 `ImageLocalizer` 渲染逻辑
1. **先构造最小合成复现样本**：使用 `pymupdf.open()` 或 `PIL.Image.new()` 在 `tests/unit/` 构造 10 行以内的合成 PDF/图解（复现特定箭头、单元格、下划线或混色块），**切勿将受版权保护的真实书页放入仓库测试夹具**。
2. **用像素/文本断言验证**：
   - 对图内本地化：断言原图箭头/标记像素未被破坏 + 目标框内出现预期色值的 CJK 墨水像素 + 无残留假名；
   - 对 PDF 覆盖层：断言页数、溢出数为 0、可点击链接目标页、书签层级与原文页脚未误伤。
3. **真实样书抽检**：在外部工作区用真实样书重跑 `rebuild` + `visual diff` 并人工/多模态目检重点变化页。

---

## 4. 跨平台工程踩坑备忘录（实战血泪总结）

在开发与调试中务必牢记以下 7 条平台与引擎陷阱：

1. **Windows vs Linux 中文字体差异**：
   - Windows 常见 `STSONG.TTF` + `STZHONGS.TTF`（宋体）与 `msyh.ttc`/`msyhbd.ttc`（黑体）；Linux（含 Docker 与 CI）依赖 `fonts-noto-cjk`；
   - **避免可变字体陷阱**：PyMuPDF 与 Matplotlib 加载 `*-VF.ttf` 可变字体时可能退化为极细 `Weight 100`，`FontRegistry` 中静态单字重字体（`.otf`/`.ttf`）必须永远排在 `*-VF.ttf` 之前。
2. **简中系统字库常见缺字字符**：
   - 日文 `・`（`U+30FB`）、`⇔`（`U+21D4`）、`↕`（`U+2195`）及带圈字母 `Ⓐ..Ⓩ` 在 `SimHei`/`msyh.ttc` 中易出现豆腐块；所有进入覆盖层或图内渲染的文本都必须经过字符归一或字形可用性检查。
3. **PyMuPDF `apply_redactions` 保护插图与矢量线框**：
   - 调用擦除时必须显式传入 `images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE`，否则会把正文下方的表格边线、底纹或邻近示意图一并抹白。
4. **PyMuPDF `Story.place()` 与 CSS 尾部半行距陷阱**：
   - CSS `line-height: 1.68` 会在段落末行底部附带约 `0.45 * (lh - 1) * fs` 的透明占位；计算连续段落紧凑流 `visual_y1` 时必须扣除这部分尾部半行距，否则段间距会显得疏散随意。
5. **细下划线误判为几何障碍物**：
   - 解析 `page.get_drawings()` 构建碰撞屏障时，必须过滤极细线条（如 `0.24pt` 文字下划线，要求矩形障碍物 `height >= 20pt`），否则会将正常文本块腰斩并引发假性 Tier-3 溢出。
6. **PDF 写入体积膨胀**：
   - 替换大批量高清 PNG 时需警惕流重复与未压缩膨胀；v1.5 改造需重点验证 `garbage=4`、`deflate_images=True`、`deflate_fonts=True` 及图像分流压缩策略对透明通道（Alpha）与色深的影响。
7. **Windows 路径与控制台编码**：
   - 所有文件读写强制显式指定 `encoding="utf-8"`；写入 `BookIR` / SQLite 的相对路径统一调用 `.as_posix()` 转为正斜杠，保证工作区跨 Windows/Linux/macOS 可迁移。

---

## 5. 面向 AI Coding Agent 的大规模翻译与审校协作范式

BookForge 天然适配与 AI Coding Agent（Claude Code / Cursor / Codex / Antigravity 等）协同处理整本书籍。总结自 `satsuma_prep` 的最佳实践如下：

1. **分章并行翻译**：按 `chapter_id` 将全书拆分为 4–6 组并发子任务，各自携带只读 `02_bible/glossary.json`、`style_guide.md` 与上一章摘要；所有译文汇总后统一走 `chunk commit` 原子入库并跑 `qa run`。
2. **分批并行多模态视觉审校**：超过 30 张配图的书籍，切忌让单个上下文一次性浏览全部图片；先用确定性脚本生成原图/汉化图并排拼图与自动缺陷报告，再拆成每批 15–20 张由多模态子任务并行输出标准 JSON 手术补丁，最后由主进程统一应用、重绘与抽检整页 `visual_diff`。
3. **严守服务层边界**：开发或翻译协作中若发现新的高频手工步骤（如本次的块合并与批量图像补丁），应立即登记进 [roadmap.md](roadmap.md) 并在下一个次版本中沉淀为正式 CLI/MCP 命令，持续减少人工胶水脚本。
