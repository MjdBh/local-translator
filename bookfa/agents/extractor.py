"""Agent 1 - Reader: PDF -> clean English chapters (one Markdown file per chapter)."""
import re
import unicodedata
from collections import Counter
from statistics import median

from pypdf import PdfReader

from ..book import is_stale
from ..config import CONFIG

CHAPTER_RE = re.compile(r"^\s*(chapter|part)\s+([0-9]+|[ivxlcdm]+|[a-z\-]+)\b.{0,60}$", re.I)


def _norm(line):
    return re.sub(r"\d+", "#", line.strip().lower())


def strip_headers_footers(pages):
    lines = [[l for l in p.split("\n") if l.strip()] for p in pages]
    counts = Counter()
    for ls in lines:
        for l in set(ls[:2] + ls[-2:]):
            counts[_norm(l)] += 1
    limit = max(3, int(len(pages) * 0.2))
    repeated = {k for k, v in counts.items() if v >= limit}
    out = []
    for ls in lines:
        keep = []
        for i, l in enumerate(ls):
            edge = i < 2 or i >= len(ls) - 2
            if edge and (_norm(l) in repeated or re.fullmatch(r"\s*([0-9]+|[ivxlcdm]+)\s*", l, re.I)):
                continue
            keep.append(l)
        out.append("\n".join(keep))
    return out


def _hkey(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def to_paragraphs(text, hindex=None):
    lines = text.split("\n")
    lens = [len(l.strip()) for l in lines if len(l.strip()) > 25]
    typical = median(lens) if lens else 60
    paras, cur = [], ""

    def flush():
        nonlocal cur
        if cur.strip():
            paras.append(re.sub(r"\s+", " ", cur).strip())
        cur = ""

    pending = None  # heading being collected across lines: [entry, text, remaining part keys]
    for raw in lines:
        s = raw.strip()
        if not s:
            flush()
            continue
        k = _hkey(s)
        if pending:
            entry, acc, rest = pending
            if rest and k == rest[0]:
                pending = [entry, acc + " " + s, rest[1:]]
                if len(rest) == 1:
                    paras.append(_mark(entry) + pending[1])
                    pending = None
                continue
            paras.append(_mark(entry) + acc)  # heading ended early
            pending = None
        hit = hindex.get(k) if hindex else None
        if hit and len(s) < 150:
            flush()
            parts = [_hkey(x) for x in (hit.get("parts") or [s])][1:]
            if parts:
                pending = [hit, s, parts]
            else:
                paras.append(_mark(hit) + s)
            continue
        # a short stand-alone line with no end punctuation is a heading
        if (not cur and len(s) < min(80, typical * 0.6) and s[:1].isupper()
                and not re.search(r"[.,;:!?\"”’)\-]$", s)):
            paras.append(("# " if CHAPTER_RE.match(s) else "## ") + s)
            continue
        if cur.endswith("-") and s[:1].islower():
            cur = cur[:-1] + s
        else:
            cur = (cur + " " + s) if cur else s
        if len(s) < typical * 0.75 and re.search(r"[.!?:\"”’)]$", s):
            flush()
    if pending:
        paras.append(_mark(pending[0]) + pending[1])
    flush()
    return paras


def _mark(entry):
    if entry.get("kind") == "h" and entry.get("level", 0) >= 1:
        return "#" * min(3, max(2, entry["level"])) + " "
    return "## "  # labels: the typesetter shows them as small kicker lines


def _outline_chapters(reader):
    try:
        outline = reader.outline
    except Exception:
        return None

    def entries(items):
        res = []
        for it in items:
            if isinstance(it, list):
                continue
            try:
                res.append((it.title.strip(), reader.get_destination_page_number(it)))
            except Exception:
                pass
        return res

    top = entries(outline)
    if len(top) < 3:  # e.g. Part I / Part II -> use the nested level
        nested = [x for it in outline if isinstance(it, list) for x in entries(it)]
        if len(nested) > len(top):
            top = sorted(nested, key=lambda x: x[1])
    return top if len(top) >= 2 else None


def _regex_chapters(pages):
    found = []
    for i, p in enumerate(pages):
        hits = [l.strip() for l in p.split("\n")[:6] if CHAPTER_RE.match(l.strip())]
        all_hits = [l for l in p.split("\n") if CHAPTER_RE.match(l.strip())]
        if hits and len(all_hits) < 3:  # 3+ hits on one page = table of contents
            found.append((hits[0], i))
    return found if len(found) >= 2 else None


def run(book, force=False, **_):
    out = book.dir("extract")
    if not force and not is_stale(book.meta_file, book.pdf):
        print("  extract: up to date (use --force to redo)")
        return
    reader = PdfReader(str(book.pdf))
    pages = strip_headers_footers([unicodedata.normalize("NFKC", p.extract_text() or "")
                                   for p in reader.pages])
    n = len(pages)
    marks, method = _outline_chapters(reader), "outline"
    if not marks:
        marks, method = _regex_chapters(pages), "headings"
    if not marks:
        method = "fixed"
        marks = [(f"Part {i // 15 + 1}", i) for i in range(0, n, 15)]
    marks = sorted({p: t for t, p in marks}.items())  # unique start pages
    if marks[0][0] > 0:
        marks.insert(0, (0, "Front matter"))
    hfound = hinfo = hindex = None
    try:
        from .. import headings
        hfound, hinfo = headings.recover(book.pdf, [t for _, t in marks])
        hindex = headings.line_index(hfound)
    except Exception as ex:
        print(f"  extract: ! heading recovery skipped: {ex}")
    chap_dir = out / "chapters"
    chap_dir.mkdir(exist_ok=True)
    chapters = []
    for idx, (start, title) in enumerate(marks):
        end = marks[idx + 1][0] if idx + 1 < len(marks) else n
        if end <= start:
            continue
        paras = to_paragraphs("\n".join(pages[start:end]), hindex)
        if CONFIG.get("strip_note_numbers", True):  # "...performance.1 We" -> "...performance. We"
            from ..notes import strip_en
            paras = [p if p.startswith("#") else strip_en(p) for p in paras]
        if not paras:
            continue
        cid = f"{len(chapters):02d}"
        # drop a first paragraph that only repeats the title
        key = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
        while paras and len(paras[0]) < 120 and key(paras[0]) and key(paras[0]) in key(title):
            paras = paras[1:]
        if not paras:
            continue
        text = "# " + title + "\n\n" + "\n\n".join(paras) + "\n"
        (chap_dir / f"{cid}.en.md").write_text(text, encoding="utf-8")
        skip = title.strip().lower() in CONFIG["skip_titles"] or title == "Front matter"
        chapters.append({"id": cid, "title": title, "pages": [start + 1, end],
                         "paragraphs": len(paras), "chars": len(text), "skip": skip})
    info = reader.metadata or {}
    old = book.meta() if book.meta_file.exists() else {}
    meta = {
        "title": old.get("title") or (info.get("/Title") or book.root.name).strip(),
        "author": old.get("author") or (info.get("/Author") or "").strip(),
        "title_fa": old.get("title_fa", ""),
        "author_fa": old.get("author_fa", ""),
        "translator_fa": old.get("translator_fa", ""),
        "split_method": method,
        "chapters": chapters,
    }
    book.save_meta(meta)
    try:
        if hfound is None:
            raise RuntimeError("no fonts")
        h = headings.save(book, [c["title"] for c in chapters], hfound, hinfo)["headings"]
        lv = {n: sum(1 for x in h if x["kind"] == "h" and x["level"] == n) for n in (1, 2, 3)}
        print(f"  extract: headings from PDF fonts: {lv[2]} level-2, {lv[3]} level-3, "
              f"{sum(1 for x in h if x['kind'] == 'label')} labels -> headings.json")
    except Exception as ex:
        print(f"  extract: ! heading recovery skipped: {ex}")
    kept = [c for c in chapters if not c["skip"]]
    print(f"  extract: {n} pages -> {len(chapters)} sections by {method}, "
          f"{len(kept)} to translate, {sum(c['chars'] for c in kept):,} chars")
