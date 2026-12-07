# BookForge 工作区使用说明

本目录为 BookForge 书籍翻译工作区，每本书籍的中间表示、术语表、审校记录、成品与视觉对比图均统一存放在 `books/<book_slug>/` 下。

## 推荐工作流

1. **格式探测与路由**：`bookforge triage <slug> <source.epub|pdf>`
2. **解析解包与锚点锁定**：`bookforge ingest <slug>`
3. **建立术语表与译风指南**：编辑 `books/<slug>/02_bible/glossary.json` 与 `style_guide.md`，执行 `bookforge bible approve <slug>` 确认检查点。
4. **分块翻译与提交**：循环使用 `bookforge chunk next <slug> --json` 获取上下文块，翻译后通过 `bookforge chunk commit <slug> -f <payload.json>` 原子提交（支持断点续传）。
5. **质量门禁校验**：`bookforge qa run <slug>`（通过全部 6 项确定性校验后才允许编译）。
6. **编译输出与视觉核验**：`bookforge rebuild <slug>` 与 `bookforge visual diff <slug>`。

## 术语变更后的局部更新

修改 `02_bible/glossary.json` 后，只需执行：

```bash
bookforge sync <slug>
bookforge impact <slug> --term "<English Term>"
bookforge chunk next <slug> --json
```

系统将仅标记受影响语义块为待重译（`stale`），保留其他已定稿章节不变。
