"""Persian + English speech with tiny-ava v2 (https://github.com/mallahyari/tiny-ava).

A Python port of the project's browser worker (demo/worker.js): the same text clean-up, the persian-g2p-tiny
ONNX model for Persian words, the English lexicon for English words, and the tiny-ava-v2 ONNX voice model.
Runs fully offline on the CPU. Models: tiny-ava weights CC BY 4.0 ("Powered by tiny-ava (Mehdi Allahyari /
OncillaAI)"), code Apache-2.0, persian-g2p-tiny MIT. Downloaded once to models/tiny-ava/.
"""
import re
import unicodedata
import urllib.request
from pathlib import Path

import numpy as np

from .config import ROOT

BASE = "https://raw.githubusercontent.com/mallahyari/tiny-ava/main/"
FILES = {"tiny-ava-v2.onnx": "models/v2/tiny-ava-v2.onnx",
         "g2p_encoder.onnx": "demo/assets/g2p/g2p_encoder.onnx",
         "g2p_decoder.onnx": "demo/assets/g2p/g2p_decoder.onnx",
         "lexicon_en.tsv": "demo/assets/lexicon_en.tsv"}
MODEL_DIR = ROOT / "models" / "tiny-ava"
SAMPLE_RATE = 24000
PEAK = 0.99
VOICES = ["parisa", "voa_man", "mana", "en_f2"]
DEFAULT_FIXED = {"پروتکل", "پروتئین", "ملاتونین", "کورتیزول", "دوپامین", "سروتونین", "آدرنالین", "نوراپی‌نفرین",
                 "کافئین", "مکمل", "متابولیسم", "هورمون", "نورون", "ریتم", "استرس", "مدیتیشن", "کالری"}

SYMBOLS = ["<pad>", "<bos>", "<eos>", "<sp>", "<unk>",
           ",", ".", "?", "!", ";", ":", '"', "'", "(", ")", "—", "…",
           "p", "b", "t", "d", "k", "ɡ", "f", "v", "θ", "ð", "s", "z", "ʃ", "ʒ", "h",
           "m", "n", "ŋ", "l", "ɹ", "j", "w", "tʃ", "dʒ", "ɾ", "ʔ", "q", "x", "r",
           "ə", "ɐ", "ɚ", "ᵻ", "ɪ", "i", "iː", "ɛ", "æ", "ʌ", "ɑː", "ɔ", "ɔː", "ʊ", "uː", "ɜː",
           "eɪ", "aɪ", "ɔɪ", "oʊ", "aʊ", "iə", "oː",
           "ɑːɹ", "ɔːɹ", "oːɹ", "ɪɹ", "ɛɹ", "ʊɹ", "aɪɚ", "aɪə", "əl", "n̩",
           "a", "e", "o", "u", "ɑ"]
BOS, EOS, SP, UNK = "<bos>", "<eos>", "<sp>", "<unk>"
PUNCT = set(SYMBOLS[5:17])
SYM_ID = {s: i for i, s in enumerate(SYMBOLS)}
PHONES = set(SYMBOLS[17:])
VOWELS = set(SYMBOLS[46:])
REPR1 = {"a": "a", "A": "ɑ", "e": "e", "o": "o", "i": "i", "u": "u", "p": "p", "b": "b", "t": "t", "d": "d",
         "k": "k", "g": "ɡ", "q": "q", "?": "ʔ", "f": "f", "v": "v", "s": "s", "z": "z", "S": "ʃ", "Z": "ʒ",
         ";": "ʒ", "x": "x", "h": "h", "C": "tʃ", "j": "dʒ", "m": "m", "n": "n", "l": "l", "r": "r", "y": "j"}
CHAR_MAP = {"\u064a": "\u06cc", "\u0649": "\u06cc", "\u0643": "\u06a9", "\u0629": "\u0647", "\u06c0": "\u0647",
            "\u0623": "\u0627", "\u0625": "\u0627", "\u0671": "\u0627", "\u0640": "", "\u200b": "", "\u200d": "",
            "\ufeff": "", "\u00a0": " ", "،": ",", "؟": "?", "؛": ";", "«": '"', "»": '"', "‘": "'", "’": "'",
            "“": '"', "”": '"', "–": "—", "―": "—"}
EN_LETTERS = {"a": "ˈeɪ", "b": "b ˈiː", "c": "s ˈiː", "d": "d ˈiː", "e": "ˈiː", "f": "ˈɛ f", "g": "dʒ ˈiː",
              "h": "ˈeɪ tʃ", "i": "ˈaɪ", "j": "dʒ ˈeɪ", "k": "k ˈeɪ", "l": "ˈɛ l", "m": "ˈɛ m", "n": "ˈɛ n",
              "o": "ˈoʊ", "p": "p ˈiː", "q": "k j ˈuː", "r": "ˈɑːɹ", "s": "ˈɛ s", "t": "t ˈiː", "u": "j ˈuː",
              "v": "v ˈiː", "w": "d ˈʌ b əl j uː", "x": "ˈɛ k s", "y": "w ˈaɪ", "z": "z ˈiː"}
EN_RULES = {"a": "æ", "b": "b", "c": "k", "d": "d", "e": "ɛ", "f": "f", "g": "ɡ", "h": "h", "i": "ɪ", "j": "dʒ",
            "k": "k", "l": "l", "m": "m", "n": "n", "o": "ɑː", "p": "p", "q": "k", "r": "ɹ", "s": "s", "t": "t",
            "u": "ʌ", "v": "v", "w": "w", "x": "k s", "y": "j", "z": "z"}
FA = r"\u0600-\u06FF"


def fetch_models(log=print):
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for name, path in FILES.items():
        dst = MODEL_DIR / name
        if dst.exists() and dst.stat().st_size > 1000:
            continue
        log(f"  audio: downloading {name} ...")
        tmp = dst.with_suffix(".part")
        urllib.request.urlretrieve(BASE + path, tmp)
        tmp.rename(dst)


# ------------------------------------------------------------------ Persian numbers -> words

_ONES = ["", "یک", "دو", "سه", "چهار", "پنج", "شش", "هفت", "هشت", "نه"]
_TEENS = ["ده", "یازده", "دوازده", "سیزده", "چهارده", "پانزده", "شانزده", "هفده", "هجده", "نوزده"]
_TENS = ["", "", "بیست", "سی", "چهل", "پنجاه", "شصت", "هفتاد", "هشتاد", "نود"]
_HUND = ["", "صد", "دویست", "سیصد", "چهارصد", "پانصد", "ششصد", "هفتصد", "هشتصد", "نهصد"]
_BIG = ["", "هزار", "میلیون", "میلیارد", "تریلیون"]


def _three(n):
    h, r = divmod(n, 100)
    parts = [_HUND[h]] if h else []
    if 10 <= r < 20:
        parts.append(_TEENS[r - 10])
    else:
        t, o = divmod(r, 10)
        if t:
            parts.append(_TENS[t])
        if o:
            parts.append(_ONES[o])
    return " و ".join(p for p in parts if p)


def num_words(n):
    if n == 0:
        return "صفر"
    groups, i = [], 0
    while n:
        n, g = divmod(n, 1000)
        if g:
            w = _three(g)
            if i == 1 and g == 1:
                w = ""
            groups.append((w + " " + _BIG[i]).strip())
        i += 1
    return " و ".join(reversed(groups))


def _to_ascii(s):
    return s.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))


def say_numbers(text):
    """۲۴.۵ -> بیست و چهار ممیز پنج, ۱۰٪ -> ده درصد, ۸:۰۰ -> هشت, ۱۰–۲۰ -> ده تا بیست."""
    t = _to_ascii(text).replace("٫", ".").replace("٬", ",")
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)
    t = re.sub(r"(\d+)\s*[–—-]\s*(\d+)", r"\1 تا \2", t)
    t = re.sub(r"(\d+)\s*[%٪]", r"\1 درصد", t)
    t = re.sub(r"\b(\d{1,2}):00\b", r"\1", t)
    t = re.sub(r"\b(\d{1,2}):(\d{2})\b", r"\1 و \2 دقیقه", t)

    def dec(m):
        a, b = m.group(1), m.group(2)
        return f"{num_words(int(a))} ممیز {num_words(int(b))}" if len(b) < 7 else m.group(0)

    t = re.sub(r"(\d+)\.(\d+)", dec, t)
    return re.sub(r"\d+", lambda m: num_words(int(m.group(0))) if len(m.group(0)) < 16 else m.group(0), t)


# ------------------------------------------------------------------ text front end (port of worker.js)

def normalize(text):
    s = unicodedata.normalize("NFC", text)
    s = "".join(CHAR_MAP.get(ch, ch) for ch in s)
    s = re.sub(r"[\u064b-\u064d\u0652-\u065f\u0670]", "", s)
    s = re.sub(r"\.{3,}", "…", s)
    s = re.sub(r"-{2,}|\s-\s", "—", s)
    s = re.sub(r"\u200c+", "\u200c", s)
    s = re.sub(r"\s+\u200c|\u200c\s+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def split_sentences(text):
    cleaned = re.sub(r"[\s\ufeff]+", " ", text).strip()
    if not cleaned:
        return []
    raw = [s.strip() for s in re.split(r"(?<=[.!؟?…])\s+|(?<=[.!؟?…][\"')\]»])\s+", cleaned) if re.search(r"\w", s)]
    out = []
    for s in raw:
        if len(s) <= 220:
            out.append(s)
            continue
        parts = [c.strip() for c in re.split(r"(?<=[،,؛;:—])\s+", s) if re.search(r"\w", c)]
        buf = ""
        for c in parts:  # join short clauses back up to ~200 chars so speech keeps its flow
            if buf and len(buf) + len(c) > 200:
                out.append(buf)
                buf = c
            else:
                buf = (buf + " " + c).strip()
        if buf:
            out.append(buf)
    return out


def ensure_mark(s):
    s = s.strip()
    return s if not s or s[-1] in ".!؟?…،,;؛:" else s + "."


def split_punct(text):
    pieces, start = [], 0
    for i, ch in enumerate(text):
        if ch not in PUNCT:
            continue
        prev = text[i - 1] if i else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if ch == "'" and re.match(r"[A-Za-z0-9]", prev or " ") and re.match(r"[A-Za-z0-9]", nxt or " "):
            continue
        if ch in ".,:" and prev.isdigit() and nxt.isdigit():
            continue
        seg = text[start:i].strip()
        if seg:
            pieces.append((False, seg))
        pieces.append((True, ch))
        start = i + 1
    tail = text[start:].strip()
    if tail:
        pieces.append((False, tail))
    return pieces


def lang_spans(piece):
    has_fa, has_en = bool(re.search(f"[{FA}]", piece)), bool(re.search(r"[A-Za-z]", piece))
    if not (has_fa and has_en):
        return [("en" if has_en else "fa", piece)]
    spans, cur, buf = [], None, []
    for tok in piece.split():
        lang = "fa" if re.search(f"[{FA}]", tok) else ("en" if re.search(r"[A-Za-z]", tok) else (cur or "fa"))
        if cur and lang != cur:
            spans.append((cur, " ".join(buf)))
            buf = []
        cur = lang
        buf.append(tok)
    if buf:
        spans.append((cur, " ".join(buf)))
    return spans


def repr1_words(repr1):
    words = []
    for raw in repr1.split():
        m = re.match(r"^(.*?)-(ye|e)$", raw)
        stem = (m.group(1) if m and m.group(1) else raw).replace("-", "")
        ez = m.group(2) if m and m.group(1) else ""
        if len(stem) >= 2 and stem[0] == "?" and stem[1] in "aAeoiu":
            stem = stem[1:]
        phones, i = [], 0
        while i < len(stem):
            if stem[i] == "z" and i + 1 < len(stem) and stem[i + 1] == "h":
                phones.append(["ʒ", 0])
                i += 2
                continue
            if stem[i] in REPR1:
                phones.append([REPR1[stem[i]], 0])
            i += 1
        for p in reversed(phones):
            if p[0] in VOWELS:
                p[1] = 1
                break
        for ch in ez:
            if ch in REPR1:
                ipa = REPR1[ch]
                phones.append([ipa, 2 if ipa in VOWELS else 0])
        if phones:
            words.append(phones)
    return words


def en_fallback(word):
    out, i = [], 0
    multi = [("tion", "ʃ ə n"), ("ch", "tʃ"), ("sh", "ʃ"), ("th", "θ"), ("ph", "f"), ("ng", "ŋ"), ("ee", "iː"),
             ("ea", "iː"), ("oo", "uː"), ("ou", "aʊ"), ("ow", "aʊ"), ("ai", "eɪ"), ("ay", "eɪ"), ("ck", "k")]
    while i < len(word):
        for k, v in multi:
            if word.startswith(k, i):
                out += v.split()
                i += len(k)
                break
        else:
            if word[i] in EN_RULES:
                out += EN_RULES[word[i]].split()
            i += 1
    return " ".join(out)


class TinyAva:
    def __init__(self, voice="mana", speed=1.0, threads=4):
        import onnxruntime as ort
        fetch_models()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        prov = ["CPUExecutionProvider"]
        self.enc = ort.InferenceSession(str(MODEL_DIR / "g2p_encoder.onnx"), opts, providers=prov)
        self.dec = ort.InferenceSession(str(MODEL_DIR / "g2p_decoder.onnx"), opts, providers=prov)
        self.tts = ort.InferenceSession(str(MODEL_DIR / "tiny-ava-v2.onnx"), opts, providers=prov)
        self.lex = {}
        for line in (MODEL_DIR / "lexicon_en.tsv").read_text(encoding="utf-8").splitlines():
            if "\t" in line:
                k, v = line.split("\t", 1)
                self.lex[k] = v.strip()
        self.voice = VOICES.index(voice) if voice in VOICES else 2
        self.speed = float(speed)
        self.g2p_cache = {}
        self.fixed_bases = set(DEFAULT_FIXED)   # words that must sound the same everywhere
        self.fixed = {}                          # written word -> stem (repr1), from the word read alone
        self.manual = {}                         # written word -> stem (repr1), from pronunciations.tsv
        self.fixed_hits = 0

    def add_fixed(self, words):
        """Terms (from the glossary) that the G2P model reads differently in different sentences."""
        for w in words:
            w = normalize(w)
            if len(w) >= 3 and re.fullmatch(f"[{FA}\u200c]+", w):
                self.fixed_bases.add(w)

    def load_pronunciations(self, path):
        """word<TAB>pronunciation lines, pronunciation in the G2P alphabet (e.g. پروتکل\tporotokol)."""
        if not path.exists():
            return 0
        n = 0
        for line in path.read_text(encoding="utf-8").splitlines():
            if "\t" in line and not line.startswith("#"):
                w, ph = line.split("\t", 1)
                if w.strip() and ph.strip():
                    self.manual[normalize(w.strip())] = ph.strip()
                    n += 1
        return n

    def _base(self, word):
        return re.sub("\u200c?(هایی|های|ها|ای|ی)$", "", word)

    def _fixed_stem(self, word):
        if word in self.manual:
            return self.manual[word]
        if self._base(word) not in self.fixed_bases and word not in self.fixed_bases:
            return None
        if word not in self.fixed:
            alone = self.fa_g2p(word).split()
            self.fixed[word] = re.sub(r"-(ye|e)$", "", alone[0]) if len(alone) == 1 else None
        return self.fixed[word]

    def fa_words(self, span):
        """G2P for a Persian span, then the fixed terms get the pronunciation they have when read alone
        (the model sometimes reads «پروتکل» as porotokol and sometimes as porotakel). Ezafe from the
        sentence is kept."""
        out = self.fa_g2p(span).split()
        words = span.split()
        if len(out) == len(words):
            for k, (w, o) in enumerate(zip(words, out)):
                stem = self._fixed_stem(w)
                if stem:
                    ez = re.search(r"-(ye|e)$", o)
                    new = stem + (ez.group(0) if ez else "")
                    if new != o:
                        out[k] = new
                        self.fixed_hits += 1
        return repr1_words(" ".join(out))

    # Persian G2P (ByT5 tiny, greedy)
    def fa_g2p(self, clause, max_len=256):
        if clause in self.g2p_cache:
            return self.g2p_cache[clause]
        ids = np.array([[b + 3 for b in clause.encode("utf-8")] + [1]], dtype=np.int64)
        attn = np.ones_like(ids)
        hidden = self.enc.run(None, {"input_ids": ids, "attention_mask": attn})[0]
        dec = [0]
        for _ in range(max_len):
            logits = self.dec.run(None, {"decoder_input_ids": np.array([dec], dtype=np.int64),
                                         "encoder_hidden_states": hidden, "encoder_attention_mask": attn})[0]
            best = int(np.argmax(logits[0, -1]))
            if best == 1:
                break
            dec.append(best)
        out = bytes(i - 3 for i in dec[1:] if 3 <= i <= 258).decode("utf-8", "ignore").strip()
        self.g2p_cache[clause] = out
        return out

    def en_words(self, span):
        spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", span)
        words = []
        for m in re.finditer(r"[A-Za-z]+(?:'[A-Za-z]+)?", spaced):
            w = m.group(0)
            low = w.lower()
            ipa = self.lex.get(low)
            if not ipa:
                if (2 <= len(w) <= 4 and w.isupper() and not re.search("[AEIOU]", w)) or w in \
                        ("AI", "UI", "UX", "ID", "OS", "TV", "PC", "OK", "FT"):
                    ipa = " ".join(EN_LETTERS.get(c, "") for c in low)
                elif low.endswith("s") and low[:-1] in self.lex:
                    ipa = self.lex[low[:-1]] + " z"
                elif low.endswith("ing") and (low[:-3] in self.lex or low[:-3] + "e" in self.lex):
                    ipa = self.lex.get(low[:-3]) or self.lex.get(low[:-3] + "e")
                    ipa += " ɪ ŋ"
                elif low.endswith("ed") and (low[:-2] in self.lex or low[:-2] + "e" in self.lex):
                    ipa = (self.lex.get(low[:-2]) or self.lex.get(low[:-2] + "e")) + " d"
                else:
                    ipa = en_fallback(low)
            units = []
            for u in ipa.split():
                lvl = 0
                if u.startswith("ˈ"):
                    lvl, u = 1, u[1:]
                elif u.startswith("ˌ"):
                    lvl, u = 2, u[1:]
                if u in PHONES:
                    units.append((u, lvl))
            if units:
                words.append(units)
        return words

    def phonemize(self, sentence):
        norm = normalize(ensure_mark(sentence))
        syms, stress = [BOS], [0]
        for is_p, val in split_punct(norm):
            if is_p:
                if syms[-1] != val and val in SYM_ID:
                    syms.append(val)
                    stress.append(0)
                continue
            for lang, span in lang_spans(val):
                words = self.fa_words(span) if lang == "fa" else self.en_words(span)
                for w in words:
                    if syms[-1] in PHONES or syms[-1] == UNK:
                        syms.append(SP)
                        stress.append(0)
                    for ph, lvl in w:
                        ok = ph in PHONES
                        syms.append(ph if ok else UNK)
                        stress.append(lvl if ok else 0)
        syms.append(EOS)
        stress.append(0)
        if not any(s in PHONES for s in syms):
            return None
        return [SYM_ID[s] for s in syms], stress

    def speak(self, text, gap=0.10):
        """Text -> float32 wave at 24 kHz."""
        waves = []
        for sent in split_sentences(say_numbers(text)):
            ph = self.phonemize(sent)
            if not ph:
                continue
            ids, stress = ph
            if len(ids) > 500:  # model limit is 512 tokens: speak the halves
                half = len(sent) // 2
                cut = sent.rfind(" ", 0, half) if " " in sent[:half] else half
                waves.append(self.speak(sent[:cut], gap))
                waves.append(self.speak(sent[cut:], gap))
                continue
            audio = self.tts.run(None, {
                "tokens": np.array([ids], dtype=np.int64), "stress": np.array([stress], dtype=np.int64),
                "voice": np.array([self.voice], dtype=np.int64), "speed": np.array([self.speed], dtype=np.float32),
                "pitch_shift": np.array([0.0], dtype=np.float32), "pitch_range": np.array([1.05], dtype=np.float32),
            })[0].reshape(-1).astype(np.float32)
            m = float(np.max(np.abs(audio))) if audio.size else 0
            if m > PEAK:
                audio *= PEAK / m
            waves.append(audio)
        if not waves:
            return np.zeros(0, dtype=np.float32)
        silence = np.zeros(int(SAMPLE_RATE * gap), dtype=np.float32)
        out = []
        for i, w in enumerate(waves):
            out.append(w)
            if i < len(waves) - 1:
                out.append(silence)
        return np.concatenate(out)


def silence(seconds):
    return np.zeros(int(SAMPLE_RATE * seconds), dtype=np.float32)


def write_wav(path, wave):
    import wave as wv
    pcm = (np.clip(wave, -1, 1) * 32767).astype("<i2")
    with wv.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SAMPLE_RATE)
        f.writeframes(pcm.tobytes())
