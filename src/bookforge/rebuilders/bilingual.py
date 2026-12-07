"""Standalone responsive side-by-side Bilingual HTML builder."""

from __future__ import annotations

import html
import os
from pathlib import Path

from bookforge.parsers.anchors import AnchorProtector
from bookforge.schemas import Block, BlockKind, BookIR, Glossary, ImageAsset

BILINGUAL_CSS = """\
:root {
  --bg: #f8f9fb;
  --card: #ffffff;
  --ink: #1a202c;
  --muted: #64748b;
  --accent: #1f4068;
  --border: #e2e8f0;
  --highlight: #fffbeb;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font-family: "Noto Sans SC", "PingFang SC", "Microsoft YaHei", -apple-system, sans-serif;
  line-height: 1.72;
}
header.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  background: #162447;
  color: #ffffff;
  padding: 14px 28px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.12);
}
header.topbar h1 { margin: 0; font-size: 1.15rem; font-weight: 600; }
header.topbar .meta { font-size: 0.85rem; opacity: 0.85; }
.layout {
  display: grid;
  grid-template-columns: 240px 1fr;
  max-width: 1440px;
  margin: 0 auto;
  min-height: calc(100vh - 56px);
}
nav.sidebar {
  background: var(--card);
  border-right: 1px solid var(--border);
  padding: 20px 16px;
  position: sticky;
  top: 56px;
  height: calc(100vh - 56px);
  overflow-y: auto;
}
nav.sidebar h2 {
  font-size: 0.8rem;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--muted);
  margin: 0 0 12px;
}
nav.sidebar a {
  display: block;
  color: var(--ink);
  text-decoration: none;
  padding: 6px 10px;
  border-radius: 6px;
  font-size: 0.9rem;
  margin-bottom: 4px;
}
nav.sidebar a:hover { background: #edf2f7; color: var(--accent); }
main { padding: 28px 36px; }
section.chapter { margin-bottom: 44px; }
.chapter-header {
  border-bottom: 2px solid var(--accent);
  padding-bottom: 8px;
  margin-bottom: 18px;
}
.chapter-header h2 { margin: 0; color: var(--accent); font-size: 1.35rem; }
.chapter-header .sub { color: var(--muted); font-size: 0.9rem; margin-top: 2px; }
.pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 20px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px 18px;
  margin-bottom: 12px;
  transition: border-color 0.15s ease;
}
.pair:hover { border-color: #94a3b8; }
.pair.kind-heading { background: #f1f5f9; font-weight: 600; }
.pair.kind-footnote { font-size: 0.88rem; color: #475569; border-left: 3px solid #94a3b8; }
.pair.kind-quote { border-left: 3px solid var(--accent); background: #f8fafc; }
.pair.kind-code_block {
  font-family: "JetBrains Mono", "Cascadia Mono", Consolas, monospace;
  font-size: 0.85rem;
  white-space: pre-wrap;
  background: #f8fafc;
}
.col-en { color: #334155; font-size: 0.94rem; border-right: 1px dashed var(--border); padding-right: 16px; }
.col-zh { color: #0f172a; font-size: 0.98rem; }
.block-tag {
  display: inline-block;
  font-size: 0.7rem;
  color: var(--muted);
  background: #f1f5f9;
  padding: 1px 6px;
  border-radius: 4px;
  margin-bottom: 6px;
  font-family: monospace;
}
.glossary-panel {
  margin-top: 40px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 18px 22px;
}
.glossary-panel table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
.glossary-panel th, .glossary-panel td {
  text-align: left;
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
}
.badge {
  display: inline-block;
  font-size: 0.72rem;
  padding: 2px 6px;
  border-radius: 999px;
}
.badge-strict { background: #dbeafe; color: #1d4ed8; }
.badge-soft { background: #fef3c7; color: #92400e; }
.figure-pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px 16px;
  margin-bottom: 14px;
}
.figure-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.figure-card img {
  width: 100%;
  height: auto;
  max-height: 460px;
  object-fit: contain;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: #ffffff;
}
.figure-cap {
  font-size: 0.76rem;
  color: var(--muted);
  font-family: monospace;
}
@media (max-width: 960px) {
  .layout { grid-template-columns: 1fr; }
  nav.sidebar { position: static; height: auto; border-right: none; border-bottom: 1px solid var(--border); }
  .pair, .figure-pair { grid-template-columns: 1fr; }
  .col-en { border-right: none; border-bottom: 1px dashed var(--border); padding-right: 0; padding-bottom: 10px; }
}
"""


def _render_plain_text(block: Block, is_target: bool) -> str:
    if not is_target:
        return html.escape(block.source_text)
    raw_zh = block.translation.effective_zh.strip() or block.source_text
    restored = AnchorProtector.restore(raw_zh, block.anchors)
    # Strip inline XML wrapper tags stored in EPUB anchors for crisp plain bilingual display,
    # keeping inner text intact.
    import re

    clean = re.sub(r"</?(?:em|strong|i|b|a|span|code|sup|sub|u|mark|cite|small)\b[^>]*>", "", restored)
    return html.escape(clean)


class BilingualHtmlBuilder:
    """Generates a self-contained side-by-side Source/ZH HTML reading and review edition."""

    def rebuild(
        self,
        book_ir: BookIR,
        output_path: Path,
        glossary: Glossary | None = None,
        book_dir: Path | None = None,
    ) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        display_title = book_ir.title_zh.strip() or book_ir.title
        nav_links: list[str] = []
        sections: list[str] = []

        # Index images by page when book_dir is supplied so diagrams render alongside text
        images_by_page: dict[int, list[ImageAsset]] = {}
        if book_dir is not None and book_ir.images:
            for asset in book_ir.images:
                if asset.pages:
                    images_by_page.setdefault(asset.pages[0], []).append(asset)
        rendered_assets: set[str] = set()

        def _rel_src(rel_path: str) -> str:
            assert book_dir is not None
            full = (book_dir / rel_path).resolve()
            return Path(os.path.relpath(full, output_path.parent.resolve())).as_posix()

        def _render_page_figures(page_num: int) -> str:
            if book_dir is None:
                return ""
            figs: list[str] = []
            for asset in images_by_page.get(page_num, []):
                if asset.asset_id in rendered_assets:
                    continue
                orig_file = book_dir / asset.extracted_path
                loc_file = (book_dir / asset.localized_path) if asset.localized_path else None
                if not orig_file.exists():
                    continue
                rendered_assets.add(asset.asset_id)
                orig_url = html.escape(_rel_src(asset.extracted_path))
                if loc_file is not None and loc_file.exists() and asset.localized_path:
                    loc_url = html.escape(_rel_src(asset.localized_path))
                    figs.append(
                        f'<div class="figure-pair" id="fig-{html.escape(asset.asset_id)}">'
                        f'<div class="figure-card"><div class="figure-cap">原图 · {html.escape(asset.asset_id)} (p.{page_num})</div>'
                        f'<img src="{orig_url}" loading="lazy" alt="{html.escape(asset.asset_id)} original" /></div>'
                        f'<div class="figure-card"><div class="figure-cap">中文汉化图解 · {html.escape(asset.asset_id)}</div>'
                        f'<img src="{loc_url}" loading="lazy" alt="{html.escape(asset.asset_id)} localized" /></div>'
                        "</div>"
                    )
                else:
                    figs.append(
                        f'<div class="figure-pair" id="fig-{html.escape(asset.asset_id)}">'
                        f'<div class="figure-card"><div class="figure-cap">原图 · {html.escape(asset.asset_id)} (p.{page_num})</div>'
                        f'<img src="{orig_url}" loading="lazy" alt="{html.escape(asset.asset_id)}" /></div>'
                        f'<div class="figure-card"><div class="figure-cap">纯图 / 无需汉化</div>'
                        f'<img src="{orig_url}" loading="lazy" alt="{html.escape(asset.asset_id)}" /></div>'
                        "</div>"
                    )
            return "\n".join(figs)

        for chap in sorted(book_ir.chapters, key=lambda c: c.order):
            chap_title = chap.title_zh.strip() or chap.title
            nav_links.append(
                f'<a href="#{html.escape(chap.chapter_id)}">{html.escape(chap_title)}</a>'
            )
            pairs_html: list[str] = []
            prev_page: int | None = None
            for block in sorted(chap.blocks, key=lambda b: b.order):
                if block.kind == BlockKind.IMAGE_PLACEHOLDER:
                    continue
                if prev_page is not None and block.page != prev_page:
                    fig_html = _render_page_figures(prev_page)
                    if fig_html:
                        pairs_html.append(fig_html)
                prev_page = block.page
                en_html = _render_plain_text(block, is_target=False)
                zh_html = _render_plain_text(block, is_target=True)
                kind_cls = f"kind-{block.kind.value}"
                pairs_html.append(
                    f'<div class="pair {kind_cls}" id="{html.escape(block.block_id)}">'
                    f'<div class="col-en"><div class="block-tag">{html.escape(block.block_id)} · {html.escape(block.kind.value)}</div><div>{en_html}</div></div>'
                    f'<div class="col-zh"><div class="block-tag">中文译文</div><div>{zh_html}</div></div>'
                    "</div>"
                )
            if prev_page is not None:
                fig_html = _render_page_figures(prev_page)
                if fig_html:
                    pairs_html.append(fig_html)

            summary_html = (
                f'<div class="sub">章节摘要：{html.escape(chap.summary_zh)}</div>'
                if chap.summary_zh.strip()
                else ""
            )
            sections.append(
                f'<section class="chapter" id="{html.escape(chap.chapter_id)}">'
                f'<div class="chapter-header"><h2>{html.escape(chap_title)}</h2>'
                f'<div class="sub">{html.escape(chap.title)}</div>{summary_html}</div>'
                + "\n".join(pairs_html)
                + "</section>"
            )

        glossary_html = ""
        if glossary and glossary.terms:
            src_col_label = "原文" if book_ir.source_lang != "en" else "English"
            rows = []
            for t in glossary.terms:
                badge = (
                    '<span class="badge badge-strict">Strict</span>'
                    if t.strict
                    else '<span class="badge badge-soft">Soft</span>'
                )
                rows.append(
                    f"<tr><td>{html.escape(t.en)}</td><td>{html.escape(t.zh)}</td>"
                    f"<td>{badge}</td><td>{html.escape(', '.join(t.forbidden))}</td>"
                    f"<td>{html.escape(t.note)}</td></tr>"
                )
            glossary_html = (
                '<section class="glossary-panel" id="glossary">'
                "<h2>术语表（Two-Tier Glossary）</h2>"
                f"<table><thead><tr><th>{src_col_label}</th><th>中文</th><th>级别</th><th>禁用译法</th><th>说明</th></tr></thead>"
                f"<tbody>{''.join(rows)}</tbody></table></section>"
            )
            nav_links.append('<a href="#glossary">术语表（Glossary）</a>')

        doc_html = (
            "<!DOCTYPE html>\n"
            '<html lang="zh-CN">\n'
            "<head>\n"
            '  <meta charset="utf-8" />\n'
            '  <meta name="viewport" content="width=device-width, initial-scale=1" />\n'
            f"  <title>{html.escape(display_title)} — 双语对照版</title>\n"
            f"  <style>{BILINGUAL_CSS}</style>\n"
            "</head>\n"
            "<body>\n"
            '  <header class="topbar">\n'
            f"    <h1>{html.escape(display_title)}</h1>\n"
            f'    <div class="meta">BookForge 双语对照版 · {html.escape(book_ir.title)}</div>\n'
            "  </header>\n"
            '  <div class="layout">\n'
            f'    <nav class="sidebar"><h2>目录</h2>{"".join(nav_links)}</nav>\n'
            f'    <main>{"".join(sections)}{glossary_html}</main>\n'
            "  </div>\n"
            "</body>\n"
            "</html>\n"
        )
        output_path.write_text(doc_html, encoding="utf-8")
        return output_path
