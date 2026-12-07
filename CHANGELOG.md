# Changelog

All notable changes to **BookForge** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Planned for v1.6.0（详见 [docs/roadmap.md](docs/roadmap.md)）
- 声明式每书排版配置 `02_bible/layout_profile.json`
- 确定性 QA 扩展至 8 项（图内本地化校验 + 成品 PDF 完整性校验）
- 页级混合扫描 OCR 回退与多尺度/竖排增强 OCR
- 多 Agent 并发翻译租约锁与 `pdf_overlay.py` 子包拆分

## [1.5.1] - 2026-12-08

### Fixed
- **跨平台测试运行器兼容**：在 `pyproject.toml` 的 `[tool.pytest.ini_options]` 中显式配置 `pythonpath = ["."]`，修复直接调用 `uv run pytest` 控制台入口时无法导入 `tests` 包的问题。
- **轻量安装优雅降级**：`ImageLocalizer.apply_translations()` 在未安装可选 `[ocr]` 依赖（无 `cv2`）时自动回退至纯 NumPy/Pillow 擦除渲染路径，保证默认轻量核心安装可完整通过全部测试。

## [1.5.0] - 2026-12-08

### Added
- **图内文字本地化 CLI & MCP 对称接口**：新增 `bookforge image extract / scan / patch / render` 及 `bookforge_image_extract / scan / patch / render` MCP 工具，将缺陷预检（`scan_manifest_defects`）与 4 类区域补丁（`apply_region_patches`）正式纳入服务层。
- **语义块事务级手术接口**：新增 `bookforge block inspect / merge / patch` 及 `bookforge_block_inspect / merge / patch` MCP 工具，合并或修改块时自动重算 `bbox`、`protected_text`、`anchors`、`source_hash` 与 `term_block_index`。
- **CLI 与 MCP 100% 对等**：MCP 工具补齐至 20 个；`bookforge_visual_diff` 补充 `translated_page_offset` 参数，`bookforge_rebuild` 支持并声明 `publish_pdf`。
- **工程文档体系**：新增 [实战复盘与改进记录](docs/retrospective_v1_to_v1.5.md)、[图内文字本地化指南](docs/image_localization_guide.md)、[后续迭代路线图](docs/roadmap.md)、[开发、版本与发布规范](docs/development_guide.md) 与 [文档索引](docs/README.md)。

### Changed
- **无损 PDF 流去重与体积压缩**：`PdfOverlayBuilder` 保存前逐页调用 `clean_contents(sanitize=True)` 清除 `replace_image()` 残留的未引用 `fzImg*` XObject，并以 `garbage=4, deflate=True, deflate_images=True, deflate_fonts=True` 对重复 `ToUnicode` CMap 与二进制流去重；47 页含 116 汉化图的 `publish_zh.pdf` 体积由 `69.59 MB` 无损压至 `22.05 MB`（`-68.3%`，小于 `25.24 MB` 原书）。
- 统一版本至 `1.5.0`，`pdf_overlay.py` 元数据 `creator` 动态读取 `__version__`；移除 `front_matter.py` 残留的单书默认作者兜底字符串并增加版本同步与通用封面回归测试。

## [1.4.0] - 2026-12-07

### Added
- **图内本地化 4 模式擦除引擎**（`image_localizer.py`）：`ImageTextRegion` 新增 `align`（`left|center`）、`erase_mode`（`default|solid_bg|inpaint_full_box|pill_bg`）与 `extra_erase_boxes`；支持纯白阈值收敛、窄框保护箭头、交错 `x0` 避让与废弃 `keep_original` 兄弟框挤压过滤。
- **PDF 页面留白注释机制**（`pdf_overlay.py`）：`PdfOverlayBuilder.rebuild()` 新增 Step 4.5 `marginal_notes`，支持在保留原画细节的同时于页面留白处渲染对照注释。

## [1.3.0] - 2026-12-07

### Added
- **原书字体气质自动匹配**：新增 `_detect_source_is_serif()` 与 `FontRegistry.cjk_overlay_serif_pair()`，识别明朝/宋体原书自动配对 `STSong`+`STZhongsong` 或 `Noto Serif CJK SC`。
- **原生行距、紧凑段流与精细元素还原**：实测原页中位行距（`1.52–1.85`）、扣除 CSS 尾部半行距实现紧致段流、支持 `●`/`★`/`※` 悬挂缩进、块内多色短语还原与基于 `Font.text_length` 的矢量虚线可点击目录。
- **缺字码位归一化扩展**：扩展归一化覆盖 `⇔`（`U+21D4`）、`↕`（`U+2195`）与带圈字母 `Ⓐ..Ⓩ` / `ⓐ..ⓩ`。

### Changed
- `publish_pdf` 默认采用 1:1 原书单页结构忠实模式（`add_front_matter=False`、`localize_footer=False`），移除额外页眉/页脚横线并保留原书版权声明。
- 页面碰撞屏障限定为图片与 `height >= 20pt` 图形框，消除极细文字下划线误判导致的假性 Tier-3 溢出。

## [1.2.0] - 2026-12-07

### Added
- **图内文字像素级本地化模块**（`visual/image_localizer.py`）与 `[ocr]` 可选依赖组（`rapidocr`、`opencv-python-headless`）。
- **出版级 PDF 重建轨道 `publish_pdf`**：原位 `replace_image()` 替换汉化图、双层 PDF 书签大纲、内部目录链接与可选 2 页 Typst 封面/术语卡（`front_matter.py`）。
- **双语 HTML 图解对照增强**（`rebuilders/bilingual.py`）与 `VisualDiffRenderer` 偏移对齐参数（`--page-offset`）。

### Fixed
- 归一化日文片假名中点 `・`（`U+30FB`）与半角中点为 `·`（`U+00B7`），避免简中字体下出现豆腐块。

## [1.0.0] - 2026-12-07

### Added
- 初始开源版本：Unified Book IR、SQLite WAL 状态机与倒排索引、双向视图同步、EPUB 原地无损解析/回填、原生 PDF 空间解析（表格屏蔽/多行脚注/XObject 去重）、MinerU/Docling 适配器、6 项确定性 QA 门禁、Typst 重排、PyMuPDF HarfBuzz 坐标覆盖与三级溢出降级、双语 HTML、Matplotlib 中文矢量图表重绘、视觉 Diff、`bookforge` CLI 与 `bookforge-mcp` 服务端。

[Unreleased]: https://github.com/omoe-Tomoe/BookForge/compare/v1.5.1...HEAD
[1.5.1]: https://github.com/omoe-Tomoe/BookForge/compare/v1.5.0...v1.5.1
[1.5.0]: https://github.com/omoe-Tomoe/BookForge/compare/2714f53...v1.5.0
[1.0.0]: https://github.com/omoe-Tomoe/BookForge/commit/2714f53
