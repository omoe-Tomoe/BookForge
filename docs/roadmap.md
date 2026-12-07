# BookForge 长期工程化开发规划与产品路线图（v1.4 → v2.0）

> **规划基准**：以 [v1.0–v1.4 实战复盘报告](retrospective_v1_to_v1.4.md) 中的 22 项实证需求为输入，围绕**工程确定性、全接口对等、出版级还原度、大书规模化与开放插件生态**五大支柱，制定可度量、分阶段落地的长期开发路线图。

---

## 1. 长期产品愿景与架构铁律

BookForge 的长期定位是**“AI 时代最可靠的开源书籍翻译工程内核”**：不绑定任何特定商业 LLM，不与外部智能体争抢翻译智能，而是把文档解包、语义状态管理、术语一致性控制、图内文字像素级还原、出版级版式重建与自动化视觉验收全部固化为**确定性、可审计、可断点续传的开源工具链**。

所有后续迭代必须坚守 **5 条架构铁律**：
1. **真相源唯一（Single Source of Truth）**：运行时状态唯一存储于 SQLite WAL（`.bookforge/state.db`），所有人工可编辑文件与批处理清单必须通过服务层事务双向同步，禁止旁路直改数据库。
2. **CLI 与 MCP 100% 能力对等**：任何新增业务能力必须先落入 `BookForgeService`，再同时暴露为 `bookforge` CLI 子命令与 `bookforge-mcp` 强类型 MCP Tool，由自动化契约测试强制保障。
3. **默认轻量、重型可选**：基础安装零 GPU/零重型深度学习依赖；OCR（`ocr`）、学术解析（`academic`）、神经修复（`inpaint`）、备选排版（`weasyprint`）全部通过 `optional-dependencies` 与延迟导入按需加载。
4. **出版忠实度优先，改造显式配置**：默认尊重原书页面结构、版权声明、字体衬线气质与阅读节奏；封面生成、页眉重写、重排主题切换一律通过声明式配置显式开启。
5. **视觉闭环与确定性闸门不可绕过**：文本与配图均需通过确定性 QA 闸门与可视化比对验证，`--force` 仅限本地调试且在输出元数据中显式留痕。

---

## 2. 分阶段里程碑总览

```mermaid
flowchart LR
    M14["v1.4.x · 当前基线<br/>像素级图文还原引擎<br/>去硬编码 · 完备文档体系"]
    M15["v1.5.0 · 工程产品化<br/>PDF 压缩 · image/block CLI+MCP<br/>layout_profile · 字形回退"]
    M16["v1.6.0 · 质量闭环与大书并发<br/>8项QA(含图内) · 混合扫描OCR<br/>并发租约锁 · Overlay模块化"]
    M20["v2.0.0 · 通用多版式出版平台<br/>多品类Typst主题 · 竖排解析<br/>Web审校工作台 · 插件生态"]

    M14 --> M15 --> M16 --> M20
```

| 里程碑 | 定位 | 预计工作规模 | 关键真实试金石（Dogfooding） |
| :--- | :--- | :---: | :--- |
| **v1.4.x** | 像素级还原基线与工程治理就绪 | 已完成 | 《撮ま！準備号》（47 页 / 116 汉化图，已交付） |
| **v1.5.0** | 接口产品化、PDF 瘦身与声明式排版 | 2–3 周 | 用纯 CLI/MCP 零脚本复现《撮ま！準備号》且成品 `<= 32 MB` |
| **v1.6.0** | 全链路 8 项 QA 与大部头并发引擎 | 3–4 周 | 《アニメーション用語事典》（250 页 / 1,780 块 / 6.8% 扫描页） |
| **v2.0.0** | 通用多语种多版式开源出版平台 | 6–8 周 | 覆盖学术双栏、辞典工具书、日文竖排、EPUB 精装四大标杆书种 |

---

## 3. 各里程碑详细技术规格

### 3.1 里程碑 v1.5.0 — 引擎产品化与工程债清零（最高优先级）

> 核心目标：把 v1.2–v1.4 实战中验证成功的全部底层能力**一等公民化、可配置化、接口对称化**，并彻底解决 PDF 体积膨胀问题。

#### (1) PDF 体积压缩与流去重（REQ-03）
- **现状问题**：`satsuma_prep_publish_zh.pdf` 达 `69.59 MB`（为原书 `25.24 MB` 的 `2.75x`），而 116 张本地化 PNG 磁盘总大小仅 `18.36 MB`。
- **技术方案**：
  1. `final_doc.save()` 升级为 `garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, clean=True`；
  2. 在 `PdfOverlayBuilder` 替换图片前增加**自适应图像编码分流器**：
     - 统计图像唯一色数与平滑度：纯色/少色矢量风示意图（如律表、线框图）转为最优 PNG（自适应量化或 `optimize=True`）；
     - 高色深摄影/渐变实景图（如曝光对照图）转为高画质 JPEG（`quality=90, subsampling=0`），避免无损 24-bit RGBA 膨胀；
  3. 排查 `insert_htmlbox` 逐框传入 `archive` 是否导致每页重复嵌入字体流，必要时改用页面级共享 `Story` / 显式字体注册 + 最终 `subset_fonts()` 统一裁剪；
  4. 新增 `tests/unit/test_pdf_size_budget.py` 回归测试，确保同画质下成品 PDF 体积控制在原书 `<= 1.25x`。

#### (2) 图内文字本地化一等命令与 MCP 工具（REQ-04）
将本次 116 图实践中的全套脚本能力沉淀进 `BookForgeService`、`cli.py` 与 `mcp_server.py`：

| CLI 命令 | MCP 工具名 | 核心能力 |
| :--- | :--- | :--- |
| `bookforge image extract <slug>` | `bookforge_image_extract` | 批量对唯一图片运行 RapidOCR + 色值采样 + 行聚类，生成 `01_ingest/image_regions.json` |
| `bookforge image scan <slug>` | `bookforge_image_scan` | 运行自动化 5 类缺陷预检（`staggered_x0`/`complex_bg`/`region_overlap`/`residual_kana`/`wide_line_gap`），输出结构化扫描报告并可选生成并排对比图 |
| `bookforge image patch <slug> -f <patch.json>` | `bookforge_image_patch` | 原子应用 4 类手术补丁（`update_region` / `split_region` / `keep_original` / `add_region`），执行 Pydantic 强校验 |
| `bookforge image render <slug>` | `bookforge_image_render` | 按清单批量渲染 `05_output/localized_assets/img_XXX_zh.png` 并自动回写 SQLite `images.localized_path` |

#### (3) 语义块外科手术接口（REQ-05）
彻底杜绝“遇到解析瑕疵就手工直改 SQLite”的反模式：
- `bookforge block inspect <slug> --page N` / `bookforge_block_inspect`：列出指定页全部块 ID、坐标、字号、状态与原文；
- `bookforge block merge <slug> <target_id> <source_ids...>` / `bookforge_block_merge`：合并误拆块，自动取并集 `bbox`、拼接 `source_text`、重跑 `AnchorProtector`、重算 `source_hash` 与更新倒排索引；
- `bookforge block split <slug> <block_id> ...` / `bookforge_block_split`：按行或自定义规则拆分误合并块；
- `bookforge block patch <slug> <block_id> ...` / `bookforge_block_patch`：安全修正 `bbox`、`kind`、`style_meta` 或原文并记录审计日志。

#### (4) 声明式每书排版配置 `02_bible/layout_profile.json`（REQ-07）
用标准化的声明式 Schema 替代 `pdf_overlay.py` 里的单书经验常量，支持经由 `bookforge sync` 双向管理：

```json
{
  "preset": "faithful",
  "font_style": "auto",
  "font_override": {
    "regular": null,
    "bold": null
  },
  "front_matter": {
    "enabled": false,
    "include_glossary_card": true,
    "edition_label": ""
  },
  "chrome": {
    "header_band_pt": 58.0,
    "footer_band_pt": 72.0,
    "localize_header": true,
    "localize_footer": false,
    "draw_header_rule": false,
    "draw_footer_rule": false
  },
  "typography": {
    "line_height_min": 1.52,
    "line_height_max": 1.85,
    "compact_paragraph_flow": true,
    "hanging_indent_bullets": ["●", "•", "・", "★", "※"]
  },
  "bookmarks": {
    "enabled": true,
    "level2_regex": "^■\\s*(.+)",
    "skip_chapters_before_order": 2
  },
  "marginal_notes_file": "02_bible/marginal_notes.json"
}
```

#### (5) OCR 启发式升级、通用字形回退与 CLI/MCP 契约测试（REQ-06/08/09/10）
- **OCR 聚类升级**：限制同行集群最大 `|x0_a - x0_b| <= 1.2 * avg_line_h`，自动识别四边闭合纯色单元格默认赋 `solid_bg + center`，复杂纹理默认建议 `pill_bg`；
- **字形回退链**：用 `pymupdf.Font.has_glyph()` 动态检查待渲染字符，若主字体缺字则自动包裹符号回退字体 `<span>`，取代脆弱的枚举替换表；
- **契约自检测试**：新增 `tests/unit/test_cli_mcp_parity.py` 与 `tests/unit/test_version_sync.py`，在 CI 中自动验证 `pyproject.toml == bookforge.__version__` 且 CLI 与 MCP 参数集合一致。

---

### 3.2 里程碑 v1.6.0 — 全链路 8 项 QA 门禁与大部头并发引擎

> 核心目标：以 250 页、1,780 块、含 6.8% 扫描页的《アニメーション用語事典》为真实压力测试，打通大书规模化翻译与端到端视觉自动化门禁。

1. **QA 门禁从 6 项升级为 8 项（REQ-11）**：
   - **Gate-7（图内本地化质量门禁）**：对全部已绑定 `localized_path` 的图片校验——(a) 二次 OCR 源语假名残留检测；(b) 活跃区域矩形重叠检测；(c) 前景/背景 WCAG 对比度下限校验；
   - **Gate-8（成品文件完整性门禁）**：在 `rebuild` 后校验页数匹配（考虑 `front_matter_pages`）、PDF 体积膨胀比阈值、零 `\ufffd`/`\u25a1` 豆腐块与目标中文字体已嵌入。
2. **多尺度 + 竖排增强 OCR（REQ-12）**：
   - 对首轮识别率偏低或局部小字密集图支持 `2x` 切片二次探测；
   - 对细长纵框（高宽比 `> 2.2`）自动尝试旋转 90° 识别日文/中文竖排标注。
3. **页级混合扫描页 OCR 回退（REQ-13）**：
   - `PdfSpatialParser` 在逐页解析时检测稀疏文本页（如字符数 `< 40` 且存在覆盖面积 `> 45%` 的整页大图），自动对该单页启用 RapidOCR 提取语义块并标注 `style_meta.ocr_sourced = true`，使扫描占比 5%–20% 的混合 PDF 无需整书切重型插件。
4. **多 Agent 并发翻译租约锁（REQ-14）**：
   - SQLite `blocks` 表新增 `lease_owner TEXT`、`lease_expires_at TEXT`（向后兼容自动迁移）；
   - `chunk next --lease-owner worker_ch04 --lease-ttl 900` 支持多个并行译者/Subagent 无冲突领块，超时未提交自动回收；
   - `bookforge status` 新增预估剩余 Token 与章节耗时指标。
5. **模块重构与容器升级（REQ-15/16/17）**：
   - 将当前 1,306 行的 `src/bookforge/rebuilders/pdf_overlay.py` 拆分为 `src/bookforge/rebuilders/overlay/` 包：
     - `style_prober.py`（原书衬线/字号/字色/多色 span 探测）
     - `barrier_map.py`（页面几何屏障地图：图片/方框/分隔线/下划线分类）
     - `toc_renderer.py`（矢量虚线目录与可点击跳转）
     - `flow_layout.py`（紧凑连续流、行距降级、悬挂缩进与留白注释）
     - `builder.py`（主编排与压缩保存）
   - 在 `BookIR` 的 `StyleMeta` 中正式加入 `inline_color_spans`；
   - `Dockerfile` 增配 `NotoSerifCJK`（`fonts-noto-cjk-extra`）并提供 `ghcr.io/omoe-tomoe/bookforge:latest-ocr` 含 OCR 预装变体。

---

### 3.3 里程碑 v2.0.0 — 通用多语种多版式开源出版平台

> 核心目标：从“面向单书/技术手册的专家工具链”演进为“覆盖主流出版品类、具备可视化审校与第三方插件生态的通用开源平台”。

1. **多品类 Typst 中文出版主题库（REQ-18）**：
   - `book_tech`（技术专著与代码书，延续并增强现版）
   - `book_glossary`（辞典/术语工具书：双栏词条、首字悬挂、眉题字母/拼音索引、词条内交叉链接）
   - `book_academic`（学术专著与论文集：定理/证明环境、双栏数学公式、BibTeX 参考文献）
   - `book_literary`（人文社科/轻小说：经典宋体正文、章扉页、优雅页眉页脚与注释）
2. **竖排（Tategaki）解析与排版支持（REQ-19）**：
   - 支持日文/繁体中文竖排 PDF 的右至左阅读序重建与竖排字符旋转还原。
3. **可选高阶神经修复插件（REQ-20）**：
   - 抽象 `BaseImageInpainter` 接口，默认内置 `OpenCVTeleaInpainter`，通过 `bookforge[inpaint]` 可选接入轻量 ONNX LaMa 修复模型应对复杂插画与彩色实景。
4. **本地轻量 Web 审校工作台 `bookforge studio`（REQ-21）**：
   - 作为独立可选包（`bookforge[studio]`），提供纯本地 FastAPI + 静态前端界面：
     - 左栏显示原图/原页，右栏实时预览中文结果；
     - 鼠标框选拖拽微调 `ImageTextRegion`、一键切换 `solid_bg` / `pill_bg` / `inpaint_full_box` 并秒级预览；
     - 直接编辑块译文与 `human_review_queue` 并通过 `BookForgeService` 原子落库。
5. **开放插件发现生态（REQ-22）**：
   - 基于 Python `importlib.metadata.entry_points` 开放四大插件组：`bookforge.parsers`、`bookforge.qa_checks`、`bookforge.inpaint`、`bookforge.themes`，让社区无需 fork 主仓库即可发布独立扩展包。

---

## 4. 长期工程质量与性能 SLO 目标

| 工程维度 | v1.4 基线 | v1.5 目标 | v1.6 / v2.0 目标 |
| :--- | :--- | :--- | :--- |
| **自动化测试覆盖率** | 24 项单元+E2E 全通过 | 核心模块行覆盖率 `>= 80%`，补齐 CLI/MCP 契约测试与 `ocr` 矩阵 | `>= 85%`，增加黄金样书视觉 SSIM 回归测试 |
| **静态分析与类型安全** | `ruff` 0 错 · `mypy` 0 错 | 维持 0 错，CI 增加版本一致性与文档断链门禁 | `mypy --strict` 覆盖 `schemas/` 与 `storage/` |
| **成品 PDF 体积膨胀比** | `2.75x`（`publish_zh.pdf`） | `<= 1.25x` 原文件体积 | `<= 1.15x` 原文件体积 |
| **图内首轮自动识别可用率** | 首轮需人工精修 89.7%（104/116） | 启发式升级后首轮高缺陷图降低 `>= 50%` | 结合 2x 切片 + 单元格自动检测后 `>= 75%` 零人工直出 |
| **大书吞吐与确定性开销** | 403 块 QA `< 0.5s` | 维持单书千块级 QA `< 1.5s` | 5,000 块级大书支持章级并发与 `< 5s` 全量 QA |
| **单文件代码复杂度** | `pdf_overlay.py` 1,306 行 | 新增模块严控 `< 450` 行 | 完成 `overlay/` 拆分，核心模块平均 `< 350` 行 |
