"""Persian mechanics + style flags, using the vendored persian_lint (MIT, see bookfa/vendor)."""
from collections import defaultdict

from .vendor import persian_lint as pl


def fix(text):
    """Safe automatic fixes: Arabic letters, digits, punctuation, half-spaces, spacing."""
    return pl.normalize(text)[0]


def flags(paras):
    """Things the linter only reports (never changes): list of dicts with paragraph number."""
    out = []
    for i, p in enumerate(paras, 1):
        for s in pl.suggestions(p, style=True):
            out.append({"para": i, "type": s["type"], "hint": s["hint"], "context": s["context"]})
    return out


def summarize(items, per_hint=3, max_hints=12):
    """Group flags by hint: [(hint, count, [examples])], most frequent first."""
    groups = defaultdict(list)
    for it in items:
        groups[it["hint"]].append(it)
    ranked = sorted(groups.items(), key=lambda kv: -len(kv[1]))[:max_hints]
    return [(h, len(v), [f"¶{x['para']}: …{x['context'].strip()}…" for x in v[:per_hint]])
            for h, v in ranked]


def report_lines(items):
    lines = []
    for hint, n, examples in summarize(items):
        lines.append(f"- ({n}×) {hint}")
        lines += [f"    - {e}" for e in examples]
    return lines
