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
    "parallel": 2,  # model calls at once; Ollama must allow it (OLLAMA_NUM_PARALLEL=2)
    "translate_batch_chars": 1200,
    "edit_window_paragraphs": 6,
    "backtranslate_every": 0,  # slow: check every Nth edit window by back-translation; 0 = off (numbers are always checked)
    "skip_titles": ["cover", "contents", "table of contents", "copyright", "index", "title page",
                    "also by", "praise for", "notes", "endnotes", "references", "bibliography",
                    "works cited", "sources"],
    "page": {"width": "14.8cm", "height": "21cm", "margin": "1.8cm 1.6cm 2cm 1.6cm",
             "font_size": "11.5pt", "line_height": "1.95"},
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
