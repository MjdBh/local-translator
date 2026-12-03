"""Make a Persian slide deck and a Persian report in NotebookLM for every chapter's protocols.

Run it in your own Terminal (it needs your Google sign-in):

    nlm login
    python3 tools/nlm_protocols.py protociols                  # create + download
    python3 tools/nlm_protocols.py protociols --download-only  # only fetch what is ready

For each books/<book>/06_protocols/NN.md it creates one notebook, adds the file as the only source,
asks for a slide deck and a report in Persian (steps only, no reasoning), waits, and downloads them to
books/<book>/06_protocols/notebooklm/. It remembers what is done in state.json, so you can run it again
after a stop; it will not make the same notebook twice.
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
GROUND = "فقط از منبع بارگذاری‌شده استفاده کن. هیچ آمار، نقل‌قول یا مثالی که در منبع نیست نساز."

SLIDES = ("یک ارائهٔ حرفه‌ای و رسمی به زبان فارسی بساز. برای هر پروتکل این فصل، به همان ترتیب منبع، "
          "یک اسلاید با عنوان پروتکل و گام‌های عملی کوتاه و روشن («چه باید کرد» و در صورت وجود «چه نباید کرد») "
          "بیاور. هیچ دلیل، توضیح علمی یا سازوکاری ننویس؛ فقط کارهایی که باید انجام شود، با عدد، زمان و مقدار "
          "دقیق همان‌طور که در منبع آمده. همهٔ پروتکل‌ها را پوشش بده. اسلاید اول عنوان فصل و فهرست پروتکل‌ها باشد. "
          + GROUND)
REPORT = ("یک گزارش حرفه‌ای و رسمی به زبان فارسی بنویس با عنوان «خلاصهٔ اجرایی پروتکل‌های {title}». "
          "برای هر پروتکل این فصل، به همان ترتیب منبع، یک بخش با عنوان پروتکل و فهرست شماره‌دار گام‌های عملی "
          "بنویس («چه باید کرد» و در صورت وجود «چه نباید کرد»). هیچ دلیل، توضیح علمی یا سازوکاری ننویس؛ "
          "فقط کارهایی که باید انجام شود، با عدد، زمان، دوز و مقدار دقیق همان‌طور که در منبع آمده. "
          "همهٔ پروتکل‌ها را بدون جاافتادگی پوشش بده. در پایان یک جدول خلاصه: پروتکل، کار اصلی، زمان یا مقدار. "
          + GROUND)


def nlm(*args, timeout=600):
    p = subprocess.run(["nlm", *args], capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def need_auth(out):
    return "Authentication" in out and ("expired" in out or "Error" in out)


def artifacts(nb):
    """[(type, id, status)] from `nlm studio status --json`, read loosely (field names vary by version)."""
    code, out = nlm("studio", "status", nb, "--json", timeout=180)
    if code != 0:
        return []
    starts = [i for i in (out.find("{"), out.find("[")) if i >= 0]
    try:
        data = json.loads(out[min(starts):]) if starts else None
    except Exception:
        return []
    found = []

    def walk(x):
        if isinstance(x, dict):
            aid = x.get("artifact_id") or x.get("id")
            typ = str(x.get("type") or x.get("artifact_type") or x.get("kind") or "").lower()
            st = str(x.get("status") or x.get("state") or "").lower()
            if aid and typ:
                found.append((typ, str(aid), st))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(data)
    return found


def wait_download(kind, nb, path, minutes=30):
    """Try the download until the artifact is ready. Prints why it is not ready yet."""
    end = time.time() + minutes * 60
    want = "slide" if kind == "slide-deck" else "report"
    last = ""
    while time.time() < end:
        ids = [a for a in artifacts(nb) if want in a[0]]
        failed = [a for a in ids if "fail" in a[2] or "error" in a[2]]
        ready = [a for a in ids if any(w in a[2] for w in ("complete", "done", "ready", "success"))]
        if failed and not ready:
            print(f"    NotebookLM says the {want} failed ({failed[-1][2]}). Start it again in NotebookLM.")
            return False
        args = ["download", kind, nb, "--output", str(path), "--no-progress"]
        if ready:
            args += ["--id", ready[-1][1]]
        code, out = nlm(*args, timeout=600)
        if code == 0 and path.exists() and path.stat().st_size > 0:
            return True
        if need_auth(out):
            sys.exit("Sign-in expired. Run: nlm login   then run this script again.")
        msg = out.strip().splitlines()[-1][:160] if out.strip() else ""
        if msg and msg != last:
            print(f"    not ready yet: {msg}")
            last = msg
        time.sleep(30)
    return False


def main(book="protociols", download_only=False):
    src = ROOT / "books" / book / "06_protocols"
    out = src / "notebooklm"
    out.mkdir(exist_ok=True)
    state_f = out / "state.json"
    state = json.loads(state_f.read_text()) if state_f.exists() else {}

    code, o = nlm("notebook", "list", timeout=120)
    if code != 0 or need_auth(o):
        sys.exit("NotebookLM sign-in is not working. Run: nlm login   then run this script again.\n" + o[-400:])

    files = sorted(f for f in src.glob("[0-9][0-9].md"))
    for f in ([] if download_only else files):
        cid = f.stem
        title = f.read_text(encoding="utf-8").splitlines()[0].lstrip("# ").strip()
        st = state.setdefault(cid, {})
        print(f"\n== {cid} {title}")
        if not st.get("notebook"):
            code, o = nlm("notebook", "create", f"پروتکل‌ها | {title}", "--json", timeout=120)
            m = UUID.search(o)
            if code != 0 or not m:
                print("  could not create the notebook:\n" + o[-300:])
                continue
            st["notebook"] = m.group(0)
            state_f.write_text(json.dumps(state, ensure_ascii=False, indent=1))
        nb = st["notebook"]
        if not st.get("source"):
            code, o = nlm("source", "add", nb, "--file", str(f), "--wait", timeout=900)
            if code != 0:
                print("  could not add the source:\n" + o[-300:])
                continue
            st["source"] = True
            state_f.write_text(json.dumps(state, ensure_ascii=False, indent=1))
            print("  source added")
        if not st.get("slides_started"):
            code, o = nlm("slides", "create", nb, "--format", "detailed_deck", "--language", "fa",
                          "--focus", SLIDES, "--confirm", timeout=300)
            print("  slides:", "started" if code == 0 else o[-200:])
            st["slides_started"] = code == 0
        if not st.get("report_started"):
            code, o = nlm("report", "create", nb, "--format", "Create Your Own", "--language", "fa",
                          "--prompt", REPORT.format(title=title), "--confirm", timeout=300)
            print("  report:", "started" if code == 0 else o[-200:])
            st["report_started"] = code == 0
        state_f.write_text(json.dumps(state, ensure_ascii=False, indent=1))

    # download everything that was started
    for f in files:
        cid, st = f.stem, state.get(f.stem, {})
        nb = st.get("notebook")
        if not nb:
            continue
        for kind, key, name in (("slide-deck", "slides_started", f"{cid}_slides.pdf"),
                                ("report", "report_started", f"{cid}_report.md")):
            path = out / name
            if st.get(key) and not path.exists():
                print(f"  waiting for {name} ...")
                ok = wait_download(kind, nb, path)
                print(f"  {name}: {'saved' if ok else 'not ready after 30 min, run the script again later'}")
    print(f"\nDone. Files: {out}")
    # merge everything into one slide deck and one report (uses the project's Python for its libraries)
    py = ROOT / ".venv" / "bin" / "python"
    subprocess.run([str(py) if py.exists() else sys.executable, str(ROOT / "tools" / "merge_protocols.py"), book])


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    main(args[0] if args else "protociols", download_only="--download-only" in sys.argv)
