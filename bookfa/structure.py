"""Turn the paragraph files (Markdown-like) into typed blocks for the typesetter.

Works on old books (flat `##` headings, split titles) and on new ones (levels, lists from the Reader).
The text of the book is never changed: blocks only carry it, merged headings are joined with a space.
"""
import re

FA_DIGIT = "0-9۰-۹٠-٩"
HEADING = re.compile(r"^(#{1,6})\s+(?:#{1,6}\s+)*(.*)$", re.S)  # "## ## x" (a translation slip) = "## x"
BULLET = re.compile(r"^[-•●▪]\s+(.*)$", re.S)
NUMBERED = re.compile(rf"^([{FA_DIGIT}]{{1,2}})[.)]\s+(.*)$", re.S)
QUOTE = re.compile(r"^>\s+(.*)$", re.S)


def _is_label(en):
    """ALL-CAPS short English heading such as 'SLEEP PROTOCOL' = a kicker line above a title."""
    letters = [c for c in en if c.isalpha()]
    return len(letters) >= 3 and en.upper() == en and len(en) <= 48


def _wrapped(prev, nxt):
    """Is `nxt` the continuation of a heading that the PDF wrapped onto a second line?"""
    a, b = prev["en_last"], nxt["en"]
    if not a or not b:
        return False
    if len(a) < 30 or len(b) > 48:
        return False
    if re.search(r"[.:;!?]$", a) or ":" in a or ":" in b or ". " in a or ". " in b:
        return False
    return True


def _key(t):
    return re.sub(r"[^a-z0-9]", "", t.lower())


class HeadingMap:
    """Lookup over the headings recovered from the PDF fonts (bookfa.headings)."""

    def __init__(self, entries):
        self.by_key = {}
        for h in entries:
            k = _key(h["text"])
            if k and k not in self.by_key:
                self.by_key[k] = h
        self.keys = sorted(self.by_key, key=len, reverse=True)

    def get(self, text):
        return self.by_key.get(_key(text))

    def is_prefix(self, text):
        k = _key(text)
        return bool(k) and any(x.startswith(k) and x != k for x in self.keys)


def _strip(md):
    return re.sub(r"^(#+|[-•●▪]|\d{1,2}[.)]|>)\s+", "", md).strip()


def parse_blocks(fa, en=None, hmap=None):
    """Return (blocks, stats). Block kinds: h (level, text), label, p, li (ordered), quote.

    With a HeadingMap (recovered from the PDF fonts) headings get real levels, split headings are
    joined and bold labels are found. Without one, simple rules are used.
    """
    if en is not None and len(en) != len(fa):
        en = None
    if en is None:
        hmap = None
    blocks, stats = [], {"merged_headings": 0, "labels": 0, "list_items": 0, "level_jumps": 0,
                         "levels_from_pdf": 0}
    last_level, i = 0, 0
    while i < len(fa):
        para = fa[i]
        e = _strip(en[i]) if en else ""
        m = HEADING.match(para)
        hit = hmap.get(e) if hmap and e else None
        # join a heading that the PDF wrapped onto 2+ lines
        if hmap and m and not hit and hmap.is_prefix(e):
            j, joined_en, joined_fa = i, e, m.group(2).strip()
            while j + 1 < len(fa) and HEADING.match(fa[j + 1]):
                nxt_en = _strip(en[j + 1])
                cand = joined_en + " " + nxt_en
                if hmap.get(cand) or hmap.is_prefix(cand):
                    j += 1
                    joined_en, joined_fa = cand, joined_fa + " " + HEADING.match(fa[j]).group(2).strip()
                    if hmap.get(cand):
                        break
                else:
                    break
            if j > i and hmap.get(joined_en):
                stats["merged_headings"] += j - i
                hit = hmap.get(joined_en)
                para, e = "## " + joined_fa, joined_en
                m = HEADING.match(para)
                i = j
        if hit and hit["kind"] in ("label", "opener") and not (m and len(m.group(1)) == 1):
            text = m.group(2).strip() if m else para
            blocks.append({"kind": "label", "text": text, "en": e})
            stats["labels"] += 1
            i += 1
            continue
        if m or (hit and hit["kind"] == "h" and len(para) < 200):
            text = m.group(2).strip() if m else para
            level = len(m.group(1)) if m else 3
            if hit and hit["kind"] == "h" and not (m and level == 1):  # '#' chapter titles stay level 1
                level = max(2, hit["level"])
                stats["levels_from_pdf"] += 1
            elif m and level >= 2 and hmap and not _is_label(e):
                level = 3  # the PDF fonts do not mark it as a section title
            elif m and level >= 2 and e and _is_label(e):
                blocks.append({"kind": "label", "text": text, "en": e})
                stats["labels"] += 1
                i += 1
                continue
            prev = blocks[-1] if blocks else None
            if (not hmap and prev and prev["kind"] == "h" and prev["level"] == level and level >= 2
                    and en is not None and _wrapped(prev, {"en": e})):
                prev["text"] += " " + text
                prev["en"] += " " + e
                prev["en_last"] = e
                stats["merged_headings"] += 1
                i += 1
                continue
            if last_level and level > last_level + 1 and level > 1:
                stats["level_jumps"] += 1
            last_level = level
            blocks.append({"kind": "h", "level": level, "text": text, "en": e, "en_last": e})
            i += 1
            continue
        m = BULLET.match(para) or NUMBERED.match(para)
        if m:
            ordered = bool(NUMBERED.match(para)) and not BULLET.match(para)
            blocks.append({"kind": "li", "ordered": ordered, "text": m.group(m.lastindex).strip()})
            stats["list_items"] += 1
            i += 1
            continue
        m = QUOTE.match(para)
        if m:
            blocks.append({"kind": "quote", "text": m.group(1).strip()})
            i += 1
            continue
        blocks.append({"kind": "p", "text": para})
        i += 1
    return blocks, stats


def plain_text(blocks):
    """All text of the blocks, for the 'content unchanged' check."""
    return "".join(b["text"] for b in blocks)


def source_text(fa):
    """The same text taken straight from the paragraph file, markers removed."""
    out = []
    for p in fa:
        out.append(re.sub(r"^(?:(?:#{1,6}\s+)+|(?:[-•●▪]|[0-9۰-۹٠-٩]{1,2}[.)]|>)\s+)", "", p).strip())
    return "".join(out)


def norm(s):
    return re.sub(r"[\s\u200c\u00a0]+", "", s)


def odd_spots(blocks):
    """Things the author or editor should look at (reported, never changed)."""
    spots = []
    for b in blocks:
        t = b["text"]
        depth = 0
        for ch in t:
            depth += ch == "("
            if ch == ")":
                depth -= 1
            if depth >= 2:
                spots.append(f"nested parentheses: …{t[:60]}…")
                break
        if t.count("(") > 2:
            spots.append(f"more than 2 parentheses in one paragraph: …{t[:60]}…")
    return spots
