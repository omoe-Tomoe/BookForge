# BookForge 开发、版本与发布规范

面向单人维护者与 AI 编程助手长期协作开发模式，提供代码模块边界、开发 SOP、版本发版规则、内容隔离红线与核心架构决策记录。

## 1. 代码模块地图与依赖约束

```text
src/bookforge/
├── __init__.py          # 运行期版本号 __version__
├── workspace.py         # 工作区脚手架与 MCP 客户端配置生成
├── service.py           # CLI 与 MCP 唯一共享的业务编排门面 BookForgeService
├── cli.py               # Typer + Rich CLI（薄包装，不承载业务逻辑）
├── mcp_server.py        # MCP stdio Server（20 Tools + 2 Resources，严格 Pydantic Input）
├── schemas/             # Pydantic v2 契约层（零内部依赖）
├── storage/             # SQLite WAL 状态机、块手术、倒排索引与 JSON/MD 双向同步
├── parsers/             # Triage、锚点锁定、EPUB/PDF 解析与 MinerU/Docling 适配器
├── qa/                  # 6 项确定性硬校验、标点规范与术语影响面追踪
├── rebuilders/          # EPUB 回填、Typst 重排、像素级 Overlay/Publish PDF、FrontMatter、双语 HTML
├── visual/              # ImageLocalizer、VisualDiffRenderer、FontRegistry、ChartLocalizer
└── templates/           # 默认工作区指南、译风模板与 Typst 出版主题
```

**三条依赖红线**：
1. `schemas` 零内部依赖；`storage` 仅依赖 `schemas`；`parsers`/`qa`/`rebuilders`/`visual` 禁止反向依赖 `cli`/`mcp_server`/`service`。
2. `cli.py` 与 `mcp_server.py` 仅做参数解析与格式化，业务逻辑统一落在 `BookForgeService`，新增能力必须 CLI 与 MCP 同步补齐。
3. 可选重型依赖（`rapidocr`、`cv2`、`docling`、`weasyprint`、`matplotlib`、`typst`）必须函数内延迟导入，保障基础安装轻量且可无依赖导入。

## 2. 日常验证命令

```bash
# Linux / macOS
uv run ruff check src tests benchmarks
uv run mypy src
uv run pytest tests -v --cov=bookforge
```

```powershell
# Windows PowerShell 5.1（不支持 &&，用 ; 并检查 $LASTEXITCODE）
.\.venv\Scripts\ruff.exe check src tests benchmarks; if ($LASTEXITCODE -eq 0) { .\.venv\Scripts\mypy.exe src }; if ($LASTEXITCODE -eq 0) { .\.venv\Scripts\python.exe -m pytest tests -v }
```

## 3. 常见迭代任务 SOP

### 3.1 新增对称 CLI + MCP 能力
1. 在 `schemas/` 定义或复用 Pydantic v2 模型（`extra="forbid"`）。
2. 在领域模块实现核心逻辑，并在 `service.py` 封装统一编排方法（含 `BibleStore.export_views()` 同步）。
3. 同步在 `cli.py` 与 `mcp_server.py` 暴露子命令与工具。
4. 在 `tests/unit/test_epub_and_mcp.py` 同步更新 MCP 工具集合断言并编写功能测试。
5. 同步更新 [cli_and_mcp.md](cli_and_mcp.md)、[user_guide.md](user_guide.md) 与 [CHANGELOG.md](../CHANGELOG.md)。

### 3.2 扩展 `BookIR` Schema 与 SQLite
1. 新字段必须提供向后兼容默认值，保证既有 `book_ir.json` 可反序列化。
2. `database.py` 初始化时对新表使用 `CREATE TABLE IF NOT EXISTS`，对旧表新增列先查 `PRAGMA table_info` 再条件 `ALTER TABLE`，保障旧工作区无损升级。

### 3.3 优化 PDF 覆盖层或图像渲染
1. 在 `tests/unit/` 用 `pymupdf` 或 `PIL` 构造最小合成复现样本与像素/文本断言，严禁把受版权保护的真实书页加入测试夹具。
2. 在外部书籍工作区抽检真实样本的重建体积与 `visual_diff` 视觉效果。

## 4. 跨平台工程踩坑备忘

1. **可变字体回退**：PyMuPDF 与 Matplotlib 加载 `*-VF.ttf` 易退化为极细字重，`FontRegistry` 中静态单字重字体须排在可变字体之前。
2. **简中常见缺字码位**：`・`（`U+30FB`）、`⇔`（`U+21D4`）、`↕`（`U+2195`）及带圈字母 `Ⓐ..Ⓩ` 在部分简中字体下呈豆腐块，渲染前须经过字符归一或字形检查。
3. **保护底图与矢量线框**：调用 `apply_redactions()` 时必须传 `images=PDF_REDACT_IMAGE_NONE, graphics=PDF_REDACT_LINE_ART_NONE`。
4. **PDF 流去重与幽灵 XObject**：`page.replace_image()` 会在页资源表残留未引用的临时 `fzImg*` 对象，`insert_htmlbox()` 会为每块生成重复 `ToUnicode` CMap 流；保存前必须逐页执行 `clean_contents(sanitize=True)` 并以 `garbage=4, deflate=True, deflate_images=True, deflate_fonts=True` 写出。
5. **CSS 尾部半行距与细下划线**：计算紧凑段流 `visual_y1` 时需扣除约 `0.45 * (lh - 1) * fs` 的底部半行距；构建页面碰撞屏障时需过滤极细下划线（仅保留图片及 `height >= 20pt` 方框）。
6. **跨平台路径与编码**：文件读写统一 `encoding="utf-8"`，存入 IR 与 SQLite 的相对路径统一 `.as_posix()`。

## 5. 单人 + AI 轻量版本管理与发版流程

### 5.1 语义化版本（SemVer 2.0.0）与版本同步
版本号格式为 `MAJOR.MINOR.PATCH`。每次发版以下 4 处必须一致：
1. [pyproject.toml](../pyproject.toml) `[project].version`
2. [src/bookforge/__init__.py](../src/bookforge/__init__.py) `__version__`（单测强制校验二者一致）
3. [CHANGELOG.md](../CHANGELOG.md) 对应版本小节
4. Git Tag `vX.Y.Z`（推送后由 `.github/workflows/release.yml` 自动验证、构建与发布）

代码中禁止硬编码版本号字符串（PDF 元数据 `creator` 与 CLI `--version` 均动态读取 `__version__`）。

### 5.2 分支与提交约定
- 日常迭代直接在 `main` 推进并保持每次提交前测试全绿；涉及高风险重构（如拆包 `pdf_overlay.py`）时开临时分支，验证通过后合并删除。
- 提交信息采用 Conventional Commits：`<type>(<scope>): <subject>`（常用 `feat` / `fix` / `perf` / `refactor` / `docs` / `test` / `chore`）。

### 5.3 发版四步清单
1. 跑通 `ruff` + `mypy` + `pytest` 全部检查。
2. 核对版本同步、文档链接无断链、[CHANGELOG.md](../CHANGELOG.md) 已归档。
3. 提交 `main` 并推送：`git push origin main`。
4. 创建并推送版本标签：`git tag -a vX.Y.Z -m "BookForge vX.Y.Z" && git push origin vX.Y.Z`。

### 5.4 文档同步与版权隔离红线
- **文档随代码同步**：改 CLI/MCP 同步改 `cli_and_mcp.md` 与 `user_guide.md`；改引擎核心同步改 `architecture.md`；改性能或实测指标同步改 `benchmark.md`；用户可见变更记入 `CHANGELOG.md`。
- **版权隔离红线**：受版权保护的原书 PDF/EPUB、全书译文、成品文件、提取原图与整页 Visual Diff 严禁提交至 BookForge 开源仓库，必须存放在外部独立工作区；框架文档中仅记录脱敏后的量化统计与通用工程规律。

## 6. 核心架构决策记录（ADR）

- **ADR-001 · SQLite WAL + 人类视图双向同步**：以 `.bookforge/state.db` 作为唯一运行时真相源，兼顾断点续传事务性与人工编辑 `glossary.json`/`style_guide.md` 的便利性。
- **ADR-002 · PDF 双轨重建**：单栏流式书籍走 Typst 重排轨道（同步产出 PDF/EPUB/HTML），高密度图解与双栏论文走 PyMuPDF 像素级坐标覆盖轨道，共享同一 `BookIR` 与 6 项确定性 QA 门禁。
- **ADR-003 · 声明式图内区域清单 + 4 模式擦除**：面对专业律表与精密图解，采用 RapidOCR 定位 + 结构化补丁 + 确定性擦除渲染，规避生成式重绘的笔画幻觉与不可复现问题。
- **ADR-004 · 出版版默认 1:1 忠实原书结构**：`publish_pdf` 默认不强插封面页（`add_front_matter=False`）、不改写页脚版权（`localize_footer=False`）、不绘多余装饰线，自动匹配原书衬线/无衬线字体风格。
- **ADR-005 · 复杂原画留白降级通道**：难以无损擦除的艺术局部置 `keep_original=True` 保留原画，经由 `PdfOverlayBuilder` Step 4.5 `marginal_notes` 在页面自然留白处提供克制的对照注释。
