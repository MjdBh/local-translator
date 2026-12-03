"""Endnote numbers from the e-book ("…our performance.1 We…") that the translation kept glued into the
Persian text ("… عملکرد ما.۱ ما …"). The book's Notes section is not translated, so these numbers
point nowhere and only look like stray digits.

The English paragraph tells us which numbers are notes: a number glued right after a letter or a
punctuation mark. Those numbers are removed from the Persian paragraph only where they are glued
too (no space before), never inside a real number.
"""
import re

EN_REF = re.compile(r"(?<=[A-Za-z.?!”\"’):;,\]])(\d{1,3})(?=\s|$)")
FA_D = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
DIG = "0123456789۰۱۲۳۴۵۶۷۸۹"
NUM_IN = re.compile(r"[0-9۰-۹]{1,3}")


def en_refs(text):
    """Note numbers in one English paragraph (no leading zero: '8:00' is a time)."""
    return [n for n in EN_REF.findall(text) if not n.startswith("0")]


def strip_fa(fa, nums):
    """Remove the note numbers `nums` from a Persian paragraph. Returns (text, removed count)."""
    if not nums:
        return fa, 0
    want = {n.translate(FA_D) for n in nums} | set(nums)
    out, i, removed = [], 0, 0
    for m in NUM_IN.finditer(fa):
        s, e = m.span()
        num = m.group(0)
        prev = fa[s - 1] if s else " "
        prev2 = fa[s - 2] if s > 1 else " "
        nxt = fa[e] if e < len(fa) else " "
        # glued to a Persian letter or a punctuation mark; never to a Latin letter (CO2, B12)
        glued = (prev not in " \t\u00a0" and prev not in DIG and not prev.isascii()) or prev in ".?!):;,»؟،؛"
        glued = glued and prev not in "٫٬/-–(+×" and not (prev in ".,:" and prev2 in DIG)  # 24.5, 1,000, 8:00
        ends = nxt in " \t.،؛:)»\n" or e == len(fa)
        if num in want and glued and ends and nxt not in DIG:
            out.append(fa[i:s])
            i = e
            removed += 1
    out.append(fa[i:])
    text = "".join(out)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text, removed


def strip_en(text):
    """For new books: drop note numbers from an English paragraph before it is translated."""
    return re.sub(r"(?<=[a-z.?!”\"’):;,\]])(?<![0-9][.,:])[1-9]\d{0,2}(?=\s|$)", "", text)
