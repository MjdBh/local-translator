"""Book workspace: folders, chapter list, paragraph files, glossary."""
import csv
import hashlib
import json
import re
from pathlib import Path

from .config import ROOT

STAGES = ["extract", "glossary", "translate", "edit", "polish", "typeset"]
DIRS = {"extract": "01_extract", "glossary": "02_glossary", "translate": "03_translate",
        "edit": "04_edit", "polish": "04_edit", "typeset": "05_typeset"}


def slugify(name):
    s = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower()
    return s[:60] or "book"


def sha(text):
    return hashlib.sha1(text.encode()).hexdigest()[:16]


class Book:
    def __init__(self, path):
        self.root = Path(path).resolve()
        if not (self.root / "00_source" / "book.pdf").exists():
            raise SystemExit(f"Not a book folder: {self.root}")

    @classmethod
    def create(cls, pdf, name=None):
        pdf = Path(pdf).expanduser().resolve()
        root = ROOT / "books" / slugify(name or pdf.stem)
        (root / "00_source").mkdir(parents=True, exist_ok=True)
        dst = root / "00_source" / "book.pdf"
        if not dst.exists():
            dst.write_bytes(pdf.read_bytes())
        return cls(root)

    # paths
    def dir(self, stage):
        d = self.root / DIRS[stage]
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def pdf(self):
        return self.root / "00_source" / "book.pdf"

    @property
    def meta_file(self):
        return self.dir("extract") / "book.json"

    @property
    def glossary_file(self):
        return self.dir("glossary") / "glossary.csv"

    @property
    def style_file(self):
        return self.dir("glossary") / "style.md"

    # metadata
    def meta(self):
        return json.loads(self.meta_file.read_text())

    def save_meta(self, meta):
        self.meta_file.write_text(json.dumps(meta, ensure_ascii=False, indent=2))

    def chapters(self, only=None):
        chs = [c for c in self.meta()["chapters"] if not c.get("skip")]
        if only:
            chs = [c for c in chs if c["id"] in only]
        return chs

    def en_file(self, ch):
        return self.dir("extract") / "chapters" / f"{ch['id']}.en.md"

    def fa_draft(self, ch):
        return self.dir("translate") / f"{ch['id']}.fa.md"

    def fa_edited(self, ch):
        return self.dir("edit") / f"{ch['id']}.fa.md"

    # glossary
    def glossary(self):
        if not self.glossary_file.exists():
            return []
        with open(self.glossary_file, encoding="utf-8-sig") as f:
            return [r for r in csv.DictReader(f) if r.get("en") and r.get("fa")]

    def save_glossary(self, rows):
        with open(self.glossary_file, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["en", "fa", "type", "count", "note"])
            w.writeheader()
            for r in rows:
                w.writerow({k: r.get(k, "") for k in w.fieldnames})

    def style(self):
        return self.style_file.read_text() if self.style_file.exists() else ""


def read_paras(path):
    text = Path(path).read_text(encoding="utf-8")
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def write_paras(path, paras):
    Path(path).write_text("\n\n".join(paras) + "\n", encoding="utf-8")


def is_stale(out, *inputs):
    out = Path(out)
    if not out.exists():
        return True
    t = out.stat().st_mtime
    return any(Path(i).exists() and Path(i).stat().st_mtime > t for i in inputs)


def terms_in(text, glossary):
    low = text.lower()
    hits = []
    for g in glossary:
        en = g["en"].lower()
        if en in low and re.search(r"(?<![a-z])" + re.escape(en) + r"(?![a-z])", low):
            hits.append(g)
    return hits


def glossary_lines(rows):
    return "\n".join(f"- {g['en']} => {g['fa']}" + (f"  ({g['note']})" if g.get("note") else "")
                     for g in rows)
