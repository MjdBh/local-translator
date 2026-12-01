"""Agent 4 - Editor: checks the Persian draft against the English, fixes it, enforces the glossary."""
import json
import re

from ..book import glossary_lines, is_stale, read_paras, sha, terms_in, write_paras
from ..config import CONFIG
from ..llm import ask_json, unload
from .. import lint
from ..persian import latin_ratio, normalize
from ..progress import Progress
from ..rules import ALL_RULES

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


BT_SYS = """Translate this Persian text into plain English, paragraph by paragraph, as faithfully as you can.
Translate only what the Persian says. Do not guess what an original might have said.
Return JSON: {"paragraphs":["English of paragraph 1", ...]} with exactly the same number of items."""

CMP_SYS = """You compare numbered English ORIGINAL paragraphs with numbered BACK-TRANSLATION paragraphs
(English made from a Persian translation). Report only real meaning problems: something omitted, added,
made stronger or weaker (hedges like may / might / suggests), a changed number, unit, name or negation.
Ignore wording and style differences.
Return JSON: {"problems":[{"n":paragraph number,"severity":"high or medium","issue":"short description"}]}.
Return an empty list when the meaning is the same."""


def _backtranslate(model, start, en, fa, cache, cf):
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
        cf.write(json.dumps({"k": key, "v": data}, ensure_ascii=False) + "\n")
        cf.flush()
    out = []
    for pr in data.get("problems", []):
        try:
            n = start + int(pr.get("n"))
        except (TypeError, ValueError):
            continue
        out.append((pr.get("severity", "medium"), f"¶{n}: back-translation [{pr.get('severity', 'medium')}] {pr.get('issue', '')}"))
    return out


def _check(en_paras, fa_paras, glossary):
    """Deterministic QA: glossary use and untranslated text."""
    problems = []
    for i, (en, fa) in enumerate(zip(en_paras, fa_paras), 1):
        for g in terms_in(en, glossary):
            core = re.split(r"\s*[(（]", g["fa"])[0].strip() or g["fa"]  # "REM (خواب سریع)" -> "REM"
            if normalize(core) not in fa and core not in fa:
                problems.append(f"¶{i}: glossary `{g['en']}` -> `{g['fa']}` not found")
        if latin_ratio(fa) > 0.3:
            problems.append(f"¶{i}: looks untranslated")
    return problems


def run(book, force=False, only=None, **_):
    model = CONFIG["models"]["general"]
    win = CONFIG["edit_window_paragraphs"]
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
    print(f"  edit: {len(todo)} chapters, {total:,} chars, model {model}\n")
    tr = CONFIG["models"]["translator"]
    if tr != model:
        print(f"  edit: freeing memory (unloading {tr}), then loading {model}; the first call can take a few minutes")
        unload(tr)
    prog = Progress(book, "edit", total)
    for ch, en, fa in todo:
        out = book.fa_edited(ch)
        prog.set_chapter(ch["id"], ch["title"], len(en))
        cache_f = out.with_suffix(".cache.jsonl")
        cache = {}
        if cache_f.exists() and not force:
            for line in cache_f.read_text().splitlines():
                d = json.loads(line)
                cache[d["k"]] = d["v"]
        edited, issues, bt_problems = [], [], []
        with open(cache_f, "a", encoding="utf-8") as cf:
            for s in range(0, len(en), win):
                e, f = en[s:s + win], fa[s:s + win]
                label, n_chars = f"¶{s + 1}-{s + len(e)}", sum(map(len, e))
                hits = terms_in(" ".join(e), glossary)
                sys = EDIT_SYS.format(n=len(e), rules=ALL_RULES, style=style[:2000],
                                      glossary=glossary_lines(hits) or "(none)")
                ctx = f"Previous edited paragraph (context only):\n{edited[-1]}\n\n" if edited else ""
                user = ctx + "\n\n".join(f"[{s + k + 1}] EN: {a}\n[{s + k + 1}] FA: {b}"
                                         for k, (a, b) in enumerate(zip(e, f)))
                key = sha(model + sys + user)
                if key in cache:
                    data = cache[key]
                    prog.doing(f"{label}: already edited (cache)")
                else:
                    prog.doing(f"{label}: editing {len(e)} paragraphs with {model}, {len(hits)} glossary terms")
                    prog.count("model calls")
                    data = ask_json(model, sys, user) or {}
                new = data.get("paragraphs")
                if isinstance(new, list) and len(new) == len(f) and all(isinstance(x, str) and x.strip() for x in new):
                    edited += [x.strip() for x in new]
                    issues += [str(x) for x in data.get("issues", [])]
                    prog.count("fixes", len(data.get("issues", [])))
                    if key not in cache:
                        cf.write(json.dumps({"k": key, "v": data}, ensure_ascii=False) + "\n")
                        cf.flush()
                else:
                    edited += f
                    issues.append(f"{label}: editor output unusable, draft kept")
                    prog.count("draft kept")
                    prog.note(f"  ! {label}: editor answer unusable, draft kept")
                every = int(CONFIG.get("backtranslate_every", 3))
                if every and (s // win) % every == 0:
                    prog.doing(f"{label}: back-translation check (Persian -> English -> compare)")
                    prog.count("model calls", 2)
                    found = _backtranslate(model, s, e, edited[s:], cache, cf)
                    if found is None:
                        prog.count("bt skipped")
                    else:
                        prog.count("bt checked")
                        for sev, text in found:
                            bt_problems.append(text)
                            prog.count("bt problems")
                            if sev == "high":
                                prog.note(f"  ! {text}")
                prog.advance(n_chars, len(e), cached=key in cache)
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
