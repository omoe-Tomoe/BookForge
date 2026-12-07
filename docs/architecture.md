# BookForge 系统架构与数据模型

BookForge 采用五层松耦合架构，各层通过强类型 Pydantic v2 数据契约（`BookIR`、`ImageLocalizationManifest`）与 SQLite WAL 原子状态机解耦通信。

## 1. 五层架构总览

```mermaid
flowchart TB
    subgraph L1["L1 · 交互入口层"]
        CLI["bookforge (Typer + Rich CLI)"]
        MCP["bookforge-mcp (MCP stdio Server · 20 Tools)"]
        WS["WorkspaceManager (目录与客户端配置)"]
    end

    subgraph L2["L2 · 状态与知识层"]
        DB["StateManager (SQLite WAL · 9 张表)"]
        IDX["term_block_index (术语倒排索引)"]
        SYNC["BibleStore (JSON / MD 双向同步)"]
    end

    subgraph L3["L3 · 文档解析层"]
        TRIAGE["TriageEngine (格式/语种/栏数/扫描率探测)"]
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
        OVL["PdfOverlayBuilder (像素级宋体/黑体覆盖 + 无损流去重 + 目录书签)"]
        BILI["BilingualHtmlBuilder (双语对照 HTML + 原图/汉化图并排)"]
        IMGLOC["ImageLocalizer (RapidOCR + 4 模式擦除 + 补丁引擎)"]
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

CLI 与 MCP 统一通过 [service.py](../src/bookforge/service.py) 中的 `BookForgeService` 编排业务，确保行为完全一致。

## 2. 核心数据契约

- **`schemas/book_ir.py`**：
  - `Block`：最小语义单元，含 `block_id`、`chapter_id`、`page`、`order`、`kind`（11 种语义类型）、`bbox`、`source_text`、`protected_text`、`anchors`、`dom_locator`、`source_hash`、`style_meta` 与 `translation`（`TranslationState`）。
  - `ImageAsset`：按内容 `sha256` 去重后的图片资产，记录原始路径、解包路径、`localized_path`、引用页码列表 `pages`、`bbox` 及关联图注 `caption_block_id`。
  - `ChapterIR` / `BookIR`：完整章节与全书中间表示。
- **`schemas/bible.py`**：`GlossaryTerm`（`strict` 硬术语 vs 软术语、`aliases`、`forbidden`、`keep_en`、`scope`）、`Entity`、`ChapterSummary`、`TranslationBible`。
- **`schemas/manifest.py`**：`TriageMetrics`、`ChapterProgress`、`BookManifest`、`BookPhase`（`initialized` → `triaged` → `ingested` → `bible_ready` → `translating` → `qa_passed` → `rebuilt` → `visual_verified`）。
- **`schemas/qa.py`**：`QAReport`、`QAIssue`、`HumanReviewItem`、`ImpactReport`、`LayoutOverflowWarning`、`ChunkPackage`、`VisualDiffResult`、`ChartSpec`。
- **`visual/image_localizer.py`**：`ImageTextRegion` 与 `ImageLocalizationManifest`，描述图内文本区域坐标、色值、方向、对齐与擦除策略。

## 3. 持久化与事务机制

- **SQLite WAL 状态库**：`.bookforge/state.db` 启用 `journal_mode=WAL`、`foreign_keys=ON`、`busy_timeout=5000`，维护 `book_meta`、`chapters`、`blocks`、`images`、`glossary`、`entities`、`term_block_index`、`qa_runs`、`human_review_queue` 九张表。
- **幂等分块调度**：`get_next_pending_chunk()` 仅筛选 `pending`、`needs_revision` 或 `stale` 块，并基于边界正则裁剪出当前块命中的最小术语子集。
- **事务性块手术**：`merge_blocks()` 与 `patch_block()` 在单事务内同步重算 `protected_text`、`anchors`、`source_hash` 与 `term_block_index`，杜绝手工改库导致的数据漂移。
- **倒排索引与双向视图**：`ImpactTracker` 借助 `term_block_index` 精准标记受术语变更影响的块；`BibleStore` 负责数据库与 `02_bible/`、`03_translation/`、`04_qa/` 人类可读文件的无损双向同步。

## 4. 关键工程实现

### 4.1 EPUB 原地 DOM 无损解析与回填
- `EpubParser` 按 spine 顺序提取叶级语义块，生成命名空间无关 XPath（`dom_locator`），将原子行内标签锁定为单锚点、可译修饰标签锁定为成对开闭锚点（`{{INLINE_N_OPEN}}` / `{{INLINE_N_CLOSE}}`）。
- `EpubRebuilder` 原地替换文本并保留原书样式表，注入 `bookforge-cjk.css` 回退规则、更新 `dc:language="zh-CN"` 并做往返解析校验。

### 4.2 原生 PDF 空间解析
1. **防表格渗入正文**：先用 `pdfplumber.find_tables()` 提取表格 `bbox` 与单元格，正文词流提取时过滤落入表格区域的行。
2. **多行脚注与图注聚类**：结合页底横线与字号阈值分离脚注，按自适应 `1.45x` 行高聚类；支持英文/日文图注标记续行合并、PDF 书签自动分章与日文首行全角缩进分段。
3. **共享 XObject 去重**：核验图片可见渲染（过滤 `< 32pt` 装饰微图）并按原始字节 SHA-256 去重，共享图片仅落盘一份并记录全部引用页码。

### 4.3 PDF 双轨重建与无损流去重
- **重排轨道（`TypstReflowBuilder`）**：编译 `BookIR` 为 `.typ` 源码并调用 `typst.compile()` 产出中文 PDF，同步支持 `build_epub_from_ir()` 导出 EPUB 及可选 WeasyPrint 备选。
- **版面锁定与出版还原轨道（`PdfOverlayBuilder`：`overlay_pdf` / `publish_pdf`）**：
  - **字体风格自动匹配**：采样正文源字体名称，自动通过 `FontRegistry.cjk_overlay_serif_pair()` 或 `cjk_overlay_pair()` 匹配宋体/黑体静态出版字体配对。
  - **原版结构忠实还原**：`publish_pdf` 默认 1:1 保留原书单页结构（`add_front_matter=False`、`localize_footer=False`），无额外页眉/页脚横线并保留原书版权声明。
  - **精细排版引擎**：实测原页中位行距（`1.52–1.85`），扣除 CSS 尾部半行距实现紧凑连续段流；过滤极细下划线仅将真实图片与 `height >= 20pt` 图形框设为碰撞屏障；支持 `●`/`★`/`※` 悬挂缩进、多色短语还原、基于 `Font.text_length` 的矢量虚线可点击目录、双层 PDF 书签大纲以及 `marginal_notes` 页面留白注释。
  - **无损擦除与三级溢出降级**：`apply_redactions(images=PDF_REDACT_IMAGE_NONE, graphics=PDF_REDACT_LINE_ART_NONE)` 保护矢量线框与插图；借助 `Story.place()` 执行三级自适应降级（压缩行距 → 缩小字号下限 `7.2pt` → 写入 `layout_overflow_warnings.json` 并于视觉 Diff 标红）。
  - **无损流清理与压缩**：保存前逐页调用 `clean_contents(sanitize=True)` 清除 `page.replace_image()` 遗留的临时 `fzImg*` 未引用 XObject，随后执行 `subset_fonts()` 并以 `garbage=4, deflate=True, deflate_images=True, deflate_fonts=True` 对全部 `ToUnicode` CMap 与二进制流去重压缩，在像素完全一致前提下大幅压缩成品体积。

### 4.4 字库治理与视觉闭环
- `FontRegistry` 优先选用静态单字重 CJK 字库避免可变字体（`*-VF.ttf`）退化为细字重。
- `ImageLocalizer` 提供双通道像素级图内文字汉化、自动化缺陷扫描与 4 类补丁操作。
- `ChartLocalizer` 通过 `font_manager.addfont()` 显式注册静态中文字体与 `DejaVu Sans` 回退链。
- `VisualDiffRenderer` 逐页渲染并排对比 PNG（支持 `translated_page_offset`），检查 `\ufffd`/`\u25a1` 缺字告警。
