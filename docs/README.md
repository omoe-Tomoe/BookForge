# BookForge 文档中心（Documentation Hub）

> **当前版本**：`v1.4.0` · **开源仓库**：[omoe-Tomoe/BookForge](https://github.com/omoe-Tomoe/BookForge) · **许可证**：Apache-2.0

本目录收录 BookForge 的全部用户手册、架构设计、实战复盘、图内本地化指南、长期工程路线图与版本治理规范。请根据你的角色快速直达对应文档：

---

## 按角色快速导航

| 你是谁 | 推荐阅读顺序 |
| :--- | :--- |
| **译者 / 技术出版用户** | [完整使用指南](user_guide.md) → [图内文字像素级本地化指南](image_localization_guide.md) → [CLI 与 MCP 接口手册](cli_and_mcp.md) |
| **开源贡献者 / 核心开发者** | [系统架构与数据模型](architecture.md) → [核心开发指导手册](development_guide.md) → [插件与二次开发指南](plugin_development.md) → [版本管理与协作规范](versioning_and_governance.md) |
| **项目维护者 / 架构规划者** | [v1.0–v1.4 实战复盘与改进报告](retrospective_v1_to_v1.4.md) → [长期工程路线图 (v1.4→v2.0)](roadmap.md) → [基准测试与实测报告](benchmark.md) → [CHANGELOG](../CHANGELOG.md) |
| **AI Agent / MCP 集成者** | [CLI 与 MCP 接口手册](cli_and_mcp.md) → [核心开发指导手册 §5（Agent 协作范式）](development_guide.md#5-面向-ai-coding-agent-的大规模翻译与审校协作范式) → [图内本地化 SOP](image_localization_guide.md#5-标准质检与精修-sop自动化初筛--多模态逐图闭环) |

---

## 全量文档清单与维护矩阵

| 文档 | 类别 | 核心内容 | 同步版本 |
| :--- | :--- | :--- | :---: |
| [user_guide.md](user_guide.md) | 用户手册 | 安装、可选扩展、工作区结构、EPUB/PDF 全流程、出版版重建、图表重绘与增量更新 | v1.4.0 |
| [cli_and_mcp.md](cli_and_mcp.md) | 接口参考 | `bookforge` CLI 全命令参数、`bookforge-mcp` 13 个工具与 2 个只读资源 Schema 及 v1.5 对齐预告 | v1.4.0 |
| [image_localization_guide.md](image_localization_guide.md) | 专题工程指南 | RapidOCR + OpenCV + Pillow 双通道图内文字汉化、4 种擦除模式选型、5 类疑难版式范式与 4 步精修 SOP | v1.4.0 |
| [architecture.md](architecture.md) | 系统设计 | 五层插件化架构、Unified Book IR、SQLite WAL 状态机、像素级 PDF 覆盖层与图内本地化引擎原理 | v1.4.0 |
| [plugin_development.md](plugin_development.md) | 扩展开发 | `BasePdfParser` 插件开发、自定义字库与宋体/黑体配对、Typst 主题定制与 `marginal_notes` 接入 | v1.4.0 |
| [development_guide.md](development_guide.md) | 开发手册 | 模块地图、依赖红线、新增 CLI/MCP/Schema/QA 标准 SOP、跨平台踩坑备忘与多 Agent 协作范式 | v1.4.0 |
| [retrospective_v1_to_v1.4.md](retrospective_v1_to_v1.4.md) | 实战复盘 | 基于《撮ま！準備号》(47页/116图) 与《アニメーション用語事典》(250页) 的 24 项真实问题复盘与 22 项 P0–P2 需求矩阵 | v1.4.0 |
| [roadmap.md](roadmap.md) | 工程规划 | v1.4 → v1.5 → v1.6 → v2.0 长期演进路线图、PDF 瘦身/接口产品化/8项QA/多品类出版平台技术规格与 SLO | v1.4.0 |
| [versioning_and_governance.md](versioning_and_governance.md) | 治理规范 | SemVer 2.0.0、分支与提交规范、发版检查清单、Docs-as-Code 同步矩阵、版权内容隔离红线与核心 ADR | v1.4.0 |
| [benchmark.md](benchmark.md) | 性能基线 | 合成样书毫秒级基线 + 真实书籍（47 页 403 块 116 图）端到端质量/体积实测数据 | v1.4.0 |
| [../CHANGELOG.md](../CHANGELOG.md) | 变更日志 | Keep a Changelog 标准的版本演进与 Git 提交追踪记录 | v1.4.0 |
