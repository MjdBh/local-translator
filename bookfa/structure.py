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
IMAGE = re.compile(r"^!\[(cap)?\]\((.+)\)$")  # picture marker put in by the typesetter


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


def parse_blocks(fa, en=None, hmap=None, heading_fixes=None):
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
    last_level, i, last_num = 0, 0, 0
    want_caption = False
    merged = None  # (joined English, joined Persian) of a heading the PDF split over 2+ lines
    while i < len(fa):
        para = fa[i]
        e = _strip(en[i]) if en else ""
        mi = IMAGE.match(para)
        if mi:
            blocks.append({"kind": "img", "uri": mi.group(2), "text": "", "src": para})
            want_caption = bool(mi.group(1))
            i += 1
            continue
        if want_caption:
            want_caption = False
            if not HEADING.match(para):
                blocks.append({"kind": "caption", "text": para})
                i += 1
                continue
        m = HEADING.match(para)
        e = EN_TODO.sub("", e) if e else e   # "Title WHAT TO DO:" -> "Title" (the label is added below)
        hit = hmap.get(e) if hmap and e else None
        # join a heading that the PDF wrapped onto 2+ lines (the last line may be a plain paragraph)
        if hmap and m and not hit and hmap.is_prefix(e):
            j, joined_en, joined_fa = i, e, m.group(2).strip()
            while j + 1 < len(fa):
                nxt_h = HEADING.match(fa[j + 1])
                nxt_en = EN_TODO.sub("", _strip(en[j + 1]))
                cand = joined_en + " " + nxt_en
                if nxt_h and (hmap.get(cand) or hmap.is_prefix(cand)) or (not nxt_h and hmap.get(cand)):
                    j += 1
                    joined_en = cand
                    joined_fa += " " + (nxt_h.group(2).strip() if nxt_h else fa[j].strip())
                    if hmap.get(cand):
                        break
                else:
                    break
            if j > i and hmap.get(joined_en):
                stats["merged_headings"] += j - i
                hit = hmap.get(joined_en)
                merged = (joined_en, joined_fa)
                # each line was translated alone, so the pieces repeat or break the meaning:
                # use the translation of the whole English title when there is one
                fix = (heading_fixes or {}).get(joined_en)
                if fix:
                    stats["headings_retranslated"] = stats.get("headings_retranslated", 0) + 1
                else:
                    stats["split_headings_left"] = stats.get("split_headings_left", 0) + 1
                para, e = "## " + (fix or joined_fa), joined_en
                m = HEADING.match(para)
                i = j
        if hit and hit["kind"] in ("label", "opener") and not (m and len(m.group(1)) == 1):
            text = m.group(2).strip() if m else para
            blocks.append({"kind": "label", "text": text, "en": e})
            stats["labels"] += 1
            i += 1
            continue
        # "Myoinositol. Dosage: 900 mg" is a list item, not a section title
        if m and len(m.group(1)) >= 2 and _is_dosage(e, m.group(2)):
            blocks.append({"kind": "li", "ordered": False, "text": m.group(2).strip()})
            stats["dosage_items"] = stats.get("dosage_items", 0) + 1
            stats["list_items"] += 1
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
            last_level, last_num = level, 0
            todo = TODO_FA.search(text) if level >= 2 else None
            if todo:
                text = text[:todo.start()].strip().rstrip(":،")
            elif level >= 2 and merged and merged[0] == e:
                todo = TODO_FA.search(merged[1])  # the label sat in the last piece of a split title
            hb = {"kind": "h", "level": level, "text": text, "en": e, "en_last": e}
            if merged and merged[0] == e:
                hb["src"], hb["merged"] = merged[1], True
                merged = None
            elif todo:
                hb["src"] = (m.group(2) if m else para) if not (merged and merged[0] == e) else hb.get("src", "")
            blocks.append(hb)
            if todo:
                neg = "نباید" in todo.group(1)
                blocks.append({"kind": "label", "text": "چه نباید کرد" if neg else "چه باید کرد",
                               "en": "WHAT NOT TO DO:" if neg else "WHAT TO DO:", "src": ""})
            i += 1
            continue
        m = BULLET.match(para) or NUMBERED.match(para)
        if m:
            if NUMBERED.match(para) and not BULLET.match(para):
                num = int(_to_ascii(m.group(1)))
                body = m.group(2).strip()
                first, _ = _strip_dup_number(body, num)
                lead = body[:len(body) - len(first)]
                more = _split_numbered(first, num + 1, allow_single=True)
                if more and more[0] is None:
                    more = None  # nothing before the next mark: not a real split
                own = more[0][1] if more else first
                text, extra = _strip_dup_number(body[:len(lead) + len(own)].strip(), num)
                blocks.append({"kind": "li", "ordered": True, "num": num, "text": text.strip().rstrip("،").strip(),
                               "removed": extra, "src": body[:len(lead) + len(own)]})
                last_num = num
                if extra:
                    stats["duplicate_numbers"] = stats.get("duplicate_numbers", 0) + 1
                if more:
                    _, items, tail = more
                    for n2, raw2, body2 in items:
                        t2, x2 = _strip_dup_number(body2.strip().rstrip("،").strip(), n2)
                        blocks.append({"kind": "li", "ordered": True, "num": n2, "text": t2,
                                       "removed": raw2 + x2, "src": raw2 + body2})
                        last_num = n2
                        stats["split_list_items"] = stats.get("split_list_items", 0) + 1
                        stats["list_items"] += 1
                    if tail:
                        blocks.append({"kind": "p", "text": tail.strip(), "src": tail})
            else:
                blocks.append({"kind": "li", "ordered": False, "text": m.group(1).strip(), "removed": ""})
            stats["list_items"] += 1
            i += 1
            continue
        m = QUOTE.match(para)
        if m:
            blocks.append({"kind": "quote", "text": m.group(1).strip()})
            i += 1
            continue
        # a protocol start glued to the end of a paragraph by the old Reader:
        # EN "... windshields do neither. SLEEP PROTOCOL View Sunlight ... WHAT TO DO:"
        # FA "... انجام نمی‌دهند. **پروتکل خواب:** تماشای نور ... **چه باید کرد:**"
        pm = PROTO_EN.search(e) if e else None
        fm = PROTO_FA.search(para) if pm else None
        if fm:
            head = para[:fm.start()].strip()
            if head:
                blocks.append({"kind": "p", "text": head, "src": para[:fm.start()]})
            kicker = fm.group("kick").strip()
            title = re.sub(r"\*+", "", fm.group("title")).strip().rstrip(".:،")
            blocks.append({"kind": "label", "text": kicker, "en": pm.group(1).strip(), "src": para[fm.start():]})
            blocks.append({"kind": "h", "level": 2, "text": title, "en": pm.group(2).strip(), "en_last": "",
                           "src": ""})
            if fm.group("todo"):
                neg = "نباید" in fm.group("todo")
                blocks.append({"kind": "label", "text": "چه نباید کرد" if neg else "چه باید کرد",
                               "en": "WHAT NOT TO DO:" if neg else "WHAT TO DO:", "src": ""})
            stats["protocol_starts_split"] = stats.get("protocol_starts_split", 0) + 1
            last_level, last_num = 2, 0
            i += 1
            continue
        # a protocol start in the middle of a paragraph: "... PROTOCOL A Tip Sheet for ... Some people ..."
        if e and not fm and PROTO_MID_EN.search(e):
            fm = PROTO_MID_FA.search(para)
            if fm and hmap:
                # the English title is a heading in the PDF: use it to know how long the Persian title is
                after = e[PROTO_MID_EN.search(e).end() - 1:]
                words = after.split()
                en_title = next((" ".join(words[:k]) for k in range(min(len(words), 25), 1, -1)
                                 if (hmap.get(" ".join(words[:k])) or {}).get("kind") == "h"), "")
                small = {"a", "an", "the", "for", "of", "to", "and", "in", "on", "at", "with", "your", "or", "by"}
                n = sum(1 for w in en_title.split() if w.lower() not in small)
                tail = (fm.group("title") + " " + fm.group("rest")).split()
                if en_title and n and len(tail) > n:
                    fm = {"kick": fm.group("kick"), "title": " ".join(tail[:n]), "rest": " ".join(tail[n:]),
                          "start": fm.start()}
                else:
                    fm = {"kick": fm.group("kick"), "title": fm.group("title"), "rest": fm.group("rest"),
                          "start": fm.start()}
            elif fm:
                fm = {"kick": fm.group("kick"), "title": fm.group("title"), "rest": fm.group("rest"), "start": fm.start()}
            if fm:
                head = para[:fm["start"]].strip()
                if head:
                    blocks.append({"kind": "p", "text": head, "src": para[:fm["start"]]})
                blocks.append({"kind": "label", "text": fm["kick"].strip(),
                               "en": PROTO_MID_EN.search(e).group(1), "src": para[fm["start"]:]})
                blocks.append({"kind": "h", "level": 2, "text": re.sub(r"\*+", "", fm["title"]).strip().rstrip(".:،"),
                               "en": "", "en_last": "", "src": ""})
                blocks.append({"kind": "p", "text": fm["rest"].strip(), "src": ""})
                stats["protocol_starts_split"] = stats.get("protocol_starts_split", 0) + 1
                last_level, last_num = 2, 0
                i += 1
                continue
        # a dosage list glued into one paragraph: "تیانین. مقدار مصرف: ... گابا. مقدار مصرف: ..."
        if _is_dosage(e, para):
            parts = _split_dosage(para)
            for k, ptext in enumerate(parts):
                src = ptext if k == 0 else " " + ptext
                blocks.append({"kind": "li", "ordered": False, "text": ptext, "src": src})
            stats["dosage_items"] = stats.get("dosage_items", 0) + len(parts)
            stats["list_items"] += len(parts)
            i += 1
            continue
        # a stack written dose first: "145–250 mg magnesium ..." (English decides)
        if e and DOSE_FIRST_EN.match(e) and len(para) < 400:
            blocks.append({"kind": "li", "ordered": False, "text": para})
            stats["dosage_items"] = stats.get("dosage_items", 0) + 1
            stats["list_items"] += 1
            i += 1
            continue
        # numbered items glued into a paragraph: "... شوند: ۱. آسیب ... ۲. تنش ..." (or the next
        # item of a list that a paragraph interrupted: "... بود. ۴. اگر ...")
        if last_num:  # a list continues only across 1-2 interrupting paragraphs
            gap = next((k for k, x in enumerate(reversed(blocks)) if x["kind"] == "li"), 99)
            if gap > 2:
                last_num = 0
        nxt_is_2 = any(re.match(r"^\s*(?:2|۲)[.)]\s", x) for x in fa[i + 1:i + 5])
        split = _split_numbered(para, last_num + 1 if last_num else 1, allow_single=bool(last_num) or nxt_is_2)
        if split:
            head, items, tail = split
            if head:
                blocks.append({"kind": "p", "text": head[0], "src": head[1]})
            for num, raw_num, body in items:
                text, extra = _strip_dup_number(body.strip().rstrip("،,").strip(), num)
                blocks.append({"kind": "li", "ordered": True, "num": num, "text": text,
                               "removed": raw_num + extra, "src": raw_num + body})
                last_num = num
            if tail:
                blocks.append({"kind": "p", "text": tail.strip(), "src": tail})
            stats["split_list_items"] = stats.get("split_list_items", 0) + len(items)
            stats["list_items"] += len(items)
            i += 1
            continue
        blocks.append({"kind": "p", "text": para})
        i += 1
    return blocks, stats


FA_DIGITS_MAP = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
ASCII_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _to_fa(n):
    return str(n).translate(FA_DIGITS_MAP)


def _to_ascii(s):
    return s.translate(ASCII_MAP)


TODO_WORDS = r"(چه باید کرد|چه نباید کرد|کارهایی که نباید انجام دهید|کارهایی که باید انجام دهید)"
TODO_FA = re.compile(r"[:：،.]?\s*\**\s*" + TODO_WORDS + r"\s*[:：؟?]?\**\s*$")
EN_TODO = re.compile(r"(?<=\S)\s+WHAT (?:NOT )?TO DO:\s*$")
PROTO_EN = re.compile(r"(?:^|[.!?”)\d]\s+)((?:[A-Z]+ ){1,3}PROTOCOL)\s+(.+?)(?:\s+WHAT TO DO:)?\s*$")
PROTO_FA = re.compile(r"(?:^|\s)\**(?P<kick>(?:دستورالعمل|پروتکل)[^:：*.\n]{1,40})[:：]\**\s*(?P<title>[^\n]{4,220}?)"
                      r"\s*(?P<todo>\**" + TODO_WORDS + r"\s*[:：]?\**)?\s*$")
PROTO_MID_EN = re.compile(r"[.!?”)\d]\s+((?:[A-Z]+ ){1,3}PROTOCOL)\s+[A-Z]")
PROTO_MID_FA = re.compile(r"(?:^|\s)\**(?P<kick>پروتکل[^:：*.\n]{1,40})[:：]\**\s*(?P<title>[^.!؟\n]{4,200}[.!؟]?)\s+(?P<rest>\S.*)$",
                          re.S)
DOSE_FA = re.compile(r"(?:مقدار مصرف|دوز مصرف|دوز|میزان مصرف)\s*:")
DOSE_FIRST_EN = re.compile(r"^\d[\d,.–\- ]*\s?(?:mg|g|mcg|µg|IU)\b")


def _is_dosage(en, fa):
    return bool(DOSE_FA.search(fa or "")) and (not en or "Dosage:" in en or "dosage:" in en)


def _split_dosage(para):
    """Split 'نام. مقدار مصرف: X. نام۲. مقدار مصرف: Y.' into items (text kept exactly)."""
    hits = [m.start() for m in DOSE_FA.finditer(para)]
    if len(hits) < 2:
        return [para.strip()]
    cuts = []
    for h in hits[1:]:
        # the item name starts after the sentence end that comes before the name's own period
        name_dot = para.rfind(".", 0, h)
        before = max(para.rfind(". ", 0, name_dot), para.rfind(") ", 0, name_dot), para.rfind("؛ ", 0, name_dot))
        if before > 0:
            cuts.append(before + 2)
    parts, last = [], 0
    for c in sorted(set(cuts)):
        if c > last:
            parts.append(para[last:c].strip())
            last = c
    parts.append(para[last:].strip())
    return [p for p in parts if p]


NUM_MARK = re.compile(r"(?:(?<=^)|(?<=[\s:،؛.!?؟»)]))((?:[0-9]{1,2}|[۰-۹]{1,2})\.)\s+")


def _split_numbered(para, start, allow_single=False):
    """Find a numbered list glued into a paragraph. Returns ((head, head_src), [(n, mark, body)], tail) or None.

    The marks must count up from `start` with no gap. A fresh list (start 1) needs at least 2 items;
    the continuation of a list may be 1 item. A mark only counts after a sentence end, a colon or a comma.
    """
    marks = []
    for m in NUM_MARK.finditer(para):
        n = int(_to_ascii(m.group(1)[:-1]))
        before = para[:m.start()].rstrip()
        if before and before[-1] not in ".:،؛!?؟»)":
            continue
        marks.append((n, m.start(), m.end(), m.group(0)))
    seq, want = [], start
    for n, s, e, raw in marks:
        if n == want:
            seq.append((n, s, e, raw))
            want += 1
        elif seq and n == seq[-1][0]:  # "۱. ۱." doubled number: part of the current item
            continue
    if not seq or (start == 1 and len(seq) < 2 and not allow_single):
        return None
    head_src = para[:seq[0][1]]
    items = []
    for k, (n, s, e, raw) in enumerate(seq):
        end = seq[k + 1][1] if k + 1 < len(seq) else len(para)
        items.append([n, raw, para[e:end]])
    # the last item ends at its first sentence when every other item is one short sentence
    tail = ""
    if len(items) >= 2 and all(len(b.strip()) < 220 and b.strip().count(". ") == 0 for _, _, b in items[:-1]):
        last = items[-1][2]
        cut = re.search(r"(?<=[.!?؟])\s+(?=\S)", last)
        if cut:
            items[-1][2], tail = last[:cut.start()], last[cut.start():]
    head = head_src.strip()
    return ((head, head_src) if head else None), [tuple(x) for x in items], tail


def _strip_dup_number(text, num):
    """'«۶. متن' or '۵. متن' or '۹ متن' at the start of item 6/5/9 is the source's own number,
    printed twice by the e-book. Returns (text without it, the removed characters)."""
    m = re.match(rf"^([«\"“(]?)\s*(?:{num}|{_to_fa(num)})(?:[.)]|\s)\s*", text)
    if not m:
        return text, ""
    return m.group(1) + text[m.end():], text[len(m.group(1)):m.end()]


def plain_text(blocks):
    """All text of the blocks, for the 'content unchanged' check (removed list numbers put back)."""
    return "".join(b.get("src", b["text"]) for b in blocks)


def source_text(fa):
    """The same text taken straight from the paragraph file, markers removed."""
    out = []
    for p in fa:
        out.append(p.strip() if IMAGE.match(p.strip()) else
                   re.sub(r"^(?:(?:#{1,6}\s+)+|(?:[-•●▪]|[0-9۰-۹٠-٩]{1,2}[.)]|>)\s+)", "", p).strip())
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
