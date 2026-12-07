# BookForge 后续迭代路线图（v1.5 → v2.0）

以单人维护者 + AI 协作节奏为前提，按投入产出比排序规划 v1.5 之后的演进路线。已完成项（无损 PDF 流去重压缩、`bookforge image *` / `bookforge block *` 与 20 个全对称 MCP 工具）已合入 `v1.5.0`。

## 1. 阶段概览

```mermaid
flowchart LR
    V15["v1.5.0 · 当前基线<br/>像素级图文还原 · 无损流压缩<br/>20 个对称 CLI/MCP 工具"]
    V16["v1.6.0 · 配置化与大书工程<br/>layout_profile · 8项QA门禁<br/>混合扫描OCR · 并发租约锁"]
    V20["v2.0.0 · 多品类出版平台<br/>辞典/学术/竖排 · Web审校台<br/>可选神经修复 · 插件发现"]

    V15 --> V16 --> V20
```

## 2. 里程碑 v1.6.0 — 声明式配置、全链路 8 项 QA 与大部头支撑

以 250 页 / 1,780 块 / 含 6.8% 扫描页的专业术语辞典作为真实压测样本。

### 2.1 声明式每书排版配置（`02_bible/layout_profile.json`）
将目前内联于 `pdf_overlay.py` 的经验常量抽离为受 `bookforge sync` 双向管理的 JSON 配置（内置 `faithful` / `editorial` 预设）：

```json
{
  "preset": "faithful",
  "font_style": "auto",
  "front_matter": { "enabled": false, "include_glossary_card": true },
  "chrome": {
    "header_band_pt": 58.0,
    "footer_band_pt": 72.0,
    "localize_header": true,
    "localize_footer": false
  },
  "typography": {
    "line_height_min": 1.52,
    "line_height_max": 1.85,
    "compact_paragraph_flow": true
  },
  "bookmarks": {
    "enabled": true,
    "level2_regex": "^■\\s*(.+)",
    "skip_chapters_before_order": 2
  },
  "marginal_notes_file": "02_bible/marginal_notes.json"
}
```

### 2.2 确定性 QA 扩展至 8 项
- **Gate-7（图内本地化校验）**：核验所有已绑定汉化图无残余源语假名、无活跃区域重叠、前景/背景对比度达标。
- **Gate-8（成品 PDF 完整性校验）**：核验输出页数匹配、体积膨胀比、目标中文字体嵌入及零 `\ufffd`/`\u25a1` 豆腐块。

### 2.3 OCR 与覆盖层引擎精进
- **聚类与擦除启发式**：收紧 `_cluster_ocr_lines` 的 `staggered_x0` 合并上限（`<= 1.2 * avg_line_h`）；自动识别四边闭合纯色单元格默认赋 `solid_bg + center`；复杂纹理区自动推荐 `pill_bg`。
- **多尺度与竖排 OCR**：支持 `2x` 局部重扫与细长纵框旋转 90° 识别，降低淡色手写与小标注漏检率。
- **动态字形回退**：基于 `pymupdf.Font.has_glyph()` 对主字体缺失字符自动包裹符号字体回退 `<span>`。
- **页级混合扫描回退**：`PdfSpatialParser` 检测单页字符数稀疏且含整页大图时，自动对该单页调用 RapidOCR 提取块，无需整书切换重型插件。

### 2.4 大部头并发与代码模块化
- **并发翻译租约锁**：SQLite `blocks` 表向后兼容新增 `lease_owner` 与 `lease_expires_at`，支持多路 AI 并发按章领块且超时自动回收。
- **拆分 `pdf_overlay.py`**：按职责拆为 `rebuilders/overlay/` 子包（`style_prober.py`、`barrier_map.py`、`toc_renderer.py`、`flow_layout.py`、`builder.py`），并将多色高亮抽象为 `StyleMeta.inline_color_spans`。
- **基础设施升级**：`Dockerfile` 增配 `NotoSerifCJK` 与可选 `ocr` 变体；GitHub Actions CI 增加 `ocr` extra 测试任务与文档断链检查。

## 3. 里程碑 v2.0.0 — 通用多版式出版平台

1. **多品类 Typst 出版主题库**：内置技术专著（`book_tech`）、辞典工具书（`book_glossary`：双栏词条、首字悬挂与索引眉题）、学术论文集（`book_academic`）与人文社科（`book_literary`）四套主题。
2. **竖排（Tategaki）解析与排版**：支持日文/繁中竖排 PDF 右至左分栏阅读序重建。
3. **可选高阶图像修复插件**：抽象 `BaseImageInpainter`，通过 `bookforge[inpaint]` 可选接入轻量 ONNX LaMa 修复复杂插画背景。
4. **本地轻量 Web 审校工作台（`bookforge[studio]`）**：纯本地预览原图/汉化图与原页/译页，支持拖拽微调 `ImageTextRegion`、切换擦除模式与即时单页刷新。
5. **Entry Points 开放插件发现**：基于 `importlib.metadata.entry_points` 自动发现第三方解析器、QA 检查与 Typst 主题包。

## 4. 量化工程目标

| 维度 | v1.5 基线 | v1.6 目标 | v2.0 目标 |
| :--- | :--- | :--- | :--- |
| **自动化测试** | 26 项单元+E2E 全绿 | 核心覆盖率 `>= 80%`，CI 含 `ocr` 矩阵 | `>= 85%`，引入黄金样书视觉回归 |
| **成品 PDF 体积比** | `0.87x` 原书（无损去重） | 稳定 `<= 1.15x` 原书 | 稳定 `<= 1.10x` 原书 |
| **图内首轮直出可用率** | 约 10% 零修直出 | 启发式升级后 `>= 55%` | 结合多尺度 OCR `>= 75%` |
| **千块级 QA 耗时** | `< 0.5 s`（403 块） | `< 1.5 s`（1,780 块，含 8 项闸门） | `< 5 s`（5,000 块级大书） |
