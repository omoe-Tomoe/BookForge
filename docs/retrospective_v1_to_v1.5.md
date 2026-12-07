# BookForge 实战复盘与改进记录（v1.0 → v1.5）

本文汇总 BookForge 在两本真实日文专业出版物上的实测验证与演进复盘：
- **完整交付验证样本**：47 页高密度图文混排实务手册（9 章、403 语义块、125 幅唯一配图，原书主字体 `KozMinPr6N-Regular` 明朝体）。
- **大部头预研样本**：250 页日文专业术语辞典（11 章、1,780 语义块、61 幅唯一配图，含 6.8% 扫描页，已完成 Triage & Ingest）。

## 1. 实战量化总览

| 维度 | 47 页图文手册（已完成） | 250 页术语辞典（预研入库） |
| :--- | :--- | :--- |
| **规模与结构** | 47 页 · 9 章 · 403 块（305 正文 / 85 标题 / 13 脚注） | 250 页 · 11 章 · 1,780 块（1,419 正文 / 305 标题 / 56 脚注） |
| **版面与路线** | 平均 1.23 栏 · 2.7 图/页 → `layout_preserving` | 平均 1.0 栏 · 6.8% 扫描页 → `reflow_typeset` |
| **图内本地化** | 116 / 125 张汉化 · 1,243 OCR 区 / 645 活跃区 | 待后续翻译阶段处理 |
| **图内质检与精修** | 自动预检命中 88 张 → 逐图精修 104 张（371 项动作：`update_region` 292 / `split_region` 54 / `keep_original` 20 / `add_region` 5） | — |
| **擦除模式分布** | `solid_bg` 332 · `default` 260 · `inpaint_full_box` 43 · `pill_bg` 10 | — |
| **最终 QA 与视觉验收** | 6 项硬校验 `PASS`（0 Error）· 0 溢出 · 0 缺字 · 二次 OCR 残余假名 0 | — |
| **成品体积演进** | 原书 `25.24 MB` → v1.4 `69.59 MB` → **v1.5 无损流去重 `22.05 MB`（-68.3%）** | — |

## 2. 已暴露问题与已落地修复（v1.0 → v1.5）

### 2.1 字体气质、缺字豆腐块与多色还原
- **问题**：日文 `・`（`U+30FB`）、`⇔`（`U+21D4`）、`↕`（`U+2195`）及带圈字母 `Ⓐ..Ⓩ` 在简中字体下出现豆腐块；明朝/宋体原书默认渲染为黑体破坏出版气质；混色强调块丢失重点色。
- **已落地修复**：扩展 `CJK_OVERLAY_CHAR_NORM` / `CJK_NORM_TABLE` 字符归一化；新增原书衬线探测与 `FontRegistry.cjk_overlay_serif_pair()`（自动配对 `STSong`+`STZhongsong` / `Noto Serif CJK SC`）；探测块内多色 span 并还原高亮短语。

### 2.2 版面结构、排版节奏与碰撞屏障
- **问题**：早期 `publish_pdf` 默认插入 2 页 `front_matter` 并绘制页眉/页脚横线、翻译页脚版权声明，破坏原书单页结构；`0.24pt` 细下划线被误判为碰撞屏障导致假性 Tier-3 溢出；CSS 尾部半行距导致段间距松散；两位数目录页码发生 67 处溢出。
- **已落地修复**：`publish_pdf` 默认调整为 1:1 原书结构忠实模式（`add_front_matter=False`、`localize_footer=False`、无多余装饰线）；碰撞屏障限定为图片及 `height >= 20pt` 图形框；实测原页中位行距（`1.52–1.85`）并在计算段流 `visual_y1` 时扣除尾部半行距；新增 `●`/`★`/`※` 悬挂缩进与基于 `Font.text_length` 的矢量虚线可点击目录。

### 2.3 图内文字像素级本地化 6 类视觉顽疾
- **问题**：律表单元格出现灰斑与 `キャメラ` 残笔；暗底实景照出现白条违和；渐变阴影与密集网格线断裂；箭头、四色菱形、手绘蝴蝶结与三色图例被误擦；交错 `x0` 避让多行合并漂移；首轮 OCR 遗漏 7 处残余假名与 5 处淡色/竖排小注。
- **已落地修复**：
  - `ImageLocalizer` 新增 `solid_bg` / `inpaint_full_box` / `pill_bg` 擦除模式、`align="center"`、`extra_erase_boxes`、纯白阈值收敛至 `20.0`、窄框收敛 `pad_x=2` 及忽略废弃 `keep_original` 兄弟框挤压；
  - `PdfOverlayBuilder` 新增 Step 4.5 `marginal_notes` 页面留白补充注释机制；
  - 将自动化 5 类缺陷扫描（`scan_manifest_defects`）与 4 类补丁引擎（`apply_region_patches`）正式封装为 `bookforge image extract / scan / patch / render` CLI 与 MCP 工具。

### 2.4 PDF 体积膨胀 175% 的根因解剖与无损根治
- **问题**：47 页手册原书 `25.24 MB`，v1.4 产出 `publish_zh.pdf` 膨胀至 `69.59 MB`（`+175%`），但磁盘 116 张汉化 PNG 总计仅 `18.36 MB`。
- **实测根因**：解剖内部 PDF 对象流定位到两处纯冗余膨胀——(1) `page.replace_image()` 在页 `/Resources/XObject` 残留了全部 116 个未引用临时 `fzImg*` 对象（多占 `19.99 MB`）；(2) `insert_htmlbox()` 为每块写出独立 61 KB `ToUnicode` CMap 流，而 `garbage=3` 不对二进制流去重（多占 `28.62 MB`）。
- **已落地修复（v1.5.0）**：保存前逐页调用 `clean_contents(sanitize=True)` 清除幽灵 XObject，并以 `garbage=4, deflate=True, deflate_images=True, deflate_fonts=True` 写出。实测 `publish_zh.pdf` 降至 **`22.05 MB`**（比原书更小，像素差异 `max_mean_pixel_diff = 0.000000`，页数/85 书签/82 目录链接 100% 保留）。

### 2.5 工程接口补齐与代码去硬编码
- **问题**：复杂双栏偶发误拆块曾需手工改库；图内本地化与块编辑缺少 CLI/MCP 入口；MCP `bookforge_visual_diff` 缺失 `translated_page_offset`；`front_matter.py` 与 `pdf_overlay.py` 存在单书作者与固定版本号硬编码。
- **已落地修复（v1.5.0）**：新增 `bookforge block inspect / merge / patch` 与 `bookforge image extract / scan / patch / render`，补齐 MCP 至 20 个全对称工具与 `translated_page_offset`；清除全部硬编码并增加版本同步与通用封面回归测试。

## 3. 尚未解决的改进项（已纳入后续路线图）

以下经实战暴露但尚未合入 v1.5.0 的需求已统一排入 [后续迭代路线图](roadmap.md)：

| 编号 | 优先级 | 问题与目标 | 计划版本 |
| :--- | :---: | :--- | :---: |
| **REQ-07** | P0 | 抽离 `pdf_overlay.py` 内的书签正则、页眉页脚保护带与字体预设至每书声明式配置 `02_bible/layout_profile.json` | v1.6 |
| **REQ-08** | P1 | 提升 `ImageLocalizer` 首轮聚类精度（收紧 `staggered_x0` 合并阈值、自动检测纯色单元格默认 `solid_bg+center`、复杂底图建议 `pill_bg`） | v1.6 |
| **REQ-09** | P1 | 用 `Font.has_glyph()` 动态符号回退链取代静态字符归一化表 | v1.6 |
| **REQ-11** | P1 | 将确定性 QA 从 6 项扩展至 8 项，纳入图内残余假名/重叠校验与成品 PDF 完整性校验 | v1.6 |
| **REQ-12** | P1 | 多尺度（`2x` 切片）与旋转 90° 竖排增强 OCR，降低淡色手写与小字漏检 | v1.6 |
| **REQ-13** | P1 | 页级混合扫描页 OCR 自动回退（解决 250 页辞典 6.8% 扫描页提取） | v1.6 |
| **REQ-14** | P1 | 多 Agent 并发翻译租约锁（`lease_owner` / `lease_expires_at`）支撑千块级大书 | v1.6 |
| **REQ-15** | P1 | 拆分 1,300+ 行 `pdf_overlay.py` 为高内聚 `overlay/` 子包，Docker 镜像增配 `NotoSerifCJK` 与 `ocr` 变体，CI 增配 `ocr` 矩阵 | v1.6 |
| **REQ-16** | P2 | `StyleMeta.inline_color_spans` 结构化入库，支持精准多色混排 | v1.6 |
| **REQ-17** | P2 | 多品类 Typst 主题库（辞典工具书/学术/技术/人文）、竖排解析、可选 LaMa 神经修复、本地 Web 审校工作台与 Entry Points 插件生态 | v2.0 |
