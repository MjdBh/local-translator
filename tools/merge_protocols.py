"""Merge the NotebookLM slide decks and reports of every chapter into two professional Persian files.

    .venv/bin/python tools/merge_protocols.py protociols

Input : books/<book>/06_protocols/notebooklm/NN_slides.pdf and NN_report.md (from tools/nlm_protocols.py)
Output: books/<book>/06_protocols/final/
          protocols_slides.pdf  cover + contents + a divider per chapter + all slides, with bookmarks
          protocols_report.pdf  book-style report: cover, contents with page numbers, one chapter each
          protocols_report.md   the same report as one Markdown file
Chapters that have no file yet are listed and skipped.
"""
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import markdown
from pypdf import PdfReader, PdfWriter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bookfa.book import Book  # noqa: E402
from bookfa.config import CONFIG  # noqa: E402
from bookfa.style_fix import fix_dashes  # noqa: E402
from bookfa import lint  # noqa: E402

FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
FONTS = (ROOT / "fonts").as_uri()
ACCENT, INK, RULE, GOLD = "#2b4a6f", "#1a1a1a", "#c9ced6", "#c9a227"


def fa(n):
    return str(n).translate(FA)


def chrome(html_file, pdf_file):
    exe = CONFIG["chrome"]
    if not Path(exe).exists():
        exe = shutil.which("google-chrome") or shutil.which("chromium") or exe
    Path(pdf_file).unlink(missing_ok=True)
    for extra in ([], ["--no-sandbox", "--disable-crash-reporter"]):
        with tempfile.TemporaryDirectory() as prof:
            subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-first-run", *extra,
                            f"--user-data-dir={prof}", "--no-pdf-header-footer", "--generate-pdf-document-outline",
                            "--virtual-time-budget=30000", f"--print-to-pdf={pdf_file}", Path(html_file).as_uri()],
                           capture_output=True, timeout=900)
        if Path(pdf_file).exists():
            return
    raise RuntimeError("Chrome could not print the PDF")


FONT_CSS = "".join(f"@font-face {{ font-family: V; src: url('{FONTS}/Vazirmatn-{n}.ttf'); font-weight: {w}; }}"
                   for n, w in (("Light", 300), ("Regular", 400), ("Medium", 500), ("Bold", 700), ("Black", 900)))


def chapters(book):
    src = book.root / "06_protocols"
    out = []
    for f in sorted(src.glob("[0-9][0-9].md")):
        lines = f.read_text(encoding="utf-8").splitlines()
        head = lines[0].lstrip("# ").strip()
        m = re.match(r"^(فصل\s+\S+)\s*:\s*(.+)$", head)
        label, title = (m.group(1), m.group(2)) if m else ("", head)
        protos = [re.sub(r"^##\s+پروتکل\s+\S+:\s*", "", l).strip() for l in lines if l.startswith("## پروتکل")]
        out.append({"id": f.stem, "label": label, "title": title, "protocols": protos,
                    "slides": src / "notebooklm" / f"{f.stem}_slides.pdf",
                    "report": src / "notebooklm" / f"{f.stem}_report.md"})
    return out


# ------------------------------------------------------------------ slides

def slides(book, chs, out_dir, meta):
    have = [c for c in chs if c["slides"].exists()]
    if not have:
        return None, [c["id"] for c in chs]
    r0 = PdfReader(str(have[0]["slides"]))
    w, h = float(r0.pages[0].mediabox.width), float(r0.pages[0].mediabox.height)
    title = meta.get("title_fa") or meta["title"]
    author = meta.get("author_fa") or ""

    toc = "".join(f'<li><span class="n">{fa(i)}</span><span class="t">{html.escape(c["title"])}</span>'
                  f'<span class="k">{fa(len(c["protocols"]))} پروتکل</span></li>' for i, c in enumerate(have, 1))
    pages = [f'''<section class="cover"><div class="band"></div><div class="in">
      <div class="kick">خلاصهٔ اجرایی</div><h1>{html.escape(title)}</h1>
      <div class="sub">همهٔ پروتکل‌های کتاب، فصل به فصل<br>فقط آنچه باید انجام دهید</div>
      <div class="rule"></div><div class="a">{html.escape(author)}</div></div></section>''',
             f'<section class="toc"><h2>فهرست فصل‌ها</h2><ol>{toc}</ol></section>']
    for i, c in enumerate(have, 1):
        items = "".join(f"<li>{html.escape(p)}</li>" for p in c["protocols"])
        pages.append(f'''<section class="div"><div class="side"><div class="num">{fa(i)}</div>
          <div class="lbl">{html.escape(c["label"] or "فصل " + fa(i))}</div></div>
          <div class="main"><h2>{html.escape(c["title"])}</h2><ol class="pl">{items}</ol></div></section>''')
    css = f"""{FONT_CSS}
    @page {{ size: {w}pt {h}pt; margin: 0; }}
    html {{ direction: rtl; }} body {{ margin: 0; font-family: V; color: {INK}; }}
    section {{ width: {w}pt; height: calc({h}pt - 0.5pt); box-sizing: border-box; overflow: hidden; position: relative; }}
    section + section {{ break-before: page; }}
    .cover {{ background: {ACCENT}; color: #f6f1e7; display: flex; align-items: center; }}
    .cover .band {{ position: absolute; inset-inline-end: 0; top: 0; bottom: 0; width: 36%; background: #233d5c; }}
    .cover .in {{ position: relative; padding: 0 8%; width: 62%; }}
    .cover .kick {{ font-size: 26pt; font-weight: 500; color: {GOLD}; }}
    .cover h1 {{ font-size: 54pt; font-weight: 900; line-height: 1.35; margin: 14pt 0; }}
    .cover .sub {{ font-size: 22pt; font-weight: 300; line-height: 1.7; }}
    .cover .rule {{ width: 120pt; height: 3pt; background: {GOLD}; margin: 30pt 0 18pt; }}
    .cover .a {{ font-size: 18pt; font-weight: 300; }}
    .toc {{ padding: 60pt 90pt; }}
    .toc h2 {{ font-size: 34pt; font-weight: 900; color: {ACCENT}; margin: 0 0 34pt; padding-bottom: 14pt; border-bottom: 2pt solid {RULE}; }}
    .toc ol {{ list-style: none; margin: 0; padding: 0; columns: 2; column-gap: 50pt; }}
    .toc li {{ display: flex; align-items: center; gap: 16pt; font-size: 20pt; margin: 0 0 22pt; break-inside: avoid; }}
    .toc .n {{ flex: 0 0 auto; width: 46pt; height: 46pt; border-radius: 8pt; background: {ACCENT}; color: #fff;
               display: flex; align-items: center; justify-content: center; font-weight: 900; }}
    .toc .t {{ flex: 1; font-weight: 700; }} .toc .k {{ font-size: 14pt; color: #667; }}
    .div {{ display: flex; }}
    .div .side {{ width: 32%; background: {ACCENT}; color: #fff; display: flex; flex-direction: column;
                 align-items: center; justify-content: center; }}
    .div .num {{ font-size: 150pt; font-weight: 900; line-height: 1; color: {GOLD}; }}
    .div .lbl {{ font-size: 26pt; font-weight: 500; margin-top: 12pt; }}
    .div .main {{ flex: 1; padding: 60pt 70pt; }}
    .div h2 {{ font-size: 40pt; font-weight: 900; color: {ACCENT}; margin: 0 0 26pt; line-height: 1.35; }}
    .div .pl {{ list-style-type: persian; margin: 0; padding-inline-start: 28pt; font-size: 17pt; line-height: 1.75; columns: 2; column-gap: 36pt; }}
    .div .pl li {{ break-inside: avoid; margin-bottom: 4pt; }}
    """
    tmp = out_dir / "work"
    tmp.mkdir(exist_ok=True)
    hf, pf = tmp / "slide_pages.html", tmp / "slide_pages.pdf"
    hf.write_text(f'<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><style>{css}</style></head>'
                  f'<body>{"".join(pages)}</body></html>', encoding="utf-8")
    chrome(hf, pf)
    made = PdfReader(str(pf))
    wr = PdfWriter()
    wr.add_page(made.pages[0])
    wr.add_page(made.pages[1])
    wr.add_outline_item(title="جلد", page_number=0)
    wr.add_outline_item(title="فهرست فصل‌ها", page_number=1)
    for i, c in enumerate(have):
        start = len(wr.pages)
        wr.add_page(made.pages[2 + i])
        for p in PdfReader(str(c["slides"])).pages:
            wr.add_page(p)
        wr.add_outline_item(title=f'{c["label"] or "فصل " + fa(i + 1)}: {c["title"]}', page_number=start)
    wr.add_metadata({"/Title": f"{title}: اسلایدهای پروتکل‌ها", "/Author": author})
    dst = out_dir / "protocols_slides.pdf"
    with open(dst, "wb") as fh:
        wr.write(fh)
    return dst, [c["id"] for c in chs if not c["slides"].exists()]


# ------------------------------------------------------------------ report

def _clean_md(text, chapter_title):
    text = re.sub(r"\[\d+(?:[,،\s\-–]+\d+)*\]", "", text)            # NotebookLM source markers [1], [2, 3]
    text = re.sub(r"\[[۰-۹]+(?:[,،\s\-–]+[۰-۹]+)*\]", "", text)
    lines = text.strip().splitlines()
    if lines and lines[0].startswith("# "):                         # its own title: the chapter head replaces it
        lines = lines[1:]
    out = []
    for l in lines:
        if l.startswith("#"):
            l = "#" + l  # shift levels down: chapter = h1
        out.append(fix_dashes(l)[0] if l.strip() else l)
    return "\n".join(out).strip()


def report(book, chs, out_dir, meta):
    have = [c for c in chs if c["report"].exists()]
    missing = [c["id"] for c in chs if not c["report"].exists()]
    if not have:
        return None, None, missing
    title = meta.get("title_fa") or meta["title"]
    author = meta.get("author_fa") or ""
    md_all, body, toc = [f"# {title}: خلاصهٔ اجرایی پروتکل‌ها", ""], [], []
    for i, c in enumerate(have, 1):
        text = _clean_md(c["report"].read_text(encoding="utf-8"), c["title"])
        md_all += [f"# {c['label'] or 'فصل ' + fa(i)}: {c['title']}", "", text, ""]
        inner = markdown.markdown(text, extensions=["tables", "sane_lists"])
        # Persian digits and punctuation in the text, never inside tags
        inner = "".join(part if part.startswith("<") else lint.fix(part)
                        for part in re.split(r"(<[^>]+>)", inner))
        cid = f"ch{c['id']}"
        toc.append(f'<li><a href="#{cid}"><span class="n">{fa(i)}</span><span class="t">{html.escape(c["title"])}</span>'
                   f'</a><span class="dots"></span><span class="pg" data-for="{cid}">۰۰</span></li>')
        body.append(f'<section class="chapter" id="{cid}"><div class="head"><div class="lbl">'
                    f'{html.escape(c["label"] or "فصل " + fa(i))}</div><h1>{html.escape(c["title"])}</h1></div>'
                    f'<div class="body">{inner}</div></section>')
    (out_dir / "protocols_report.md").write_text("\n".join(md_all), encoding="utf-8")
    css = f"""{FONT_CSS}
    @page {{ size: 170mm 240mm; margin: 22mm 18mm 24mm; @bottom-center {{ content: counter(page, persian); font-family: V;
             font-size: 9pt; color: #666; }} }}
    @page cover {{ margin: 0; @bottom-center {{ content: none; }} }}
    html {{ direction: rtl; }} body {{ margin: 0; font-family: V; font-size: 11pt; line-height: 1.85; color: {INK};
          text-align: justify; }}
    .cover {{ page: cover; width: 170mm; height: calc(240mm - 0.3mm); background: {ACCENT}; color: #f6f1e7;
             display: flex; flex-direction: column; justify-content: center; padding: 0 22mm; box-sizing: border-box; }}
    .cover .kick {{ color: {GOLD}; font-size: 15pt; font-weight: 500; }}
    .cover h1 {{ font-size: 30pt; font-weight: 900; line-height: 1.45; margin: 6mm 0; }}
    .cover .sub {{ font-size: 13pt; font-weight: 300; line-height: 1.8; }}
    .cover .rule {{ width: 34mm; height: 1.6pt; background: {GOLD}; margin: 12mm 0 6mm; }}
    .toc {{ break-before: page; }}
    .toc h2 {{ font-size: 20pt; font-weight: 900; color: {ACCENT}; margin: 0 0 8mm; background: none; padding: 0 0 4mm;
              border-bottom: 0.8pt solid {RULE}; border-radius: 0; }}
    .toc ol {{ list-style: none; padding: 0; margin: 0; }}
    .toc li {{ display: flex; align-items: baseline; margin: 0 0 4mm; font-size: 12pt; }}
    .toc a {{ color: inherit; text-decoration: none; display: flex; gap: 3mm; }}
    .toc .n {{ color: {ACCENT}; font-weight: 900; min-width: 7mm; }} .toc .t {{ font-weight: 700; }}
    .toc .dots {{ flex: 1; border-bottom: 1px dotted #999; margin: 0 2mm; }}
    .chapter {{ break-before: page; }}
    .chapter .head {{ padding: 6mm 0 5mm; margin-bottom: 7mm; border-bottom: 0.8pt solid {RULE}; }}
    .chapter .lbl {{ color: {ACCENT}; font-size: 14pt; font-weight: 700; }}
    .chapter h1 {{ font-size: 22pt; font-weight: 900; margin: 2mm 0 0; line-height: 1.45; }}
    h2 {{ font-size: 14pt; font-weight: 900; color: #fff; background: {ACCENT}; padding: 2mm 4mm; margin: 8mm 0 4mm;
          break-after: avoid; border-radius: 1mm; }}
    h3 {{ font-size: 12pt; font-weight: 900; color: {ACCENT}; margin: 6mm 0 2mm; break-after: avoid; }}
    h4 {{ font-size: 11pt; font-weight: 700; margin: 4mm 0 1mm; break-after: avoid; }}
    p {{ margin: 0 0 2.5mm; orphans: 2; widows: 2; }}
    ol, ul {{ margin: 1mm 0 4mm; padding-inline-start: 7mm; }}
    li {{ margin: 0 0 1.6mm; break-inside: avoid; }}
    ol li::marker {{ color: {ACCENT}; font-weight: 900; }}
    ul li::marker {{ color: {ACCENT}; }}
    strong {{ font-weight: 700; }}
    table {{ width: 100%; border-collapse: collapse; margin: 4mm 0 6mm; font-size: 9.5pt; line-height: 1.6;
             break-inside: auto; }}
    thead {{ display: table-header-group; }}
    th {{ background: {ACCENT}; color: #fff; font-weight: 700; padding: 2mm; text-align: right; }}
    td {{ padding: 1.8mm 2mm; border-bottom: 0.5pt solid {RULE}; vertical-align: top; text-align: right; }}
    tr {{ break-inside: avoid; }} tbody tr:nth-child(even) td {{ background: #f3f5f8; }}
    blockquote {{ margin: 3mm 0; padding: 2mm 4mm; background: #eef0f3; border-inline-start: 2pt solid {ACCENT}; }}
    ol {{ list-style-type: persian; }}
    section.toc h2 {{ background: none; color: {ACCENT}; padding: 0 0 4mm; border-radius: 0; }}
    """
    cover = (f'<section class="cover"><div class="kick">خلاصهٔ اجرایی</div><h1>{html.escape(title)}</h1>'
             f'<div class="sub">همهٔ پروتکل‌های کتاب، فصل به فصل<br>فقط آنچه باید انجام دهید</div>'
             f'<div class="rule"></div><div class="sub">{html.escape(author)}</div></section>')
    doc = lambda pg: (f'<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><title>{html.escape(title)}'
                      f'</title><style>{css}</style></head><body>{cover}<section class="toc"><h2>فهرست</h2><ol>'
                      + "".join(re.sub(r'data-for="(ch\d+)">۰۰', lambda m: f'data-for="{m.group(1)}">{pg.get(m.group(1), "۰۰")}', t)
                                for t in toc)
                      + "</ol></section>" + "".join(body) + "</body></html>")
    tmp = out_dir / "work"
    tmp.mkdir(exist_ok=True)
    hf, pf = tmp / "report.html", out_dir / "protocols_report.pdf"
    hf.write_text(doc({}), encoding="utf-8")
    chrome(hf, pf)
    # page numbers for the contents: find each chapter's first page by its bookmark (cover has no number)
    r = PdfReader(str(pf))
    pages = {}
    titles = {c["title"]: f"ch{c['id']}" for c in have}
    norm = lambda s: "".join(sorted(re.sub(r"[\s\u200c]", "", s)))
    for item in r.outline:
        if isinstance(item, list):
            continue
        for t, cid in titles.items():
            if norm(item.title) == norm(t) and cid not in pages:
                pages[cid] = fa(r.get_destination_page_number(item) + 1)  # same number as the page footer
    hf.write_text(doc(pages), encoding="utf-8")
    chrome(hf, pf)
    return pf, out_dir / "protocols_report.md", missing


def main(name="protociols"):
    book = Book(ROOT / "books" / name)
    meta = book.meta()
    chs = chapters(book)
    out = book.root / "06_protocols" / "final"
    out.mkdir(exist_ok=True)
    s, s_miss = slides(book, chs, out, meta)
    r, md, r_miss = report(book, chs, out, meta)
    if s:
        print(f"  slides : {len(PdfReader(str(s)).pages)} pages -> {s}")
    if r:
        print(f"  report : {len(PdfReader(str(r)).pages)} pages -> {r}")
        print(f"           {md}")
    if s_miss:
        print(f"  no slide deck yet for chapters: {', '.join(s_miss)}")
    if r_miss:
        print(f"  no report yet for chapters: {', '.join(r_miss)}")
    shutil.rmtree(out / "work", ignore_errors=True)


if __name__ == "__main__":
    main(*sys.argv[1:2])
