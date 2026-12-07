"""Deterministic synthetic EPUB and native PDF test book generators."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pymupdf
from ebooklib import epub
from PIL import Image, ImageDraw


def _make_sample_diagram_png(label: str = "Attention Scaling") -> bytes:
    """Create a crisp deterministic PNG diagram for embedding in EPUB/PDF fixtures."""
    img = Image.new("RGB", (480, 260), color=(248, 250, 252))
    draw = ImageDraw.Draw(img)
    draw.rectangle([(12, 12), (468, 248)], outline=(31, 64, 104), width=3)
    draw.rectangle([(40, 170), (110, 220)], fill=(59, 130, 246))
    draw.rectangle([(150, 120), (220, 220)], fill=(37, 99, 235))
    draw.rectangle([(260, 75), (330, 220)], fill=(29, 78, 216))
    draw.rectangle([(370, 45), (440, 220)], fill=(30, 58, 138))
    draw.line([(30, 220), (455, 220)], fill=(30, 41, 59), width=2)
    draw.text((28, 22), f"Figure: {label}", fill=(22, 36, 71))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def create_sample_epub(dest_path: Path) -> Path:
    """Generate a rich 3-chapter illustrated EPUB with inline tags, tables, footnotes, and shared images."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    book = epub.EpubBook()
    book.set_identifier("bookforge-sample-epub-001")
    book.set_title("Modern Book Translation Engineering")
    book.set_language("en")
    book.add_author("Ada Lin")

    # Shared PNG diagram + cover image
    diagram_bytes = _make_sample_diagram_png("Context Window Cost")
    diagram_item = epub.EpubImage(
        uid="img_diagram",
        file_name="Images/scaling_chart.png",
        media_type="image/png",
        content=diagram_bytes,
    )
    book.add_item(diagram_item)

    cover_bytes = _make_sample_diagram_png("BookForge Cover")
    book.set_cover("Images/cover.png", cover_bytes)

    style_item = epub.EpubItem(
        uid="style_main",
        file_name="Styles/main.css",
        media_type="text/css",
        content=b"body { font-family: Georgia, serif; margin: 1em; } table { border-collapse: collapse; }\n",
    )
    book.add_item(style_item)

    ch1 = epub.EpubHtml(title="Chapter 1: Foundations", file_name="OEBPS/ch01.xhtml", lang="en")
    ch1.add_item(style_item)
    ch1.content = """\
<html xmlns="http://www.w3.org/1999/xhtml" lang="en">
<head><title>Chapter 1: Foundations</title></head>
<body>
  <h1>Chapter 1: Foundations of Context Window Design</h1>
  <p>In modern language models, <em>Context Window</em> memory scales at <code>O(n^2)</code> with sequence length<sup>1</sup>.</p>
  <p>Caching cuts inference Latency by 42% and reduces serving cost from $120 to $69.60 per million requests. See https://example.org/bookforge for benchmarks.</p>
  <blockquote>Deterministic verification guarantees zero structural drift across long books.</blockquote>
  <figure>
    <img src="../Images/scaling_chart.png" alt="Scaling Chart" />
    <figcaption>Figure 1.1: Context Window scaling behavior across four sequence budgets.</figcaption>
  </figure>
</body>
</html>
"""

    ch2 = epub.EpubHtml(title="Chapter 2: Metrics", file_name="OEBPS/ch02.xhtml", lang="en")
    ch2.add_item(style_item)
    ch2.content = """\
<html xmlns="http://www.w3.org/1999/xhtml" lang="en">
<head><title>Chapter 2: Metrics</title></head>
<body>
  <h1>Chapter 2: Latency and Throughput Benchmarks</h1>
  <p>We evaluated <strong>Latency</strong> across three production clusters in 2026.</p>
  <ul>
    <li>Baseline throughput reached 1,250 tokens per second.</li>
    <li>Optimized Context Window routing improved throughput by 35%.</li>
  </ul>
  <table>
    <tr><th>Metric</th><th>Value</th></tr>
    <tr><td>Context Window</td><td>128,000</td></tr>
    <tr><td>Latency</td><td>18.5 ms</td></tr>
  </table>
</body>
</html>
"""

    ch3 = epub.EpubHtml(title="Chapter 3: Deployment", file_name="OEBPS/ch03.xhtml", lang="en")
    ch3.add_item(style_item)
    ch3.content = """\
<html xmlns="http://www.w3.org/1999/xhtml" lang="en">
<head><title>Chapter 3: Deployment</title></head>
<body>
  <h1>Chapter 3: Production Rollout</h1>
  <p>Teams inspect every release with <a href="https://example.org/qa">deterministic quality gates</a> before shipping.</p>
  <figure>
    <img src="../Images/scaling_chart.png" alt="Shared Chart" />
    <figcaption>Figure 3.1: Reused diagram confirming zero duplicate image assets.</figcaption>
  </figure>
  <pre>bookforge qa run sample_book</pre>
</body>
</html>
"""

    for ch in (ch1, ch2, ch3):
        book.add_item(ch)

    book.toc = (
        epub.Link("OEBPS/ch01.xhtml", "Chapter 1: Foundations", "ch1"),
        epub.Link("OEBPS/ch02.xhtml", "Chapter 2: Metrics", "ch2"),
        epub.Link("OEBPS/ch03.xhtml", "Chapter 3: Deployment", "ch3"),
    )
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", ch1, ch2, ch3]

    epub.write_epub(str(dest_path), book)
    return dest_path


def create_sample_tech_pdf(dest_path: Path) -> Path:
    """Generate a 3-page single-column native PDF with running headers, multi-line footnote,
    bordered table, formulas, code block, and a shared XObject image rendered on pages 1 & 3."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    shared_png = _make_sample_diagram_png("Shared XObject Chart")

    # Helper to draw running header & footer on every page
    def _draw_chrome(page: pymupdf.Page, page_num: int) -> None:
        page.insert_text((54, 34), "Modern Book Translation Engineering", fontsize=8.5, fontname="helv", color=(0.45, 0.45, 0.45))
        page.insert_text((285, 810), f"{page_num}", fontsize=9, fontname="helv", color=(0.45, 0.45, 0.45))

    # ---------------- Page 1: Heading, Paragraphs, Formula, Shared Image, Multi-line Footnote ----------------
    p1 = doc.new_page(width=595, height=842)
    _draw_chrome(p1, 1)
    p1.insert_text((54, 88), "Chapter 1: Context Window Scaling", fontsize=18, fontname="hebo")
    p1.insert_textbox(
        pymupdf.Rect(54, 112, 540, 185),
        "Modern transformer architectures exhibit quadratic attention complexity O(n^2) "
        "as the Context Window expands[1]. In production deployments, memory bandwidth "
        "limits Latency by up to 42% while GPU costs reach $120 per node.",
        fontsize=11,
        fontname="helv",
        lineheight=1.35,
    )
    p1.insert_textbox(
        pymupdf.Rect(54, 195, 540, 260),
        "Energy equivalence $E = mc^2$ and algorithmic scaling share strict symbolic invariants. "
        "Documentation is hosted at https://example.org/bookforge for reproducible builds.",
        fontsize=11,
        fontname="helv",
        lineheight=1.35,
    )

    # Insert shared XObject image on page 1 (capture xref so page 3 reuses exact same XObject!)
    img_xref = p1.insert_image(pymupdf.Rect(110, 285, 485, 470), stream=shared_png)
    p1.insert_text(
        (110, 488),
        "Figure 1.1: Context Window memory scaling curve.",
        fontsize=9.5,
        fontname="heit",
    )

    # Multi-line footnote at bottom of page 1 separated by horizontal rule
    p1.draw_line((54, 708), (220, 708), color=(0.3, 0.3, 0.3), width=0.6)
    p1.insert_textbox(
        pymupdf.Rect(54, 715, 540, 775),
        "1 Notice that quadratic O(n^2) scaling assumes dense causal attention without sparse "
        "block routing or FlashAttention tiling optimizations across long documents.",
        fontsize=8.5,
        fontname="helv",
        lineheight=1.25,
    )

    # ---------------- Page 2: Structured Bordered Table + Code Block ----------------
    p2 = doc.new_page(width=595, height=842)
    _draw_chrome(p2, 2)
    p2.insert_text((54, 88), "Chapter 2: Benchmark Tables and Tooling", fontsize=18, fontname="hebo")
    p2.insert_textbox(
        pymupdf.Rect(54, 112, 540, 170),
        "Table 2.1 summarizes Latency improvements achieved after introducing SQLite WAL "
        "state persistence and deterministic verification gates in 2026.",
        fontsize=11,
        fontname="helv",
        lineheight=1.35,
    )

    # Draw a crisp 3x3 bordered table so pdfplumber detects exact table bbox
    table_x = [54, 215, 380, 540]
    table_y = [190, 222, 254, 286]
    rows_data = [
        ["Metric", "Baseline", "Optimized"],
        ["Context Window", "32,000", "128,000"],
        ["Latency", "94.5 ms", "18.5 ms"],
    ]
    for y in table_y:
        p2.draw_line((table_x[0], y), (table_x[-1], y), color=(0.2, 0.2, 0.2), width=0.8)
    for x in table_x:
        p2.draw_line((x, table_y[0]), (x, table_y[-1]), color=(0.2, 0.2, 0.2), width=0.8)
    for r_idx, row in enumerate(rows_data):
        for c_idx, cell_text in enumerate(row):
            p2.insert_text(
                (table_x[c_idx] + 8, table_y[r_idx] + 20),
                cell_text,
                fontsize=10,
                fontname="hebo" if r_idx == 0 else "helv",
            )

    p2.insert_textbox(
        pymupdf.Rect(54, 315, 540, 375),
        "Body text below the table must remain strictly separated from table cells. "
        "No table header or numeric column may bleed into this paragraph.",
        fontsize=11,
        fontname="helv",
        lineheight=1.35,
    )

    # Monospace code block
    p2.draw_rect(pymupdf.Rect(54, 395, 540, 455), color=(0.8, 0.8, 0.8), fill=(0.95, 0.96, 0.97))
    p2.insert_textbox(
        pymupdf.Rect(64, 405, 530, 450),
        "uv tool install bookforge\nbookforge qa run sample_tech_book",
        fontsize=9.5,
        fontname="cour",
        lineheight=1.3,
    )

    # ---------------- Page 3: Reuses EXACT SAME XObject Image ----------------
    p3 = doc.new_page(width=595, height=842)
    _draw_chrome(p3, 3)
    p3.insert_text((54, 88), "Chapter 3: Visual Verification Loop", fontsize=18, fontname="hebo")
    p3.insert_textbox(
        pymupdf.Rect(54, 112, 540, 175),
        "Reusing the exact same XObject image on page 3 verifies that SHA-256 "
        "deduplication extracts only one unique image file across the book.",
        fontsize=11,
        fontname="helv",
        lineheight=1.35,
    )
    p3.insert_image(pymupdf.Rect(110, 200, 485, 385), xref=img_xref)
    p3.insert_text(
        (110, 405),
        "Figure 3.1: Shared diagram rendered again on page 3.",
        fontsize=9.5,
        fontname="heit",
    )

    doc.save(str(dest_path))
    doc.close()
    return dest_path


def create_sample_academic_2col_pdf(dest_path: Path) -> Path:
    """Generate a 2-column academic PDF to test multi-column triage, reading order,
    and layout-preserving PDF overlay with 3-tier overflow fallback."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    chart_png = _make_sample_diagram_png("Academic Latency Profile")

    page = doc.new_page(width=595, height=842)
    # Full-width spanning title & author header
    page.insert_textbox(
        pymupdf.Rect(48, 44, 547, 94),
        "Deterministic Translation Gates for Multi-Column Scientific Papers",
        fontsize=16,
        fontname="hebo",
        align=1,
    )
    page.insert_textbox(
        pymupdf.Rect(48, 96, 547, 120),
        "Ada Lin, Grace Chen - Systems Publishing Lab, 2026",
        fontsize=10,
        fontname="heit",
        align=1,
    )

    # Left column (x: 48..282)
    page.insert_text((48, 152), "1. Introduction", fontsize=12, fontname="hebo")
    page.insert_textbox(
        pymupdf.Rect(48, 165, 282, 315),
        "Scientific papers rely on dense two-column layouts where formulas such as O(n^2) "
        "and figures stay tightly coupled. Expanding the Context Window increases memory "
        "pressure by 42%, making accurate Latency tracking essential.",
        fontsize=10,
        fontname="helv",
        lineheight=1.35,
    )
    page.insert_text((48, 336), "2. Method", fontsize=12, fontname="hebo")
    page.insert_textbox(
        pymupdf.Rect(48, 349, 282, 480),
        "Our layout-preserving overlay erases source text inside each original bounding box "
        "and applies three-tier adaptive line-height and font-size fallback when translations "
        "exceed target geometry.",
        fontsize=10,
        fontname="helv",
        lineheight=1.35,
    )
    # Intentionally tight short box to exercise overflow fallback when long translation is written
    page.insert_textbox(
        pymupdf.Rect(48, 500, 282, 526),
        "Tight box note: Latency drops 35%.",
        fontsize=10,
        fontname="helv",
        lineheight=1.2,
    )

    # Right column (x: 312..547)
    page.insert_text((312, 152), "3. Experimental Results", fontsize=12, fontname="hebo")
    page.insert_textbox(
        pymupdf.Rect(312, 165, 547, 305),
        "Across 12 benchmark documents, deterministic QA gates intercepted 100% of "
        "injected anchor, glossary, numeric, and punctuation faults without wasting model tokens.",
        fontsize=10,
        fontname="helv",
        lineheight=1.35,
    )
    page.insert_image(pymupdf.Rect(312, 320, 547, 455), stream=chart_png)
    page.insert_textbox(
        pymupdf.Rect(312, 464, 547, 515),
        "Figure 1: Latency comparison across Context Window budgets from 8,000 to 128,000 tokens.",
        fontsize=8.8,
        fontname="heit",
        lineheight=1.25,
    )
    page.insert_text((312, 540), "4. Conclusion", fontsize=12, fontname="hebo")
    page.insert_textbox(
        pymupdf.Rect(312, 553, 547, 665),
        "Combining strict Pydantic BookIR schemas with visual diff verification yields "
        "reliable Chinese editions for academic literature.",
        fontsize=10,
        fontname="helv",
        lineheight=1.35,
    )

    doc.save(str(dest_path))
    doc.close()
    return dest_path
