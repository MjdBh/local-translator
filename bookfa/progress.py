"""Live progress: bars in the terminal + progress.json for `./book status` from another terminal."""
import json
import sys
import threading
import time

BAR = 28


def _bar(frac):
    frac = max(0.0, min(1.0, frac))
    full = int(frac * BAR)
    part = " ▏▎▍▌▋▊▉"[int((frac * BAR - full) * 8)] if full < BAR else ""
    return "▕" + "█" * full + part + " " * (BAR - full - len(part)) + "▏"


def _dur(sec):
    if sec is None or sec != sec or sec < 0:
        return "--"
    sec = int(sec)
    h, m = divmod(sec // 60, 60)
    return f"{h}h{m:02d}m" if h else f"{m}m{sec % 60:02d}s"


class Progress:
    """total = work units for the whole stage (chars, batches...)."""

    def __init__(self, book, stage, total, unit="chars"):
        self.book, self.stage, self.total, self.unit = book, stage, max(1, total), unit
        self.done = 0          # units finished (incl. cached)
        self.fresh = 0         # units done by the model in this run (for speed/ETA)
        self.counts = {}       # cached / retries / fallback / errors ...
        self.chapter, self.ch_done, self.ch_total = "", 0, 1
        self.action = "starting"
        self.start = time.time()
        self.lines = 0
        self.tty = sys.stdout.isatty()
        self.last_draw = self.last_save = 0
        self.lock = threading.Lock()
        self.chapters = {}     # id -> state for the status file
        self.calls = []        # labels of model calls running right now
        self.action_since = time.time()
        self._stop = threading.Event()
        threading.Thread(target=self._tick, daemon=True).start()  # redraw while a model call blocks

    def _tick(self):
        while not self._stop.wait(1.0):
            try:
                self.draw()
            except Exception:
                pass

    # ----- updates -----
    def set_chapter(self, cid, title, total):
        with self.lock:
            self.chapter, self.ch_done, self.ch_total = f"{cid} {title[:40]}", 0, max(1, total)
            self.chapters[cid] = "running"
        self.draw(force=True)

    def chapter_done(self, cid, note="done"):
        with self.lock:
            self.chapters[cid] = note
        self.draw(force=True)

    def doing(self, text):
        self.action, self.action_since = text, time.time()
        self.draw()

    def call_start(self, label):
        with self.lock:
            self.calls.append(label)
            self.action_since = time.time()
            self.action = f"{len(self.calls)} calls running: " + ", ".join(self.calls)
        self.draw()

    def call_end(self, label):
        with self.lock:
            if label in self.calls:
                self.calls.remove(label)
            self.action = (f"{len(self.calls)} calls running: " + ", ".join(self.calls)) if self.calls else "waiting"
        self.draw()

    def advance(self, units, ch_units=0, cached=False):
        with self.lock:
            self.done += units
            self.ch_done += ch_units
            if cached:
                self.count("cached", ch_units or 1)
            else:
                self.fresh += units
        self.draw()

    def count(self, key, n=1):
        self.counts[key] = self.counts.get(key, 0) + n

    # ----- output -----
    def eta(self):
        el = time.time() - self.start
        if self.fresh <= 0 or el < 5:
            return None, 0
        rate = self.fresh / el  # units per second
        return (self.total - self.done) / rate, rate * 60

    def render(self):
        eta, per_min = self.eta()
        pct = self.done / self.total
        counts = " · ".join(f"{k} {v}" for k, v in self.counts.items()) or "-"
        return [
            f"  {self.stage:9} {_bar(pct)} {pct*100:5.1f}%  {self.done:,}/{self.total:,} {self.unit}"
            f"  ETA {_dur(eta)}  ({per_min:,.0f} {self.unit}/min, ran {_dur(time.time() - self.start)})",
            f"  chapter   {_bar(self.ch_done / self.ch_total)} {self.ch_done}/{self.ch_total}  {self.chapter}",
            f"  now: {self.action[:90]}  [{_dur(time.time() - self.action_since)}]"
            + ("  (first call loads the model, can take minutes)"
               if self.fresh == 0 and time.time() - self.action_since > 60 else ""),
            f"  {counts}",
        ]

    def draw(self, force=False):
        now = time.time()
        with self.lock:
            if now - self.last_save > 2 or force:
                self._save()
                self.last_save = now
            if self.tty:
                if now - self.last_draw < 0.3 and not force:
                    return
                out = ("\033[F\033[K" * self.lines) + "\n".join(self.render()) + "\n"
                self.lines = 4
                sys.stdout.write(out)
                sys.stdout.flush()
            elif now - self.last_draw > 30 or force:
                print(" | ".join(x.strip() for x in self.render()[:3]), flush=True)
            self.last_draw = now

    def note(self, text):
        """Print a permanent line above the live bars."""
        with self.lock:
            if self.tty:
                sys.stdout.write(("\033[F\033[K" * self.lines) + text + "\n")
                self.lines = 0
            else:
                print(text, flush=True)
        self.draw(force=True)

    def _save(self):
        eta, per_min = self.eta()
        data = {"stage": self.stage, "done": self.done, "total": self.total, "unit": self.unit,
                "percent": round(100 * self.done / self.total, 1), "eta_sec": eta, "per_min": per_min,
                "chapter": self.chapter, "chapter_done": self.ch_done, "chapter_total": self.ch_total,
                "now": self.action, "counts": self.counts, "chapters": self.chapters,
                "started": self.start, "updated": time.time(), "finished": False}
        (self.book.root / "progress.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))

    def finish(self, text=""):
        self._stop.set()
        self.action = text or "finished"
        self.draw(force=True)
        data = json.loads((self.book.root / "progress.json").read_text())
        data["finished"] = True
        (self.book.root / "progress.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
