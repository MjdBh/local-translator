"""Agent 3 - Translator: English paragraphs -> Persian draft (paragraph-aligned)."""
import json
import re

from ..book import is_stale, read_paras, sha, terms_in, glossary_lines, write_paras
from ..config import CONFIG
from ..llm import TG_PROMPT, chat
from ..persian import latin_ratio

GEN_SYS = """You are a professional literary translator from English to Persian (Farsi) for an Iranian publisher.
Translate faithfully and completely into fluent, formal written Persian. Do not summarise, skip or add anything.
Keep paragraph breaks exactly: paragraphs are separated by one blank line, output the same number of paragraphs.
A line starting with '#' is a heading: keep the '#' marks and translate the heading text.
Use the glossary renderings exactly. Output only the Persian text.
{style}
Glossary:
{glossary}"""


def _translate(text, model, glossary, style):
    if "translategemma" in model:
        return chat(model, [{"role": "user", "content": TG_PROMPT.format(text=text)}],
                    temperature=0.1, num_ctx=4096)
    hits = terms_in(text, glossary)
    sys = GEN_SYS.format(style=style[:1500], glossary=glossary_lines(hits) or "(none)")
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


def _one(en, glossary, style, log):
    """Translate one heading/paragraph, with QA and fallback model."""
    heading = re.match(r"^(#+)\s+(.*)$", en)
    body = heading.group(2) if heading else en
    fa = _translate(body, CONFIG["models"]["translator"], glossary, style)
    problem = _bad(body, fa)
    if problem:
        log.append(f"retry ({problem}): {body[:70]}")
        fa = _translate(body, CONFIG["models"]["general"], glossary, style)
    fa = fa.strip().lstrip("#").strip() if heading else fa.strip()
    fa = re.sub(r"\s*\n\s*", " ", fa)  # one paragraph stays one paragraph
    return (heading.group(1) + " " + fa) if heading else fa


def run(book, force=False, only=None, **_):
    glossary, style = book.glossary(), book.style()
    limit = CONFIG["translate_batch_chars"]
    for ch in book.chapters(only):
        src, out = book.en_file(ch), book.fa_draft(ch)
        if not force and not is_stale(out, src):
            print(f"  translate: {ch['id']} up to date")
            continue
        cache_f = out.with_suffix(".cache.jsonl")
        cache = {}
        if cache_f.exists() and not force:
            for line in cache_f.read_text().splitlines():
                d = json.loads(line)
                cache[d["k"]] = d["fa"]
        paras = read_paras(src)
        result, log, i = [], [], 0
        with open(cache_f, "a", encoding="utf-8") as cf:
            while i < len(paras):
                # group short body paragraphs into one call, then split back
                group = [paras[i]]
                if not paras[i].startswith("#"):
                    while (i + len(group) < len(paras) and not paras[i + len(group)].startswith("#")
                           and sum(map(len, group)) + len(paras[i + len(group)]) < limit):
                        group.append(paras[i + len(group)])
                keys = [sha(CONFIG["models"]["translator"] + p) for p in group]
                if all(k in cache for k in keys):
                    result += [cache[k] for k in keys]
                    i += len(group)
                    continue
                outs = None
                if len(group) > 1:
                    joined = "\n\n".join(group)
                    fa = _translate(joined, CONFIG["models"]["translator"], glossary, style)
                    parts = [p.strip() for p in re.split(r"\n\s*\n", fa) if p.strip()]
                    if len(parts) == len(group) and all(not _bad(e, f) for e, f in zip(group, parts)):
                        outs = parts
                if outs is None:
                    outs = [cache.get(k) or _one(p, glossary, style, log) for p, k in zip(group, keys)]
                for k, f in zip(keys, outs):
                    cache[k] = f
                    cf.write(json.dumps({"k": k, "fa": f}, ensure_ascii=False) + "\n")
                cf.flush()
                result += outs
                i += len(group)
                print(f"\r  translate: {ch['id']} {i}/{len(paras)} paragraphs", end="", flush=True)
        write_paras(out, result)
        if log:
            out.with_suffix(".log").write_text("\n".join(log), encoding="utf-8")
        print(f"\r  translate: {ch['id']} done, {len(result)} paragraphs, {len(log)} retries      ")
