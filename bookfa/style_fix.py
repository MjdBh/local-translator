"""Style rules that are applied, not only reported.

- Dashes: fixed by code (punctuation only, no words change).
- Machine-Persian phrases (توسط، به عنوان، مورد ... قرار گرفتن ...): found by code, fixed by the model
  in the polish stage, one phrase at a time.
"""
import re

FA = "\u0600-\u06FF"

# phrase -> what the model should do with it
PHRASES = [
    ("tavasot", r"توسط", "«توسط» passive: make the sentence active (او نوشت), or use «از سوی» only if no agent can lead"),
    ("be_onvan", r"به\s?عنوان", "«به عنوان» copies English 'as': drop it, or use «در نقش» / «چون» / «مثل»"),
    ("mored_gharar", r"مورد\s+[^.،؛]{1,30}?\s+قرار\s+(?:گرفت|گرفته|می\u200cگیرد|میگیرد|می\u200cگیرند|دهد|داد|می\u200cدهد)",
     "«مورد ... قرار گرفتن»: use the plain verb (بررسی کردند، استفاده می‌شود)"),
    ("daraye", r"دارای\s+[^.،؛]{1,40}?\s+(?:است|هستند|بود|می\u200cباشد)", "«دارای X است»: write «X دارد»"),
    ("mibashad", r"می\u200c?باشد|می\u200c?باشند", "«می‌باشد»: write «است» / «هستند»"),
    ("filler", r"لازم به ذکر است|شایان ذکر است|قابل ذکر است|نکتهٔ مهم این است که|نکته مهم این است که",
     "filler that only announces: delete it and keep the point"),
    ("yek_ast", r"(?<![\u0600-\u06FF])یک\s+[\u0600-\u06FF\u200c]+\s+(?:است|بود|هستم|هستید)(?![\u0600-\u06FF])",
     "«یک X است» copies English 'a': write «Xی است» or «X است» unless it means the number one"),
    ("naghsh", r"نقش\s+(?:مهمی|کلیدی|حیاتی|اساسی)\s+(?:را\s+)?ایفا\s+می\u200c?کند", "«نقش مهمی ایفا می‌کند»: say what it does"),
]
# reported in review, not sent to the model
REPORT_ONLY = [("in_amr", re.compile(r"(?<![\u0600-\u06FF])این\s+(?:امر|موضوع|مسئله)(?![\u0600-\u06FF])"))]
PHRASE_RE = [(k, re.compile(p), h) for k, p, h in PHRASES]


def find_phrases(text):
    """[(key, matched text, hint)] for one paragraph."""
    out = []
    for k, rx, hint in PHRASE_RE:
        for m in rx.finditer(text):
            out.append((k, m.group(0), hint))
    return out


def count_phrases(paras):
    c = {k: 0 for k, _, _ in PHRASES}
    for p in paras:
        for k, rx, _ in PHRASE_RE:
            c[k] += len(rx.findall(p))
    c["em_dash"] = sum(p.count("—") for p in paras)
    for k, rx in REPORT_ONLY:
        c[k + " (report only)"] = sum(len(rx.findall(p)) for p in paras)
    return c


def fix_dashes(text):
    """Remove em dashes, the way a Persian editor would. Returns (text, number of dashes fixed)."""
    # a spaced en dash between words is a sentence dash too; "۱۰–۲۰" (a range) stays
    t = re.sub(r"(?<![0-9۰-۹])\s+–\s+(?![0-9۰-۹])", "—", text)
    if "—" not in t:
        return text, 0
    n = t.count("—")
    t = re.sub(r"(?<=[0-9۰-۹])\s*—\s*(?=[0-9۰-۹])", "–", t)                       # 10—20 -> range dash
    t = re.sub(r"^\s*—\s*", "", t)                                                 # dash at the start
    t = re.sub(r"\s*—\s*$", "", t)
    # paired dashes inside one sentence: an aside -> between commas
    t = re.sub(r"\s*—\s*([^—.!?؟]{1,160}?)\s*—\s*", r"، \1، ", t)
    # a dash before a closing mark
    t = re.sub(r"\s*—\s*(?=[.!?؟»)])", "", t)
    # single dash left: introduces an explanation -> comma
    t = re.sub(r"\s*—\s*", "، ", t)
    # tidy up doubled punctuation
    t = re.sub(r"،\s*،", "،", t)
    t = re.sub(r"[،]\s*([.!?؟؛:])", r"\1", t)
    t = re.sub(r"([.!?؟؛:(«])\s*،\s*", r"\1 ", t)
    t = re.sub(r"\(\s+", "(", t)
    t = re.sub(r"[ \t]{2,}", " ", t).strip()
    return t, n - t.count("—")


NUM = re.compile(r"[0-9۰-۹]+")
WORD = re.compile(r"[\u0600-\u06FF\u200cA-Za-z0-9۰-۹]+")


def safe_fix(old, new, flagged):
    """Is this replacement safe? Returns None if yes, else the reason.

    flagged = the phrases code found in this paragraph. A fix must touch one of them, keep every
    number, stay about the same size and not delete content.
    """
    o, n = old.strip(), new.strip()
    if not o:
        return "empty old"
    if not any(f in o for f in flagged):
        return "does not touch a flagged phrase"
    if len(o) > 160:
        return "span too long"
    if sorted(NUM.findall(o)) != sorted(NUM.findall(n)):
        return "numbers changed"
    filler = re.fullmatch(r"[—\s]*(?:لازم به ذکر است|شایان ذکر است|قابل ذکر است|نکته(?:ٔ)? مهم این است که)[\s،]*", o)
    wo, wn = len(WORD.findall(o)), len(WORD.findall(n))
    if not filler and wo >= 3 and wn < 0.6 * wo:
        return "too many words removed"
    if wn > 1.6 * wo + 3:
        return "too many words added"
    return None
