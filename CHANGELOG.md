# Changelog

All notable changes to **BookForge** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Planned for v1.5.0（详见 [docs/roadmap.md](docs/roadmap.md)）
- **PDF 体积压缩与流去重（REQ-03）**：升级 `garbage=4`、`deflate_images=True`、`deflate_fonts=True` 及图文编码分流，目标将高密度汉化图出版 PDF 体积压至原文件 `<= 1.25x`。
- **图内本地化一等 CLI/MCP 命令（REQ-04）**：新增 `bookforge image extract / scan / patch / render` 及对应 MCP 工具。
- **语义块外科手术接口（REQ-05）**：新增 `bookforge block inspect / merge / split / patch` 及对应 MCP 工具。
- **CLI 与 MCP 100% 参数对等（REQ-06）**：补齐 MCP `bookforge_visual_diff` 的 `translated_page_offset` 参数与契约回归测试。
- **每书声明式排版配置（REQ-07）**：引入 `02_bible/layout_profile.json` 统一控制字体风格、封面开关、页眉页脚保护带与书签提取规则。

---

## [1.4.0] - 2026-12-07

> 里程碑总结：经《撮ま！準備号》（47 页 · 403 语义块 · 116 张高密度律表/图解汉化）完整交付实战验证，实现像素级图文双还原，并补齐完整工程文档与版本治理体系。

### Added
- **图内文字本地化 4 模式擦除引擎**（`ea542e6` · `src/bookforge/visual/image_localizer.py`）：
  - `ImageTextRegion` 新增 `align`（`left | center`）、`erase_mode`（`default | solid_bg | inpaint_full_box | pill_bg`）与 `extra_erase_boxes` 字段。
  - Pass 1 擦除支持：`solid_bg` 精确单色填底（消除律表单元格灰斑与残影）、`inpaint_full_box` 全框平滑 Telea 修复（`radius=6`，适配渐变与网格线）、`pill_bg` 全框擦除 + 圆角底托（适配暗底实景照片与屋顶标注），以及纯白背景收敛阈值 `max_thresh = 20.0` 与窄框（`< 90px`）收敛 `pad_x = 2` 保护邻近箭头。
  - Pass 2 渲染支持居中对齐、交错 `x0` 避让感知，以及自动忽略被合并吸收的 `keep_original` 兄弟框以杜绝邻框误挤压。
- **PDF 页面留白补充注释机制**（`ea542e6` · `src/bookforge/rebuilders/pdf_overlay.py`）：`PdfOverlayBuilder.rebuild()` 新增 Step 4.5 `marginal_notes` 参数，支持对不适合破坏原画的复杂图形区域在页面自然留白处插入细字号同色补充注释。
- **完整工程文档与长期治理体系**（`docs/`）：新增 [实战复盘与改进建议报告](docs/retrospective_v1_to_v1.4.md)、[图内文字本地化指南](docs/image_localization_guide.md)、[长期工程路线图](docs/roadmap.md)、[版本管理与协作规范](docs/versioning_and_governance.md)、[核心开发指导手册](docs/development_guide.md)、[文档中心总索引](docs/README.md) 及本 `CHANGELOG.md`，并同步升级全部 5 份既有核心文档至 v1.4.0。

### Changed
- 统一项目版本号至 `1.4.0`（`pyproject.toml`、`src/bookforge/__init__.py`），`pdf_overlay.py` 元数据 `creator` 改为动态读取 `bookforge.__version__`。
- 清理 `src/bookforge/rebuilders/front_matter.py` 中遗留的单书默认作者兜底字符串：当 `BookIR.author` 为空时不再回退至特定作者名，改为优雅省略作者行。

---

## [1.3.0] - 2026-12-07

> 里程碑总结：面向像素级出版忠实度重构 `PdfOverlayBuilder`（`32b4a95`），全面还原原书字体气质、排版节奏、元素对齐与目录交互体验。

### Added
- **原书衬线/无衬线自动探测与宋体出版配对**（`font_registry.py`、`pdf_overlay.py`）：新增 `_detect_source_is_serif()` 与 `FontRegistry.cjk_overlay_serif_pair()`，识别日文明朝/宋体原书（如 `KozMinPr6N-Regular`）自动匹配 `STSong` + `STZhongsong` 或 `Noto Serif CJK SC`。
- **原生舒展行距 + 紧凑连续段流**：自动探测源页中位行距（`1.52–1.85`），在计算段间续排坐标 `visual_y1` 时扣除 CSS 尾部半行距，兼顾行内呼吸感与段间紧凑度。
- **精细排版元素还原**：支持 `●`/`★`/`※` 悬挂缩进、块内多色短语混合高亮还原、基于 `Font.text_length` 的矢量虚线引导线目录（彻底解决两位数页码溢出）与 `LINK_GOTO` 可点击跳转。
- **易缺字码位归一化扩展**：扩展 `CJK_OVERLAY_CHAR_NORM` 与 `CJK_NORM_TABLE`，统一归一 `⇔`（`U+21D4`）、`↕`（`U+2195`）与带圈字母 `Ⓐ..Ⓩ` / `ⓐ..ⓩ`。

### Changed
- `publish_pdf` 默认调整为 **1:1 原书单页结构忠实模式**（`add_front_matter=False`、`localize_footer=False`），移除额外页眉/页脚装饰线并原文保留原书版权声明（仍可通过显式参数启用 2 页 `front_matter`）。
- 碰撞屏障检测限制为图片与 `height >= 20pt` 的真实图形框，修复原书 `0.24pt` 细文字下划线被误判为障碍物引发的假性 Tier-3 溢出与行距异常压紧。

---

## [1.2.0] - 2026-12-07

> 里程碑总结：引入图内文字像素级 OCR 本地化引擎与出版级 PDF 构建轨道（`c6317e0`）。

### Added
- **图内文字像素级本地化模块**（`src/bookforge/visual/image_localizer.py`）与可选依赖组 `ocr`（`rapidocr>=3.0.0`、`opencv-python-headless>=4.9.0`）：支持 OCR 行检测、前景彩色墨水优先采样、水平分隔线感知行聚类、箭头保护擦除与 CJK 渲染。
- **出版级 PDF 重建模式 `publish_pdf`**（`cli.py`、`service.py`、`pdf_overlay.py`、`front_matter.py`）：支持原位 `page.replace_image()` 替换本地化配图、双层可点击 PDF 书签大纲、内部目录链接与可选 2 页 Typst 封面/术语速查卡。
- **双语 HTML 图解对照增强**（`rebuilders/bilingual.py`）：在双语对照页中嵌入原图 vs 汉化图并排展示卡片。
- **视觉 Diff 偏移对齐**（`visual/diff_renderer.py`、`cli.py`）：新增 `--page-offset` 参数与 `render_single_pages()`，支持含前置页成品与原书的精准逐页对齐对比。

### Fixed
- **片假名中点豆腐块修复**（`e900e69`）：将日文片假名中点 `・`（`U+30FB`）与半角中点（`U+FF65`）归一化为 `·`（`U+00B7`），防止在 `SimHei` 等简中字体下渲染为缺字方块。

---

## [1.0.0] - 2026-12-07

> 首次开源发布（`2714f53`）：完整交付五层插件化开源书籍翻译工程框架。

### Added
- **统一中间表示（Unified Book IR）**与 Pydantic v2 强类型数据模型（`schemas/`）。
- **SQLite WAL 原子状态机**、术语倒排索引（`term_block_index`）、MQM 四维评估与 2 次重试熔断、以及 Git 友好 JSON/MD 双向同步（`bookforge sync`）。
- **多源文档解析层**：`TriageEngine`（支持 `en`/`ja`/`zh` 探测与路线推荐）、`EpubParser`（无损 XPath + 行内成对锚点）、`PdfSpatialParser`（`pdfplumber` 表格屏蔽、多行脚注/图注聚类、SHA-256 XObject 图片去重）、`MinerU` 与 `Docling` 学术解析适配器、`AnchorProtector`。
- **6 项确定性质量门禁**（`DeterministicQAGate`）与术语变更增量影响面追踪（`ImpactTracker`）。
- **多格式确定性重建器**：`EpubRebuilder`（原地回填 + 往返校验）、`TypstReflowBuilder`（Typst 中文重排 + IR→EPUB + 可选 WeasyPrint）、`PdfOverlayBuilder`（HarfBuzz CJK 坐标回填 + 三级溢出自适应降级 + 字体子集化）、`BilingualHtmlBuilder`。
- **视觉工具链**：跨平台 `FontRegistry`、`ChartLocalizer`（Matplotlib 中文矢量图表重绘）与 `VisualDiffRenderer`。
- **对称 CLI 与 MCP 入口**：`bookforge` Typer CLI 与 `bookforge-mcp`（13 个 MCP 工具 + 2 个只读资源）、Dockerfile、GitHub Actions CI/Release 工作流与可复现性能基准套件。

[Unreleased]: https://github.com/omoe-Tomoe/BookForge/compare/v1.4.0...HEAD
[1.4.0]: https://github.com/omoe-Tomoe/BookForge/compare/v1.0.0...v1.4.0
[1.0.0]: https://github.com/omoe-Tomoe/BookForge/releases/tag/v1.0.0
