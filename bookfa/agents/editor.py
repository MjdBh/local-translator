"""Agent 4 - Editor: checks the Persian draft against the English, fixes it, enforces the glossary.

Speed: the model returns only small replacements ("old" -> "new") instead of rewriting every
paragraph, because writing text is the slow part. Windows run in parallel. A paragraph whose
replacement cannot be applied is rewritten in full as a fallback.
"""
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from ..book import glossary_lines, is_stale, read_paras, sha, terms_in, write_paras
from ..config import CONFIG
from ..llm import ask_json, model_exists, unload
from .. import lint
from ..persian import latin_ratio, normalize
from ..progress import Progress
from ..rules import ALL_RULES

FIX_SYS = """You are the senior Persian copy-editor of a professional publishing house.
You get numbered English paragraphs ([n] EN) and their Persian draft translation ([n] FA).
Do NOT rewrite whole paragraphs. List only the small corrections that are needed.
Look for: mistranslation, omission, addition, wrong glossary term, wrong person or tense,
awkward or machine-sounding Persian (follow the style rules below), wrong punctuation.
For every paragraph that needs a change give replacements:
  {"n": 3, "fix": [{"old": "exact words copied from the Persian draft", "new": "corrected words"}]}
"old" must be copied exactly from the draft, 2 to 12 words, long enough to be unique in that paragraph.
If a whole sentence must change, "old" is that sentence. Leave out paragraphs that are already good.
Return JSON: {"edits":[...], "issues":["short note for each important fix"]}
Return {"edits":[],"issues":[]} when nothing needs changing.

<<RULES>>
Translation brief:
<<STYLE>>"""

EDIT_SYS = """You are the senior Persian copy-editor of a professional publishing house.
You receive numbered English source paragraphs and their Persian draft translation.
For every paragraph:
1. Fix mistranslations, omissions, additions and wrong tone, by comparing with the English.
2. Use the glossary renderings exactly, every time.
3. Make the Persian fluent, natural, formal written Persian (نثر کتابی), correct grammar and spelling,
   Persian punctuation (، ؛ ؟ « »), half-space (نیم‌فاصله) in words like می‌شود and کتاب‌ها.
4. Keep headings short. Keep '#' marks at the start of headings.
5. Remove machine-Persian habits by following the style rules below.
Do not merge or split paragraphs.
Return JSON: {{"paragraphs":["edited paragraph 1", ...], "issues":["short note on each important fix"]}}
The "paragraphs" list must have exactly {n} items, in the same order.

{rules}
Translation brief:
{style}

Glossary for this passage:
{glossary}"""

ZW = "\u200c"


def _find(par, old):
    """Locate `old` in `par`, ignoring spaces and half-spaces (models often drop or add them)."""
    idx = [i for i, ch in enumerate(par) if ch not in (ZW, " ")]
    plain = "".join(par[i] for i in idx)
    needle = old.replace(ZW, "").replace(" ", "")
    if not needle:
        return None
    pos = plain.find(needle)
    if pos < 0:
        return None
    return idx[pos], idx[pos + len(needle) - 1] + 1


def apply_fixes(par, fixes):
    """Apply [{"old","new"}] to one paragraph. Returns (new paragraph, [fixes that did not match])."""
    failed = []
    for fx in fixes if isinstance(fixes, list) else []:
        if not isinstance(fx, dict):
            continue
        old, new = str(fx.get("old", "")), str(fx.get("new", ""))
        if not old.strip() or old == new:
            continue
        span = _find(par, old)
        if span is None:
            failed.append(fx)
        else:
            par = par[:span[0]] + new + par[span[1]:]
    return par, failed


BT_SYS = """Translate this Persian text into plain English, paragraph by paragraph, as faithfully as you can.
Translate only what the Persian says. Do not guess what an original might have said.
Return JSON: {"paragraphs":["English of paragraph 1", ...]} with exactly the same number of items."""

CMP_SYS = """You compare numbered English ORIGINAL paragraphs with numbered BACK-TRANSLATION paragraphs
(English made from a Persian translation). Report only real meaning problems: something omitted, added,
made stronger or weaker (hedges like may / might / suggests), a changed number, unit, name or negation.
Ignore wording and style differences.
Return JSON: {"problems":[{"n":paragraph number,"severity":"high or medium","issue":"short description"}]}.
Return an empty list when the meaning is the same."""


def _backtranslate(model, start, en, fa, cache, save):
    """Back-translate the edited Persian, then compare with the English. Returns problem strings."""
    key = sha("bt" + model + "".join(fa))
    if key in cache:
        data = cache[key]
    else:
        back = ask_json(model, BT_SYS, "\n\n".join(f"[{i + 1}] {p}" for i, p in enumerate(fa))) or {}
        parts = back.get("paragraphs")
        if not (isinstance(parts, list) and len(parts) == len(en)):
            return None
        pairs = "\n\n".join(f"[{i + 1}] ORIGINAL: {a}\n[{i + 1}] BACK-TRANSLATION: {b}"
                            for i, (a, b) in enumerate(zip(en, parts)))
        data = ask_json(model, CMP_SYS, pairs) or {"problems": []}
        save(key, data)
    out = []
    for pr in data.get("problems", []):
        try:
            n = start + int(pr.get("n"))
        except (TypeError, ValueError):
            continue
        out.append((pr.get("severity", "medium"), f"¶{n}: back-translation [{pr.get('severity', 'medium')}] {pr.get('issue', '')}"))
    return out


FA_TO_EN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
NUM = re.compile(r"(?<![\w.:])\d+(?::\d{2})?(?:[.,]\d+)?(?![\w])")


def _numbers(text):
    t = text.translate(FA_TO_EN_DIGITS).replace("٫", ".").replace("٬", ",")
    t = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", t)  # 1,000 -> 1000
    return {m.replace(",", ".") for m in NUM.findall(t)}


def _check(en_paras, fa_paras, glossary):
    """Deterministic QA: numbers, glossary use and untranslated text."""
    problems = []
    for i, (en, fa) in enumerate(zip(en_paras, fa_paras), 1):
        missing = sorted(n for n in _numbers(en) - _numbers(fa) if len(n) > 1)
        if missing:
            problems.append(f"¶{i}: number(s) {', '.join(missing[:5])} not found in the Persian (may be spelled out)")
        for g in terms_in(en, glossary):
            core = re.split(r"\s*[(（]", g["fa"])[0].strip() or g["fa"]  # "REM (خواب سریع)" -> "REM"
            if normalize(core) not in fa and core not in fa:
                problems.append(f"¶{i}: glossary `{g['en']}` -> `{g['fa']}` not found")
        if latin_ratio(fa) > 0.3:
            problems.append(f"¶{i}: looks untranslated")
    return problems


def _pick_model():
    wanted = CONFIG["models"].get("editor") or CONFIG["models"]["general"]
    if wanted != CONFIG["models"]["general"] and not model_exists(wanted):
        print(f"  edit: model {wanted} is not installed (ollama pull {wanted}); using {CONFIG['models']['general']}")
        return CONFIG["models"]["general"]
    return wanted


def _window(model, s, e, f, glossary, style, cache, save, bt_every, win):
    """Edit one window of paragraphs. Returns (new paragraphs, issues, problems, from_cache, notes)."""
    hits = terms_in(" ".join(e), glossary)
    system = FIX_SYS.replace("<<RULES>>", ALL_RULES).replace("<<STYLE>>", style[:2000])
    user = ("Glossary for this passage:\n" + (glossary_lines(hits) or "(none)") + "\n\nParagraphs:\n"
            + "\n\n".join(f"[{s + k + 1}] EN: {a}\n[{s + k + 1}] FA: {b}" for k, (a, b) in enumerate(zip(e, f))))
    key = sha(model + system + user)
    cached = key in cache
    if cached:
        data = cache[key]
    else:
        try:
            data = ask_json(model, system, user, max_tokens=2500) or {}
        except Exception as ex:  # a stuck or failed call: keep the draft for this window
            data = {"_error": str(ex)[:120]}
    notes, issues, new = [], [], list(f)
    edits = data.get("edits")
    if not isinstance(edits, list):
        notes.append(f"¶{s + 1}-{s + len(e)}: editor answer unusable, draft kept")
    else:
        if not cached:
            save(key, data)
        issues = [str(x) for x in data.get("issues", []) if x]
        for ed in edits:
            try:
                k = int(ed.get("n")) - s - 1
            except (TypeError, ValueError, AttributeError):
                continue
            if not 0 <= k < len(f):
                continue
            new[k], failed = apply_fixes(new[k], ed.get("fix"))
            for fx in failed:  # no extra model call: list it so you can apply it by hand
                notes.append(f"¶{s + k + 1}: could not apply «{str(fx.get('old'))[:60]}» -> «{str(fx.get('new'))[:60]}»")
    problems = []
    if bt_every and (s // win) % bt_every == 0:
        found = _backtranslate(model, s, e, new, cache, save)
        problems = found if found is not None else None
    return new, issues, problems, cached, notes


def run(book, force=False, only=None, **_):
    model = _pick_model()
    win = CONFIG["edit_window_paragraphs"]
    workers = max(1, int(CONFIG.get("parallel", 2)))
    bt_every = int(CONFIG.get("backtranslate_every", 6))
    glossary, style = book.glossary(), book.style()
    todo = []
    for ch in book.chapters(only):
        en_f, draft_f, out = book.en_file(ch), book.fa_draft(ch), book.fa_edited(ch)
        if not draft_f.exists():
            print(f"  edit: {ch['id']} has no draft yet, skipped")
        elif not force and not is_stale(out, en_f, draft_f, book.glossary_file, book.style_file):
            print(f"  edit: {ch['id']} up to date")
        else:
            en, fa = read_paras(en_f), read_paras(draft_f)
            if len(en) != len(fa):
                raise SystemExit(f"Chapter {ch['id']}: {len(en)} English vs {len(fa)} Persian paragraphs. "
                                 f"Fix {draft_f} so each paragraph matches (blank line between paragraphs).")
            todo.append((ch, en, fa))
    if not todo:
        return
    total = sum(len(p) for _, en, _ in todo for p in en)
    print(f"  edit: {len(todo)} chapters, {total:,} chars, model {model}, {workers} calls at once\n")
    for other in {CONFIG["models"]["translator"], CONFIG["models"]["general"]} - {model}:
        unload(other)  # free memory so the editor model loads alone
    prog = Progress(book, "edit", total)
    lock = threading.Lock()
    for ch, en, fa in todo:
        out = book.fa_edited(ch)
        prog.set_chapter(ch["id"], ch["title"], len(en))
        cache_f = out.with_suffix(".cache.jsonl")
        cache = {}
        if cache_f.exists() and not force:
            for line in cache_f.read_text().splitlines():
                try:
                    d = json.loads(line)
                    cache[d["k"]] = d["v"]
                except (ValueError, KeyError):
                    pass
        results, issues, bt_problems = {}, [], []
        with open(cache_f, "a", encoding="utf-8") as cf:
            def save(key, data):
                with lock:
                    cf.write(json.dumps({"k": key, "v": data}, ensure_ascii=False) + "\n")
                    cf.flush()

            def work(s):
                e, f = en[s:s + win], fa[s:s + win]
                label = f"¶{s + 1}-{s + len(e)}"
                prog.call_start(label)
                prog.count("model calls")
                try:
                    return s, e, _window(model, s, e, f, glossary, style, cache, save, bt_every, win)
                finally:
                    prog.call_end(label)

            with ThreadPoolExecutor(workers) as pool:
                for fut in as_completed([pool.submit(work, s) for s in range(0, len(en), win)]):
                    s, e, (new, iss, problems, cached, notes) = fut.result()
                    results[s] = new
                    issues += iss
                    prog.count("fixes", len(iss))
                    for n in notes:
                        issues.append(n)
                        prog.count("fallbacks")
                        prog.note(f"  ! {n}")
                    if problems is None:
                        prog.count("bt skipped")
                    elif problems != []:
                        for sev, text in problems:
                            bt_problems.append(text)
                            prog.count("bt problems")
                            if sev == "high":
                                prog.note(f"  ! {text}")
                    if problems is not None and not cached and bt_every and (s // win) % bt_every == 0:
                        prog.count("bt checked")
                    prog.advance(sum(map(len, e)), len(e), cached=cached)
        edited = [p for s in sorted(results) for p in results[s]]
        prog.doing(f"chapter {ch['id']}: Persian typography + glossary check")
        edited = [lint.fix(normalize(p)) for p in edited]
        write_paras(out, edited)
        qa = _check(en, edited, glossary) + bt_problems
        style_flags = lint.report_lines(lint.flags(edited))
        prog.count("open issues", len(qa))
        report = out.with_suffix(".report.md")
        report.write_text(f"# Chapter {ch['id']}: {ch['title']}\n\n## Editor fixes\n"
                          + "\n".join(f"- {x}" for x in issues)
                          + "\n\n## Needs your review\n" + ("\n".join(f"- {x}" for x in qa) or "- none")
                          + "\n\n## Style flags (linter, not changed)\n" + ("\n".join(style_flags) or "- none")
                          + "\n", encoding="utf-8")
        prog.chapter_done(ch["id"], f"done, {len(issues)} fixes, {len(qa)} open")
        prog.note(f"  ✔ chapter {ch['id']} done: {len(issues)} fixes, {len(qa)} open issues -> {report.name}")
    prog.finish("edit finished")
