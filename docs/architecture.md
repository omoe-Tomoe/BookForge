# BookForge 系统架构与数据模型（v1.4.0）

BookForge 采用**五层松耦合插件化架构**，所有模块之间通过强类型 Pydantic v2 数据模型（`BookIR`、`ImageLocalizationManifest`）与 SQLite WAL 原子状态机通信，确保内容翻译、图内本地化与版面编译彻底解耦。

---

## 1. 五层架构总览

```mermaid
flowchart TB
    subgraph L1["L1 · 交互入口层"]
        CLI["bookforge (Typer + Rich CLI)"]
        MCP["bookforge-mcp (MCP stdio Server)"]
        WS["WorkspaceManager (配置与目录初始化)"]
    end

    subgraph L2["L2 · 状态与知识层"]
        DB["StateManager (SQLite WAL · 9张核心表)"]
        IDX["term_block_index (术语倒排索引)"]
        SYNC["BibleStore (JSON / MD 双向同步)"]
    end

    subgraph L3["L3 · 文档解析层"]
        TRIAGE["TriageEngine (格式/语种/栏数/公式/表格探测)"]
        EPUBP["EpubParser (ebooklib + lxml XPath)"]
        PDFP["PdfSpatialParser (PyMuPDF + pdfplumber)"]
        PLUG["扩展插件 (MinerU / Docling · BasePdfParser)"]
        ANC["AnchorProtector (不可译锚点锁定)"]
    end

    subgraph L4["L4 · 质量门禁层"]
        QA["DeterministicQAGate (6 项确定性硬校验)"]
        MQM["MQM 四维评分与 2 次重试熔断"]
        IMP["ImpactTracker (术语变更影响面追踪)"]
    end

    subgraph L5["L5 · 重建与视觉层"]
        EPUBR["EpubRebuilder (原地 DOM 回填 + 往返校验)"]
        TYPST["TypstReflowBuilder (Typst 中文重排 + IR->EPUB + FrontMatter)"]
        OVL["PdfOverlayBuilder (宋体/黑体像素还原 + 矢量目录 + 书签 + 留白注释)"]
        BILI["BilingualHtmlBuilder (独立双语对照 HTML + 原图/汉化图并排)"]
        IMGLOC["ImageLocalizer (RapidOCR + 4模式擦除 + CJK 像素渲染)"]
        VIS["VisualDiffRenderer + ChartLocalizer + FontRegistry"]
    end

    L1 --> L2
    L3 --> ANC --> L2
    L2 --> L4
    L4 -->|"QA PASS"| L5
    IMGLOC -->|"localized_assets"| OVL
    IMGLOC -->|"localized_assets"| BILI
    L5 -->|"视觉对比图"| L1
```

CLI 与 MCP Server 共同调用 [service.py](../src/bookforge/service.py) 中的 `BookForgeService`，避免业务逻辑重复并确保行为一致。

---

## 2. 统一中间表示（Unified Book IR）与图像清单契约

核心数据契约位于 `src/bookforge/schemas/` 与 `src/bookforge/visual/image_localizer.py`：

- **`schemas/book_ir.py`**：
  - `Block`：最小语义单元，包含 `block_id`、`chapter_id`、`page`、`order`、`kind`（`title`、`heading`、`paragraph`、`quote`、`caption`、`footnote`、`list_item`、`table_cell`、`code_block`、`formula_block`、`image_placeholder`）、`bbox`、`source_text`、`protected_text`、`anchors`、`dom_locator`、`source_hash`、`style_meta` 与 `translation`（`TranslationState`）。
  - `ImageAsset`：按内容 `sha256` 去重后的图片资产，记录原始路径、解包路径、本地化重绘路径（`localized_path`，可指向 `ChartLocalizer` 矢量图或 `ImageLocalizer` 像素汉化图）、引用页码列表 `pages`、`bbox` 及关联图注 `caption_block_id`。
  - `ChapterIR` / `BookIR`：完整章节与全书结构。
- **`schemas/bible.py`**：
  - `GlossaryTerm`：两级术语定义（`strict` 硬术语 vs 软术语、`aliases` 允许变体、`forbidden` 禁用译法、`keep_en` 保留原词、`scope` 全局或章级作用域）。
  - `Entity`、`ChapterSummary`、`TranslationBible`。
- **`schemas/manifest.py`**：
  - `TriageMetrics`、`ChapterProgress`、`BookManifest`、`BookPhase`（`initialized` → `triaged` → `ingested` → `bible_ready` → `translating` → `qa_passed` → `rebuilt` → `visual_verified`）。
- **`schemas/qa.py`**：
  - `QAReport`、`QAIssue`、`HumanReviewItem`、`ImpactReport`、`LayoutOverflowWarning`、`ChunkPackage`、`VisualDiffResult`、`ChartSpec`。
- **`visual/image_localizer.py`（v1.2–v1.4 新增）**：
  - `ImageTextRegion`：单个图内文本区域的像素框 `bbox`、`line_bboxes`、`orientation`（`horizontal`/`vertical`）、`fg_rgb`/`bg_rgb`、`align`（`left`/`center`）、`erase_mode`（`default`/`solid_bg`/`inpaint_full_box`/`pill_bg`）、`extra_erase_boxes` 与 `keep_original`。
  - `ImageLocalizationManifest`：单张配图的完整图内文字提取与汉化清单。

---

## 3. 持久化策略：SQLite WAL + 双向视图同步

- **运行时真相源**：`.bookforge/state.db` 启用 `PRAGMA journal_mode=WAL`、`PRAGMA foreign_keys=ON` 与 `busy_timeout=5000`，维护 `book_meta`、`chapters`、`blocks`、`images`、`glossary`、`entities`、`term_block_index`、`qa_runs`、`human_review_queue` 九张核心表。
- **幂等分块调度**：`StateManager.get_next_pending_chunk()` 仅筛选状态属于 `pending`、`needs_revision` 或 `stale` 的块，并基于正则边界匹配从全书术语表中裁剪出当前块命中的最小术语子集，兼顾上下文信噪比与低开销。
- **倒排索引增量追踪**：每次入库、更新术语或提交译文时实时维护 `term_block_index`；`ImpactTracker` 通过索引直接定位所有受影响的 `block_id` 并仅将其标记为 `stale`，其余块状态与 `updated_at` 保持不变。
- **Git 友好双向同步**：`BibleStore` 负责在数据库与 `manifest.json`、`02_bible/glossary.json`、`entities.json`、`style_guide.md`、`04_qa/human_review_queue.md` 之间无损导出与导入。

---

## 4. 关键工程问题与解法

### 4.1 EPUB 原地 DOM 无损解析与回填
- `EpubParser` 按 spine 顺序解析 XHTML，跳过外层包含子块元素的容器节点避免重复提取，生成命名空间无关的精确 `dom_locator`（如 `OEBPS/ch01.xhtml#xpath(/html/body/p[4])`）。
- 将原子行内标签（`<code>`、`<sup>`、`<sub>`、`<math>` 等）锁定为单占位符，将可译修饰标签（`<em>`、`<strong>`、`<a>`、`<span>` 等）锁定为成对开闭占位符（`{{INLINE_1_OPEN}}` / `{{INLINE_1_CLOSE}}`），在翻译内部文本的同时 100% 保留标签属性。
- `EpubRebuilder` 原地替换 DOM 内容、保留原有 `<link>` 样式表并注入 `bookforge-cjk.css` 中文字体回退规则、更新 `dc:language="zh-CN"`，最后使用 `ebooklib.epub.read_epub()` 执行往返结构校验。

### 4.2 原生 PDF 空间解析（多语种与复杂版面支持）
1. **防表格渗入正文**：先用 `pdfplumber.find_tables()` 提取精确表格 `bbox` 与结构化单元格，随后在 PyMuPDF 正文词流提取中严格过滤中心点落入表格 `bbox` 的文本行。
2. **防多行脚注与多行图注截断**：结合底部横线分隔符（`page.get_drawings()`）与字号阈值分离脚注区，按自适应 `1.45x` 行高聚类合并多行脚注；支持英文/日文图注标记（`Figure`/`Table`/`図`/`表`/`▲`）的同字号续行合并，并识别 PDF 书签目录（`doc.get_toc()`）分章、日文全角首行缩进（`\u3000`）分段与标题符号标记（`◆`/`■`/`【`）。
3. **防共享 XObject 图片重复提取**：通过 `page.get_image_info(xrefs=True)` 核验图片在当前页实际可见渲染（过滤 `< 32pt` 装饰微图标），再计算原始字节 SHA-256 哈希去重，相同 XObject 仅落盘一份文件并在 `ImageAsset.pages` 记录全部引用页码。
4. **字色与排版样式保留**：提取文本 span 颜色（`style_meta.text_color`）、字号、粗斜体与等宽特征，供后续重排与坐标覆盖还原。

### 4.3 PDF 双轨确定性重建（v1.2–v1.4 像素级升级）

- **重排轨道（`TypstReflowBuilder`）**：将 `BookIR` 编译为内置中文出版主题（`templates/typst/book_theme.typ`）的 `.typ` 源码并调用 `typst.compile()` 毫秒级产出 PDF；自动重建 `#table`、代码块、脚注、插图与目录，同时支持经由 `build_epub_from_ir()` 一键导出中文 EPUB，或通过 `WeasyPrintReflowBuilder` 作为备选重排引擎。
- **版面锁定与出版还原轨道（`PdfOverlayBuilder`，支持 `overlay_pdf` 与 `publish_pdf`）**：
  1. **原书字体气质自动匹配（v1.3）**：`_detect_source_is_serif()` 采样前 12 页正文源字体名称（如 `KozMinPr6N-Regular` / `Mincho` / `Song`），自动通过 `FontRegistry.cjk_overlay_serif_pair()` 匹配宋体配对（`STSong` + `STZhongsong` 或 `NotoSerifCJK`），黑体原书则匹配无衬线配对。
  2. **像素级单页忠实还原（v1.3）**：`publish_pdf` 默认 100% 保留原书单页结构（`add_front_matter=False`，如需 2 页封面+术语卡可显式开启 `front_matter.py`）、不绘制多余页眉/页脚横线、默认保留原书页脚版权声明原文（`localize_footer=False`）。
  3. **原生行距、紧凑流与精细元素对齐（v1.3）**：实测原页中位行距（`1.52–1.85`）作为舒展正文行高；扣除 CSS 尾部半行距实现紧致连续段流；过滤 `0.24pt` 细下划线仅将真实图片与 `height >= 20pt` 方框作为碰撞屏障；支持 `●`/`★`/`※` 悬挂缩进、多色块混合高亮还原、矢量虚线目录（`Font.text_length` 精确测宽 + `LINK_GOTO` 内部跳转）以及双层可点击 PDF 书签大纲。
  4. **无损擦除与三级溢出降级**：使用 `add_redact_annot` + `apply_redactions(images=PDF_REDACT_IMAGE_NONE, graphics=PDF_REDACT_LINE_ART_NONE)` 保护矢量线框与插图；借助 `pymupdf.Story.place()` 执行三级自适应降级（压缩行距 → 缩小字号下限 `7.2pt` → 写入 `04_qa/layout_overflow_warnings.json` 并于视觉 Diff 标红）。
  5. **原位图片替换与留白补充注释（v1.2 & v1.4）**：按 `ImageAsset.localized_path` 原位调用 `page.replace_image()` 替换全部汉化图；对极度复杂需保留原画的区域，支持通过 Step 4.5 `marginal_notes` 在页面留白处渲染细字号对照注释。
  6. **字符归一与字体子集化**：通过 `CJK_OVERLAY_CHAR_NORM` 归一 `・`/`⇔`/`↕`/`Ⓐ..Ⓩ` 等易缺字码位，写入后执行 `doc.subset_fonts()` 并经 `pypdf` 校验页数与嵌入字体。

### 4.4 图内文字像素级本地化与视觉闭环（v1.2–v1.4）
- **`ImageLocalizer`**：基于 `RapidOCR`（`[ocr]` 可选扩展）+ 本地色值采样 + 水平分隔线感知行聚类提取区域；渲染时执行双通道管线（Pass 1 支持 `default` / `solid_bg` / `inpaint_full_box` / `pill_bg` 四种擦除模式及 `extra_erase_boxes`；Pass 2 支持横/竖排、居中对齐、交错 `x0` 避让与废弃兄弟框挤压过滤）。详见 [图内文字本地化指南](image_localization_guide.md)。
- **`FontRegistry`**：优先选用静态单字重 CJK 字库避免可变字体退化，同时提供无衬线与宋体两套 Regular/Bold 出版配对。
- **`BilingualHtmlBuilder`**：除逐块双语对照外，自动在对应章节内嵌**原图 vs 汉化图并排对比卡片**，便于译者与读者联动核对图内信息。
- **`VisualDiffRenderer`**：支持 `--page-offset`（用于开启 `front_matter` 时的页码对齐），逐页渲染高分辨率并排 PNG 并核验 `\ufffd`/`\u25a1` 零缺字告警。
