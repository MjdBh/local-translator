"""Agent 4 - Editor: checks the Persian draft against the English, fixes it, enforces the glossary."""
import re

from ..book import glossary_lines, is_stale, read_paras, terms_in, write_paras
from ..config import CONFIG
from ..llm import ask_json
from ..persian import latin_ratio, normalize

EDIT_SYS = """You are the senior Persian copy-editor of a professional publishing house.
You receive numbered English source paragraphs and their Persian draft translation.
For every paragraph:
1. Fix mistranslations, omissions, additions and wrong tone, by comparing with the English.
2. Use the glossary renderings exactly, every time.
3. Make the Persian fluent, natural, formal written Persian (نثر کتابی), correct grammar and spelling,
   Persian punctuation (، ؛ ؟ « »), half-space (نیم‌فاصله) in words like می‌شود and کتاب‌ها.
4. Keep headings short. Keep '#' marks at the start of headings.
Do not merge or split paragraphs.
Return JSON: {{"paragraphs":["edited paragraph 1", ...], "issues":["short note on each important fix"]}}
The "paragraphs" list must have exactly {n} items, in the same order.

Translation brief:
{style}

Glossary for this passage:
{glossary}"""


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
    for ch in book.chapters(only):
        en_f, draft_f, out = book.en_file(ch), book.fa_draft(ch), book.fa_edited(ch)
        if not draft_f.exists():
            print(f"  edit: {ch['id']} has no draft yet, skipped")
            continue
        if not force and not is_stale(out, en_f, draft_f, book.glossary_file, book.style_file):
            print(f"  edit: {ch['id']} up to date")
            continue
        en, fa = read_paras(en_f), read_paras(draft_f)
        if len(en) != len(fa):
            raise SystemExit(f"Chapter {ch['id']}: {len(en)} English vs {len(fa)} Persian paragraphs. "
                             f"Fix {draft_f} so each paragraph matches (blank line between paragraphs).")
        edited, issues = [], []
        for s in range(0, len(en), win):
            e, f = en[s:s + win], fa[s:s + win]
            hits = terms_in(" ".join(e), glossary)
            sys = EDIT_SYS.format(n=len(e), style=style[:2000], glossary=glossary_lines(hits) or "(none)")
            ctx = f"Previous edited paragraph (context only):\n{edited[-1]}\n\n" if edited else ""
            user = ctx + "\n\n".join(f"[{s + k + 1}] EN: {a}\n[{s + k + 1}] FA: {b}"
                                     for k, (a, b) in enumerate(zip(e, f)))
            data = ask_json(model, sys, user) or {}
            new = data.get("paragraphs")
            if isinstance(new, list) and len(new) == len(f) and all(isinstance(x, str) and x.strip() for x in new):
                edited += [x.strip() for x in new]
                issues += [str(x) for x in data.get("issues", [])]
            else:
                edited += f
                issues.append(f"¶{s + 1}-{s + len(f)}: editor output unusable, draft kept")
            print(f"\r  edit: {ch['id']} {len(edited)}/{len(en)}", end="", flush=True)
        edited = [normalize(p) for p in edited]
        write_paras(out, edited)
        qa = _check(en, edited, glossary)
        report = out.with_suffix(".report.md")
        report.write_text(f"# Chapter {ch['id']}: {ch['title']}\n\n## Editor fixes\n"
                          + "\n".join(f"- {x}" for x in issues)
                          + "\n\n## Needs your review\n" + ("\n".join(f"- {x}" for x in qa) or "- none")
                          + "\n", encoding="utf-8")
        print(f"\r  edit: {ch['id']} done, {len(issues)} fixes, {len(qa)} open issues -> {report.name}")
