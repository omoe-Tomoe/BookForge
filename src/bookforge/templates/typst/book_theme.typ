// BookForge Editorial CJK Publishing Theme (Typst)
#let bookforge_doc(
  title: "译本",
  subtitle: "",
  author: "",
  cjk_font: "Noto Sans SC",
  serif_font: "Noto Serif SC",
  mono_font: "DejaVu Sans Mono",
  body,
) = {
  set document(title: title, author: author)
  set page(
    paper: "a4",
    margin: (top: 24mm, bottom: 24mm, left: 22mm, right: 22mm),
    header: context {
      if counter(page).get().first() > 1 [
        #set text(size: 8.5pt, fill: luma(110))
        #h(1fr) #title
        #v(-2mm)
        #line(length: 100%, stroke: 0.4pt + luma(210))
      ]
    },
    footer: context {
      if counter(page).get().first() > 1 [
        #set text(size: 9pt, fill: luma(110))
        #align(center)[— #counter(page).display() —]
      ]
    },
  )

  set text(
    font: (cjk_font, "Noto Sans CJK SC", "Microsoft YaHei", "SimHei", "DejaVu Sans"),
    size: 10.5pt,
    lang: "zh",
    region: "CN",
    fill: luma(30),
  )

  set par(
    leading: 0.85em,
    spacing: 1.05em,
    justify: true,
    first-line-indent: 0em,
  )

  show heading.where(level: 1): it => {
    v(1.2em, weak: true)
    set text(
      font: (serif_font, cjk_font, "Noto Serif CJK SC", "SimSun", "Microsoft YaHei"),
      size: 18pt,
      weight: "bold",
      fill: rgb("#162447"),
    )
    block(above: 1.2em, below: 0.7em, sticky: true)[#it.body]
    line(length: 100%, stroke: 0.8pt + rgb("#1f4068"))
    v(0.4em)
  }

  show heading.where(level: 2): it => {
    v(1.0em, weak: true)
    set text(
      font: (serif_font, cjk_font, "Microsoft YaHei"),
      size: 14pt,
      weight: "bold",
      fill: rgb("#1f4068"),
    )
    block(above: 1.0em, below: 0.5em, sticky: true)[#it.body]
  }

  show heading.where(level: 3): it => {
    v(0.8em, weak: true)
    set text(size: 11.8pt, weight: "bold", fill: rgb("#2c3e50"))
    block(above: 0.8em, below: 0.4em, sticky: true)[#it.body]
  }

  show raw.where(block: true): it => {
    set text(font: (mono_font, "Cascadia Mono", "Consolas", cjk_font), size: 8.8pt)
    block(
      width: 100%,
      fill: luma(246),
      stroke: 0.5pt + luma(210),
      inset: 9pt,
      radius: 4pt,
      breakable: true,
      it,
    )
  }

  show quote: it => {
    block(
      width: 100%,
      inset: (left: 12pt, right: 8pt, top: 6pt, bottom: 6pt),
      stroke: (left: 2.5pt + rgb("#3b6978")),
      fill: rgb("#f7fafc"),
      it.body,
    )
  }

  // Title Page
  page(header: none, footer: none)[
    #v(28%)
    #align(left)[
      #text(size: 10pt, fill: rgb("#3b6978"), weight: "semibold")[BOOKFORGE 中文出版译本]
      #v(0.8em)
      #text(
        font: (serif_font, cjk_font, "Microsoft YaHei"),
        size: 26pt,
        weight: "bold",
        fill: rgb("#162447"),
      )[#title]
      #if subtitle != "" [
        #v(0.6em)
        #text(size: 13pt, fill: luma(90))[#subtitle]
      ]
      #v(1.4em)
      #line(length: 40%, stroke: 1.5pt + rgb("#1f4068"))
      #v(1.0em)
      #if author != "" [
        #text(size: 12pt, fill: luma(60))[著：#author]
      ]
    ]
    #v(1fr)
    #text(size: 8.5pt, fill: luma(130))[由 BookForge 确定性排版管线编译生成（Typst Reflow Edition）]
  ]

  body
}
