"""Polish: apply the style rules to the edited chapters (04_edit) in place.

1. Code finds every rule break in each paragraph: em dashes and machine-Persian phrases
   (bookfa.style_fix.PHRASES).
2. The model gets only those paragraphs, with the English and the exact phrases to fix, and returns
   small replacements ("old" -> "new"). Meaning must not change.
3. Any em dash still left is fixed by code (punctuation only).
4. Hand edits are kept: it works on the current 04_edit files, and saves the old file in
   04_edit/before_polish/ the first time.
"""
import json
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from ..book import read_paras, sha, write_paras
from ..config import CONFIG
from ..llm import ask_json, model_exists, unload
from ..progress import Progress
from ..style_fix import count_phrases, find_phrases, fix_dashes, safe_fix
from .editor import apply_fixes
from .. import headfix

SYS = """You are the senior Persian copy-editor of a professional publishing house.
For each numbered paragraph you get the English source, the Persian text, and a list of PROBLEMS:
exact phrases in the Persian that break the house style, each with a hint.
Fix only those problems. Rewrite as little as possible: the smallest span that makes the sentence natural.
Keep the meaning exactly: every fact, number, name, negation and hedge stays.
Never delete a clause or a word that carries meaning. Each "old" must contain the flagged phrase and be
at most one short clause long. Do not touch any other part of the paragraph.
Rules: no em dash (—): use a comma, a colon, a period or parentheses, whichever fits the sentence.
Active, plain verbs. If a flagged phrase is already the most natural choice in that sentence, leave it.
"old" must be copied exactly from the Persian text.
Return JSON: {"edits":[{"n": paragraph number, "fix":[{"old":"...","new":"..."}]}]}"""

BATCH = 6


def _problems(p):
    probs = [(m, hint) for _, m, hint in find_phrases(p)]
    if "—" in p or " – " in p:
        probs.append(("—" if "—" in p else "–", "em dash: not Persian punctuation; use a comma, colon, period or parentheses"))
    return probs


def run(book, force=False, only=None, **_):
    model = CONFIG["models"].get("editor") or CONFIG["models"]["general"]
    if not model_exists(model):
        model = CONFIG["models"]["general"]
    workers = max(1, int(CONFIG.get("parallel", 2)))
    todo = []
    for ch in book.chapters(only):
        f = book.fa_edited(ch)
        if not f.exists():
            print(f"  polish: {ch['id']} not edited yet, skipped")
            continue
        mark = f.with_suffix(".polished")
        if not force and mark.exists() and mark.stat().st_mtime >= f.stat().st_mtime:
            print(f"  polish: {ch['id']} already polished (use --force to redo)")
            continue
        en, fa = read_paras(book.en_file(ch)), read_paras(f)
        if len(en) != len(fa):
            print(f"  polish: {ch['id']} paragraph count differs from English, using Persian only")
            en = [""] * len(fa)
        idx = [i for i, p in enumerate(fa) if _problems(p)]
        todo.append((ch, f, en, fa, idx))
    _, n = headfix.run(book)
    if n:
        print(f"  polish: {n} split heading(s) translated as one title -> {headfix.path(book)}")
    if not todo:
        return
    before = count_phrases([p for _, _, _, fa, _ in todo for p in fa])
    total = sum(len(idx) for *_, idx in todo)
    print(f"  polish: {total} paragraphs to fix in {len(todo)} chapters, model {model}, {workers} calls at once\n")
    for other in {CONFIG["models"]["translator"]} - {model}:
        unload(other)
    prog = Progress(book, "polish", max(total, 1), unit="paragraphs")
    lock = threading.Lock()
    report = []
    for ch, f, en, fa, idx in todo:
        prog.set_chapter(ch["id"], ch["title"], max(len(idx), 1))
        backup = f.parent / "before_polish" / f.name
        if not backup.exists():
            backup.parent.mkdir(exist_ok=True)
            shutil.copyfile(f, backup)
        cache_f = f.with_suffix(".polish.jsonl")
        cache = {}
        if cache_f.exists() and not force:
            for line in cache_f.read_text().splitlines():
                try:
                    d = json.loads(line)
                    cache[d["k"]] = d["v"]
                except (ValueError, KeyError):
                    pass
        new = list(fa)
        unmatched, rejected = [], []
        batches = [idx[i:i + BATCH] for i in range(0, len(idx), BATCH)]
        with open(cache_f, "a", encoding="utf-8") as cf:
            def work(batch):
                parts = []
                for j in batch:
                    probs = "\n".join(f"   - «{m}»: {h}" for m, h in _problems(fa[j]))
                    parts.append(f"[{j + 1}] EN: {en[j]}\n[{j + 1}] FA: {fa[j]}\n[{j + 1}] PROBLEMS:\n{probs}")
                user = "\n\n".join(parts)
                key = sha(model + SYS + user)
                if key in cache:
                    return batch, cache[key], True
                label = f"¶{batch[0] + 1}…{batch[-1] + 1}"
                prog.call_start(label)
                prog.count("model calls")
                try:
                    data = ask_json(model, SYS, user, max_tokens=1500) or {}
                except Exception as ex:  # a stuck or failed call: skip this batch, keep going
                    prog.count("failed calls")
                    prog.note(f"  ! {label}: model call failed, batch skipped ({str(ex)[:80]})")
                    return batch, {}, True  # not cached: it is tried again next run
                finally:
                    prog.call_end(label)
                with lock:
                    cf.write(json.dumps({"k": key, "v": data}, ensure_ascii=False) + "\n")
                    cf.flush()
                return batch, data, False

            with ThreadPoolExecutor(workers) as pool:
                for fut in as_completed([pool.submit(work, b) for b in batches]):
                    batch, data, cached = fut.result()
                    for ed in data.get("edits") or []:
                        try:
                            j = int(ed.get("n")) - 1
                        except (TypeError, ValueError, AttributeError):
                            continue
                        if j not in batch:
                            continue
                        flagged = [m for m, _ in _problems(fa[j])]
                        good = []
                        for fx in ed.get("fix") or []:
                            if not isinstance(fx, dict):
                                continue
                            why = safe_fix(str(fx.get("old", "")), str(fx.get("new", "")), flagged)
                            if why:
                                rejected.append((j, fx, why))
                                prog.count("rejected")
                            else:
                                good.append(fx)
                        new[j], failed = apply_fixes(new[j], good)
                        prog.count("fixes", len(good) - len(failed))
                        unmatched += [(j, fx) for fx in failed]
                    prog.advance(len(batch), len(batch), cached=cached)
        dashes = 0
        for j in range(len(new)):
            new[j], n = fix_dashes(new[j])
            dashes += n
        prog.count("dashes by code", dashes)
        write_paras(f, new)
        f.with_suffix(".polished").write_text("done\n")
        changed = sum(1 for a, b in zip(fa, new) if a != b)
        report.append((ch, changed, unmatched, rejected))
        prog.chapter_done(ch["id"], f"{changed} paragraphs changed")
        prog.note(f"  ✔ chapter {ch['id']}: {changed} paragraphs changed, {len(rejected)} unsafe fixes rejected, "
                  f"{len(unmatched)} did not match")
    prog.finish("polish finished")
    after = count_phrases([p for ch, f, *_ in todo for p in read_paras(f)])
    lines = ["# Polish report", "", "| Rule | Before | After |", "|---|---|---|"]
    lines += [f"| {k} | {before[k]} | {after[k]} |" for k in before]
    lines += ["", "Phrases still left were judged natural by the editor, or are inside quotes.", ""]
    for ch, changed, unmatched, rejected in report:
        if rejected:
            lines.append(f"## {ch['id']} {ch['title']}: fixes rejected as unsafe (not applied)")
            lines += [f"- ¶{j + 1} ({why}): «{fx.get('old', '')}» -> «{fx.get('new', '')}»" for j, fx, why in rejected[:60]]
        if unmatched:
            lines.append(f"## {ch['id']} {ch['title']}: fixes that did not match the text")
            lines += [f"- ¶{j + 1}: «{fx.get('old', '')}» -> «{fx.get('new', '')}»" for j, fx in unmatched[:40]]
    out = book.dir("edit") / "polish_report.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n  " + "\n  ".join(lines[2:4 + len(before)]))
    print(f"  polish: report -> {out}\n  polish: old files kept in {book.dir('edit') / 'before_polish'}")
