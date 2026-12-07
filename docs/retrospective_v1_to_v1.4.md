# BookForge v1.0 → v1.4 实战复盘、问题清单与改进建议报告

> **文档定位**：基于 BookForge v1.0.0 开源初版在真实日文专业出版物上的全流程交付验证，系统复盘工程痛点、梳理演进脉络，并沉淀为下一阶段（v1.5–v2.0）可落地的需求池与架构改进建议。  
> **实证样本**：  
> 1. **完整交付样书**：《撮ま！準備号》（*Satsuma Prep*，日文动画摄影与合成实务手册，47 页、高密度图文混排、含 125 幅专业律表/示意图）  
> 2. **大部头预研样书**：《アニメーション用語事典》（*Anime Glossary*，日文动画术语辞典，250 页、1,780 语义块、含 6.8% 扫描页，已完成 Triage & Ingest）  
> **对应代码基线**：`main` 分支 `2714f53`（v1.0.0）→ `ea542e6`（v1.4.0）

---

## 1. 实战样本与量化指标总览

### 1.1 完整交付项目指标（`satsuma_prep`）

| 维度 | 实测指标 | 工程说明 |
| :--- | :--- | :--- |
| **原书规模** | 47 页 · 9 章 · 403 语义块（305 正文 / 85 标题 / 13 脚注） | 原书主字体 99% 为 `KozMinPr6N-Regular`（明朝/宋体），平均栏数 `1.23`，图片密度 `2.7 张/页` |
| **翻译圣经规模** | 30 条两级术语 + 5 条核心实体 | 统一动画摄影/律表领域专业术语（如 `タイムシート → 律表`、`セル → 赛璐珞/层`、`T.U/T.B` 等） |
| **配图资产规模** | 125 张唯一图片 → **116 张完成图内像素级汉化**（9 张无日文/纯图保留原图） | 全量提取 `1,243` 个 OCR 文本区域，其中 `645` 个为活跃汉化区，`598` 个标记 `keep_original` |
| **自动化缺陷扫描** | 116 张中命中 **88 张**潜在问题图 | `complex_bg: 118`、`staggered_x0: 63`、`region_overlap: 55`、`residual_kana: 7`、`wide_line_gap: 4` |
| **多模态逐图精修** | 6 组并行审校 116/116 全覆盖；**104 张执行 371 项精准修复** + 2 项终检微调 | 操作分布：`update_region: 292`、`split_region: 54`、`keep_original: 20`、`add_region: 5` |
| **擦除与排版分布** | `solid_bg: 332` · `default: 260` · `inpaint_full_box: 43` · `pill_bg: 10` | 对齐分布：`left: 501` / `center: 144`；方向分布：`horizontal: 625` / `vertical: 20` |
| **确定性 QA 轮次** | 累计运行 **11 轮** 6 项硬校验，终版 `PASS`（0 Error，2 Warning） | 终版 0 条人工复核队列、0 处 Tier-3 溢出、0 处缺字豆腐块 |
| **最终成品产出** | 47 页出版级 PDF（82 处可点击目录 + 85 条双层书签）+ 覆盖版 PDF + 双语 HTML + 47 页视觉 Diff | 完整保留原书 47 页单页结构、无额外页脚线、原文版权页脚原样留存 |
| **文件体积对比** | 原书 `25.24 MB` → `overlay_zh.pdf` `41.77 MB`（+65%）→ `publish_zh.pdf` **`69.59 MB`（+175%）** | **关键工程债发现**：磁盘上 116 张本地化 PNG 总计仅 `18.36 MB`（小于原图 `20.35 MB`），说明 PDF 写入阶段存在显著流膨胀 |

### 1.2 大部头预研样书指标（`anime_glossary`）

| 维度 | 实测指标 | 暴露的新场景需求 |
| :--- | :--- | :--- |
| **原书规模** | 250 页 · 11 章 · **1,780 语义块**（1,419 正文 / 305 标题 / 56 脚注） | 规模达 `satsuma_prep` 的 4.4 倍，需章级并发锁、成本预算与进度快照 |
| **图片与扫描特征** | 457 次引用 → 62/61 张唯一图片；**扫描页占比 `6.8%`** | 存在少量混合扫描页，需要针对单个低文本密度页自动触发局部 OCR 补全 |
| **版式特征** | 单栏辞典型（`avg_columns: 1.0`），推荐 `reflow_typeset`（Typst） | 需要辞典/索引书专用 Typst 主题（词条挂缩进、眉题导航、交叉引用跳转） |

---

## 2. 从 v1.0.0 到 v1.4.0 的真实演进脉络

本次真实交付并非一次性跑通，而是经历了 **4 轮高密度“实测暴露 → 视觉审校 → 引擎改造 → 回归验证”闭环**：

```mermaid
flowchart LR
    V10["v1.0.0 (2714f53)<br/>开源框架初版<br/>EPUB/PDF IR + 6项QA"]
    V101["Hotfix (e900e69)<br/>修复片假名中点 U+30FB<br/>杜绝 SimHei 豆腐块"]
    V12["v1.2 (c6317e0)<br/>RapidOCR 图内本地化<br/>publish_pdf + 书签目录"]
    V13["v1.3 (32b4a95)<br/>宋体像素级还原·原生行距<br/>紧凑段流·矢量虚线目录"]
    V14["v1.4 (ea542e6)<br/>4种擦除模式·居中/避让<br/>371项精修·页面留白注释"]

    V10 --> V101 --> V12 --> V13 --> V14
```

每一次版本跃迁都对应来自真实出版验收的直接反馈：
1. **v1.0.0 → `e900e69`**：首次实跑日文书即在覆盖层出现 `・`（`U+30FB`）豆腐块，推动建立 `CJK_OVERLAY_CHAR_NORM` 字符归一化表。
2. **v1.0.0 → v1.2（`c6317e0`）**：纯文本覆盖对高密度图解书远远不够——书中有 116 张带日文律表/操作注释的配图，催生了基于 RapidOCR + OpenCV Telea + Pillow 的 `ImageLocalizer`，以及 `publish_pdf` 出版版、双语 HTML 原图/汉化图并排对比和 `VisualDiffRenderer` 页码偏移对齐。
3. **v1.2 → v1.3（`32b4a95`）**：用户对照 47 页 `visual_diff` 提出极高出版美学要求——删去强加的 2 页 `front_matter` 与页眉页脚线、原样保留版权声明、还原原书明朝/宋体气质、加大行距同时收紧段间距、修复目录两位数页码溢出与多色混排。引擎由此从“能读的覆盖版”进化为“像素级出版还原引擎”。
4. **v1.3 → v1.4（`ea542e6`）**：围绕 116 张配图的细节缺陷（残余假名、灰斑遮挡、箭头/标记被擦、暗底白条、邻框挤压），升级了 `solid_bg` / `inpaint_full_box` / `pill_bg` 擦除策略、交错 `x0` 避让与 `marginal_notes` 留白注释钩子，完成 371 项逐图手术修复。

---

## 3. 全链路问题深度复盘（7 大维度 · 24 项真实问题）

### 3.1 维度一：PDF 空间解析与语义块切分

| 编号 | 真实问题现象 | 根本原因分析 | 当前处置 | 长期工程化改进方向 |
| :--- | :--- | :--- | :--- | :--- |
| **P-01** | 第 19 页底部双栏出现重复提取（`b009` 重复、`b010`/`b004` 提示框被拆裂），覆盖时两栏文字碰撞 | `pdf_spatial.py` 对双栏底部跨越/贴近栏隙的浅底提示框聚类边界过于敏感 | 手工更新 SQLite 合并块坐标、原文与锚点后重跑 QA | 新增 `bookforge block merge / split / patch` 工具与 CLI/MCP 接口，禁止任何手工直改 SQLite |
| **P-02** | 第 7 页行末独立符号 `★` 被切分为孤立块 `b007`，导致译文脱离所属段落 | 水平间距略大或不同 span 样式触发了独立块切分 | 合并至上一语义块并对齐 `bbox` | 在 `pdf_spatial.py` 增加孤立标点/装饰符（`★`/`※`/`●` 长度 ≤ 2）向同行左侧块回并规则 |
| **P-03** | 块合并或手动修正原文后，若忘记同步 `protected_text` 和 `source_hash` 会触发 QA 阻断或误判 | 缺少经过服务层事务校验的块编辑 API，手动编辑易破坏字段一致性 | 复跑 `AnchorProtector` 并经 6 项 QA 拦截后修正 | 在 `StateManager.patch_block()` 中自动重算 `protected_text`、`anchors`、`source_hash` 与倒排索引 |
| **P-04** | `anime_glossary` 存在 6.8% 扫描页，纯文本流提取会遗漏整页内容 | `pdf_spatial.py` 目前仅在整书维度判断 `is_scanned`，未实现页级混合 OCR 回退 | 已在 Triage 记录 `scan_ratio: 0.068` | 增加**页级稀疏文本检测**（单页字符数 < 阈值且含大图时），仅对该页自动调用 RapidOCR 补录块 |

### 3.2 维度二：字体匹配、缺字豆腐块与多色混排

| 编号 | 真实问题现象 | 根本原因分析 | 当前处置 | 长期工程化改进方向 |
| :--- | :--- | :--- | :--- | :--- |
| **P-05** | `・`（`U+30FB`）、`⇔`（`U+21D4`）、`↕`（`U+2195`）、`Ⓐ..Ⓩ`（`U+24B6..`）在 `SimHei` / `msyh.ttc` 中渲染为豆腐块 | 简中常用系统字库未覆盖部分日文标点与数学/带圈字母码位 | 建立 `CJK_OVERLAY_CHAR_NORM` 与 `CJK_NORM_TABLE` 统一归一化 | 在渲染前增加基于 `fontTools` / `pymupdf.Font.has_glyph()` 的**全字符预检**，对任意缺字码位自动回退到覆盖该码位的符号字体（如 `DejaVu Sans` / `Segoe UI Symbol`） |
| **P-06** | 原书 99% 使用明朝/宋体（`KozMinPr6N-Regular`），v1.0–v1.2 默认渲染为黑体，导致整书气质失真 | `FontRegistry` 早期仅配对黑体（`cjk_overlay_pair`），未探测原书衬线/无衬线风格 | v1.3 新增 `_detect_source_is_serif()` 与 `cjk_overlay_serif_pair()`（优先 `STSong` + `STZhongsong` / `NotoSerifCJK`） | 在 `layout_profile.json` 中支持显式配置 `font_style: auto | serif | sans` 与自定义字体家族映射；Linux Docker 镜像预装 `NotoSerifCJK` |
| **P-07** | 部分块内含红/蓝高亮短语（全书共 5 处混色块），单色块渲染丢失强调层次 | `StyleMeta` 仅存单一 `text_color`，未建模块内多色 span 映射 | v1.3 在 `_probe_source_block_style` 探测 `color_counts` 并做语义短语高亮还原 | 在 `BookIR` 的 `StyleMeta` 中正式增加 `inline_color_spans` 结构化字段，在入库阶段保存色值与语义锚点 |

### 3.3 维度三：页面版式忠实度与出版美学

| 编号 | 真实问题现象 | 根本原因分析 | 当前处置 | 长期工程化改进方向 |
| :--- | :--- | :--- | :--- | :--- |
| **P-08** | v1.2 `publish_pdf` 默认强插 2 页 `front_matter`（封面+术语卡）并绘制页眉页脚装饰横线、翻译页脚版权声明，破坏原书 47 页单页结构与版权原貌 | 过度预设“改造原书版式”为默认出版标准，忽略了大量技术手册译者追求“1:1 忠实复刻原书结构”的需求 | v1.3 默认 `add_front_matter=False`、`localize_footer=False`、取消额外页眉页脚线，完整保持 47 页与原文版权 | 将出版策略抽象为可配置 Preset：`faithful`（默认 1:1 原版结构）与 `editorial`（含封面/术语卡/定制页眉） |
| **P-09** | v1.2 目录页（TOC）在两位数页码处出现 **67 处溢出**，且点引导线参差不齐 | 直接用等宽空格或文本省略号拼接目录行，在不同 CJK 宽度下极易超宽折行 | v1.3 改用 `Font.text_length` 精确测量左右文字宽度 + 矢量虚线引导线（`dashes="[0.85 2.55] 0"`）+ `LINK_GOTO` 可点击跳转 | 沉淀为通用 `TocRenderer` 组件，支持多级缩进目录与罗马数字页码 |
| **P-10** | 书签提取规则（`TOPIC_HEADING_RE = ^■` 且 `chap.order >= 2`）与页眉页脚保护带（`58pt / 72pt`）带有 `satsuma_prep` 经验假设 | 为快速交付在 `pdf_overlay.py` 内联了启发式规则 | 仅在 `satsuma_prep` 表现良好，但换书（如 `anime_glossary`）可能失准 | 抽离至每书级 `layout_profile.json`（支持自定义 `bookmark_patterns`、`header_band_pt`、`footer_band_pt`） |

### 3.4 维度四：排版节奏、行距段距与碰撞屏障

| 编号 | 真实问题现象 | 根本原因分析 | 当前处置 | 长期工程化改进方向 |
| :--- | :--- | :--- | :--- | :--- |
| **P-11** | 第 7 页、第 44 页误报 Tier-3 溢出，第 11 页行距被异常压紧，第 40 页 `b012` 错位成孤块 | 原书 `0.24pt` 细文字下划线被 `page.get_drawings()` 误判为矩形碰撞障碍物，人为截断了文本块可用高度 | v1.3 限制 `barriers` 仅包含图片及 `height >= 20pt` 的真实图形框，并修复跨栏屏障区间 | 为 `PdfOverlayBuilder` 建立独立的 `PageBarrierMap` 类，区分实心底框、分隔线、下划线与配图四类几何对象并配专项单测 |
| **P-12** | 早期译文整体显得“行距偏挤、段间偏散”，与原书精致紧凑的出版节奏不符 | CSS `line-height` 底部存在约 `0.45 * (lh - 1) * fs` 的隐形尾部半行距；连续段落叠加后视觉空隙被放大，而行内呼吸感不足 | v1.3 实测原页中位行距（`1.52–1.85`）作为默认舒展行距，并在计算下一段紧凑续排 `visual_y1` 时扣除尾部半行距 | 将行距自适应探测、紧凑流控与悬挂缩进（`●`/`★`/`※`）封装为独立可测模块 `overlay_layout.py` |

### 3.5 维度五：图内文字像素级本地化（116 张配图实证）

通过对 116 张配图的全量扫描（命中 88 张）与 6 组多模态逐图复检（修正 104 张、371 项动作），沉淀出 6 类高频图像本地化顽疾：

| 编号 | 视觉顽疾类别 | 实证案例与频次 | 根本原因分析 | v1.4 解法与后续升级方向 |
| :--- | :--- | :--- | :--- | :--- |
| **P-13** | **单元格灰斑与残影** | 律表表头 `キャメラ`（数十处）及 `img_007`、`img_086`、`img_095`–`099` 残留灰影或 `メラ`/`ラ` 残笔 | OpenCV Telea 修复遇到紧贴细黑边框的浅灰/纯白文字框时会把边框颜色拖涂进框内；白底差异阈值偏松导致浅灰抗锯齿残留 | v1.4 引入 `solid_bg` 精确单色填底 + 纯白背景收敛阈值 `max_thresh = 20.0`。**后续**：自动识别“四边闭合纯色表格单元格”，无需人工指定即默认启用 `solid_bg` + `align="center"` |
| **P-14** | **暗底实景照与彩色底图违和** | 第 26 页 6 张曝光对照图（`img_070`–`075`）与 `img_016` 屋顶标注出现白条或低对比重影 | 复杂摄影背景无法靠单色填充恢复，直接叠加文字又会与背景纹理混杂 | v1.4 引入 `pill_bg`（先全框 Telea 消除原字，再渲染半透明/深色圆角徽章底托 + 高对比文字）。**后续**：当 `bg_is_clean == False` 且背景局部方差超阈值时自动推荐 `pill_bg` |
| **P-15** | **平滑渐变与网格线断裂** | `img_116` 灰色渐变光影锥、`img_023`/`050`/`062`/`063` 律表密集横线 | 仅按像素掩码局部擦除容易漏掉渐变边缘残墨，直接填纯色又会破坏渐变或切断网格线 | v1.4 引入 `inpaint_full_box`（Telea `radius=6` 全框平滑修复），并允许把复杂径向渐变内文字标记 `keep_original`。**后续**：引入轻量神经修复（如 LaMa ONNX 可选 extra）处理高复杂度背景 |
| **P-16** | **原图箭头、标记与线稿被误擦** | `img_004` 四色菱形、`img_005` 蓝箭头、`img_048` 人物马尾轮廓、`img_058` `↕`、`img_079` 蝴蝶结 `⋈`、`img_080` 三色图例、`img_117` 圆圈箭头 | OCR 聚类常把相邻符号/箭头划入文本 `bbox`；窄框向外扩张 `pad_x` 过宽会切到邻近图形线 | v1.4 对窄框（`< 90px`）收敛 `pad_x = 2`，通过 `split_region`（54 次）与 `keep_original`（20 次）剥离非文本图形。**后续**：在 `_cluster_ocr_lines` 中接入连通域几何特征过滤（高长宽比箭头、独立几何封闭图形不参与合并） |
| **P-17** | **交错 `x0` 多行聚合导致文字漂移与挤压** | 自动扫描命中 `staggered_x0: 63`、`region_overlap: 55`（如 `img_002.r_003`、`img_005`、`img_006` 5 行虚线） | 多行标注因避让中间箭头或对齐 5 条虚线而左右错位，旧版按垂直邻近合并成一个大矩形后丢失每行精确锚点；且已置 `keep_original` 的废弃子框仍参与邻框高度挤压计算 | v1.4 已在渲染阶段忽略被吸收的 `keep_original` 兄弟框，并支持交错 `x0` 避让感知。**后续**：在 `_cluster_ocr_lines` 中严格约束同行集群的最大 `|x0_a - x0_b|` 偏差（如 `<= 1.2 * line_h`），从源头杜绝错位误合并 |
| **P-18** | **OCR 漏检与残余假名** | 7 张图出现假名残留（`img_002`、`007`、`073`、`075`、`108`、`116`、`121`），5 处小标注或竖排字（`img_050`、`055`、`087`）被首轮 OCR 漏检 | 低对比淡绿色手写字（`コマ`、`フェアリング`）、极细竖排字或贴边括号字在单尺度 RapidOCR 下置信度偏低 | 本次靠二轮 RapidOCR 复扫 + 多模态人工审校 + `add_region`（5 次）全部兜底。**后续**：实现**双尺度（1x + 2x 放大切片）+ 旋转 90° 竖排增强 OCR**，并将“渲染后残余源语假名二次扫描”固化为第 7 项确定性 QA 门禁 |

### 3.6 维度六：工程化债务与接口完整性

| 编号 | 暴露问题 | 影响范围 | 具体证据 | 建议修复方案 |
| :--- | :--- | :--- | :--- | :--- |
| **P-19** | **成品 PDF 体积膨胀 175%** | 传输分发与阅读器加载性能 | 原书 `25.24 MB` → `overlay_zh.pdf` `41.77 MB` → `publish_zh.pdf` **`69.59 MB`**，但磁盘 116 张 PNG 仅 `18.36 MB` | 1) `save()` 升级为 `garbage=4, deflate=True, deflate_images=True, deflate_fonts=True`；<br>2) `replace_image` 按图像特征分流压缩（纯色图解转 8-bit 索引/优化 PNG，实景照片转高质量 JPEG q=90）；<br>3) 复用页级字体 `Archive` 避免逐 `insert_htmlbox` 重复写入字体流。目标体积 `<= 1.25x` 原文件 |
| **P-20** | **CLI 与 MCP 工具滞后于核心引擎** | 自动化编排与外部用户复用 | `ImageLocalizer` 尚无 `bookforge image *` 命令与 MCP 工具；`mcp_server.py` 缺少 `page_offset` 参数与 `publish_pdf` 描述；本次 116 图批量扫描与补丁需借助临时脚本 | v1.5 将 `image extract / scan / patch / render / qa` 与 `block merge / split / patch` 提升为 `BookForgeService` 一等方法，并实现 CLI 与 MCP 100% 参数对等 |
| **P-21** | **代码库版本号滞后与单书硬编码残留** | 开源发布专业度与通用性 | `pyproject.toml` / `__init__.py` 仍为 `1.0.0`；`front_matter.py:40` 残留 `satsuma_prep` 默认作者名；`pdf_overlay.py:1255` 硬编码 `BookForge v1.2` | 本次提交立即清理 2 处硬编码并统一升级版本至 `1.4.0`；在 CI 增加“禁止非泛化硬编码”与“版本号一致性校验” |
| **P-22** | **文档体系滞后于 v1.2–v1.4 能力** | 新用户上手与贡献者协作 | 原 `docs/` 与 `README.md` 未覆盖图内本地化、`publish_pdf`、宋体配对与 4 种擦除模式，且缺少 `CHANGELOG.md` 与路线图 | 本次提交系统化补全并建立 Docs-as-Code 同步更新规范 |

### 3.7 维度七：面向大部头与复杂书种的前瞻痛点（`anime_glossary` 预研）

| 编号 | 暴露问题 | 具体特征 | 工程化解决方案 |
| :--- | :--- | :--- | :--- |
| **P-23** | **大规模分章并发翻译缺少租约锁与聚合进度** | 250 页 / 1,780 块需要 5–10 个 Agent 并发翻译，当前 `chunk next` 无“已签出（leased）”状态，并发拉取同一章易重复工作 | v1.6 在 SQLite `blocks` 表引入 `lease_owner` + `lease_expires_at` 幂等签出机制与 `bookforge chunk lease/release` |
| **P-24** | **辞典/学术/竖排等多书种主题与解析尚不完备** | 辞典书需词条索引与交叉引用；部分日文原书存在竖排正文（Tategaki） | v2.0 建设多品类 Typst 主题库与竖排阅读序解析插件 |

---

## 4. 新增需求与修改建议汇总矩阵（可执行 Backlog）

> 优先级定义：**P0（立即/下一版本必做，直接影响开源可用性与质量闭环）** · **P1（中期核心能力建设）** · **P2（长期生态与体验拓展）**

| ID | 优先级 | 目标版本 | 需求/修正项 | 归属模块 | 关键验收标准（DoD） |
| :--- | :---: | :---: | :--- | :--- | :--- |
| **REQ-01** | **P0** | v1.4.0 | 清理 `front_matter.py` 硬编码作者与 `pdf_overlay.py` 硬编码版本号，统一版本至 `1.4.0` | `rebuilders/`, `pyproject.toml`, `__init__.py` | `bookforge --version` 输出 `1.4.0`；全库零单书硬编码；24/24 单测通过 |
| **REQ-02** | **P0** | v1.4.0 | 补齐实战复盘报告、图内本地化指南、长期路线图、版本治理规范、开发手册与 `CHANGELOG.md` | `docs/`, `README.md`, `CHANGELOG.md` | 全文档与 v1.4 代码 100% 同步，所有站内链接有效 |
| **REQ-03** | **P0** | v1.5.0 | **PDF 体积压缩与流去重**：`garbage=4` + `deflate_images/fonts` + 图解/照片分流压缩 + 字体流复用 | `rebuilders/pdf_overlay.py` | 47 页 `satsuma_prep_publish_zh.pdf` 体积从 `69.59 MB` 降至 `<= 32 MB`（`<= 1.25x` 原书），画质视觉无损 |
| **REQ-04** | **P0** | v1.5.0 | **图像本地化 CLI & MCP 一等公民化**：`bookforge image extract / scan / patch / render` 及对应 MCP 工具 | `service.py`, `cli.py`, `mcp_server.py`, `visual/image_localizer.py` | 零临时脚本即可端到端完成 116 图提取、缺陷扫描、JSON 补丁应用、批量渲染与状态库绑定 |
| **REQ-05** | **P0** | v1.5.0 | **语义块手术接口**：`bookforge block inspect / merge / split / patch`（自动重算锚点与倒排索引） | `storage/database.py`, `service.py`, `cli.py`, `mcp_server.py` | 修改任意块坐标/文本后 `protected_text`/`anchors`/`source_hash`/`term_block_index` 保持强一致 |
| **REQ-06** | **P0** | v1.5.0 | **CLI 与 MCP 100% 参数对等**：补齐 MCP `VisualDiffInput.page_offset`、`RebuildInput` 支持 `publish_pdf` 与配置参数 | `mcp_server.py`, `cli.py`, `tests/unit/test_epub_and_mcp.py` | 自动化单测校验 CLI 子命令核心选项与 MCP Tool Schema 一致性 |
| **REQ-07** | **P0** | v1.5.0 | **声明式每书排版配置 `02_bible/layout_profile.json`**：外置字体风格、front_matter 开关、页眉页脚保护带、书签正则、行距区间、留白注释 | `schemas/`, `rebuilders/pdf_overlay.py`, `storage/sync.py` | 换书无需改代码即可通过 JSON 精确控制出版策略（内置 `faithful` / `editorial` 预设） |
| **REQ-08** | **P1** | v1.5.0 | **OCR 聚类与擦除自研启发式升级**：收紧 `staggered_x0` 阈值、单元格自动检测 `solid_bg+center`、复杂纹理自动推荐 `pill_bg` | `visual/image_localizer.py` | 在 116 张 `satsuma_prep` 基准图上首轮自动扫描问题图数量降低 `>= 50%` |
| **REQ-09** | **P1** | v1.5.0 | **字形缺字自动回退与预检**：基于 `Font.has_glyph()` 替换硬编码字符映射表为通用多字体回退链 | `visual/font_registry.py`, `rebuilders/pdf_overlay.py` | 含任意生僻符号/数学箭头/圈字母的测试 PDF 零豆腐块 |
| **REQ-10** | **P1** | v1.5.0 | **CI 增强**：加入 `ocr` extra 测试任务、版本号一致性门禁与文档断链检查 | `.github/workflows/ci.yml` | PR 自动执行 `ruff + mypy + pytest (core+ocr) + version sync` |
| **REQ-11** | **P1** | v1.6.0 | **QA 门禁扩展至 8 项**：新增 Gate-7（图内残余源语/区域重叠/低对比度）与 Gate-8（成品 PDF 页数/体积/字体/零豆腐块） | `qa/deterministic_gate.py`, `visual/image_localizer.py` | 注入图内残余假名或豆腐块故障时 QA 确定性返回 `BLOCKED`（退出码 `2`） |
| **REQ-12** | **P1** | v1.6.0 | **多尺度 + 竖排增强 OCR 探测**：支持 2x 局部重扫与 90° 竖排增强，降低淡色手写/小字漏检率 | `visual/image_localizer.py` | 覆盖 `img_002`/`img_050`/`img_055`/`img_087` 类历史漏检场景 |
| **REQ-13** | **P1** | v1.6.0 | **页级混合扫描回退**：`pdf_spatial.py` 对低文本密度扫描页自动局部 OCR 入库 | `parsers/pdf_spatial.py` | `anime_glossary` 中 6.8% 扫描页文本完整提取入库，无整页空白 |
| **REQ-14** | **P1** | v1.6.0 | **大书并发翻译租约锁与断点观测**：`lease_owner` / `lease_expires_at` 防止多 Agent 并发冲突 | `storage/database.py`, `cli.py`, `mcp_server.py` | 5 路并发拉取 1,780 块零重复签出、超时自动回收 |
| **REQ-15** | **P1** | v1.6.0 | **Docker 镜像升级**：预装 `NotoSerifCJK`（衬线匹配）与可选 `bookforge[ocr]` 镜像变体 | `Dockerfile`, `.github/workflows/release.yml` | Linux 容器内宋体原书可直接匹配 `NotoSerifCJK` 零退化 |
| **REQ-16** | **P1** | v1.6.0 | **PDF 空间解析孤立符号回并与 `PageBarrierMap` 模块化**：拆分 1,300 行 `pdf_overlay.py` 为内聚子模块 | `parsers/pdf_spatial.py`, `rebuilders/overlay/` | 单文件控制在 400 行以内，独立单测覆盖率 `>= 85%` |
| **REQ-17** | **P2** | v1.6.0 | **块内多色 Span 结构化入库**：`StyleMeta.inline_color_spans` 支持精准语义多色还原 | `schemas/book_ir.py`, `parsers/pdf_spatial.py`, `rebuilders/` | 混色标注不依赖二次启发式匹配即可 100% 还原 |
| **REQ-18** | **P2** | v2.0.0 | **多品类 Typst 出版主题库**：辞典工具书、学术双栏、图解手册、轻小说/人文社科四套内置主题 | `templates/typst/` | `anime_glossary` 250 页一键编译为带词条索引的出版级中文辞典 PDF |
| **REQ-19** | **P2** | v2.0.0 | **日文/繁中竖排（Tategaki）解析与排版支持** | `parsers/`, `rebuilders/` | 支持竖排日文小说/传统画册的正确右至左分栏阅读序提取 |
| **REQ-20** | **P2** | v2.0.0 | **高复杂度背景可选神经修复插件（LaMa ONNX）** | `visual/inpaint_plugins/` | 通过 `bookforge[inpaint]` 可选安装，复杂纹理擦除无涂抹痕迹 |
| **REQ-21** | **P2** | v2.0.0 | **本地轻量可视化审校工作台（Web Review Studio）** | `studio/`（独立可选包） | 浏览器中可视化拖拽调整 `ImageTextRegion`、切换擦除模式、即时单页预览 |
| **REQ-22** | **P2** | v2.0.0 | **开放插件注册表（Entry Points）**：支持第三方 `BasePdfParser` / `BaseQACheck` / `BaseRebuildTheme` 自动发现 | `pyproject.toml`, `plugins/` | 外部 pip 包安装后无需改主仓库代码即可被 `bookforge` 自动识别 |

---

## 5. 结论与下一里程碑行动建议

本次《撮ま！準備号》47 页真实交付验证了 BookForge 的核心设计哲学——**“确定性底层工程引擎 + 外部智能体翻译/多模态审校”**完全可行，能够在真实复杂图解出版物上达到出版级还原度。

下一阶段（**v1.5.0**）的最高杠杆投入并非堆砌新模型，而是将本次实战中“靠工程经验和脚本手工打通的高质量技巧”**全面产品化、配置化与接口化**：
1. 优先攻克 **PDF 体积压缩（REQ-03）** 与 **`bookforge image` / `bookforge block` 一等命令（REQ-04/05）**；
2. 落地 **`layout_profile.json` 声明式排版配置（REQ-07）** 与 **CLI/MCP 100% 对等（REQ-06）**；
3. 以 250 页的《アニメーション用語事典》作为 v1.5–v1.6 的第二块真实试金石，验证大部头并发翻译、混合扫描页 OCR 与辞典型 Typst 出版主题。
