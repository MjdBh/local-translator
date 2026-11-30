"""Agent 5 - Typesetter: edited Persian chapters -> print-ready RTL PDF (HTML + headless Chrome)."""
import html
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from pypdf import PdfReader

from ..book import read_paras
from ..config import CONFIG, ROOT
from ..persian import FA_DIGITS

ORD = ["اول", "دوم", "سوم", "چهارم", "پنجم", "ششم", "هفتم", "هشتم", "نهم", "دهم", "یازدهم",
       "دوازدهم", "سیزدهم", "چهاردهم", "پانزدهم", "شانزدهم", "هفدهم", "هجدهم", "نوزدهم", "بیستم"]


def fa_num(n):
    return str(n).translate(FA_DIGITS)


def ordinal(n):
    return ORD[n - 1] if 0 < n <= len(ORD) else fa_num(n)


def inline(t):
    t = html.escape(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<!\*)\*(?!\s)(.+?)\*", r"<em>\1</em>", t)
    return t


CSS = """
@font-face {{ font-family: V; src: url('{fonts}/Vazirmatn-Regular.ttf'); font-weight: 400; }}
@font-face {{ font-family: V; src: url('{fonts}/Vazirmatn-Light.ttf'); font-weight: 300; }}
@font-face {{ font-family: V; src: url('{fonts}/Vazirmatn-Bold.ttf'); font-weight: 700; }}
@page {{ size: {w} {h}; margin: {margin};
  @bottom-center {{ content: counter(page, persian); font-family: V; font-size: 9pt; color: #555; }} }}
@page cover {{ margin: 0; @bottom-center {{ content: none; }} }}
@page front {{ @bottom-center {{ content: none; }} }}
* {{ box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
html {{ direction: rtl; }}
body {{ margin: 0; font-family: V, sans-serif; font-size: {fs}; line-height: {lh}; color: #1b1b1b;
  text-align: justify; text-justify: inter-word; hyphens: none; }}
.cover {{ page: cover; width: {w}; height: {h}; background: #14213d; color: #f4efe6; display: flex;
  flex-direction: column; justify-content: center; align-items: center; text-align: center; padding: 2.5cm 1.8cm; }}
.cover .t {{ font-size: 26pt; font-weight: 700; line-height: 1.5; }}
.cover .rule {{ width: 3cm; height: 2px; background: #c9a227; margin: 1.1cm auto; }}
.cover .a {{ font-size: 14pt; font-weight: 300; }}
.cover .tr {{ font-size: 10.5pt; font-weight: 300; margin-top: 2.2cm; opacity: .85; }}
.front {{ page: front; break-before: page; }}
.title-page {{ text-align: center; padding-top: 30%; }}
.title-page .t {{ font-size: 20pt; font-weight: 700; }}
.title-page .en {{ direction: ltr; font-size: 10pt; color: #666; margin-top: .4cm; }}
.title-page .a {{ font-size: 12pt; margin-top: 1.4cm; }}
.title-page .tr {{ font-size: 10.5pt; margin-top: .4cm; color: #444; }}
.toc h2 {{ font-size: 15pt; text-align: center; margin: 1cm 0 .8cm; }}
.toc ol {{ list-style: none; padding: 0; margin: 0; }}
.toc li {{ display: flex; align-items: baseline; margin: .22cm 0; text-align: right; }}
.toc li .n {{ color: #8a6d1a; min-width: 1.6cm; font-size: 9.5pt; }}
.toc li .dots {{ flex: 1; border-bottom: 1px dotted #aaa; margin: 0 .2cm; }}
.toc a {{ color: inherit; text-decoration: none; }}
.chapter {{ break-before: page; position: relative; }}
.chapter-head {{ text-align: center; padding: 22% 0 1.1cm; }}
.chapter-head .n {{ font-size: 10.5pt; color: #8a6d1a; letter-spacing: .05em; }}
.chapter-head h1 {{ font-size: 19pt; font-weight: 700; line-height: 1.6; margin: .25cm 0 0; }}
.chapter-head .rule {{ width: 1.6cm; height: 1.5px; background: #c9a227; margin: .6cm auto 0; }}
p {{ margin: 0; text-indent: 1.3em; orphans: 2; widows: 2; }}
.chapter-head + p, h2 + p, h3 + p {{ text-indent: 0; }}
h2 {{ font-size: 13pt; margin: .7cm 0 .25cm; break-after: avoid; }}
h3 {{ font-size: 11.5pt; margin: .5cm 0 .2cm; break-after: avoid; }}
blockquote {{ margin: .3cm 1cm; color: #333; font-weight: 300; }}
.marker {{ position: absolute; top: 0; left: 0; font-size: 2px; color: #fff; direction: ltr; }}
"""


def build_html(book, pages=None, markers=True):
    meta, cfg = book.meta(), CONFIG["page"]
    fonts = (ROOT / "fonts").as_uri()
    title_fa = meta.get("title_fa") or meta["title"]
    author_fa = meta.get("author_fa") or meta.get("author", "")
    tr = meta.get("translator_fa", "")
    body, toc = [], []
    chapters = book.chapters()
    for idx, ch in enumerate(chapters, 1):
        f = book.fa_edited(ch) if book.fa_edited(ch).exists() else book.fa_draft(ch)
        if not f.exists():
            continue
        paras = read_paras(f)
        title = ch["title"]
        if paras and paras[0].startswith("# "):
            title = paras.pop(0)[2:].strip()
        # "فصل اول: نگهبان" -> "نگهبان" (the chapter number is printed above the title)
        title = re.sub(r"^(فصل|بخش)\s+[^\s:：.\-–—]+\s*[:：.\-–—]\s*", "", title).strip() or title
        pg = fa_num(pages[ch["id"]]) if pages and ch["id"] in pages else ""
        toc.append(f'<li><span class="n">فصل {ordinal(idx)}</span><a href="#c{ch["id"]}">{inline(title)}</a>'
                   f'<span class="dots"></span><span>{pg}</span></li>')
        out = [f'<section class="chapter" id="c{ch["id"]}">']
        if markers:
            out.append(f'<span class="marker">QQCH{ch["id"]}QQ</span>')
        out.append(f'<div class="chapter-head"><div class="n">فصل {ordinal(idx)}</div>'
                   f'<h1>{inline(title)}</h1><div class="rule"></div></div>')
        for p in paras:
            if p.startswith("### "):
                out.append(f"<h3>{inline(p[4:])}</h3>")
            elif p.startswith("#"):
                out.append(f"<h2>{inline(p.lstrip('#').strip())}</h2>")
            elif p.startswith("> "):
                out.append(f"<blockquote>{inline(p[2:])}</blockquote>")
            else:
                out.append(f"<p>{inline(p)}</p>")
        out.append("</section>")
        body.append("\n".join(out))
    css = CSS.format(fonts=fonts, w=cfg["width"], h=cfg["height"], margin=cfg["margin"],
                     fs=cfg["font_size"], lh=cfg["line_height"])
    tr_line = f'<div class="tr">ترجمهٔ {inline(tr)}</div>' if tr else ""
    return f"""<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8">
<title>{inline(title_fa)}</title><style>{css}</style></head><body>
<div class="cover"><div class="t">{inline(title_fa)}</div><div class="rule"></div>
<div class="a">{inline(author_fa)}</div>{tr_line}</div>
<div class="front title-page"><div class="t">{inline(title_fa)}</div>
<div class="en">{inline(meta['title'])}</div><div class="a">{inline(author_fa)}</div>{tr_line}</div>
<div class="front toc"><h2>فهرست</h2><ol>{''.join(toc)}</ol></div>
{''.join(body)}
</body></html>"""


def _print(html_file, pdf_file):
    chrome = CONFIG["chrome"]
    if not Path(chrome).exists():
        chrome = shutil.which("google-chrome") or shutil.which("chromium") or chrome
    Path(pdf_file).unlink(missing_ok=True)
    # 2nd try without Chrome's own sandbox: needed when this runs inside another sandbox.
    # Safe here: the page is our own local HTML with all text escaped.
    for extra in ([], ["--no-sandbox", "--disable-crash-reporter"]):
        with tempfile.TemporaryDirectory() as prof:
            subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-first-run", *extra,
                            f"--user-data-dir={prof}", "--no-pdf-header-footer",
                            "--generate-pdf-document-outline", "--virtual-time-budget=20000",
                            f"--print-to-pdf={pdf_file}", html_file.as_uri()],
                           capture_output=True, timeout=600)
        if Path(pdf_file).exists():
            return
    raise RuntimeError("Chrome could not print the PDF")


def run(book, **_):
    out = book.dir("typeset")
    html_f, pdf_f = out / "book.html", out / f"{book.root.name}.fa.pdf"
    # pass 1: find on which page each chapter starts
    html_f.write_text(build_html(book), encoding="utf-8")
    _print(html_f, pdf_f)
    pages = {}
    for i, page in enumerate(PdfReader(str(pdf_f)).pages, 1):
        for cid in re.findall(r"QQCH(\d+)QQ", page.extract_text() or ""):
            pages.setdefault(cid, i)
    # pass 2: same layout, page numbers in the table of contents
    html_f.write_text(build_html(book, pages, markers=False), encoding="utf-8")
    _print(html_f, pdf_f)
    n = len(PdfReader(str(pdf_f)).pages)
    print(f"  typeset: {n} pages -> {pdf_f}")
    return pdf_f
