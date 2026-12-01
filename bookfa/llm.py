"""Small Ollama client (stdlib only)."""
import json
import re
import time
import urllib.error
import urllib.request

from .config import CONFIG

TG_NUM_CTX = 32768   # context window for translategemma calls

TG_PROMPT = (
    "convey the meaning and nuances of the original English text while adhering to Persian grammar, "
    "vocabulary, and cultural sensitivities.\n"
    "Produce only the Persian translation, without any additional explanations or commentary. "
    "Please translate the following English text into Persian:\n\n\n{text}"
)

TG_NUM_CTX = 32768   # context window for translategemma calls


def _post(path, body, timeout=1800):
    req = urllib.request.Request(
        CONFIG["ollama_host"].rstrip("/") + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def chat(model, messages, json_mode=False, temperature=0.2, num_ctx=8192, retries=3):
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "keep_alive": "20m",
        "options": {"temperature": temperature, "num_ctx": num_ctx},
    }
    if json_mode:
        body["format"] = "json"
    last = None
    for attempt in range(retries):
        try:
            return _post("/api/chat", body)["message"]["content"].strip()
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="ignore")
            if "think" in msg and "think" in body:  # model has no thinking switch
                body.pop("think")
                continue
            last = f"HTTP {e.code}: {msg}"
        except Exception as e:  # network / timeout
            last = repr(e)
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Ollama call failed ({model}): {last}")


def ask_json(model, system, user, num_ctx=16384, temperature=0.2):
    """Chat and parse a JSON object from the answer."""
    for _ in range(2):
        out = chat(model, [{"role": "system", "content": system}, {"role": "user", "content": user}],
                   json_mode=True, num_ctx=num_ctx, temperature=temperature)
        data = parse_json(out)
        if data is not None:
            return data
    return None


def parse_json(text):
    text = re.sub(r"^```(json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"[\[{].*[\]}]", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
    return None


def unload(model):
    """Ask Ollama to drop a model from memory now."""
    try:
        _post("/api/generate", {"model": model, "keep_alive": 0}, timeout=60)
    except Exception:
        pass


def model_exists(model):
    try:
        tags = _post("/api/show", {"model": model}, timeout=30)
        return bool(tags)
    except Exception:
        return False
