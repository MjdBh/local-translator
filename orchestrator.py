#!/usr/bin/env python3
"""Orchestrator: runs the book agents in order, pauses for your review, keeps state.

  ./book start ~/Books/mybook.pdf        # new book, runs stage 1 then pauses
  ./book run mybook                      # next stage, then pause
  ./book run mybook --auto               # all remaining stages, no pauses
  ./book run mybook --from edit          # redo from a stage (after you fixed files)
  ./book stage translate mybook --only 03 --force
  ./book status mybook
  ./book lint mybook                       # Persian style flags (linter) -> lint.md
  ./book audio mybook                      # audio book (tiny-ava, offline)
  ./book check
"""
import argparse
import json
import shutil
import sys
import time
from pathlib import Path

from bookfa.agents import editor, extractor, glossary, polish, translator, typesetter
from bookfa.book import STAGES, Book
from bookfa.config import CONFIG, ROOT
from bookfa.llm import model_exists

AGENTS = {"extract": extractor, "glossary": glossary, "translate": translator,
          "edit": editor, "polish": polish, "typeset": typesetter}

REVIEW = {
    "extract": "Check the chapters: {d}/01_extract/chapters/*.en.md\n"
               "  In {d}/01_extract/book.json set \"skip\": true/false per chapter, fix titles.",
    "glossary": "Edit the glossary (Excel or any editor): {d}/02_glossary/glossary.csv\n"
                "  Edit the brief: {d}/02_glossary/style.md  and Persian title in 01_extract/book.json",
    "translate": "Drafts: {d}/03_translate/*.fa.md (one paragraph per English paragraph).",
    "edit": "Read the reports: {d}/04_edit/*.report.md and fix {d}/04_edit/*.fa.md directly.\n"
            "  Set \"translator_fa\" in 01_extract/book.json for the cover.",
    "polish": "Before/after counts: {d}/04_edit/polish_report.md (old files in 04_edit/before_polish/).",
    "typeset": "Final PDF: {d}/05_typeset/",
}


def load_state(book):
    f = book.root / "state.json"
    return json.loads(f.read_text()) if f.exists() else {"done": {}}


def save_state(book, st):
    (book.root / "state.json").write_text(json.dumps(st, indent=2))


def resolve(name):
    p = Path(name).expanduser()
    if not p.exists():
        p = ROOT / "books" / name
    return Book(p)


def run_stage(book, stage, st, **kw):
    print(f"\n== [{STAGES.index(stage) + 1}/{len(STAGES)}] {stage} agent: {WHAT[stage]} ==")
    t = time.time()
    AGENTS[stage].run(book, **kw)
    st["done"][stage] = time.strftime("%Y-%m-%d %H:%M")
    save_state(book, st)
    print(f"   finished in {(time.time() - t) / 60:.1f} min")


def summary(book):
    lines, total = [], 0
    for ch in book.chapters():
        r = book.fa_edited(ch).with_suffix(".report.md")
        if r.exists():
            open_items = r.read_text().split("## Needs your review")[-1].count("\n- ¶")
            total += open_items
            lines.append(f"| {ch['id']} | {ch['title'][:50]} | {open_items} |")
    if lines:
        txt = "# Review summary\n\n| Ch | Title | Open issues |\n|---|---|---|\n" + "\n".join(lines) + "\n"
        (book.root / "review.md").write_text(txt, encoding="utf-8")
        print(f"   {total} open issues across chapters -> {book.root / 'review.md'}")


def cmd_run(book, a):
    st = load_state(book)
    if a.from_stage:
        for s in STAGES[STAGES.index(a.from_stage):]:
            st["done"].pop(s, None)
    todo = [s for s in STAGES if s not in st["done"]]
    if a.to_stage:
        todo = [s for s in todo if STAGES.index(s) <= STAGES.index(a.to_stage)]
    if not todo:
        print("All stages done. Use --from <stage> to redo.")
        return
    for s in todo if a.auto else todo[:1]:
        run_stage(book, s, st, force=a.force, only=a.only)
        if s == "edit":
            summary(book)
    last = todo[-1] if a.auto else todo[0]
    print("\n>> Review now: " + REVIEW[last].format(d=book.root))
    nxt = [s for s in STAGES if s not in st["done"]]
    if nxt:
        print(f">> Then continue: ./book run {book.root.name}     (next: {nxt[0]})")


WHAT = {
    "extract": "PDF -> English chapters (no model)",
    "glossary": "term list + style brief (gemma4)",
    "translate": "English -> Persian draft (translategemma, gemma4 on retry)",
    "edit": "compare, fix, glossary + typography (gemma4)",
    "polish": "fix em dashes and machine-Persian phrases in 04_edit (gemma4 + code)",
    "typeset": "Persian PDF (Chrome)",
}


def _live(book):
    f = book.root / "progress.json"
    if not f.exists():
        return None
    p = json.loads(f.read_text())
    alive = not p["finished"] and time.time() - p["updated"] < 600
    return p, alive


def cmd_status(book):
    from bookfa.progress import _bar, _dur
    st, meta = load_state(book), book.meta() if book.meta_file.exists() else {"chapters": []}
    live = _live(book)
    print(f"Book: {book.root}\n\nStages")
    for s in STAGES:
        mark, when = ("✔", st["done"][s]) if s in st["done"] else ("·", "")
        if live and live[1] and live[0]["stage"] == s:
            mark, when = "▶", "running"
        print(f"  {mark} {s:10} {when:17} {WHAT[s]}")
    if live:
        p, alive = live
        print(f"\nLast run: {p['stage']} ({'running' if alive else 'finished' if p['finished'] else 'stopped'}, "
              f"updated {time.strftime('%H:%M:%S', time.localtime(p['updated']))})")
        print(f"  {_bar(p['percent'] / 100)} {p['percent']}%  {p['done']:,}/{p['total']:,} {p['unit']}"
              f"  ETA {_dur(p['eta_sec']) if alive else '--'}  ({p['per_min'] or 0:,.0f} {p['unit']}/min)")
        print(f"  chapter {p['chapter']}  {p['chapter_done']}/{p['chapter_total']} paragraphs")
        print(f"  now: {p['now']}")
        print("  " + (" · ".join(f"{k} {v}" for k, v in p["counts"].items()) or "-"))
    chs = live[0]["chapters"] if live else {}
    print("\nChapters   (T = draft, E = edited)")
    for c in meta["chapters"]:
        flags = "".join(m for m, f in (("T", book.fa_draft(c)), ("E", book.fa_edited(c))) if f.exists())
        state = "skip" if c.get("skip") else chs.get(c["id"], "")
        print(f"   {c['id']} {flags:2} {c['title'][:45]:45} {state}")


def cmd_lint(book):
    from bookfa import lint
    from bookfa.book import read_paras
    out, total = ["# Persian lint report\n"], 0
    for ch in book.chapters():
        f = book.fa_edited(ch) if book.fa_edited(ch).exists() else book.fa_draft(ch)
        if not f.exists():
            continue
        paras = read_paras(f)
        items = lint.flags(paras)
        total += len(items)
        print(f"  {ch['id']} {ch['title'][:45]:45} {len(items)} flags")
        out += [f"\n## {ch['id']} {ch['title']} ({f.parent.name})"] + (lint.report_lines(items) or ["- none"])
    (book.root / "lint.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"\n  {total} flags in total -> {book.root / 'lint.md'}")


def cmd_check():
    ok = True
    for role, m in CONFIG["models"].items():
        good = model_exists(m)
        ok &= good
        print(f"  {'✔' if good else '✘'} {role} model {m}" + ("" if good else f"   -> ollama pull {m}"))
    try:
        import subprocess
        par = subprocess.run(["launchctl", "getenv", "OLLAMA_NUM_PARALLEL"], capture_output=True, text=True).stdout.strip()
    except Exception:
        par = ""
    if CONFIG.get("parallel", 1) > 1 and not par:
        print("  ! OLLAMA_NUM_PARALLEL is not set, so Ollama runs 1 call at a time and parallel calls only queue.\n"
              "    Fix: launchctl setenv OLLAMA_NUM_PARALLEL 2   then quit and reopen Ollama")
    chrome = Path(CONFIG["chrome"]).exists() or shutil.which("chromium")
    print(f"  {'✔' if chrome else '✘'} Chrome for PDF output")
    return ok and chrome


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("start", "run", "stage"):
        p = sub.add_parser(name)
        if name == "stage":
            p.add_argument("stage", choices=STAGES)
        p.add_argument("target", help="PDF file (start) or book name/folder")
        p.add_argument("--only", type=lambda s: s.split(","), help="chapter ids, e.g. 01,02")
        p.add_argument("--force", action="store_true", help="redo even if up to date")
        if name != "stage":
            p.add_argument("--auto", action="store_true", help="no pauses between stages")
            p.add_argument("--from", dest="from_stage", choices=STAGES)
            p.add_argument("--to", dest="to_stage", choices=STAGES)
        if name == "start":
            p.add_argument("--name", help="short book name")
    sp = sub.add_parser("status")
    sp.add_argument("target")
    sp.add_argument("--watch", action="store_true", help="refresh every 3 s (Ctrl-C to stop)")
    sub.add_parser("check")
    sub.add_parser("lint").add_argument("target")
    ap_audio = sub.add_parser("audio", help="audio book with tiny-ava (MP3 per chapter + M4B)")
    ap_audio.add_argument("target")
    ap_audio.add_argument("--voice", default="mana", choices=["mana", "parisa"])
    ap_audio.add_argument("--speed", type=float, default=1.0)
    ap_audio.add_argument("--only", type=lambda s: s.split(","))
    ap_audio.add_argument("--force", action="store_true")
    a = ap.parse_args()

    if a.cmd == "check":
        sys.exit(0 if cmd_check() else 1)
    if a.cmd == "start":
        if not cmd_check():
            sys.exit("Fix the items above first.")
        book = Book.create(a.target, a.name)
        print(f"Book folder: {book.root}")
        cmd_run(book, a)
    elif a.cmd == "run":
        cmd_run(resolve(a.target), a)
    elif a.cmd == "stage":
        book = resolve(a.target)
        run_stage(book, a.stage, load_state(book), force=a.force, only=a.only)
    elif a.cmd == "audio":
        from bookfa import audiobook
        audiobook.run(resolve(a.target), force=a.force, only=a.only, voice=a.voice, speed=a.speed)
    elif a.cmd == "lint":
        cmd_lint(resolve(a.target))
    elif a.cmd == "status":
        book = resolve(a.target)
        while True:
            if a.watch:
                print("\033[2J\033[H", end="")
            cmd_status(book)
            if not a.watch:
                break
            try:
                time.sleep(3)
            except KeyboardInterrupt:
                break


if __name__ == "__main__":
    main()
