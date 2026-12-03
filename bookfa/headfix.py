"""Headings the PDF split over two lines were translated line by line ("…پس از بیدار شدن، … قرار
بگیرید." + "بیدار شدن"). Joining the pieces repeats words. This translates the whole English title
once and saves it in 04_edit/heading_fixes.json; the typesetter uses it instead of the pieces.

New books do not need it: the Reader joins such headings before translation.
"""
import json

from .book import glossary_lines, read_paras, terms_in
from .config import CONFIG
from .llm import ask_json

SYS = """You translate one section title of a book from English to Persian for a professional publisher.
The title is a short instruction or topic. Write natural, formal written Persian, no em dash, no period at
the end unless the English title has two sentences. Use the glossary terms exactly.
Return JSON: {"fa": "Persian title"}

Glossary:
<<G>>"""


def path(book):
    return book.dir("edit") / "heading_fixes.json"


def load(book):
    f = path(book)
    return json.loads(f.read_text()) if f.exists() else {}


def split_headings(book):
    """English titles of headings that were joined from 2+ lines, with the joined Persian."""
    from . import headings
    from .structure import HeadingMap, parse_blocks

    hmap = HeadingMap(headings.load(book)["headings"])
    found = {}
    for ch in book.chapters():
        f = book.fa_edited(ch) if book.fa_edited(ch).exists() else book.fa_draft(ch)
        if not f.exists():
            continue
        fa, en = read_paras(f), read_paras(book.en_file(ch))
        if len(fa) != len(en):
            continue
        blocks, _ = parse_blocks(fa, en, hmap)
        for b in blocks:
            if b.get("merged"):
                found[b["en"]] = b["src"]
    return found


def run(book, prog_note=print):
    model = CONFIG["models"].get("editor") or CONFIG["models"]["general"]
    fixes = load(book)
    todo = {en: fa for en, fa in split_headings(book).items() if en not in fixes}
    if not todo:
        return fixes, 0
    glossary = book.glossary()
    done = 0
    for en, old in todo.items():
        sys = SYS.replace("<<G>>", glossary_lines(terms_in(en, glossary)) or "(none)")
        try:
            data = ask_json(model, sys, en, num_ctx=4096, max_tokens=200) or {}
        except Exception as ex:
            prog_note(f"  ! heading not retranslated ({str(ex)[:60]}): {en[:60]}")
            continue
        fa = str(data.get("fa", "")).strip().replace("—", "، ")
        if fa:
            fixes[en] = fa
            done += 1
            prog_note(f"  heading: «{old[:50]}» -> «{fa[:50]}»")
    path(book).write_text(json.dumps(fixes, ensure_ascii=False, indent=1), encoding="utf-8")
    return fixes, done
