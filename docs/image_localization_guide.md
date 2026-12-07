# 图内文字本地化工程指南

面向含大量嵌字示意图、律表（Timesheet）、界面截图与对照照片的技术类书籍，BookForge 提供基于 [image_localizer.py](../src/bookforge/visual/image_localizer.py) 的像素级图内文字本地化管线。

## 1. 环境准备

```bash
uv pip install ".[ocr]"
# 依赖：rapidocr>=3.0.0, opencv-python-headless>=4.9.0
```

## 2. 管线流程与数据模型

```mermaid
flowchart LR
    IMG["原图 (01_ingest/images/)"]
    EXT["bookforge image extract"]
    MAN["image_regions.json"]
    SCN["bookforge image scan"]
    PAT["bookforge image patch"]
    RND["bookforge image render"]
    OUT["localized_assets/img_XXX_zh.png"]
    PDF["bookforge rebuild -f publish_pdf"]

    IMG --> EXT --> MAN
    MAN --> RND --> OUT
    MAN --> SCN --> PAT --> MAN
    OUT --> PDF
```

### `ImageTextRegion` 核心字段

| 字段 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `region_id` | `str` | 必填 | 图内唯一区域 ID |
| `bbox` | `(x0, y0, x1, y1)` | 必填 | 像素边界框 |
| `line_bboxes` | `list[tuple]` | `[]` | 聚合前逐行 OCR 框，用于交错 `x0` 避让与扫描 |
| `orientation` | `"horizontal" \| "vertical"` | `"horizontal"` | 横排或竖排渲染 |
| `source_text` / `translated_zh` | `str` | 必填 / `""` | 原文与译文（自动经 `CJK_NORM_TABLE` 归一特殊字符） |
| `keep_original` | `bool` | `False` | `True` 时跳过擦除与绘制，用于纯符号/复杂图形保护或废弃父框标记 |
| `fg_rgb` / `bg_rgb` | `(R, G, B)` | `(20,20,20)` / `(255,255,255)` | 前景墨色（优先采样高饱和彩色墨水）与局部背景色 |
| `bg_is_clean` | `bool` | `True` | 外围采样环内背景一致性是否 `>= 80%` |
| `align` | `"left" \| "center"` | `"left"` | 水平对齐方式 |
| `erase_mode` | `"default" \| "solid_bg" \| "inpaint_full_box" \| "pill_bg"` | `"default"` | Pass 1 擦除策略 |
| `extra_erase_boxes` | `list[tuple]` | `[]` | 附加擦除框，清理主框外残余笔划或偏旁 |

## 3. 四种擦除模式选型

| `erase_mode` | 底层行为 | 适用场景 | 注意事项 |
| :--- | :--- | :--- | :--- |
| `default` | 颜色距离掩码提取文字墨水（白底阈值收敛至 `20.0`），连通域过滤保护长线条与箭头后局部修复 | 开放白底、紧邻箭头的常规图解标注 | 宽度 `< 90px` 的窄框自动收敛 `pad_x=2` 避免误切邻近线条 |
| `solid_bg` | 用 `bg_rgb` 精确填充 `bbox` 内部 | 律表/表格表头单元格、白底或浅色实底说明框 | `bbox` 应收在黑框线内缘 2–3px，配合 `align="center"` 彻底消除 Telea 灰斑 |
| `inpaint_full_box` | 全框 Telea 修复（`inpaintRadius=6`） | 平滑灰阶渐变、律表密集细横线背景 | 不适用于紧贴粗线稿或径向高亮中心字 |
| `pill_bg` | Pass 1 全框 Telea 擦除；Pass 2 在中文下方绘圆角徽章底托再写字 | 实景照片、深色曝光对照图、彩绘/建筑背景标签 | 同组对照图保持统一 `bg_rgb` 与 `fg_rgb` 以确保视觉一致 |

## 4. 常见疑难版式处理范式

1. **表格与律表表头**：收缩 `bbox` 至单元格内壁，设置 `erase_mode="solid_bg"` 与 `align="center"`，消除灰斑与末字残影。
2. **交错 `x0` 避让箭头 / 多行对齐虚线**：使用 `split_region` 将误合并的多行拆分为独立单行子区，逐行精确锁定各自坐标。
3. **保留原图彩色符号与手绘标记**（菱形、蝴蝶结、带圈字母、三色图例、箭头）：收缩 `bbox` 或通过 `keep_original=True` 剥离图形区，仅汉化紧邻文字。引擎渲染时会自动忽略被吸收的 `keep_original` 兄弟框，防止误触发邻框挤压。
4. **暗底实景照标签**：改用 `erase_mode="pill_bg"` 与深色高对比徽章底色（如 `(28, 32, 40)` 配近白字）。
5. **不可破坏的复杂艺术区域降级（`marginal_notes`）**：将图内对应区置 `keep_original=True` 保留原画，调用 `PdfOverlayBuilder.rebuild(..., marginal_notes={page_num: [...]})` 在页面自然留白处插入克制的细字号同色注释：

```python
marginal_notes = {
    12: [
        {
            "bbox": [360.0, 412.0, 535.0, 448.0],
            "text": "注：图中手绘标注意为“渐慢/加减速过渡”。",
            "color_hex": "#4a5568",
            "font_size": 7.8,
            "align": "left",
        }
    ]
}
```

## 5. 标准四步质检精修流程

1. **提取与初译**：执行 `bookforge image extract <slug>` 生成 `01_ingest/image_regions.json`，对照 `02_bible/glossary.json` 填充全部 `translated_zh`，随后执行 `bookforge image render <slug>`。
2. **自动缺陷扫描**：执行 `bookforge image scan <slug> --ocr-residual --json`，自动定位 `complex_bg`、`staggered_x0`、`region_overlap`、`wide_line_gap` 与 `residual_kana` 问题图。
3. **手术补丁精修**：结合原图与汉化图逐图复检，构造包含 4 种标准原子操作的补丁 JSON 并执行 `bookforge image patch <slug> -f patches.json`：
   - `update_region`：调整坐标、色值、擦除模式、对齐、附加擦除框或译文
   - `split_region`：将原区置 `keep_original=True` 并拆分为多个独立子区
   - `keep_original`：还原误检图形或纯符号区
   - `add_region`：补录首轮 OCR 漏检的手写/淡色/竖排小标注
4. **重绘与整页复核**：执行 `bookforge image render <slug>`、`bookforge rebuild <slug> -f publish_pdf` 与 `bookforge visual diff <slug>`，复核整页视觉效果并确认残余假名为 0。
