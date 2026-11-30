"""Rule-based Persian typography clean-up (runs after the editor)."""
import re

ZWNJ = "\u200c"
FA = "\u0600-\u06FF"
FA_DIGITS = str.maketrans("0123456789٠١٢٣٤٥٦٧٨٩", "۰۱۲۳۴۵۶۷۸۹۰۱۲۳۴۵۶۷۸۹")


def latin_ratio(text):
    letters = re.findall(r"[A-Za-z" + FA + "]", text)
    if not letters:
        return 0.0
    return sum(1 for c in letters if c.isascii()) / len(letters)


def _digits(m):
    return m.group(0).translate(FA_DIGITS)


def normalize(text):
    t = text.replace("ي", "ی").replace("ك", "ک").replace("ى", "ی")
    # numbers not glued to Latin text become Persian digits
    t = re.sub(r"(?<![A-Za-z0-9.\-/])[0-9٠-٩]+(?:[.,][0-9]+)?(?![A-Za-z0-9])", _digits, t)
    # punctuation after Persian letters
    t = re.sub(rf"(?<=[{FA}])\s*,", "،", t)
    t = re.sub(rf"(?<=[{FA}])\s*;", "؛", t)
    t = re.sub(rf"(?<=[{FA}])\s*\?", "؟", t)
    # quotes around Persian text -> guillemets
    t = re.sub(rf'["“”]([^"“”\n]*[{FA}][^"“”\n]*)["“”]', r"«\1»", t)
    # half-spaces
    t = re.sub(rf"(?<![{FA}])(ن?می)\s+(?=[{FA}])", r"\1" + ZWNJ, t)
    t = re.sub(rf"(?<=[{FA}])\s+(ها|های|هایی|هایم|هایت|هایش|هایمان|هایتان|هایشان|ترین)(?![{FA}])",
               ZWNJ + r"\1", t)
    # spacing
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\s+([،؛؟.!:»)])", r"\1", t)
    t = re.sub(r"([«(])\s+", r"\1", t)
    return t.strip()
