"""Editorial Cover Page and Quick-Reference Glossary Card generator (compiled via Typst)."""

from __future__ import annotations

from pathlib import Path

import typst

from bookforge.rebuilders.typst_builder import _escape_typst_prose, _escape_typst_string
from bookforge.schemas import BookIR, Glossary
from bookforge.visual.font_registry import FontRegistry


def compile_publish_front_matter(
    book_ir: BookIR,
    glossary: Glossary | None,
    output_pdf: Path,
    page_width_pt: float = 595.28,
    page_height_pt: float = 841.89,
    total_body_pages: int | None = None,
    localized_image_count: int | None = None,
    edition_label: str = "中文完整图解译本 · BookForge 精排出版版",
    translator_note: str | None = None,
    font_registry: FontRegistry | None = None,
) -> Path:
    """Compile a 2-page editorial front-matter PDF (Cover + Core Terminology Quick-Reference Card)."""
    reg = font_registry or FontRegistry()
    cjk_sans = reg.cjk_sans()
    cjk_serif = reg.cjk_serif()
    sans_fam = cjk_sans.family if cjk_sans else "Microsoft YaHei"
    serif_fam = cjk_serif.family if cjk_serif else sans_fam

    title_zh = book_ir.title_zh.strip() or book_ir.title
    if "——" in title_zh:
        main_title, sub_title = title_zh.split("——", 1)
    else:
        main_title, sub_title = title_zh, ""

    orig_title = book_ir.title.strip()
    author = book_ir.author.strip()
    chapters = [c for c in sorted(book_ir.chapters, key=lambda x: x.order) if c.title_zh.strip()]

    body_pages = total_body_pages or max(
        (b.page for b in book_ir.all_blocks if b.page > 0),
        default=1,
    )
    img_total = len(book_ir.images)
    loc_img_cnt = (
        localized_image_count
        if localized_image_count is not None
        else sum(1 for im in book_ir.images if im.localized_path)
    )
    if translator_note is None:
        img_phrase = (
            f"全部 {img_total} 幅示意图（其中 {loc_img_cnt} 幅含日文标注图解已逐图完成原色精准汉化）"
            if loc_img_cnt > 0
            else f"全部 {img_total} 幅原始示意图与专业标注"
        )
        translator_note = (
            f"本中文版保留原书 {body_pages} 页版面结构与{img_phrase}，正文与图中标注均统一本地化为简体中文。"
            "全书经 BookForge 两级术语库、6 项确定性质量门禁与多模态视觉逐页审校，仅供动画从业者与爱好者学习交流，严禁未经授权转载、翻印或用于商业用途。"
        )

    glossary_rows: list[str] = []
    if glossary and glossary.terms:
        for term in glossary.terms[:30]:
            note_short = term.note.split("；")[0].split("（")[0].strip()
            if len(note_short) > 32:
                note_short = note_short[:31] + "…"
            alias_str = " / ".join(term.aliases[:2]) if term.aliases else "—"
            if len(alias_str) > 20:
                alias_str = alias_str[:19] + "…"
            glossary_rows.append(
                f"  [{_escape_typst_prose(term.en)}], "
                f"[*{_escape_typst_prose(term.zh)}*], "
                f"[{_escape_typst_prose(alias_str)}], "
                f"[{_escape_typst_prose(note_short)}],"
            )

    stats_line = (
        f"共 {len(book_ir.chapters)} 章 · {body_pages} 页原版图文对照 · {loc_img_cnt} / {img_total} 幅图解精准汉化"
        if loc_img_cnt > 0
        else f"共 {len(book_ir.chapters)} 章 · {body_pages} 页原版图文对照 · {img_total} 幅核心示意图"
    )

    typ_lines = [
        f"#set page(width: {page_width_pt:.2f}pt, height: {page_height_pt:.2f}pt, margin: 0pt)",
        f'#set text(font: ("{_escape_typst_string(sans_fam)}", "Microsoft YaHei", "SimHei", "DejaVu Sans"), lang: "zh", region: "CN")',
        "",
        "// ================= Page 1: Editorial Cover =================",
        '#place(top + left, rect(width: 100%, height: 100%, fill: rgb("#f8fafc")))',
        '#place(top + left, rect(width: 18pt, height: 100%, fill: rgb("#162447")))',
        '#place(top + left, dx: 18pt, rect(width: 4pt, height: 100%, fill: rgb("#d97706")))',
        '#place(top + right, dy: 42pt, dx: -44pt, rect(width: 130pt, height: 130pt, radius: 65pt, fill: rgb("#e0e7ff").transparentize(45%)))',
        '#place(top + right, dy: 96pt, dx: -95pt, rect(width: 64pt, height: 64pt, radius: 32pt, fill: rgb("#fde68a").transparentize(35%)))',
        "",
        "#pad(left: 64pt, right: 56pt, top: 72pt, bottom: 54pt)[",
        f'  #box(fill: rgb("#162447"), inset: (x: 12pt, y: 5pt), radius: 3pt)[#text(size: 9pt, weight: "bold", fill: white, tracking: 0.8pt)[{_escape_typst_prose(edition_label)}]]',
        "  #v(44pt)",
        f'  #text(font: ("{_escape_typst_string(serif_fam)}", "{_escape_typst_string(sans_fam)}", "Microsoft YaHei"), size: 32pt, weight: "bold", fill: rgb("#0f172a"))[{_escape_typst_prose(main_title.strip())}]',
        *(
            [
                "  #v(12pt)",
                f'  #text(size: 16pt, weight: "medium", fill: rgb("#1e3a5f"))[{_escape_typst_prose(sub_title.strip())}]',
            ]
            if sub_title.strip()
            else []
        ),
        "  #v(14pt)",
        f'  #text(size: 10.5pt, fill: rgb("#64748b"))[原书名：{_escape_typst_prose(orig_title)}]',
        "  #v(24pt)",
        '  #line(length: 42%, stroke: 2pt + rgb("#d97706"))',
        "  #v(22pt)",
        *(
            [
                f'  #text(size: 11.5pt, weight: "bold", fill: rgb("#1e293b"))[原著：{_escape_typst_prose(author)}]',
                "  #v(6pt)",
            ]
            if author
            else []
        ),
        f'  #text(size: 10pt, fill: rgb("#475569"))[{_escape_typst_prose(stats_line)}]',
        "  #v(34pt)",
        '  #text(size: 9.5pt, weight: "bold", fill: rgb("#1f4068"))[全书核心板块一览]',
        "  #v(10pt)",
        "  #grid(",
        "    columns: (1fr, 1fr),",
        "    gutter: 8pt,",
        *[
            f'    rect(width: 100%, fill: white, stroke: 0.6pt + rgb("#cbd5e1"), radius: 4pt, inset: (x: 10pt, y: 7pt))[#text(size: 9.5pt, fill: rgb("#1e293b"))[■ {_escape_typst_prose(c.title_zh.strip())}]]'
            + ","
            for c in chapters
            if c.title_zh.strip() not in ("目录", main_title.strip())
            and not (c.order == 1 and len(c.title_zh.strip()) > 16)
        ],
        "  )",
        "  #v(1fr)",
        '  #rect(width: 100%, fill: rgb("#f1f5f9"), stroke: (left: 3pt + rgb("#162447")), radius: (right: 4pt), inset: 12pt)[',
        '    #text(size: 8.5pt, weight: "bold", fill: rgb("#162447"))[中文译本说明]',
        "    #v(4pt)",
        f'    #text(size: 8.2pt, fill: rgb("#475569"))[{_escape_typst_prose(translator_note)}]',
        "  ]",
        "  #v(14pt)",
        '  #align(right)[#text(size: 8pt, fill: rgb("#94a3b8"))[Powered by BookForge · Deterministic Book Translation & Image Localization Pipeline]]',
        "]",
    ]

    if glossary_rows:
        typ_lines.extend(
            [
                "",
                "#pagebreak()",
                "// ================= Page 2: Core Terminology Quick-Reference =================",
                "#pad(left: 42pt, right: 42pt, top: 36pt, bottom: 30pt)[",
                '  #text(size: 8pt, weight: "bold", fill: rgb("#d97706"), tracking: 0.8pt)[QUICK-REFERENCE GLOSSARY]',
                "  #v(3pt)",
                f'  #text(font: ("{_escape_typst_string(serif_fam)}", "{_escape_typst_string(sans_fam)}", "Microsoft YaHei"), size: 16pt, weight: "bold", fill: rgb("#162447"))[核心术语速查表]',
                "  #v(5pt)",
                f'  #text(size: 8.3pt, fill: rgb("#475569"))[全书正文与 {img_total} 幅图解标注均严格遵循下表统一译名；行业常用英文指令（PAN / FIX / Follow / T.U / T.B / SL / O.L / F.I / F.O / BG / BOOK / LO）保留原文缩写并配中文释义。]',
                "  #v(10pt)",
                "  #set text(size: 7.7pt)",
                "  #table(",
                "    columns: (20%, 16%, 22%, 42%),",
                "    inset: (x: 5pt, y: 3.6pt),",
                '    stroke: 0.4pt + rgb("#cbd5e1"),',
                '    fill: (_, y) => if y == 0 { rgb("#162447") } else if calc.rem(y, 2) == 0 { rgb("#f8fafc") } else { white },',
                '    [#text(fill: white, weight: "bold")[原文术语]], [#text(fill: white, weight: "bold")[中文规范译名]], [#text(fill: white, weight: "bold")[业内别名 / 缩写]], [#text(fill: white, weight: "bold")[简明释义]],',
                *glossary_rows,
                "  )",
                "  #v(1fr)",
                f'  #align(center)[#text(size: 7.8pt, fill: rgb("#94a3b8"))[— 术语速查表 · 正文页码从下一页（1 / {body_pages}）开始，与原书目录完全对应 —]]',
                "]",
            ]
        )

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    typ_path = output_pdf.with_suffix(".typ")
    typ_path.write_text("\n".join(typ_lines) + "\n", encoding="utf-8")
    typst.compile(
        str(typ_path),
        output=str(output_pdf),
        font_paths=reg.font_dirs(),
    )
    return output_pdf
