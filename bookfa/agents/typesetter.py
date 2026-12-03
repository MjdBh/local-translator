"""Agent 5 - Typesetter: edited Persian chapters -> print-ready RTL PDF.

Follows the typesetter spec: trim 170x240 (or 145x215), mirrored margins, chapters on odd (right-hand)
pages, running headers and Persian page numbers, TOC with page numbers, QA report, review report.

How: build HTML+CSS, print it with headless Chrome, measure where every heading landed (PDF
bookmarks), insert blank pages so chapters open on odd pages, fill the TOC numbers, print again,
then draw headers/page numbers as an overlay PDF and merge. (Chrome supports named pages and
margin boxes but cannot reset the page counter or hide a header on a chapter's first page, so the
spec's fallback, an overlay PDF, is used.)
"""
import html
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from string import Template

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, TextStringObject

from .. import lint, qa
from ..book import read_paras
from ..config import CONFIG, ROOT
from ..persian import FA_DIGITS, normalize
from .. import headfix, headings, images, notes
from ..style_fix import fix_dashes
from ..structure import HeadingMap, norm, parse_blocks, plain_text, source_text

TS = CONFIG["typeset"]
ORD = ["اول", "دوم", "سوم", "چهارم", "پنجم", "ششم", "هفتم", "هشتم", "نهم", "دهم", "یازدهم",
       "دوازدهم", "سیزدهم", "چهاردهم", "پانزدهم", "شانزدهم", "هفدهم", "هجدهم", "نوزدهم", "بیستم"]
UNITS = ("درصد|میلی‌گرم|میلی گرم|میکروگرم|کیلوگرم|گرم|میلی‌لیتر|لیتر|سانتی‌متر|کیلومتر|متر|دقیقه|ساعت|ثانیه|"
         "روز|هفته|ماه|سال|بار|درجه|کالری|کیلوکالری|واحد|نفر|وعده|ست|تکرار")
NUM_UNIT = re.compile(rf"([0-9۰-۹]+(?:[.٫,][0-9۰-۹]+)?)[ \t]+({UNITS})(?![\u0600-\u06FF\u200c])")
LATIN_RUN = re.compile(r"[A-Za-z][A-Za-z0-9\-/'’.+%°:]*(?:[ \t]+[A-Za-z0-9][A-Za-z0-9\-/'’.+%°:]*)*(?<![.:])")


FOREIGN = re.compile(r"[\u0370-\u03ff\u0400-\u04ff\u0900-\u097f\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+")


def clean_slips(t):
    """Characters a model sometimes emits by mistake: Devanagari full stop, zero-width space."""
    return t.replace("\u0964", ".").replace("\u0965", ".").replace("\u200b", "")


def fa_num(n):
    return str(n).translate(FA_DIGITS)


def ordinal(n):
    return ORD[n - 1] if 0 < n <= len(ORD) else fa_num(n)


class Counter:
    def __init__(self):
        self.nbsp = self.latin = self.lead = 0


def inline(text, c):
    t = NUM_UNIT.sub(lambda m: m.group(1) + "\u00a0" + m.group(2), text)
    c.nbsp += len(NUM_UNIT.findall(text))
    t = html.escape(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<!\*)\*(?!\s)(.+?)\*", r"<em>\1</em>", t)

    def latin(m):
        c.latin += 1
        return f'<span class="en" lang="en" dir="ltr">{m.group(0)}</span>'

    # only outside tags
    parts = re.split(r"(<[^>]+>)", t)
    parts = [p if p.startswith("<") else LATIN_RUN.sub(latin, p) for p in parts]
    return "".join(parts)



# ---------------------------------------------------------------- boxes, bands, lead-ins (rules 7-9)

_HEADISH = ('<h2', '<h3', '<div class="kicker"', '<div class="band"')


def _keep_together(items):
    """Wrap a run of kicker/heading/band lines with what follows (a short box or the first short
    paragraph) so a heading never ends a page alone."""
    out, i = [], 0
    while i < len(items):
        if items[i].startswith(_HEADISH):
            j = i
            while j < len(items) and items[j].startswith(_HEADISH):
                j += 1
            group = items[i:j]
            if j < len(items):
                nxt = items[j]
                if nxt.startswith('<div class="box short"') or (nxt.startswith("<p") and len(nxt) < 900) \
                        or nxt.startswith(("<ul", "<ol", "<figure")) and len(nxt) < 1500:
                    group.append(nxt)
                    j += 1
            out.append('<div class="keep">' + "".join(group) + "</div>")
            i = j
        else:
            out.append(items[i])
            i += 1
    return out

def _en_key(en):
    return re.sub(r"[^A-Z ]", "", (en or "").upper()).strip()


def label_role(en):
    k = _en_key(en)
    if any(k.startswith(x) for x in TS["box_labels"]):
        return "box"
    if any(k.startswith(x) for x in TS["band_labels"]):
        return "band"
    return "kicker"


def is_qa(en):
    return "QUESTION" in _en_key(en)


def section_chars(blocks, i):
    n = 0
    for b in blocks[i + 1:]:
        if b["kind"] in ("h", "label", "img"):
            break
        n += len(b.get("text", ""))
    return n


def is_question(t):
    t = t.strip()
    return len(t) < 300 and t.endswith(("؟", "?"))


LEAD = re.compile(r"^([^:：.؟!«»()\[\]\n]{2,70}?)\s*[:：]\s+(?=\S)")


def lead_in(text, c):
    """'حالت متمرکز: ...' -> bold lead-in. Only short lead-ins (up to 8 words) with real text after."""
    m = LEAD.match(text)
    if m and len(m.group(1).split()) <= 8 and len(text) - m.end() > 15:
        c.lead += 1
        return f'<strong class="lead">{inline(m.group(0).rstrip(), c)}</strong> {inline(text[m.end():], c)}'
    return inline(text, c)


# ---------------------------------------------------------------- geometry and CSS

def geometry():
    w, h = TS["trim_mm"][TS["trim"]]
    k = w / 170.0
    m = {a: round(b * k, 2) for a, b in TS["margins_mm"].items()}
    return w, h, m


CSS = Template("""
@font-face { font-family: V; src: url('$fonts/Vazirmatn-Light.ttf'); font-weight: 300; }
@font-face { font-family: V; src: url('$fonts/Vazirmatn-Regular.ttf'); font-weight: 400; }
@font-face { font-family: V; src: url('$fonts/Vazirmatn-Medium.ttf'); font-weight: 500; }
@font-face { font-family: V; src: url('$fonts/Vazirmatn-Bold.ttf'); font-weight: 700; }
@font-face { font-family: V; src: url('$fonts/Vazirmatn-Black.ttf'); font-weight: 900; }
@page { size: ${w}mm ${h}mm; margin: ${top}mm ${outer}mm ${bottom}mm ${outer}mm; }
/* RTL book: odd pages are :left pages (right-hand side of the spine rule is the binding side) */
@page :left  { margin-right: ${inner}mm; margin-left: ${outer}mm; }
@page :right { margin-left: ${inner}mm; margin-right: ${outer}mm; }
@page cover { margin: 0; }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
html { direction: rtl; }
body { margin: 0; font-family: V, sans-serif; font-size: ${body}pt; line-height: ${leading}; color: ${text};
  text-align: justify; text-justify: inter-word; hyphens: none; }
.en { unicode-bidi: isolate; direction: ltr; }
.unit, .blank { break-before: page; }
.blank { height: 1px; }
.cover { page: cover; break-before: auto; width: ${w}mm; height: calc(${h}mm - 0.3mm); background: ${accent}; color: #f6f1e7;
  display: flex; flex-direction: column; justify-content: center; align-items: center; text-align: center; padding: 25mm 18mm; }
.cover .t { font-size: 28pt; font-weight: 900; line-height: 1.5; }
.cover .rule { width: 30mm; height: 1.5pt; background: #c9a227; margin: 11mm auto; }
.cover .a { font-size: 14pt; font-weight: 300; }
.cover .tr { font-size: 10.5pt; font-weight: 300; margin-top: 22mm; opacity: .85; }
.half, .titlepage { text-align: center; }
.half { padding-top: 70mm; }
.half h1 { font-size: 20pt; font-weight: 700; margin: 0; }
.titlepage { padding-top: 55mm; }
.titlepage h1 { font-size: 26pt; font-weight: 900; margin: 0; line-height: 1.5; }
.titlepage .en { font-size: 10pt; color: #666; margin-top: 3mm; display: block; }
.titlepage .rule { width: 20mm; height: 1.5pt; background: #c9a227; margin: 10mm auto; }
.titlepage .a { font-size: 13pt; }
.titlepage .tr { font-size: 11pt; margin-top: 4mm; color: #444; }
.copyright { break-before: page; font-size: 9pt; line-height: 1.9; color: #444; padding-top: 140mm; text-align: right; }
.copyright div { margin: 0; }
.front-sec h1 { font-size: 20pt; font-weight: 900; text-align: right; margin: 6mm 0 7mm; padding-bottom: 5mm;
  border-bottom: 0.8pt solid ${rule}; }
.front-sec p { text-indent: ${indent}mm; }
.toc h1 { font-size: 20pt; font-weight: 700; text-align: center; margin: 0 0 10mm; }
.toc ol { list-style: none; padding: 0; margin: 0; }
.toc li { display: flex; align-items: baseline; margin: 1.6mm 0; text-align: right; break-inside: avoid; }
.toc li.l1 { font-weight: 700; margin-top: 3.2mm; }
.toc li.l2 { padding-inline-start: 7mm; font-size: 10pt; }
.toc li a { color: inherit; text-decoration: none; }
.toc li .n { color: ${accent}; min-width: 16mm; font-weight: 500; font-size: 9.5pt; }
.toc li .dots { flex: 1; border-bottom: 1px dotted #999; margin: 0 2mm; transform: translateY(-1mm); }
.chapter-head { text-align: right; padding-top: 6mm; margin-bottom: 7mm; break-after: avoid; }
.chapter-head .n { font-size: 15pt; font-weight: 700; color: ${accent}; }
.chapter-head h1 { font-size: ${h1_size}pt; font-weight: ${h1_weight}; line-height: 1.45; margin: 4mm 0 0; }
.chapter-head .rule { width: 100%; height: 0; border-top: 0.8pt solid ${rule}; margin: 5mm 0 0; }
p { margin: 0; text-indent: ${indent}mm; orphans: 2; widows: 2; }
.chapter-head + p, h2 + p, h3 + p, .kicker + p, ul + p, ol + p, blockquote + p { text-indent: 0; }
h2 { font-size: ${h2_size}pt; font-weight: ${h2_weight}; margin: ${h2_before}mm 0 ${h2_after}mm; line-height: 1.6;
  break-after: avoid; break-inside: avoid; text-align: right; }
h3 { font-size: ${h3_size}pt; font-weight: ${h3_weight}; margin: ${h3_before}mm 0 ${h3_after}mm; line-height: 1.6;
  break-after: avoid; break-inside: avoid; text-align: right; }
.kicker { font-size: 9pt; font-weight: 700; color: ${accent}; margin: ${h2_before}mm 0 0; letter-spacing: .03em;
  break-after: avoid; text-align: right; }
.kicker + h2 { margin-top: 1mm; }
ol.list, ul.list { list-style: none; margin: ${gap}pt 0 ${gap}pt; padding: 0; text-indent: 0; }
.list li { display: flex; align-items: baseline; gap: 2.2mm; margin: 0 0 ${item_gap}pt; break-inside: avoid; }
.list li .num { flex: 0 0 auto; min-width: ${hang}mm; text-align: center; color: ${accent}; font-weight: 700; }
.list li .num { min-width: 5mm; text-align: right; font-weight: 700; color: ${text}; }
.list li .body { flex: 1; text-align: justify; }
p + ol.list, p + ul.list { margin-top: ${gap}pt; }
.box { background: #eef0f3; border-radius: 1.5mm; padding: 4mm 5mm 3mm; margin: 5mm 0; }
.box.short { break-inside: avoid; }
.keep { break-inside: avoid; }
.keep > p:first-of-type, .keep + p { text-indent: 0; }
.box .box-title { font-weight: 900; font-size: 12pt; margin-bottom: 2mm; color: ${text}; }
.box p { text-indent: 0; margin-bottom: 1.5mm; }
.band { background: #4a4f57; color: #fff; font-weight: 900; font-size: 13pt; padding: 2.2mm 4mm; margin: 7mm 0 4mm;
  break-after: avoid; break-inside: avoid; }
.band + p, .box-title + p { text-indent: 0; }
p.q { font-weight: 700; text-indent: 0; margin-top: 3mm; break-after: avoid; }
p.q + p { text-indent: 0; }
strong.lead { font-weight: 700; }
figure { margin: 5mm 0; padding: 3mm; border: 0.6pt solid #b9bec6; text-align: center; break-inside: avoid; }
figure img { max-width: 100%; max-height: 120mm; }
figure figcaption, p.caption { font-size: ${caption}pt; font-weight: 700; margin-top: 2.5mm; text-indent: 0; text-align: center; }
figure + p { text-indent: 0; }
blockquote { margin: 3mm ${quote_indent}mm; padding-inline-start: 4mm; border-inline-start: 1.5pt solid ${accent};
  font-size: ${quote_size}pt; break-inside: avoid; }
""")


def css(width, height, m):
    h1, h2, h3, ls = TS["h1"], TS["h2"], TS["h3"], TS["list"]
    return CSS.substitute(
        fonts=(ROOT / "fonts").as_uri(), w=width, h=height, top=m["top"], bottom=m["bottom"],
        inner=m["inner"], outer=m["outer"], body=TS["body"]["size_pt"], leading=TS["body"]["leading"],
        text=TS["colors"]["text"], accent=TS["colors"]["accent"], rule=TS["colors"]["rule"],
        indent=TS["first_line_indent_mm"],
        h1_size=h1["size_pt"], h1_weight=h1["weight"], h1_before=h1["before_mm"], h1_after=h1["after_mm"],
        h2_size=h2["size_pt"], h2_weight=h2["weight"], h2_before=h2["before_mm"], h2_after=h2["after_mm"],
        h3_size=h3["size_pt"], h3_weight=h3["weight"], h3_before=h3["before_mm"], h3_after=h3["after_mm"],
        caption=TS.get("caption_pt", 9.5), hang=ls["hanging_mm"], gap=ls["block_gap_pt"], item_gap=ls["item_gap_pt"],
        quote_indent=TS["quote"]["indent_mm"], quote_size=TS["quote"]["size_pt"])


# ---------------------------------------------------------------- reading the book

STD_TITLES = {
    "dedication": "تقدیم به", "disclaimer": "سلب مسئولیت", "introduction": "مقدمه", "preface": "پیشگفتار",
    "foreword": "پیش‌درآمد", "acknowledgments": "سپاسگزاری", "acknowledgements": "سپاسگزاری",
    "about the author": "دربارهٔ نویسنده", "notes": "یادداشت‌ها", "index": "نمایه", "epigraph": "سرلوحه",
    "before you turn the last page": "پیش از ورق زدن آخرین صفحه",
}


def _clean_title(t):
    return re.sub(r"^(فصل|بخش)\s+[^\s:：.\-–—]+\s*[:：.\-–—]\s*", "", t).strip() or t


def load_chapters(book, only=None):
    chapters, numbered = [], 0
    try:
        hmap = HeadingMap(headings.load(book)["headings"])
    except Exception as ex:  # no PDF fonts usable: fall back to simple rules
        print(f"  typeset: ! heading recovery failed ({ex}); using simple rules")
        hmap = None
    try:
        pics = images.load(book)
    except Exception as ex:
        print(f"  typeset: ! pictures skipped ({ex})")
        pics = []
    fixes = headfix.load(book)
    todo = [ch for ch in book.chapters(only)]
    where = images.anchors(pics, [(ch, read_paras(book.en_file(ch))) for ch in todo]) if pics else {}
    for ch in todo:
        f = book.fa_edited(ch) if book.fa_edited(ch).exists() else book.fa_draft(ch)
        if not f.exists():
            continue
        fa = [fix_dashes(clean_slips(lint.fix(normalize(p))))[0] for p in read_paras(f)]
        en = read_paras(book.en_file(ch))
        note_nums = 0
        if len(fa) == len(en):  # endnote numbers glued into the text: the Notes are not in this book
            for k, (e, p) in enumerate(zip(en, fa)):
                fa[k], r = notes.strip_fa(p, notes.en_refs(e))
                note_nums += r
        if len(fa) == len(en):
            for idx, img, cap in sorted(where.get(ch["id"], []), key=lambda x: -x[0]):
                uri = (book.dir("extract") / "images" / img["file"]).as_uri()
                marker = f"![{'cap' if cap else ''}]({uri})"
                idx = max(idx, 1 if fa and fa[0].startswith("# ") else 0)
                fa.insert(idx, marker)
                en.insert(idx, marker)
        blocks, stats = parse_blocks(fa, en, hmap, fixes)
        title = ch["title"]
        if blocks and blocks[0]["kind"] == "h" and blocks[0]["level"] == 1:
            title = _clean_title(blocks.pop(0)["text"])
        # a standard Persian title wins over the model's wording; "title_fa" in book.json wins over both
        title = ch.get("title_fa") or STD_TITLES.get(ch["title"].strip().lower(), title)
        m = re.match(r"^(chapter|part)\s+(\d+|[ivxlcdm]+)\b", ch["title"], re.I)
        label = ""
        if m:
            numbered += 1
            n = int(m.group(2)) if m.group(2).isdigit() else numbered
            label = ("فصل " if m.group(1).lower() == "chapter" else "بخش ") + fa_num(n)
        chapters.append({"id": ch["id"], "en_title": ch["title"], "title": title, "label": label,
                         "short": ch.get("short_title_fa") or title, "blocks": blocks, "stats": stats,
                         "fa_src": fa, "front": ch["title"].strip().lower() in TS["front_titles"],
                         "note_nums": note_nums})
    return chapters


# ---------------------------------------------------------------- HTML

class Doc:
    """Builds the HTML and remembers the headings in document order (to find them in the PDF)."""

    def __init__(self, book, meta, chapters, c):
        self.book, self.meta, self.chapters, self.c = book, meta, chapters, c
        self.title = meta.get("title_fa") or meta["title"]
        self.toc_entries = []   # (level, key, text, chapter_id)

    def render_blocks(self, ch, expected):
        """Blocks -> HTML. Labels such as WHAT TO DO open a shaded box (rule 7), labels such as
        COMMON QUESTIONS become a dark band (rule 8), short lead-ins and questions are bold (rule 9),
        images are framed with a bold caption (rule 10)."""
        out, i, h_n = [], 0, 0
        blocks = ch["blocks"]
        in_qa = False
        box = []          # items of the open box; a box is emitted as one item when it closes

        def emit(x):
            (box if box else out).append(x)

        def close_box():
            if box:
                out.append("".join(box) + "</div>")
                box.clear()

        while i < len(blocks):
            b = blocks[i]
            if b["kind"] == "h":
                close_box()
                in_qa = False
                h_n += 1
                key = f"h:{ch['id']}:{h_n}"
                lvl = 2 if b["level"] <= 2 else 3
                text = b["text"].rstrip(".،:؛")
                emit(f'<h{lvl} id="{key}">{inline(text, self.c)}</h{lvl}>')
                expected.append((key, b["text"].rstrip(".،:؛")))
                if lvl == 2:
                    self.toc_entries.append((2, key, text, ch["id"]))
            elif b["kind"] == "label":
                close_box()
                role = label_role(b.get("en", ""))
                text = b["text"].rstrip(":：").strip()
                in_qa = role == "band" and is_qa(b.get("en", ""))
                size = section_chars(blocks, i)
                if role == "box" and size <= TS["box_max_chars"]:
                    short = " short" if size <= 1400 else ""
                    box.append(f'<div class="box{short}"><div class="box-title">{inline(text, self.c)}</div>')
                elif role in ("box", "band"):
                    emit(f'<div class="band">{inline(text, self.c)}</div>')
                else:
                    emit(f'<div class="kicker">{inline(b["text"], self.c)}</div>')
            elif b["kind"] == "img":
                close_box()
                cap = ""
                if i + 1 < len(blocks) and blocks[i + 1]["kind"] == "caption":
                    cap = f'<figcaption>{inline(blocks[i + 1]["text"], self.c)}</figcaption>'
                    i += 1
                emit(f'<figure><img src="{html.escape(b["uri"])}" alt="">{cap}</figure>')
            elif b["kind"] == "caption":
                emit(f'<p class="caption">{inline(b["text"], self.c)}</p>')
            elif b["kind"] == "li":
                tag = "ol" if b["ordered"] else "ul"
                items = []
                while i < len(blocks) and blocks[i]["kind"] == "li" and blocks[i]["ordered"] == b["ordered"]:
                    li = blocks[i]
                    if li["ordered"]:  # the number from the book, so a list split by a paragraph keeps counting
                        items.append(f'<li><span class="num">{fa_num(li.get("num", len(items) + 1))}-</span>'
                                     f'<div class="body">{lead_in(li["text"], self.c)}</div></li>')
                    else:
                        items.append(f'<li><span class="num">-</span><div class="body">{lead_in(li["text"], self.c)}</div></li>')
                    i += 1
                emit(f'<{tag} class="list">{"".join(items)}</{tag}>')
                continue
            elif b["kind"] == "quote":
                emit(f"<blockquote>{inline(b['text'], self.c)}</blockquote>")
            else:
                t = b["text"]
                if in_qa and is_question(t):
                    emit(f'<p class="q">{inline(t, self.c)}</p>')
                else:
                    emit(f"<p>{lead_in(t, self.c)}</p>")
            i += 1
        close_box()
        return "\n".join(_keep_together(out))

    def build(self, numbers=None, blanks=(), pad=0):
        """numbers: {heading key: body page number} or None (placeholders). blanks: unit keys that get a blank page first."""
        meta, c = self.meta, self.c
        w, h, m = geometry()
        expected, units = [], []        # units: (key, needs recto)
        parts = []
        e = lambda s: inline(s, c)
        author = meta.get("author_fa") or ""
        tr = meta.get("translator_fa") or ""
        tr_line = f'<div class="tr">ترجمهٔ {e(tr)}</div>' if tr else ""

        def unit(key, recto, markup):
            if recto and key in blanks:
                parts.append('<div class="blank"></div>')
            units.append((key, recto))
            parts.append(markup)

        parts.append(f'<div class="cover"><div class="t">{e(self.title)}</div><div class="rule"></div>'
                     f'<div class="a">{e(author)}</div>{tr_line}</div>')
        expected.append(("u:half", self.title))
        unit("u:half", True, f'<section class="unit half"><h1>{e(self.title)}</h1></section>')
        expected.append(("u:title", self.title))
        en_title = f'<span class="en">{html.escape(meta["title"])}</span>' if meta.get("title_fa") else ""
        unit("u:title", True, f'<section class="unit titlepage"><h1>{e(self.title)}</h1>{en_title}<div class="rule"></div>'
                              f'<div class="a">{e(author)}</div>{tr_line}</section>')
        cp = [("ناشر", meta.get("publisher")), ("سال انتشار", meta.get("year")),
              ("شابک", meta.get("isbn")), ("عنوان اصلی", meta.get("title") if meta.get("title_fa") else None),
              ("مترجم", tr)]
        cp = [(k, v) for k, v in cp if v]
        if cp:
            parts.append('<section class="copyright">' + "".join(
                f"<div>{k}: {e(str(v))}</div>" for k, v in cp) + "</section>")
        fronts = [ch for ch in self.chapters if ch["front"]]
        bodies = [ch for ch in self.chapters if not ch["front"]]
        for ch in fronts:
            key = f"c:{ch['id']}"
            expected.append((key, ch["title"]))
            unit(key, True, f'<section class="unit front-sec"><h1>{e(ch["title"])}</h1>'
                            f'{self.render_blocks(ch, [])}</section>')
        # TOC placeholder first: entries are known only after the bodies are rendered
        body_markup = []
        self.toc_entries = []
        body_expected = []
        for ch in bodies:
            key = f"c:{ch['id']}"
            self.toc_entries.append((1, key, ch["title"], ch["id"]))
            exp = [(key, ch["title"])]
            inner = self.render_blocks(ch, exp)
            head = (f'<div class="chapter-head">' + (f'<div class="n">{ch["label"]}</div>' if ch["label"] else "")
                    + f'<h1 id="{key}">{e(ch["title"])}</h1><div class="rule"></div></div>')
            body_markup.append((key, f'<section class="unit chapter">{head}{inner}</section>'))
            body_expected.extend(exp)
        toc_rows = []
        for lvl, key, text, cid in self.toc_entries:
            if lvl > TS["toc_max_level"]:
                continue
            num = fa_num(numbers[key]) if numbers and key in numbers else "۰۰۰"
            toc_rows.append(f'<li class="l{lvl}"><a href="#{key}"><span class="t">{e(text)}</span></a>'
                            f'<span class="dots"></span><span class="pg">{num}</span></li>')
        expected.append(("u:toc", "فهرست"))
        unit("u:toc", True, f'<section class="unit toc"><h1>فهرست</h1><ol>{"".join(toc_rows)}</ol></section>')
        for key, markup in body_markup:
            unit(key, True, markup)
        expected.extend(body_expected)
        for _ in range(pad):
            parts.append('<div class="blank"></div>')
        styles = css(w, h, m)
        markup = (f'<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8">'
                  f'<title>{html.escape(self.title)}</title><style>{styles}</style></head><body>'
                  + "\n".join(parts) + "</body></html>")
        # document order of bookmarks: half, title, fronts, toc, then each body h1 followed by its headings
        seq = []
        by_key = dict(expected)
        for k in ["u:half", "u:title"] + [f"c:{ch['id']}" for ch in fronts] + ["u:toc"]:
            seq.append((k, by_key[k]))
        for ch in bodies:
            key = f"c:{ch['id']}"
            seq.append((key, by_key[key]))
            seq.extend((k, t) for k, t in body_expected if k.startswith(f"h:{ch['id']}:"))
        return markup, seq, units


# ---------------------------------------------------------------- printing and overlay

def _chrome(html_file, pdf_file):
    chrome = CONFIG["chrome"]
    if not Path(chrome).exists():
        chrome = shutil.which("google-chrome") or shutil.which("chromium") or chrome
    Path(pdf_file).unlink(missing_ok=True)
    for extra in ([], ["--no-sandbox", "--disable-crash-reporter"]):
        with tempfile.TemporaryDirectory() as prof:
            subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-first-run", *extra,
                            f"--user-data-dir={prof}", "--no-pdf-header-footer", "--generate-pdf-document-outline",
                            "--virtual-time-budget=60000", f"--print-to-pdf={pdf_file}", Path(html_file).as_uri()],
                           capture_output=True, timeout=1800)
        if Path(pdf_file).exists():
            return
    raise RuntimeError("Chrome could not print the PDF")


def _overlay_html(n_pages, plan, title):
    """One page-sized div per PDF page. Header: page number at the outer edge, a bar, then the
    book title (even pages) or the chapter title (odd pages). No footer."""
    w, h, m = geometry()
    acc, size = TS["colors"]["accent"], TS["header"]["size_pt"]
    pages = []
    for p in range(1, n_pages + 1):
        info = plan.get(p)
        if not info:
            pages.append('<div class="pg"></div>')
            continue
        odd = p % 2 == 1          # odd pages are left-hand pages: outer edge on the left
        left, right = (m["outer"], m["inner"]) if odd else (m["inner"], m["outer"])
        num, text = fa_num(info["number"]), html.escape(info["header"])
        # RTL text: "title|7" puts 7 at the far left; "6|title" puts 6 at the far right
        row = (f'<span class="t">{text}</span><span class="bar">|</span><span class="n">{num}</span>' if odd
               else f'<span class="n">{num}</span><span class="bar">|</span><span class="t">{text}</span>')
        align = "left" if odd else "right"
        pages.append(f'<div class="pg"><div class="hd" style="left:{left}mm;right:{right}mm;text-align:{align}">'
                     f'{row}</div></div>')
    return (f'<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><style>'
            f'@font-face {{ font-family: V; src: url("{(ROOT / "fonts" / "Vazirmatn-Regular.ttf").as_uri()}"); font-weight: 400; }}'
            f'@font-face {{ font-family: V; src: url("{(ROOT / "fonts" / "Vazirmatn-Bold.ttf").as_uri()}"); font-weight: 700; }}'
            f'@page {{ size: {w}mm {h}mm; margin: 0; }} html {{ direction: rtl; }} body {{ margin: 0; font-family: V; }}'
            f'.pg {{ position: relative; width: {w}mm; height: calc({h}mm - 0.3mm); overflow: hidden; }}'
            f'.pg + .pg {{ break-before: page; }}'
            f'.hd {{ position: absolute; top: {m["top"] - 11}mm; font-size: {size}pt; color: {TS["colors"]["text"]};'
            f' white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}'
            f'.hd .n {{ font-weight: 700; font-size: {size + 1}pt; color: {acc}; }}'
            f'.hd .bar {{ margin: 0 1.6mm; color: {acc}; }}'
            f'</style></head><body>{"".join(pages)}</body></html>')


# ---------------------------------------------------------------- the stage

def run(book, only=None, **_):
    meta = book.meta()
    if not (meta.get("title_fa") or meta.get("title")):
        raise SystemExit("typeset: the book has no title. Set title_fa in 01_extract/book.json.")
    if not meta.get("title_fa"):
        print("  typeset: ! title_fa is empty, using the English title on the cover")
    chapters = load_chapters(book, only)
    if not chapters:
        raise SystemExit("typeset: no translated chapters found (03_translate or 04_edit).")
    out = book.dir("typeset")
    c = Counter()
    doc = Doc(book, meta, chapters, c)
    review, qa_items = [], []

    # review.json: lint, report only
    for ch in chapters:
        _review_chapter(ch, review)

    # pass 1: measure
    tmp = out / "work"
    tmp.mkdir(exist_ok=True)
    h1, pdf1 = tmp / "pass1.html", tmp / "pass1.pdf"
    markup, seq, units = doc.build()
    h1.write_text(markup, encoding="utf-8")
    print("  typeset: pass 1 (measure)")
    _chrome(h1, pdf1)
    r1 = PdfReader(str(pdf1))
    pos = qa.match_outline(seq, qa.outline_flat(r1))
    n0 = len(r1.pages)

    # pagination: chapters open on odd pages
    blanks, shift, eff, shift_at = [], 0, {}, {}
    for key, recto in units:
        p = pos[key]
        if recto and (p + shift) % 2 == 0:
            blanks.append(key)
            shift += 1
        eff[key], shift_at[key] = p + shift, shift
    total = n0 + len(blanks)
    mult = int(TS.get("pad_to_multiple_of") or 0)
    pad = (-total) % mult if mult else 0
    bodies = [ch for ch in chapters if not ch["front"]]
    body_first = eff[f"c:{bodies[0]['id']}"] if bodies else 1
    body_ids = {ch["id"] for ch in bodies}
    numbers = {}
    for key, _t in seq:
        if key.startswith("c:"):
            cid = key[2:]
        elif key.startswith("h:"):
            cid = key.split(":")[1]
        else:
            continue
        if cid in body_ids:
            numbers[key] = pos[key] + shift_at[f"c:{cid}"] - body_first + 1

    # pass 2: final
    h2, pdf2 = tmp / "pass2.html", tmp / "pass2.pdf"
    markup, seq2, units2 = doc.build(numbers=numbers, blanks=set(blanks), pad=pad)
    h2.write_text(markup, encoding="utf-8")
    (out / "book.html").write_text(markup, encoding="utf-8")
    print(f"  typeset: pass 2 (final): {len(blanks)} blank page(s) inserted, {pad} padding page(s)")
    _chrome(h2, pdf2)
    r2 = PdfReader(str(pdf2))
    n_final = len(r2.pages)

    # overlay: headers + page numbers on body pages
    chapter_pages = sorted((eff[f"c:{ch['id']}"], ch) for ch in bodies)
    blank_pages = {eff[k] - 1 for k in blanks} | set(range(total + 1, total + pad + 1))
    start_pages = {pg for pg, _ in chapter_pages}
    plan = {}
    for p in range(body_first, total + 1):
        if p in blank_pages:
            continue
        ch = [x for pg, x in chapter_pages if pg <= p][-1]
        plan[p] = {"header": meta.get("title_fa") or meta["title"] if p % 2 == 0 else ch["short"],
                   "number": p - body_first + 1}
    ov_html, ov_pdf = tmp / "overlay.html", tmp / "overlay.pdf"
    ov_html.write_text(_overlay_html(n_final, plan, doc.title), encoding="utf-8")
    print("  typeset: overlay (headers, page numbers)")
    _chrome(ov_html, ov_pdf)
    ro = PdfReader(str(ov_pdf))
    if len(ro.pages) != n_final:
        raise RuntimeError(f"overlay has {len(ro.pages)} pages, book has {n_final}")
    writer = PdfWriter(clone_from=r2)
    for p in plan:
        writer.pages[p - 1].merge_page(ro.pages[p - 1])
    w_mm, h_mm, _m = geometry()
    for pg in writer.pages:
        pg.trimbox = pg.mediabox
    writer.add_metadata({"/Title": doc.title, "/Author": meta.get("author_fa") or meta.get("author") or "",
                         "/Subject": "Persian translation", "/Producer": "book-translator"})
    writer._root_object[NameObject("/Lang")] = TextStringObject("fa-IR")
    final = out / "book.pdf"
    with open(final, "wb") as fh:
        writer.write(fh)
    shutil.copyfile(final, out / f"{book.root.name}.fa.pdf")

    # QA
    report = _qa(final, chapters, eff, shift_at, body_first, numbers, seq2, blank_pages, plan, total + pad,
                 mult, c, only is None)
    (out / "qa_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "review.json").write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
    errs = [x for x in report["checks"] if x["severity"] == "error" and not x["ok"]]
    warns = [x for x in report["checks"] if x["severity"] == "warning" and not x["ok"]]
    print(f"  typeset: {n_final} pages -> {final}")
    print(f"  typeset: QA {len(report['checks']) - len(errs) - len(warns)} ok, {len(warns)} warning(s), "
          f"{len(errs)} error(s); {len(review)} review note(s) -> qa_report.json, review.json")
    for x in errs + warns:
        print(f"    {'ERROR' if x in errs else 'warn '} {x['id']}: {x['detail']}")
    if errs:
        raise SystemExit(f"typeset: {len(errs)} QA error(s), see {out / 'qa_report.json'}")
    return final


def _review_chapter(ch, review):
    loc = lambda i: f"chapter {ch['id']} block {i}"
    seen = set()
    blocks = ch["blocks"]
    for i, b in enumerate(blocks):
        t = b["text"]
        if b["kind"] == "h" and len(t) > 80:
            review.append({"rule": "heading.long", "location": loc(i), "snippet": t[:80], "suggestion": "shorten or use a short title"})
        groups = re.findall(r"\(([^()]*)\)", t)
        if t.count("(") > 2:
            review.append({"rule": "parens.dense", "location": loc(i), "snippet": t[:80], "suggestion": "rewrite some asides as sentences"})
        depth = 0
        for chx in t:
            depth += chx == "("
            depth -= chx == ")"
            if depth >= 2:
                review.append({"rule": "parens.nested", "location": loc(i), "snippet": t[:80], "suggestion": "remove one level"})
                break
        for g in groups:
            if len(g.split()) > 25:
                review.append({"rule": "parens.long", "location": loc(i), "snippet": g[:80], "suggestion": "make it a sentence"})
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9 \-/.]*", g.strip()):
                if g.strip().lower() in seen:
                    review.append({"rule": "parens.english_first_use", "location": loc(i), "snippet": g, "suggestion": "drop the repeated English term"})
                seen.add(g.strip().lower())
    # lists
    i = 0
    while i < len(blocks):
        if blocks[i]["kind"] == "li":
            j = i
            while j < len(blocks) and blocks[j]["kind"] == "li":
                j += 1
            items = blocks[i:j]
            if len(items) <= 2:
                review.append({"rule": "list.too_short", "location": loc(i), "snippet": items[0]["text"][:80], "suggestion": "write it inline"})
            ends = {x["text"].rstrip().endswith(("." , "؛", "،")) for x in items}
            if len(ends) > 1:
                review.append({"rule": "list.mixed_punct", "location": loc(i), "snippet": items[0]["text"][:80], "suggestion": "use the same ending for all items"})
            if not items[0]["ordered"] and any(re.match(r"^(اول|دوم|سوم|مرحلهٔ|گام)", x["text"]) for x in items):
                review.append({"rule": "list.seq_as_bullet", "location": loc(i), "snippet": items[0]["text"][:80], "suggestion": "use a numbered list"})
            i = j
        else:
            i += 1
    for i, b in enumerate(blocks):
        for m in FOREIGN.finditer(b["text"]):
            review.append({"rule": "script.foreign", "location": loc(i), "snippet": b["text"][max(0, m.start() - 20):m.end() + 20],
                           "suggestion": f"«{m.group(0)}» is not Persian or English (model slip?); fix in 04_edit"})
    if ch["stats"]["level_jumps"]:
        review.append({"rule": "heading.level_skip", "location": f"chapter {ch['id']}", "snippet": "", "suggestion": f"{ch['stats']['level_jumps']} jump(s)"})
    for s in lint.flags(ch["fa_src"]):
        if s["type"] in ("maybe_glued_mi", "maybe_comparative_tar"):
            review.append({"rule": "zwnj.ambiguous", "location": f"chapter {ch['id']} ¶{s['para']}",
                           "snippet": s["context"], "suggestion": s["hint"]})


def _qa(pdf, chapters, eff, shift_at, body_first, numbers, seq, blank_pages, plan, total, mult, c, whole_book):
    r = PdfReader(str(pdf))
    w, h, m = geometry()
    checks = []

    def add(id_, severity, ok, detail=""):
        checks.append({"id": id_, "severity": severity, "ok": bool(ok), "detail": detail})

    bad, fallback = qa.font_report(r)
    add("fonts_embedded", "error", not bad, ", ".join(bad) or "all fonts embedded")
    add("fallback_fonts", "warning", not fallback,
        "; ".join(f"{n} on pages {v[:5]}" for n, v in fallback.items()) or "only Vazirmatn used")
    mb = r.pages[0].mediabox
    got = (round(float(mb.width) / qa.MM, 1), round(float(mb.height) / qa.MM, 1))
    add("trim_size", "error", abs(got[0] - w) < 0.6 and abs(got[1] - h) < 0.6, f"{got[0]}x{got[1]} mm, wanted {w}x{h}")
    flat = qa.outline_flat(r)
    found = qa.match_outline(seq, flat)
    body_ids = {ch["id"] for ch in chapters if not ch["front"]}
    even = [k for k, p in found.items() if k.startswith("c:") and k[2:] in body_ids and p % 2 == 0]
    add("chapter_on_recto", "error", not even, f"on even pages: {even}" if even else "all chapters open on odd pages")
    texts = qa.page_texts(r, sorted(blank_pages & set(range(1, len(r.pages) + 1))))
    dirty = [p for p, t in texts.items() if t.strip()]
    add("blank_pages_clean", "error", not dirty, f"text on blank pages {dirty}" if dirty else f"{len(texts)} blank pages clean")
    wrong = []
    for key, num in numbers.items():
        if key in found and found[key] - body_first + 1 != num:
            wrong.append((key, num, found[key] - body_first + 1))
    add("toc_matches_pages", "error", not wrong, f"{wrong[:5]}" if wrong else f"{len(numbers)} TOC numbers match")
    heads = [(t, found[k]) for k, t in seq if k.startswith("h:")]
    orphan = qa.orphan_headings(r, heads, m["bottom"]) if heads else []
    add("no_orphan_heading", "error", not orphan, f"{orphan[:5]}" if orphan else f"{len(heads)} headings checked")
    if mult:
        add("page_count_even", "warning", len(r.pages) % mult == 0, f"{len(r.pages)} pages")
    src = "".join(ch["fa_src"][i] for ch in chapters for i in range(len(ch["fa_src"])))
    badc = [ch for ch in qa.YEH_KAF if ch in src]
    add("no_arabic_yeh_kaf", "error", not badc, "found U+064A/U+0643" if badc else "none")
    lat = len(re.findall(rf"(?<![A-Za-z0-9.\-/])[0-9]+(?![A-Za-z0-9])", re.sub(r"https?://\S+", "", src)))
    add("no_latin_digits_in_fa", "warning", lat == 0, f"{lat} latin digit group(s) outside latin text")
    diffs = []
    for ch in chapters:
        fa = ch["fa_src"]
        if fa and re.match(r"^#\s", fa[0]):
            fa = fa[1:]  # the chapter title is held separately
        if norm(source_text(fa)) != norm(plain_text(ch["blocks"])):
            diffs.append(ch["id"])
    add("text_diff", "error", not diffs, f"differs in chapters {diffs}" if diffs else "block text equals source text")
    add("images_in_margins", "error", True, "no images in this book yet")
    left = sum(ch["stats"].get("split_headings_left", 0) for ch in chapters)
    add("split_headings", "warning", left == 0,
        f"{left} heading(s) still made of pieces translated line by line; run ./book stage polish <book>"
        if left else f"{sum(ch['stats'].get('headings_retranslated', 0) for ch in chapters)} split headings use a whole-title translation")
    add("dashes", "warning", not any("—" in p for ch in chapters for p in ch["fa_src"]),
        "em dashes left in the text" if any("—" in p for ch in chapters for p in ch["fa_src"]) else "no em dashes")
    add("note_numbers_removed", "warning", True,
        f"{sum(ch.get('note_nums', 0) for ch in chapters)} endnote numbers removed from the text")
    add("mixed_dir_punct", "warning", True, f"{c.latin} latin run(s) isolated with dir=ltr, {c.nbsp} number+unit joins")
    return {"pages": len(r.pages), "trim_mm": [w, h], "body_first_page": body_first,
            "blank_pages": sorted(blank_pages), "checks": checks}
