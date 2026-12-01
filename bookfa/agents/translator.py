"""Agent 3 - Translator: English paragraphs -> Persian draft (paragraph-aligned)."""
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from ..book import is_stale, read_paras, sha, terms_in, glossary_lines, write_paras
from ..config import CONFIG
from ..llm import TG_NUM_CTX, TG_PROMPT, chat
from ..persian import latin_ratio
from ..progress import Progress
from ..rules import ALL_RULES

GEN_SYS = """You are a professional literary translator from English to Persian (Farsi) for an Iranian publisher.
Translate faithfully and completely into fluent, formal written Persian. Do not summarise, skip or add anything.
Keep paragraph breaks exactly: paragraphs are separated by one blank line, output the same number of paragraphs.
A line starting with '#' is a heading: keep the '#' marks and translate the heading text.
Use the glossary renderings exactly. Output only the Persian text.
{rules}
{style}
Glossary:
{glossary}"""


def _translate(text, model, glossary, style):
    if "translategemma" in model:
        return chat(model, [{"role": "user", "content": TG_PROMPT.format(text=text)}],
                    temperature=0.1, num_ctx=TG_NUM_CTX)
    hits = terms_in(text, glossary)
    sys = GEN_SYS.format(rules=ALL_RULES, style=style[:1500], glossary=glossary_lines(hits) or "(none)")
    return chat(model, [{"role": "system", "content": sys}, {"role": "user", "content": text}],
                temperature=0.2, num_ctx=8192)


def _bad(en, fa):
    if not fa.strip():
        return "empty"
    if latin_ratio(fa) > 0.35:
        return "untranslated"
    r = len(fa) / max(1, len(en))
    if len(en) > 80 and (r < 0.45 or r > 2.6):
        return f"length ratio {r:.2f}"
    return None


def _split_heading(en):
    m = re.match(r"^(#+)\s+(.*)$", en)
    return (m.group(1), m.group(2)) if m else ("", en)


def _clean(mark, fa):
    fa = fa.strip().lstrip("#").strip() if mark else fa.strip()
    fa = re.sub(r"\s*\n\s*", " ", fa)  # one paragraph stays one paragraph
    return (mark + " " + fa) if mark else fa


def _groups(paras, limit):
    """Short body paragraphs are sent together in one call; headings alone."""
    out, i = [], 0
    while i < len(paras):
        g = [paras[i]]
        if not paras[i].startswith("#"):
            while (i + len(g) < len(paras) and not paras[i + len(g)].startswith("#")
                   and sum(map(len, g)) + len(paras[i + len(g)]) < limit):
                g.append(paras[i + len(g)])
        out.append((i, g))
        i += len(g)
    return out


def _primary(start, group, glossary, style, prog):
    """Translate one group with the main model. Returns [(fa, problem or None)]."""
    tr = CONFIG["models"]["translator"]
    if len(group) > 1:
        prog.count("model calls")
        fa = _translate("\n\n".join(group), tr, glossary, style)
        parts = [p.strip() for p in re.split(r"\n\s*\n", fa) if p.strip()]
        if len(parts) == len(group) and all(not _bad(e, f) for e, f in zip(group, parts)):
            prog.count("group ok")
            return [(_clean("", f), None) for f in parts]
        prog.count("group split")
    res = []
    for p in group:
        mark, body = _split_heading(p)
        prog.count("model calls")
        fa = _translate(body, tr, glossary, style)
        res.append((_clean(mark, fa), _bad(body, fa)))
    return res


def run(book, force=False, only=None, **_):
    glossary, style = book.glossary(), book.style()
    limit = CONFIG["translate_batch_chars"]
    tr, gen = CONFIG["models"]["translator"], CONFIG["models"]["general"]
    workers = max(1, int(CONFIG.get("parallel", 3)))
    todo = []
    for ch in book.chapters(only):
        if not force and not is_stale(book.fa_draft(ch), book.en_file(ch)):
            print(f"  translate: {ch['id']} up to date")
        else:
            todo.append((ch, read_paras(book.en_file(ch))))
    if not todo:
        return
    total = sum(len(p) for _, paras in todo for p in paras)
    print(f"  translate: {len(todo)} chapters, {total:,} chars, model {tr}, {workers} calls at once\n")
    prog = Progress(book, "translate", total)
    lock = threading.Lock()
    retry = []  # (chapter, paragraph index, english) fixed at the end with the general model
    finished = []  # (chapter, result list, out file)

    for ch, paras in todo:
        out = book.fa_draft(ch)
        prog.set_chapter(ch["id"], ch["title"], len(paras))
        cache_f = out.with_suffix(".cache.jsonl")
        cache = {}
        if cache_f.exists() and not force:
            for line in cache_f.read_text().splitlines():
                d = json.loads(line)
                cache[d["k"]] = d["fa"]
        result = [None] * len(paras)
        jobs = []
        for start, group in _groups(paras, limit):
            keys = [sha(tr + p) for p in group]
            if all(k in cache for k in keys):
                for j, k in enumerate(keys):
                    result[start + j] = cache[k]
                prog.advance(sum(map(len, group)), len(group), cached=True)
            else:
                jobs.append((start, group, keys))

        def work(job):
            start, group, keys = job
            label = f"¶{start + 1}" + (f"-{start + len(group)}" if len(group) > 1 else "")
            prog.call_start(label)
            try:
                return job, _primary(start, group, glossary, style, prog)
            finally:
                prog.call_end(label)

        with open(cache_f, "a", encoding="utf-8") as cf, ThreadPoolExecutor(workers) as pool:
            for fut in as_completed([pool.submit(work, j) for j in jobs]):
                (start, group, keys), outs = fut.result()
                with lock:
                    for j, ((fa, problem), k) in enumerate(zip(outs, keys)):
                        result[start + j] = fa
                        if problem:
                            retry.append((ch, start + j, group[j], problem))
                            prog.count("to retry")
                        else:
                            cf.write(json.dumps({"k": k, "fa": fa}, ensure_ascii=False) + "\n")
                    cf.flush()
                prog.advance(sum(map(len, group)), len(group))
        write_paras(out, result)
        finished.append((ch, result, out))
        n_retry = sum(1 for r in retry if r[0] is ch)
        prog.chapter_done(ch["id"], f"draft done, {n_retry} to retry" if n_retry else "done")
        prog.note(f"  ✔ chapter {ch['id']} done: {len(result)} paragraphs"
                  + (f", {n_retry} saved for retry" if n_retry else "") + f" -> {out.name}")

    # Retries last, so the second model is loaded once instead of swapping mid-run.
    if retry:
        prog.note(f"  retry pass: {len(retry)} paragraphs with {gen}")
        logs = {}
        for n, (ch, idx, en, problem) in enumerate(retry, 1):
            mark, body = _split_heading(en)
            prog.doing(f"retry {n}/{len(retry)}: ch {ch['id']} ¶{idx + 1} ({problem}) with {gen}")
            prog.count("model calls")
            fa = _translate(body, gen, glossary, style)
            still = _bad(body, fa)
            if still:
                prog.count("still bad")
            res, out = next((r, o) for c, r, o in finished if c is ch)
            res[idx] = _clean(mark, fa)
            logs.setdefault(out, []).append(f"¶{idx + 1} {problem} -> retried"
                                            + (f", STILL {still}" if still else "") + f": {body[:70]}")
            with open(out.with_suffix(".cache.jsonl"), "a", encoding="utf-8") as cf:
                cf.write(json.dumps({"k": sha(tr + en), "fa": res[idx]}, ensure_ascii=False) + "\n")
        for ch, res, out in finished:
            write_paras(out, res)
            if out in logs:
                out.with_suffix(".log").write_text("\n".join(logs[out]), encoding="utf-8")
                prog.chapter_done(ch["id"], f"done, {len(logs[out])} retried")
    prog.finish("translate finished")
