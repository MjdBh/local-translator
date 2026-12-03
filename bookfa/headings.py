"""Recover heading structure from the source PDF's fonts (spec: structure_recovery).

Reads every text span with its size, font and position, then:
- body size = the most common size (weighted by characters),
- heading lines = larger than the body, or a whole line in bold,
- lines of the same size and weight that follow each other closely are one heading (fixes split titles),
- distinct heading sizes, largest first, become levels 2 and 3 (level 1 = chapter, from the PDF outline),
- short bold lines at body size are labels (e.g. "SLEEP PROTOCOL", "WHAT TO DO:").

Output: a list of {"text", "level", "kind", "page", "size", "confidence"} written to 01_extract/headings.json.
It never changes the chapter files, so it is safe on a book that is already translated.
"""
import json
import re
from collections import Counter, defaultdict

from pypdf import PdfReader

BOLD = re.compile(r"bold|black|heavy|semibold|demi", re.I)


def key(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _lines(reader):
    lines = []
    for pno, page in enumerate(reader.pages, 1):
        spans = []

        def visit(text, cm, tm, fd, fs):
            if not text or not text.strip():
                return
            sx = abs(tm[0] or 1) * abs((cm[0] if cm else 1) or 1)
            y = tm[5] * (cm[3] if cm else 1) + (cm[5] if cm else 0)
            name = str((fd or {}).get("/BaseFont", "")) if fd else ""
            spans.append((round(y, 1), round(fs * sx, 2), bool(BOLD.search(name)), text))

        try:
            page.extract_text(visitor_text=visit)
        except Exception:
            continue
        rows = defaultdict(list)
        for y, size, bold, text in spans:
            rows[y].append((size, bold, text))
        for y in sorted(rows, reverse=True):
            parts = rows[y]
            text = re.sub(r"\s+", " ", "".join(t for _, _, t in parts)).strip()
            if not text:
                continue
            chars = [(s, b, len(t.strip())) for s, b, t in parts if t.strip()]
            size = max(s for s, _, _ in chars)
            bold = all(b for _, b, _ in chars)
            lines.append({"page": pno, "y": y, "size": size, "bold": bold, "text": text})
    return lines


def recover(pdf_path, chapter_titles=()):
    reader = PdfReader(str(pdf_path))
    lines = _lines(reader)
    weight = Counter()
    for ln in lines:
        weight[round(ln["size"] * 2) / 2] += len(ln["text"])
    if not weight:
        return []
    body = weight.most_common(1)[0][0]
    # running headers/footers: same text on many pages
    freq = Counter(key(ln["text"]) for ln in lines)
    pages = len(reader.pages)
    noise = {k for k, v in freq.items() if v >= max(5, 0.3 * pages)}
    chap = {key(t) for t in chapter_titles}

    cands = []
    for ln in lines:
        t = ln["text"]
        k = key(t)
        if not k or k in noise or re.fullmatch(r"[\d\W]+", t) or len(t) > 140:
            continue
        big = ln["size"] >= body * 1.12
        label = (not big and ln["bold"] and len(t) <= 60 and abs(ln["size"] - body) <= body * 0.1)
        if big or label:
            cands.append(dict(ln, kind="label" if label else "h"))

    # merge lines of one heading
    merged = []
    for c in cands:
        p = merged[-1] if merged else None
        if (p and p["kind"] == c["kind"] == "h" and p["page"] == c["page"]
                and abs(p["size"] - c["size"]) <= 0.5 and p["bold"] == c["bold"]
                and 0 < p["y_last"] - c["y"] <= 1.5 * 1.25 * c["size"]):
            p["text"] += " " + c["text"]
            p["parts"].append(c["text"])
            p["y_last"] = c["y"]
            p["lines"] += 1
            continue
        merged.append(dict(c, y_last=c["y"], lines=1, parts=[c["text"]]))

    # Chapter-level sizes: any size used by an outline title, or by "CHAPTER n" openers.
    def rs(m):
        return round(m["size"] * 2) / 2

    opener = re.compile(r"^(chapter|part)\s+(\d+|[ivxlcdm]+|[a-z]+)$", re.I)
    chap_sizes = {rs(m) for m in merged if m["kind"] == "h" and (key(m["text"]) in chap or opener.match(m["text"]))}
    sizes = sorted({rs(m) for m in merged if m["kind"] == "h"} - chap_sizes, reverse=True)
    level_of = {s: (2 if i == 0 else 3) for i, s in enumerate(sizes)}
    out = []
    for m in merged:
        t = m["text"]
        if m["kind"] == "label":
            if t.upper() == t or t.rstrip().endswith(":"):
                out.append({"text": t, "level": 0, "kind": "label", "page": m["page"], "size": m["size"],
                            "confidence": 0.8})
            else:  # bold, mixed case, own line = lowest heading
                out.append({"text": t, "level": 3, "kind": "h", "page": m["page"], "size": m["size"],
                            "lines": m["lines"], "confidence": 0.7, "parts": m["parts"]})
            continue
        if key(t) in chap or opener.match(t) or rs(m) in chap_sizes:
            kind = "opener" if opener.match(t) else "h"
            out.append({"text": t, "level": 1, "kind": kind, "page": m["page"], "size": m["size"],
                        "lines": m["lines"], "confidence": 1.0 if key(t) in chap else 0.6,
                        "parts": m["parts"]})
            continue
        level = level_of.get(rs(m), 3)
        out.append({"text": t, "level": level, "kind": "h", "page": m["page"], "size": m["size"],
                    "lines": m["lines"], "confidence": 0.9 if len(sizes) <= 2 else 0.7,
                    "parts": m["parts"]})
    return out, {"body_size": body, "heading_sizes": sizes, "chapter_sizes": sorted(chap_sizes), "pages": pages}


def line_index(found):
    """{key(first line of a heading): entry} for the Reader."""
    idx = {}
    for h in found:
        parts = h.get("parts") or [h["text"]]
        k = key(parts[0])
        if len(k) >= 3 and k not in idx:
            idx[k] = h
    return idx


def save(book, chapter_titles, found=None, info=None):
    if found is None:
        found, info = recover(book.pdf, chapter_titles)
    data = {"info": info, "headings": found}
    f = book.dir("extract") / "headings.json"
    f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def load(book):
    f = book.dir("extract") / "headings.json"
    if not f.exists():
        titles = [c["title"] for c in book.meta()["chapters"]]
        return save(book, titles)
    return json.loads(f.read_text())
