"""Extract every protocol of each chapter (title + WHAT TO DO), in Persian, one Markdown file per chapter.

    .venv/bin/python tools/protocols.py protociols

Writes books/<book>/06_protocols/NN.md and an index. Only the action part of each protocol
(the WHAT TO DO / WHAT NOT TO DO sections), not HOW IT WORKS or COMMON QUESTIONS.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bookfa.agents.typesetter import load_chapters  # noqa: E402
from bookfa.book import Book  # noqa: E402
from bookfa.config import ROOT  # noqa: E402
from bookfa.agents.typesetter import fa_num  # noqa: E402

ACTION = ("WHAT TO DO", "WHAT NOT TO DO")
STOP = ("HOW IT WORKS", "COMMON QUESTIONS", "WHAT")


def en_key(en):
    return re.sub(r"[^A-Z ]", "", (en or "").upper()).strip()


def protocols(ch):
    out, cur, mode = [], None, None
    blocks = ch["blocks"]
    for i, b in enumerate(blocks):
        k = en_key(b.get("en", ""))
        if b["kind"] == "label" and k.endswith("PROTOCOL"):
            cur = {"kicker": b["text"], "title": "", "do": [], "dont": []}
            out.append(cur)
            mode = "title"
            continue
        if b["kind"] == "h" and b["level"] <= 2:
            if cur is not None and mode == "title":
                cur["title"] = b["text"].rstrip(".:")
                mode = "do"  # some protocols give the steps right after the title, with no label
            else:
                mode = None
            continue
        if cur is None:
            continue
        if b["kind"] == "label":
            if k.startswith("WHAT NOT TO DO"):
                mode = "dont"
            elif k.startswith("WHAT TO DO"):
                mode = "do"
            elif k.startswith(("HOW IT WORKS", "COMMON QUESTIONS")):
                mode = None
            elif mode in ("do", "dont"):
                cur[mode].append(("sub", b["text"].rstrip(":")))
            continue
        if b["kind"] == "h":
            if mode in ("do", "dont"):
                mode = None
            continue
        if mode in ("do", "dont") and b["kind"] in ("p", "li", "quote"):
            text = re.sub(r"^\**\s*چه باید کرد\s*[:：]\**\s*", "", b["text"])
            cur[mode].append(("li" if b["kind"] == "li" else "p", text))
    return [p for p in out if p["title"] and (p["do"] or p["dont"])]


def to_md(ch, items):
    lines = [f"# {ch['label'] + ': ' if ch['label'] else ''}{ch['title']}", "",
             f"این فایل فقط «چه باید کرد» هر پروتکل این فصل را دارد ({fa_num(len(items))} پروتکل).", ""]
    for n, p in enumerate(items, 1):
        lines += [f"## پروتکل {fa_num(n)}: {p['title']}", ""]
        for head, key in (("چه باید کرد", "do"), ("چه نباید کرد", "dont")):
            if not p[key]:
                continue
            lines += [f"### {head}", ""]
            for kind, text in p[key]:
                lines.append(f"**{text}**" if kind == "sub" else f"- {text}" if kind == "li" else text)
                lines.append("")
    return "\n".join(lines).strip() + "\n"


def main(name):
    book = Book(ROOT / "books" / name)
    out = book.root / "06_protocols"
    out.mkdir(exist_ok=True)
    index = []
    for ch in load_chapters(book):
        items = protocols(ch)
        if not items:
            continue
        f = out / f"{ch['id']}.md"
        f.write_text(to_md(ch, items), encoding="utf-8")
        index.append((ch, items, f))
        print(f"  {ch['id']} {ch['title'][:40]:40} {len(items):2} protocols -> {f.name}")
    lines = ["# فهرست پروتکل‌ها", ""]
    for ch, items, f in index:
        lines.append(f"## {ch['title']}")
        lines += [f"{fa_num(n)}. {p['title']}" for n, p in enumerate(items, 1)] + [""]
    (out / "index.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"  {sum(len(i) for _, i, _ in index)} protocols in {len(index)} chapters -> {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "protociols")
