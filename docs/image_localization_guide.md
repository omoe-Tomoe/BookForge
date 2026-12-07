# 图内文字像素级本地化工程指南（Image Localization Guide）

> **适用版本**：BookForge v1.2 – v1.4+  
> **核心模块**：[image_localizer.py](../src/bookforge/visual/image_localizer.py) · [pdf_overlay.py](../src/bookforge/rebuilders/pdf_overlay.py) · [font_registry.py](../src/bookforge/visual/font_registry.py)

对于技术手册、动画/设计教程、架构图解类书籍，正文翻译只是完成了一半——大量核心信息沉淀在**嵌字示意图、律表（Timesheet）、操作界面截图与实景对照图**中。BookForge 提供一套两阶段像素级图内文字本地化管线，在 100% 保护原图线条、箭头、彩色标记与摄影质感的前提下，将图内源语标注替换为风格一致的简体中文。

---

## 1. 环境准备

图内文字本地化属于轻量可选扩展 `ocr`（按需安装，不拖慢基础安装）：

```bash
uv pip install ".[ocr]"
# 安装内容：rapidocr>=3.0.0, opencv-python-headless>=4.9.0
```

---

## 2. 管线架构与数据契约

整个流程采用 **“检测 → 翻译/审校清单 → 双通道渲染 → 多模态补丁迭代”** 的声明式数据驱动架构：

```mermaid
flowchart LR
    IMG["原图 PNG/JPEG<br/>(01_ingest/images/)"]
    OCR["RapidOCR 探测 +<br/>色值采样 + 行聚类"]
    MAN["ImageLocalizationManifest<br/>(image_regions_zh.json)"]
    SCAN["自动化缺陷预检<br/>(staggered_x0 / overlap / kana)"]
    QA["多模态逐图审校 &<br/>手术补丁 (4类操作)"]
    P1["Pass 1: 自适应擦除<br/>default / solid_bg / inpaint / pill"]
    P2["Pass 2: CJK 排版渲染<br/>原色·字号·对齐·避让·竖排"]
    OUT["汉化图<br/>(05_output/localized_assets/)"]
    PDF["PdfOverlayBuilder<br/>replace_image() + marginal_notes"]

    IMG --> OCR --> MAN
    MAN --> P1 --> P2 --> OUT
    OUT --> SCAN --> QA -->|"修正清单"| MAN
    OUT --> PDF
```

### 2.1 核心 Pydantic 数据模型

`ImageTextRegion`（定义于 [image_localizer.py](../src/bookforge/visual/image_localizer.py)）完整描述单个图内文本区域的几何、色彩、擦除与排版参数：

| 字段 | 类型 | 默认值 | 工程语义 |
| :--- | :--- | :--- | :--- |
| `region_id` | `str` | 必填 | 图内唯一区域 ID（如 `r_001`、拆分后的 `r_003a`） |
| `bbox` | `(x0, y0, x1, y1)` | 必填 | 像素级边界框 |
| `line_bboxes` | `list[tuple]` | `[]` | 聚合前的原始逐行 OCR 框，用于交错 `x0` 检测与按行精准擦除 |
| `orientation` | `"horizontal" \| "vertical"` | `"horizontal"` | 横排或竖排（支持日文律表/标注中的竖排中文渲染） |
| `source_text` | `str` | 必填 | OCR 提取的原文（多行以 `\n` 分隔） |
| `translated_zh` | `str` | `""` | 对应中文译文（需通过 `CJK_NORM_TABLE` 归一特殊字符） |
| `keep_original` | `bool` | `False` | 置 `True` 时跳过擦除与渲染（用于纯编号、数字、英文缩写或复杂符号保护）；被合并吸收的废弃子框亦标记 `True` |
| `fg_rgb` / `bg_rgb` | `(R, G, B)` | `(20,20,20)` / `(255,255,255)` | 自动采样的前景色（墨色，优先捕获红/蓝等彩色墨水）与局部背景色 |
| `bg_is_clean` | `bool` | `True` | 外围采样环内背景像素一致性是否 `>= 80%` |
| `avg_line_height` | `float` | `24.0` | 原始平均行高，用于自动估算目标中文字号 |
| `is_bold` | `bool` | `False` | 是否使用粗体字库渲染 |
| `align` | `"left" \| "center"` | `"left"` | **v1.4 新增**：水平对齐方式（单元格表头、方框标题推荐 `center`） |
| `erase_mode` | `"default" \| "solid_bg" \| "inpaint_full_box" \| "pill_bg"` | `"default"` | **v1.4 新增**：擦除策略选择 |
| `extra_erase_boxes` | `list[tuple]` | `[]` | **v1.4 新增**：附加擦除框，用于清理溢出主框外的残余偏旁、假名或长尾巴笔划 |

---

## 3. 四种擦除模式选型决策表（v1.4 核心特性）

在 116 张真实图解书实践中，单一的 OpenCV Telea 擦除在律表细框、暗底实景照与平滑渐变场景下会产生灰斑、露白边或残影。v1.4 提供 4 种精细模式：

| `erase_mode` | 底层行为 | 适用场景 | 实战占比（`satsuma_prep`） | 典型避坑要点 |
| :--- | :--- | :--- | :---: | :--- |
| **`default`** | 基于颜色距离掩码提取文字墨水（白底收敛至 `max_thresh=20.0`），结合连通域过滤保护长线条/箭头后做局部修复 | 开放白底、紧邻箭头的通用图解标注 | 260 / 645 (40.3%) | 窄框（宽度 `< 90px`）自动收敛 `pad_x=2` 防止误切邻近箭头 |
| **`solid_bg`** | 直接用精确 `bg_rgb` 填充 `bbox` 内部（不扩散至边框外） | 律表表头单元格（如 `キャメラ → 摄影机`）、白底/黄底纯色说明方框、独立图注 | 332 / 645 (51.5%) | 边界必须严格贴合单元格**内缘**（留 2–3px 避开黑框线），可彻底消除 Telea 灰斑与残笔 |
| **`inpaint_full_box`** | 对整个 `bbox` 执行 Telea 全框修复（`inpaintRadius=6`） | 平滑灰阶渐变（如光影阴影锥）、均匀密集细横线/律表网格背景 | 43 / 645 (6.7%) | 不可用于紧贴粗图形或径向高亮中心文字（此类应置 `keep_original` 或改用 `pill_bg`） |
| **`pill_bg`** | Pass 1 全框 Telea 擦除原字；Pass 2 在中文文字背后绘制高对比圆角徽章底托（pill）再绘字 | 实景照片、深色背景曝光对照图、建筑屋顶/彩绘背景上的悬浮标签 | 10 / 645 (1.5%) | `bg_rgb` 控制徽章底色（深色照片推荐 `(28, 32, 40)` 配近白 `fg_rgb`），彻底消除杂乱背景上的白条感 |

---

## 4. 五类高频疑难版式的标准处理范式

### 4.1 律表与表格单元格表头
- **问题**：原文表头（如 `キャメラ`、`原画`、`動画`）贴近灰色单元格线，默认修复会拖出灰斑或留下末字残影。
- **解法**：精确收缩 `bbox` 至黑线内侧 2px，设置 `erase_mode="solid_bg"`、`align="center"`，并显式指定纯白或浅灰单元格真实 `bg_rgb`。

### 4.2 交错 `x0` 避让箭头与多行虚线对齐
- **问题**：多行标注为了避让中间贯穿的蓝/红箭头或分别对齐右侧 5 条水平虚线，每行左边界 `x0` 明显错开。若 OCR 将其合并为一个大框，渲染时会丢失避让关系并压到箭头或错位。
- **解法**：使用 `split_region` 将聚合框拆分为独立单行子区，逐行精确锁定各自的 `bbox` 与垂直中心线。

### 4.3 保留原图彩色几何标记与手绘符号
- **问题**：原图包含四色菱形标记、手绘蝴蝶结 `BG1 ⋈ BG2`、三色 `★【指示1】【指示2】` 图例、带圈字母 `Ⓐ`/`Ⓑ` 或手绘双向箭头 `↕`。
- **解法**：
  - 将纯符号/图形区从 `bbox` 中切除（收缩 `x0`/`x1` 或拆分为 `keep_original=True`），仅汉化紧随其后的文字说明；
  - 严禁把已被合并吸收的旧区域继续留在邻框高度挤压计算中（v1.4 引擎已自动忽略与活跃区重叠的 `keep_original` 兄弟框）。

### 4.4 暗底实景照与彩色场景标注
- **问题**：曝光对照图或实景背景亮度变化剧烈，单色擦除会留下突兀的矩形补丁。
- **解法**：统一设置 `erase_mode="pill_bg"`，同一组对照图（如 6 连曝光图）保持完全一致的徽章底色、字体字号与边缘留白，形成统一的出版视觉语言。

### 4.5 极度密集不可破坏图形的降级方案（`marginal_notes`）
当某张艺术线稿或复杂渐变上的手写标注**无法在不破坏画面美观的前提下进行图内擦除**时，不要强行涂抹原图：
1. 在 `ImageLocalizationManifest` 中将对应区域标记为 `keep_original=True`（原样保留画面艺术细节）；
2. 通过 `PdfOverlayBuilder.rebuild(..., marginal_notes={page_num: [...]})` 在当前页中文排版空出的自然留白处插入克制的细字号对照注释（默认 `7.8pt`、`line-height: 1.42`、可配原图同色 `color_hex`）：

```python
marginal_notes = {
    12: [
        {
            "bbox": [360.0, 412.0, 535.0, 448.0],
            "text": "注：图中手绘标注「フェアリング」意为「渐慢/加减速过渡」。",
            "color_hex": "#4a5568",
            "font_size": 7.8,
            "align": "left",
        }
    ]
}
```

---

## 5. 标准质检与精修 SOP（自动化初筛 + 多模态逐图闭环）

在大批量图解书（50–200+ 张图）中，推荐严格执行 **4 步质检闭环**，避免“盲翻盲替换”：

1. **步骤 1 · 首次提取与初版渲染**
   - 对全书唯一图片运行 RapidOCR 提取生成初始 `image_regions_zh.json`；
   - 结合翻译圣经（`02_bible/glossary.json`）批量翻译 `source_text → translated_zh`，确保图内术语与正文 100% 统一；
   - 生成初版汉化图与**原图 vs 汉化图并排对比拼图**（`pairs/img_XXX_cmp.png`）。
2. **步骤 2 · 自动化定量缺陷预检**
   - 扫描全部汉化图，自动标记 5 类客观风险信号：
     - `residual_kana`：对汉化图再次运行 RapidOCR，凡检出源语假名立即报警；
     - `region_overlap`：任意两个活跃 `bbox` 发生 IoU / 矩形重叠；
     - `staggered_x0`：同一聚合区内各 `line_bboxes` 左边界方差过大；
     - `complex_bg`：`bg_is_clean == False` 的复杂纹理背景区；
     - `wide_line_gap`：聚合区内行间距异常偏大（疑似误合并两段独立标注）。
3. **步骤 3 · 分批并行多模态逐图复检与手术补丁**
   - 将所有并排对比图按每批 15–20 张分组，逐图检查 6 个维度：**残余源语、文字遮挡/重叠、箭头/线条被擦、底色灰斑/串色、字号对齐失衡、漏检小标注**；
   - 输出结构化 JSON 补丁，严格限定为 4 种原子操作：
     - `update_region`：微调 `bbox`、`fg_rgb`、`bg_rgb`、`erase_mode`、`align`、`extra_erase_boxes`、`translated_zh`；
     - `split_region`：将误合并区拆分为多个独立区域（原区域置 `keep_original=True`）；
     - `keep_original`：将误检图形/纯符号区还原为原图；
     - `add_region`：补录首轮 OCR 漏检的手写/淡色/竖排文字区。
4. **步骤 4 · 全量重绘、整页重建与整页视觉复核**
   - 应用全部补丁保存最终清单（如 `01_ingest/image_regions_zh_polished.json`），重绘全量 PNG 并更新 SQLite `images.localized_path`；
   - 重新运行 `bookforge rebuild <slug> -f publish_pdf -f overlay_pdf -f bilingual_html` 与 `bookforge visual diff <slug>`；
   - 抽检关键复杂页面的整页并排对照图（`06_visual_diff/page_XXX_diff.png`），确认图内与正文整体协调无瑕。

> **演进提示**：上述步骤 2–4 的脚本化能力将在 **v1.5.0** 正式沉淀为 `bookforge image extract / scan / patch / render` CLI 与 MCP 一等工具，详见 [长期工程规划路线图](roadmap.md)。
