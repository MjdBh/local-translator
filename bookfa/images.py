"""Pictures from the source PDF (rule 10): extract them and find where they belong in the text.

For every image drawn on a page we record its position. The first text line below it tells us which
English paragraph comes right after the picture, so the picture is placed before that paragraph in
the Persian book. If that paragraph is short and sits right under the picture, it is the caption.
Skipped: the cover (page 1), tiny images (icons), and images repeated on 3+ pages (ornaments).
Saved to 01_extract/images/ and 01_extract/images.json.
"""
import json
import re
from collections import Counter

from pypdf import PdfReader

MIN_PT = 40          # drawn size in points
MIN_PX = 60          # pixel size


def key(t):
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def _placements(page):
    """[(xobject name, x, y_bottom, w, h)] in points, plus [(y, text)] lines."""
    placed, lines = [], {}

    def before(op, args, cm, tm):
        if op == b"Do" and args:
            placed.append((str(args[0]), cm[4], cm[5], abs(cm[0]), abs(cm[3])))

    def text(t, cm, tm, fd, fs):
        if t and t.strip():
            y = round(tm[5] * (cm[3] if cm else 1) + (cm[5] if cm else 0), 1)
            lines.setdefault(y, []).append(t)

    page.extract_text(visitor_operand_before=before, visitor_text=text)
    rows = [(y, re.sub(r"\s+", " ", "".join(v)).strip()) for y, v in lines.items()]
    return placed, sorted([r for r in rows if r[1]], reverse=True)


def extract(book):
    reader = PdfReader(str(book.pdf))
    out_dir = book.dir("extract") / "images"
    found, seen = [], Counter()
    for pno, page in enumerate(reader.pages, 1):
        try:
            res = page["/Resources"].get_object()
            xo = res.get("/XObject")
            xo = xo.get_object() if xo else {}
        except Exception:
            continue
        imgs = {k: v.get_object() for k, v in xo.items() if v.get_object().get("/Subtype") == "/Image"}
        if not imgs:
            continue
        try:
            placed, lines = _placements(page)
        except Exception:
            continue
        for name, x, y, w, h in placed:
            o = imgs.get(name)
            if o is None:
                continue
            seen[(o.get("/Width"), o.get("/Height"), int(o.get("/Length", 0)))] += 1
            found.append({"page": pno, "name": name, "x": x, "y": y, "w": w, "h": h,
                          "px": [int(o.get("/Width", 0)), int(o.get("/Height", 0))],
                          "sig": [o.get("/Width"), o.get("/Height"), int(o.get("/Length", 0))],
                          "below": [t for yy, t in lines if yy < y][:3],
                          "below_gap": next((y - yy for yy, t in lines if yy < y), None),
                          "above": [t for yy, t in lines if yy > y + h][-2:]})
    keep = []
    for f in found:
        sig = tuple(f.pop("sig"))
        reason = None
        ph = float(reader.pages[f["page"] - 1].mediabox.height)
        if f["h"] > 0.8 * ph:
            reason = "full page (cover or title art)"
        elif min(f["px"]) < MIN_PX or min(f["w"], f["h"]) < MIN_PT:
            reason = "too small"
        elif seen[sig] >= 3:
            reason = "repeated ornament"
        f["skip"] = reason
        keep.append(f)
    # save the image files that are used
    out_dir.mkdir(exist_ok=True)
    for f in keep:
        if f["skip"]:
            continue
        page = reader.pages[f["page"] - 1]
        want = f["name"].lstrip("/")
        for im in page.images:
            if im.name.rsplit(".", 1)[0] == want:
                fn = f"p{f['page']:04d}_{want}.{im.name.rsplit('.', 1)[-1] if '.' in im.name else 'png'}"
                try:
                    im.image.convert("RGB").save(out_dir / (fn.rsplit(".", 1)[0] + ".jpg"), quality=90)
                    f["file"] = fn.rsplit(".", 1)[0] + ".jpg"
                except Exception:
                    (out_dir / fn).write_bytes(im.data)
                    f["file"] = fn
                break
        if not f.get("file"):
            f["skip"] = "could not save"
    (book.dir("extract") / "images.json").write_text(json.dumps(keep, indent=1, ensure_ascii=False))
    return keep


def load(book):
    f = book.dir("extract") / "images.json"
    if not f.exists():
        return extract(book)
    return json.loads(f.read_text())


def anchors(images, chapters_en):
    """chapters_en: [(chapter meta, english paragraphs)]. Returns {chapter id: [(para index, image, caption?)]}."""
    out = {}
    for img in images:
        if img.get("skip"):
            continue
        for ch, en in chapters_en:
            a, b = ch.get("pages", [0, 0])
            if not (a <= img["page"] <= b):
                continue
            k_en = [key(p) for p in en]
            idx = None
            for line in img["below"]:
                k = key(line)[:40]
                if len(k) < 8:
                    continue
                idx = next((j for j, kp in enumerate(k_en) if k in kp), None)
                if idx is not None:
                    break
            if idx is None:  # nothing below: place after the paragraph above
                for line in reversed(img["above"]):
                    k = key(line)[:40]
                    j = next((j for j, kp in enumerate(k_en) if len(k) >= 8 and k in kp), None)
                    if j is not None:
                        idx = j + 1
                        break
            if idx is None:
                idx = len(en)
            cap = (idx < len(en) and len(en[idx]) < 220 and not en[idx].startswith("#")
                   and img.get("below_gap") is not None and img["below_gap"] < 40)
            out.setdefault(ch["id"], []).append((idx, img, cap))
            break
    return out
