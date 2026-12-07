# BookForge 基准测试与性能报告

BookForge 内置可复现的端到端基准测试脚本 [benchmarks/run_benchmark.py](../benchmarks/run_benchmark.py)，覆盖三条核心处理链路（EPUB 原地回填、单栏技术 PDF Typst 重排、双栏学术论文 PDF 坐标回填 + 图表矢量重绘 + 增量术语影响面）。

本地运行方式：

```bash
uv run python -m benchmarks.run_benchmark
```

---

## 实测基线数据

测试环境：Windows 11 x64 · Python 3.12.10 · PyMuPDF 2.2 · Typst 0.15.2 · SQLite WAL · 静态中文字体 + DejaVu Sans。

| 样书类型 | 重建路线 | 语义块数 | 锁定锚点数 | 唯一图片数 | Triage | Ingest | 6 项 QA | 成品重建 | 视觉 Diff | 术语影响面查询 | 缺字告警 | MQM 基线 |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **多章含图 EPUB**（3 章、行内标签、表格、复用插图） | `epub_inplace` | 19 | 9 | 2 | 61.5 ms | 45.0 ms | 30.3 ms | 79.0 ms *(EPUB+HTML)* | — | — | **0** | 96.0 |
| **单栏技术 PDF**（3 页、表格、多行脚注、公式、共享 XObject） | `reflow_typeset` | 21 | 5 | 1 | 101.7 ms | 86.2 ms | 29.4 ms | 447.2 ms *(PDF+EPUB+HTML)* | 312.2 ms *(5 页)* | — | **0** | 96.0 |
| **双栏学术 PDF**（双栏、中文图表重绘、坐标回填） | `layout_preserving` | 12 | 1 | 1 | 87.1 ms | 64.5 ms | 37.2 ms | 810.0 ms *(子集化 PDF+HTML)* | 183.8 ms *(1 页)* | 35.1 ms *(命中 3 块)* | **0** | 96.0 |

---

## 关键工程性能特性

1. **零模型开销的毫秒级质量门禁**：全部 6 项确定性硬校验单书耗时约 **30–37 ms**，在编译前 100% 拦截锚点丢失、禁用词、数值漂移、英文残留与半角标点缺陷。
2. **高信噪比上下文装配**：`chunk next` 按当前块原文正则过滤两级术语表，避免将全书数百条无关术语注入单次上下文。
3. **亚秒级局部增量更新**：修改术语后通过 SQLite `term_block_index` 倒排索引查询受影响块耗时仅 **~35 ms**，仅重译受影响块即可快速重新编译。
4. **HarfBuzz CJK 排版与字体子集化**：`PdfOverlayBuilder` 借助 `pymupdf.Story.place()` 实现亚毫秒级溢出预检，并通过 `doc.subset_fonts()` 对嵌入中文字体做子集化压缩，使输出 PDF 体积小、加载快且视觉对比渲染耗时显著降低。
