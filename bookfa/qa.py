"""Machine checks on the final PDF (from the typesetter spec). Errors fail the build."""
import re

from pypdf import PdfReader

MM = 72 / 25.4
YEH_KAF = "\u064a\u0643"


def nrm(s):
    return re.sub(r"[\s\u200c\u00a0\u200f\u200e]+", "", s or "")


def outline_flat(reader):
    """[(title, page_number_1_based, level)] in document order."""
    out = []

    def walk(items, level):
        for it in items:
            if isinstance(it, list):
                walk(it, level + 1)
            else:
                try:
                    out.append((it.title, reader.get_destination_page_number(it) + 1, level))
                except Exception:
                    pass

    walk(reader.outline, 1)
    return out


def match_outline(expected, flat):
    """expected = [(key, title)] in document order. Returns {key: page}. Raises if one is missing."""
    # Chrome writes bookmark titles in visual (bidi-reordered) order when Persian, numbers and
    # Latin mix, so compare the sorted characters; the order of headings is kept by `ptr`.
    sig = lambda t: "".join(sorted(nrm(t).replace(".", "").replace(":", "")))
    ptr, found = 0, {}
    for key, title in expected:
        want = sig(title)
        for j in range(ptr, len(flat)):
            if sig(flat[j][0]) == want:
                found[key] = flat[j][1]
                ptr = j + 1
                break
        else:
            raise RuntimeError(f"heading not found in the PDF bookmarks: {title[:60]!r}")
    return found


def font_report(reader):
    """Returns (not embedded font names, {fallback font name: [pages]}).

    Type3 fonts carry their glyphs inside the PDF, so they count as embedded. Any font that is not
    the book font (Vazirmatn) is a fallback: some character was missing from the book font.
    """
    bad, fallback = set(), {}
    for pno, page in enumerate(reader.pages, 1):
        res = page.get("/Resources")
        fonts = (res.get_object().get("/Font") if res else None) or {}
        for ref in fonts.values():
            f = ref.get_object()
            sub = str(f.get("/Subtype", ""))
            name = str(f.get("/BaseFont", "Type3" if sub == "/Type3" else "?"))
            if "Vazirmatn" not in name:
                fallback.setdefault(name.split("+")[-1].lstrip("/"), []).append(pno)
            if sub == "/Type3":
                continue
            descs = [d.get_object() for d in f["/DescendantFonts"]] if "/DescendantFonts" in f else [f]
            for d in descs:
                fd = d.get("/FontDescriptor")
                fd = fd.get_object() if fd else {}
                if not any(k in fd for k in ("/FontFile", "/FontFile2", "/FontFile3")):
                    bad.add(str(d.get("/BaseFont", "?")))
    return sorted(bad), fallback


def page_texts(reader, pages):
    return {p: (reader.pages[p - 1].extract_text() or "") for p in pages}


def orphan_headings(reader, headings, bottom_mm):
    """Headings that are the last body text on their page. headings = [(title, page)]."""
    bad = []
    by_page = {}
    for t, p in headings:
        by_page.setdefault(p, []).append(t)
    floor = (bottom_mm + 4) * MM
    for p, titles in by_page.items():
        spans = []

        def visit(text, cm, tm, font_dict, font_size):
            if text and text.strip():
                y = tm[5] * cm[3] + cm[5] if cm else tm[5]
                size = font_size * abs(tm[3] or 1) * abs((cm[3] if cm else 1) or 1)
                spans.append((y, text, size))

        reader.pages[p - 1].extract_text(visitor_text=visit)
        body = [(y, t, s) for y, t, s in spans if y > floor]
        if not body:
            continue
        sizes = sorted(s for _, _, s in body)
        body_size = sizes[len(sizes) // 2]  # most text on a page is body text
        for title in titles:
            want = nrm(title)
            # only large text can be the heading itself; the same words in body text do not count
            ys = [y for y, t, s in body if s > body_size * 1.15 and len(nrm(t)) >= 3
                  and (nrm(t) in want or want in nrm(t))]
            if not ys:
                continue
            low_heading = min(ys)
            others = [y for y, t, s in body if y < low_heading - 1]
            if not others:
                bad.append((title, p))
    return bad
