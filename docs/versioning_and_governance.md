# BookForge 版本管理、内容治理与长期协作规范

> 本规范用于保障 BookForge（`https://github.com/omoe-Tomoe/BookForge`）在从 v1.0 走向 v2.0 的长期迭代中，代码版本、项目文档、测试基线与真实书籍翻译工作区始终保持**清晰、可回溯、无版权污染、可自动化发布**的工程状态。

---

## 1. 语义化版本管理规范（SemVer 2.0.0）

BookForge 严格遵循 [Semantic Versioning 2.0.0](https://semver.org/)，版本号格式为 `MAJOR.MINOR.PATCH`（可选预发布后缀如 `1.5.0-rc.1`）：

| 版本位 | 递增触发条件 | 示例 |
| :--- | :--- | :--- |
| **MAJOR（主版本）** | `BookIR` / SQLite Schema / CLI 命令 / MCP Tool 出现不向后兼容的破坏性变更 | `1.x → 2.0.0`（如插件架构重构或 Schema v2） |
| **MINOR（次版本）** | 向后兼容的新增功能、新重建轨道、新 CLI/MCP 工具、新排版或图像能力 | `1.3.0 → 1.4.0`（新增 4 种图像擦除模式与页面留白注释） |
| **PATCH（修订号）** | 向后兼容的缺陷修复、缺字归一化补丁、性能优化、文档与安全修复 | `1.4.0 → 1.4.1`（修复单书硬编码与文档同步） |

### 1.1 单一版本真相源（Version Sync Rule）
以下 **4 处**版本号在每次发版提交中必须保持 100% 同步：
1. [pyproject.toml](../pyproject.toml) 的 `[project].version`
2. [src/bookforge/__init__.py](../src/bookforge/__init__.py) 的 `__version__`
3. [CHANGELOG.md](../CHANGELOG.md) 最新发布小节标题与日期
4. Git Annotated Tag：`vX.Y.Z`（触发 `.github/workflows/release.yml` 自动验证、构建与发布）

> PDF 元数据中的 `creator` 字段（`pdf_overlay.py`）与 CLI `--version` 均必须动态读取 `bookforge.__version__`，**严禁**在任何源码中硬编码版本号字符串。

---

## 2. Git 分支模型、提交规范与发布流水线

### 2.1 分支策略（轻量 Trunk-Based）
- **`main`**：受保护主分支，始终保持 `ruff` + `mypy` + `pytest` 全部绿色、可随时发布。
- **短生命周期主题分支**：
  - `feat/<short-name>`：新功能（如 `feat/pdf-stream-compression`、`feat/cli-image-commands`）
  - `fix/<short-name>`：缺陷修复（如 `fix/front-matter-author-fallback`）
  - `docs/<short-name>`：纯文档或规范更新（如 `docs/v1.4-retrospective-and-roadmap`）
  - `refactor/<short-name>`：内部模块重构（如 `refactor/split-pdf-overlay`）
  - `release/vX.Y`：仅在重大次版本需要发布前稳定缓冲时创建，发布后合回 `main` 并打 Tag。

### 2.2 Conventional Commits 提交规范
所有提交信息遵循 `<type>(<scope>): <subject>` 格式，便于自动生成 Changelog 与溯源：

| `type` | 含义 | 示例 |
| :--- | :--- | :--- |
| `feat` | 新功能 | `feat(image): add bookforge image scan and patch CLI/MCP tools` |
| `fix` | 缺陷修复 | `fix(overlay): deduplicate image streams with garbage=4 to curb PDF bloat` |
| `refactor` | 重构（不改外部行为） | `refactor(overlay): split pdf_overlay.py into cohesive overlay subpackage` |
| `perf` | 性能/体积优化 | `perf(image): route flat diagrams to indexed PNG and photos to JPEG q90` |
| `docs` | 文档更新 | `docs(roadmap): publish v1.4 retrospective and v1.5-v2.0 engineering plan` |
| `test` | 测试补充 | `test(mcp): add CLI-to-MCP parameter parity contract tests` |
| `chore` | 工程配置/依赖/发版 | `chore(release): bump version to 1.4.0 and update CHANGELOG` |

### 2.3 标准发版检查清单（Release Checklist）
每次创建 GitHub Release 与 `vX.Y.Z` Tag 前，维护者必须完成以下 6 步：
1. 运行全量校验：`uv run ruff check src tests benchmarks && uv run mypy src && uv run pytest tests -v`；
2. 如核心链路性能发生变化，重新运行 `uv run python -m benchmarks.run_benchmark` 并更新 [docs/benchmark.md](benchmark.md)；
3. 核对 `pyproject.toml`、`src/bookforge/__init__.py`、`CHANGELOG.md` 版本号一致，确认 `[Unreleased]` 已归档为 `vX.Y.Z`；
4. 运行 `uv build` 确认 Wheel 与 sdist 构建无警告；
5. 提交 `chore(release): release vX.Y.Z`，推送 `main` 并打带注释标签：`git tag -a vX.Y.Z -m "BookForge vX.Y.Z"` 后推送标签；
6. 确认 GitHub Actions `BookForge CI` 与 `Release BookForge` 全部绿色通过，并在 GitHub Release 页面粘贴 `CHANGELOG.md` 对应章节说明。

---

## 3. 文档与内容管理规范（Docs-as-Code）

### 3.1 开源框架文档维护矩阵
文档与代码同仓演进，遵循 **“改代码必同步文档（Doc Sync Gate）”** 原则：

| 代码变更位置 | 必须同步检查/更新的文档 |
| :--- | :--- |
| `src/bookforge/cli.py` 或 `mcp_server.py` | [docs/cli_and_mcp.md](cli_and_mcp.md)、[docs/user_guide.md](user_guide.md)、[README.md](../README.md) |
| `src/bookforge/schemas/` 或 `storage/database.py` | [docs/architecture.md](architecture.md)、[docs/development_guide.md](development_guide.md) |
| `src/bookforge/visual/image_localizer.py` | [docs/image_localization_guide.md](image_localization_guide.md)、[docs/architecture.md](architecture.md) |
| `src/bookforge/parsers/plugins/` 或 `font_registry.py` | [docs/plugin_development.md](plugin_development.md) |
| `benchmarks/` 或重排/覆盖层核心性能 | [docs/benchmark.md](benchmark.md) |
| 任意用户可见变更或缺陷修复 | [CHANGELOG.md](../CHANGELOG.md)（`[Unreleased]` 节） |
| 重大架构取舍（如默认行为变更、Schema 演进） | 本文第 5 节 ADR 索引或新建 `docs/adr/ADR-NNN-*.md` |

### 3.2 框架仓库 vs 真实书籍工作区的内容隔离边界（红线规则）

为了严守开源合规与版权安全，**BookForge 代码仓库**与**真实书籍翻译工作区**必须物理隔离：

| 资产类别 | 存放位置 | 是否提交至 BookForge GitHub 仓库 | 管理方式 |
| :--- | :--- | :---: | :--- |
| 框架源码、单测、合成测试夹具（`tests/fixtures/generator.py`）、基准脚本、工程文档 | `BookForge/` 仓库 | **是** | Git + SemVer + GitHub Releases |
| 受版权保护的原书 PDF/EPUB、全书译文、汉化后成品 PDF/HTML、原书提取图片、逐页视觉 Diff | 外部独立工作区（如 `D:\BookTranslations\books\<slug>\`） | **严禁提交！** | 独立本地/私有备份；可对 `02_bible/`、`03_translation/`、`01_ingest/image_regions_*.json` 建私有 Git 跟踪修订 |
| 实战复盘中的脱敏统计数据与技术规律 | `docs/retrospective_*.md` | **是**（仅保留统计指标与通用模式，不泄露受版权保护的大段原文或全页原图） | 随框架版本沉淀为公共工程知识 |

### 3.3 书籍工作区内部的版本与内容管理建议
针对单本真实书籍的翻译周期（可能跨数天至数周、多轮审校），建议按如下规则管理工作区内容：
1. **将 SQLite 视为运行时主库，将 JSON/MD 视为审计快照**：每完成一个重要里程碑（如全章初译、术语大改、全图初版、终版精修），执行一次 `bookforge sync <slug> -d export` 并为 `.bookforge/state.db` 保留里程碑备份（如 `.bookforge/backups/state_v1.3.db`）。
2. **图像清单采用不可变阶段命名**：保留 `01_ingest/image_regions_raw.json` → `image_regions_zh_v1.json` → `image_regions_zh_polished.json` 的演进链，任何补丁脚本可幂等重放，杜绝覆盖丢失前序标注。
3. **成品输出明确版本语义**：当同一本书产出多个试验版时，保留最近一次通过 QA 的正式产物在 `05_output/`，视觉复审截图按页号覆盖在 `06_visual_diff/`，避免工作区堆积无法区分来源的孤立 PDF。

---

## 4. Pull Request 质量审查清单

每个面向 `main` 的 PR 应逐项核验：
- [ ] **无单书硬编码**：源码中不含特定书名、特定作者名、特定本地绝对路径或固定版本号字面量。
- [ ] **接口对等性**：若新增用户能力，是否已抽象至 `BookForgeService` 并同步提供 CLI 与 MCP 接口（或在 [roadmap.md](roadmap.md) 中显式标注分期）。
- [ ] **延迟导入边界**：可选依赖（`rapidocr`、`cv2`、`docling`、`weasyprint`）均采用函数内延迟导入，未安装扩展时 `import bookforge` 与基础测试不受影响。
- [ ] **测试覆盖**：新增逻辑配有单元测试或 E2E 回归测试；`ruff`、`mypy`、`pytest` 全绿。
- [ ] **文档与变更日志同步**：对应 `/docs` 文件与 `CHANGELOG.md` 已同步更新。

---

## 5. 核心架构决策记录（ADR 摘要）

重大工程取舍以精简 ADR（Architecture Decision Record）固化，防止后续迭代走回头路（后续大型决策可在 `docs/adr/ADR-NNN-<slug>.md` 独立展开）：

### ADR-001：运行时真相源采用 SQLite WAL + 人类视图双向同步（v1.0.0）
- **背景**：纯 JSON 文件在长篇多章断点续传和并发增量更新时容易产生脏写与索引退化；纯数据库又不利于人工批量审校术语表和译风指南。
- **决策**：以 `.bookforge/state.db`（WAL 模式 + 倒排索引）作为唯一运行时真相源，通过 `BibleStore`（`bookforge sync`）实现与 `02_bible/`、`03_translation/`、`04_qa/` 的无损双向同步。

### ADR-002：PDF 重建采用“Typst 重排 + PyMuPDF HarfBuzz 坐标覆盖”双轨制（v1.0.0）
- **背景**：单栏纯文本/技术书适合现代化中文化重排（可同时导出 PDF/EPUB），而高密度图解手册与双栏论文必须严格保留原书版面坐标。
- **决策**：由 `TriageEngine` 自动分流 `reflow_typeset`（Typst）与 `layout_preserving`（PyMuPDF `Story.place()` 三级降级），两者共享同一套 `BookIR` 与 6 项确定性 QA 闸门。

### ADR-003：图内文字本地化采用“声明式区域清单 + 四模式擦除”而非端到端生成式重绘（v1.2–v1.4）
- **背景**：扩散/生成式图像编辑模型对密集专业律表、精确数字刻度、小字中文清晰度容易产生幻觉或笔画扭曲，且缺乏可复现的局部手术能力。
- **决策**：采用 RapidOCR 定位 + Pydantic 结构化区域清单 + 确定性双通道渲染（`default` / `solid_bg` / `inpaint_full_box` / `pill_bg`），辅以人工/多模态 JSON 手术补丁，实现 100% 字体锐利、零幻觉、可逐区精修的出版级还原。

### ADR-004：`publish_pdf` 默认采用 1:1 原书结构忠实还原（`add_front_matter=False`、`localize_footer=False`）（v1.3）
- **背景**：v1.2 实测反馈表明，擅自插入 2 页封面/术语卡、绘制页眉页脚装饰线及翻译原书版权声明会破坏专业技术手册的原始单页结构与版权严谨性。
- **决策**：默认 100% 保留原书页数、去除额外页眉页脚线、原文保留版权声明、自动匹配原书衬线/无衬线字体气质；将 `add_front_matter=True` 保留为显式可选能力，后续在 v1.5 收敛至 `layout_profile.json` 预设。

### ADR-005：面向复杂不可破坏图形保留“图内留白 + PDF 留白注释（`marginal_notes`）”双通道（v1.4）
- **背景**：部分艺术插画或复杂径向渐变背景上的手写标注，强行图内擦除会损害原画美感。
- **决策**：允许单区置 `keep_original=True` 保留原画，同时在 `PdfOverlayBuilder` Step 4.5 提供 `marginal_notes` 机制，在中文重排自然空出的页面留白处以克制细字号补充对照注释，兼顾原画完整度与读者可读性。
