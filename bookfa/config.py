import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULTS = {
    "ollama_host": "http://127.0.0.1:11434",
    "models": {
        "translator": "translategemma:27b",  # first draft
        "general": "gemma4:26b",             # glossary, fallback translator
        "editor": "gemma4:26b",              # edit stage; MoE, ~4B active per token = much faster
    },
    "call_timeout_sec": 900,   # one model call; a stuck call is retried, then skipped
    "json_max_tokens": 3000,   # longest answer for glossary / edit / polish calls
    "parallel": 2,  # model calls at once; Ollama must allow it (OLLAMA_NUM_PARALLEL=2)
    "translate_batch_chars": 1200,
    "edit_window_paragraphs": 6,
    "backtranslate_every": 0,  # slow: check every Nth edit window by back-translation; 0 = off (numbers are always checked)
    "skip_titles": ["cover", "contents", "table of contents", "copyright", "index", "title page",
                    "also by", "praise for", "notes", "endnotes", "references", "bibliography",
                    "works cited", "sources"],
    "typeset": {
        "trim": "vaziri",                                  # vaziri 170x240 mm | roqe 145x215 mm
        "trim_mm": {"vaziri": [170, 240], "roqe": [145, 215]},
        "margins_mm": {"top": 22, "bottom": 24, "inner": 22, "outer": 18},   # for vaziri, scaled for other trims
        "body": {"size_pt": 11.5, "leading": 1.55},
        "first_line_indent_mm": 6,
        "h1": {"size_pt": 26, "weight": 900, "before_mm": 40, "after_mm": 14},
        "h2": {"size_pt": 16, "weight": 700, "before_mm": 10, "after_mm": 4},
        "h3": {"size_pt": 13, "weight": 700, "before_mm": 7, "after_mm": 3},
        "quote": {"size_pt": 11, "indent_mm": 8},
        "list": {"hanging_mm": 6, "item_gap_pt": 2, "block_gap_pt": 6},
        "colors": {"text": "#1a1a1a", "accent": "#2b4a6f", "rule": "#c9ced6"},
        "header": {"size_pt": 9},
        "toc_max_level": 2,
        "front_titles": ["disclaimer", "dedication", "copyright", "epigraph", "preface", "foreword"],
        "pad_to_multiple_of": 4,
        "box_labels": ["WHAT TO DO", "WHAT NOT TO DO", "KEY POINT", "CAUTION", "WARNING", "NOTE", "TIP",
                       "IMPORTANT", "TRY IT", "EXERCISE", "TAKEAWAY"],
        "band_labels": ["HOW IT WORKS", "COMMON QUESTIONS", "WHATS AHEAD", "SUMMARY", "CHAPTER SUMMARY",
                        "KEY TAKEAWAYS", "REVIEW", "CHECK YOUR UNDERSTANDING", "IN MY EXPERIENCE"],
        "box_max_chars": 3000,
        "caption_pt": 9.5,
    },
    "chrome": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
}


def _load():
    cfg = json.loads(json.dumps(DEFAULTS))
    f = ROOT / "config.json"
    if f.exists():
        user = json.loads(f.read_text())
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


CONFIG = _load()
