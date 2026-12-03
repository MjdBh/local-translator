"""Agent 2 - Terminologist: builds the book-wide glossary and style guide.

Fast path:
1. Count candidate terms over the whole book with plain Python (names, acronyms, recurring phrases).
2. Send only the candidate list (with one example sentence each) to the model, in parallel batches.
3. Save after every batch, so a stop resumes and glossary.csv fills while it runs.
"""
import json
import re
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

from ..book import is_stale, sha
from ..config import CONFIG
from ..llm import ask_json

TERM_SYS = """You are a senior terminologist preparing an English-to-Persian book translation.
You get candidate terms from the book, each with how often it appears and one example sentence.
Keep ONLY items that must be translated the same way in every chapter: proper names (people, places,
organisations), technical terms, key concepts, acronyms, titles of works. Drop ordinary words and phrases.
For each kept item give the standard Persian rendering used by professional Iranian publishers
(names transliterated in Persian script by common usage; acronyms: Persian form or keep the Latin form).
Return JSON: {"terms":[{"en":"exact candidate","fa":"Persian","type":"name|term|concept|acronym|title"}]}"""

STYLE_SYS = """You are a Persian publishing editor. Read the opening of an English book and write a translation brief.
Return JSON: {"title_fa":"Persian title for the book","author_fa":"author name in Persian script, or empty string if unknown",
"genre":"...","audience":"...","tone":"...",
"narration":"register of the narration, e.g. formal written Persian",
"dialogue":"how speech and quotes should sound (spoken forms or written forms) and why",
"address":"default for you: «شما» or «تو», and when it changes",
"rules":["6-10 concrete rules for the Persian translation: register (formal written Persian), sentence length,
how to treat names, numbers, quotations, footnotes, and anything specific to this book"]}"""

STOP = set("""a an the and or but if of to in on at by for with from as is are was were be been being this that
these those it its it's they them their there here he she his her we our you your i me my not no so than then
which who whom what when where why how all any each some such can could would should will may might must
do does did done have has had into over under about after before between through during also very more most
one two other only own same just like up out off down new first last many much us see per no vs etc
january february march april may june july august september october november december""".split())

BATCH = 50


def _sentences(text):
    return re.split(r"(?<=[.!?])\s+", text)


def candidates(text, limit=700):
    words = len(text.split())
    body = re.sub(r"^#+ .*$", "", text, flags=re.M)
    body = re.sub(r"https?://\S+|www\.\S+|\S+\.(?:org|com|gov)\S*|\bet al\b\.?", " ", body)
    plain = Counter(re.findall(r"\b[a-z][a-z'\-]+", body))  # words seen in lowercase
    capital = Counter(re.findall(r"\b[A-Z][a-zA-Z'\-]+", body))
    found = Counter()
    # Capitalised phrases (names, titles). A single word must be capitalised most of the time,
    # otherwise it is just an ordinary word at the start of a sentence.
    for m in re.finditer(r"\b[A-Z][a-zA-Z'\-]+(?:\s+(?:of|the|de|and|for|von|van)?\s*[A-Z][a-zA-Z'\-]+)*", body):
        ph = m.group(0).strip()
        first = ph.split()[0]
        if first.lower() in STOP:
            if " " not in ph:
                continue
            ph = ph.split(" ", 1)[1]
            first = ph.split()[0]
        if " " in ph and ph.isupper():  # ALL-CAPS heading, not a name
            continue
        if " " not in ph and plain[ph.lower()] > 0.25 * capital[ph]:
            continue
        found[ph] += 1
    # Acronyms
    for a in re.findall(r"\b[A-Z][A-Z0-9]{1,7}s?\b", body):
        if a.lower() not in STOP and plain[a.lower()] < 3:  # skip ALL-CAPS headings like HOW IT WORKS
            found[a] += 1
    # Recurring lowercase 2-3 word phrases (technical terms)
    toks = re.findall(r"[a-z][a-z\-]+", body.lower())
    min_phrase = max(4, words // 40000)
    grams = Counter()
    for n in (2, 3):
        for i in range(len(toks) - n + 1):
            g = toks[i:i + n]
            if g[0] in STOP or g[-1] in STOP:
                continue
            grams[" ".join(g)] += 1
    for g, c in grams.items():
        if c >= min_phrase:
            found[g] = c
    keep = [(t, c) for t, c in found.items() if c >= 2 and len(t) > 1]
    keep.sort(key=lambda x: -x[1])
    return keep[:limit]


def _example(term, sentences):
    pat = re.compile(r"(?<![A-Za-z])" + re.escape(term) + r"(?![A-Za-z])", re.I)
    for s in sentences:
        if 30 < len(s) < 300 and pat.search(s):
            return s.strip()
    return ""


def run(book, force=False, **_):
    model = CONFIG["models"]["general"]
    workers = int(CONFIG.get("parallel", 2))
    chapters = book.chapters()
    en_files = [book.en_file(c) for c in chapters]
    if not force and not is_stale(book.glossary_file, book.meta_file, *en_files):
        print("  glossary: up to date (use --force to redo)")
        return
    all_text = "\n\n".join(f.read_text() for f in en_files)
    work = book.dir("glossary") / "batches"
    work.mkdir(exist_ok=True)
    if force:
        for f in work.glob("*.json"):
            f.unlink()

    # 1) style brief (one call)
    meta = book.meta()
    if force or not book.style_file.exists():
        head = f"Title: {meta['title']}\nAuthor: {meta.get('author') or 'unknown'}\n\n"
        s = ask_json(model, STYLE_SYS, head + all_text[:9000]) or {}
        meta["title_fa"] = meta.get("title_fa") or s.get("title_fa", "")
        if meta.get("author") and not meta.get("author_fa"):  # never invent an author
            meta["author_fa"] = s.get("author_fa", "")
        book.save_meta(meta)
        rules = "\n".join(f"- {r}" for r in s.get("rules", []))
        book.style_file.write_text(
            f"# Translation brief\n\nBook: {meta['title']} / {meta['title_fa']}\n"
            f"Genre: {s.get('genre','')}\nAudience: {s.get('audience','')}\nTone: {s.get('tone','')}\n"
            f"Narration: {s.get('narration','')}\nDialogue: {s.get('dialogue','')}\nAddress: {s.get('address','')}\n\n"
            f"## Rules\n{rules}\n", encoding="utf-8")
        print("  glossary: style brief written")

    # 2) candidates, counted in Python
    cands = candidates(all_text)
    sents = _sentences(all_text)
    counts = dict(cands)
    batches = [cands[i:i + BATCH] for i in range(0, len(cands), BATCH)]
    print(f"  glossary: {len(cands)} candidate terms -> {len(batches)} batches, {workers} in parallel")

    # 3) model decides + translates, batches in parallel, each saved on finish
    human = {r["en"].lower(): r for r in book.glossary()}
    lock = threading.Lock()
    results = {}

    def save_csv():
        rows = {}
        for terms in results.values():
            for t in terms:
                en, fa = str(t.get("en", "")).strip(), str(t.get("fa", "")).strip()
                if en and fa:
                    rows.setdefault(en.lower(), {"en": en, "fa": fa, "type": t.get("type", "term"),
                                                 "count": counts.get(en, ""), "note": ""})
        rows.update(human)  # your own edits always win
        book.save_glossary(sorted(rows.values(), key=lambda r: -int(r.get("count") or 0)))
        return len(rows)

    def do(batch):
        f = work / f"{sha(json.dumps(batch))}.json"
        if f.exists():
            return f, json.loads(f.read_text())
        listing = "\n".join(f"- {t} (x{c}): {_example(t, sents)[:220]}" for t, c in batch)
        data = ask_json(model, TERM_SYS, listing, num_ctx=8192) or {}
        terms = [t for t in data.get("terms", []) if isinstance(t, dict)]
        f.write_text(json.dumps(terms, ensure_ascii=False))
        return f, terms

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for fut in as_completed([pool.submit(do, b) for b in batches]):
            f, terms = fut.result()
            with lock:
                results[f.name] = terms
                done += 1
                n = save_csv()
            print(f"  glossary: batch {done}/{len(batches)} done, {n} terms saved", flush=True)
    print(f"  glossary: {save_csv()} terms -> {book.glossary_file}")
