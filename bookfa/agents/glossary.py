"""Agent 2 - Terminologist: builds the book-wide glossary and style guide."""
import re
from collections import Counter, defaultdict

from ..book import is_stale
from ..config import CONFIG
from ..llm import ask_json

TERM_SYS = """You are a senior terminologist preparing an English-to-Persian book translation.
From the English text, list the items that must be translated the SAME way in every chapter:
proper names (people, places, organisations), technical terms, key concepts, recurring phrases, acronyms, titles of works.
Skip common everyday words.
For each give the best standard Persian rendering used by professional Iranian publishers
(transliterate names in Persian script following common usage).
Return JSON: {"terms":[{"en":"...","fa":"...","type":"name|term|concept|acronym|title","note":"short reason or usage hint"}]}"""

REVIEW_SYS = """You are the chief editor of a Persian publishing house. Review this glossary for an English book.
Pick ONE final Persian rendering for each English entry, keep related terms consistent with each other,
prefer established Persian equivalents over loanwords where publishers commonly do so.
Return JSON: {"terms":[{"en":"...","fa":"...","note":"..."}]} with exactly the same "en" values."""

STYLE_SYS = """You are a Persian publishing editor. Read the opening of an English book and write a translation brief.
Return JSON: {"title_fa":"Persian title for the book","author_fa":"author name in Persian script, or empty string if unknown",
"genre":"...","audience":"...","tone":"...",
"rules":["6-10 concrete rules for the Persian translation: register (formal written Persian), sentence length,
how to treat names, numbers, quotations, footnotes, and anything specific to this book"]}"""


def _windows(text, size=10000):
    paras, cur = text.split("\n\n"), ""
    for p in paras:
        if len(cur) + len(p) > size and cur:
            yield cur
            cur = ""
        cur += p + "\n\n"
    if cur.strip():
        yield cur


def run(book, force=False, **_):
    model = CONFIG["models"]["general"]
    chapters = book.chapters()
    en_files = [book.en_file(c) for c in chapters]
    if not force and not is_stale(book.glossary_file, book.meta_file, *en_files):
        print("  glossary: up to date (use --force to redo)")
        return
    full = {c["id"]: book.en_file(c).read_text() for c in chapters}
    all_text = "\n\n".join(full.values())

    # 1) style brief
    meta = book.meta()
    head = f"Title: {meta['title']}\nAuthor: {meta.get('author') or 'unknown'}\n\n"
    s = ask_json(model, STYLE_SYS, head + all_text[:9000]) or {}
    meta["title_fa"] = meta.get("title_fa") or s.get("title_fa", "")
    if meta.get("author") and not meta.get("author_fa"):  # never invent an author
        meta["author_fa"] = s.get("author_fa", "")
    book.save_meta(meta)
    rules = "\n".join(f"- {r}" for r in s.get("rules", []))
    book.style_file.write_text(
        f"# Translation brief\n\nBook: {meta['title']} / {meta['title_fa']}\n"
        f"Genre: {s.get('genre','')}\nAudience: {s.get('audience','')}\nTone: {s.get('tone','')}\n\n"
        f"## Rules\n{rules}\n", encoding="utf-8")
    print("  glossary: style brief written")

    # 2) term mining per chapter
    proposals, types, notes = defaultdict(Counter), {}, {}
    for c in chapters:
        for i, win in enumerate(_windows(full[c["id"]])):
            data = ask_json(model, TERM_SYS, win) or {}
            for t in data.get("terms", []):
                en, fa = str(t.get("en", "")).strip(), str(t.get("fa", "")).strip()
                if not en or not fa or len(en) > 60:
                    continue
                key = en.lower()
                proposals[key][fa] += 1
                types.setdefault(key, (en, t.get("type", "term")))
                notes.setdefault(key, t.get("note", ""))
        print(f"  glossary: chapter {c['id']} mined, {len(proposals)} candidate terms")

    # 3) keep terms that recur (names/acronyms always)
    low = all_text.lower()
    rows = []
    for key, fas in proposals.items():
        en, typ = types[key]
        count = len(re.findall(r"(?<![a-z])" + re.escape(key) + r"(?![a-z])", low))
        if count >= 2 or typ in ("name", "acronym", "title"):
            rows.append({"en": en, "fa": fas.most_common(1)[0][0], "type": typ, "count": count,
                         "note": notes.get(key, ""), "_alts": list(fas)})

    # 4) chief-editor review for consistency
    rows.sort(key=lambda r: -r["count"])
    for i in range(0, len(rows), 60):
        batch = rows[i:i + 60]
        listing = "\n".join(f"- {r['en']} | options: {' / '.join(r['_alts'][:4])}" for r in batch)
        data = ask_json(model, REVIEW_SYS, listing) or {}
        final = {str(t.get("en", "")).lower(): t for t in data.get("terms", [])}
        for r in batch:
            t = final.get(r["en"].lower())
            if t and t.get("fa"):
                r["fa"] = t["fa"].strip()
                r["note"] = t.get("note") or r["note"]

    # 5) the human's earlier fixes win
    for old in book.glossary():
        for r in rows:
            if r["en"].lower() == old["en"].lower():
                r["fa"], r["note"] = old["fa"], old.get("note", r["note"])
                break
        else:
            rows.append(old)
    book.save_glossary(rows)
    print(f"  glossary: {len(rows)} terms -> {book.glossary_file}")
