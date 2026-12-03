"""Audio book from the finished Persian text, with tiny-ava (bookfa.tts).

Reads the same cleaned text the PDF uses (edited chapters, note numbers removed, dashes fixed, split
headings repaired). One MP3 per chapter in books/<book>/07_audio/, plus one M4B audiobook file with a
chapter mark for every chapter. A chapter that already has its MP3 is skipped (use --force to redo).
"""
import json
import os
import subprocess
import time
from pathlib import Path

from .agents.typesetter import fa_num, load_chapters
from .config import ROOT
from .tts import SAMPLE_RATE, TinyAva, silence, write_wav

ORD_WORDS = ["", "یک", "دو", "سه", "چهار", "پنج", "شش", "هفت", "هشت", "نه", "ده", "یازده", "دوازده"]


def chapter_script(ch):
    """[(text, pause_after_seconds)] for one chapter."""
    out = []
    head = (ch["label"] + ". " if ch["label"] else "") + ch["title"] + "."
    out.append((head, 1.4))
    for b in ch["blocks"]:
        k, t = b["kind"], b.get("text", "").strip()
        if not t:
            continue
        if k == "h":
            out[-1] = (out[-1][0], max(out[-1][1], 0.9))
            out.append((t.rstrip(".:") + ".", 0.7))
        elif k == "label":
            out.append((t.rstrip(":") + ":", 0.4))
        elif k == "li":
            n = b.get("num")
            lead = (ORD_WORDS[n] if n and n < len(ORD_WORDS) else fa_num(n)) + ". " if b.get("ordered") and n else ""
            out.append((lead + t, 0.45))
        elif k in ("p", "quote", "caption"):
            out.append((t, 0.55))
    return out


def _ffmpeg(*args):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr[-400:])


def run(book, force=False, only=None, voice="mana", speed=1.0, **_):
    out = book.root / "07_audio"
    out.mkdir(exist_ok=True)
    lock = out / ".audio.lock"
    if lock.exists() and time.time() - lock.stat().st_mtime < 6 * 3600:
        raise SystemExit(f"Another audio run is working on this book ({lock}). Wait for it, or delete the lock file.")
    lock.write_text(str(os.getpid()))
    try:
        _run(book, out, force, only, voice, speed)
    finally:
        lock.unlink(missing_ok=True)


def _run(book, out, force, only, voice, speed):
    chapters = load_chapters(book, only)
    meta = book.meta()
    title = meta.get("title_fa") or meta["title"]
    tts = TinyAva(voice=voice, speed=speed)
    tts.add_fixed(w for g in book.glossary() for w in g["fa"].split())
    n_manual = tts.load_pronunciations(ROOT / "data" / "pronunciations.tsv") + \
        tts.load_pronunciations(book.root / "pronunciations.tsv")
    if n_manual:
        print(f"  audio: {n_manual} pronunciations from pronunciations.tsv")
    done = []
    total_chars = sum(len(t) for ch in chapters for t, _ in chapter_script(ch))
    seen, start = 0, time.time()
    print(f"  audio: {len(chapters)} chapters, {total_chars:,} chars, voice {voice}, speed {speed}")
    for n, ch in enumerate(chapters, 1):
        mp3 = out / f"{ch['id']}.mp3"
        script = chapter_script(ch)
        chars = sum(len(t) for t, _ in script)
        if mp3.exists() and not force:
            print(f"  audio: {ch['id']} already done")
            seen += chars
            done.append((ch, mp3))
            continue
        waves = [silence(0.4)]
        for i, (text, pause) in enumerate(script, 1):
            waves.append(tts.speak(text))
            waves.append(silence(pause))
            seen += len(text)
            if i % 20 == 0 or i == len(script):
                el = time.time() - start
                eta = el / max(seen, 1) * (total_chars - seen)
                print(f"\r  audio: {ch['id']} {i}/{len(script)} parts · book {100 * seen / total_chars:4.1f}% · "
                      f"ETA {int(eta // 60)}m{int(eta % 60):02d}s   ", end="", flush=True)
        import numpy as np
        wave = np.concatenate(waves)
        wav = out / f".{ch['id']}.{os.getpid()}.wav"
        write_wav(wav, wave)
        part = mp3.with_suffix(".part.mp3")
        _ffmpeg("-i", str(wav), "-ac", "1", "-b:a", "64k",
                "-metadata", f"title={ch['title']}", "-metadata", f"album={title}",
                "-metadata", f"track={n}/{len(chapters)}", str(part))
        part.rename(mp3)  # only a finished chapter gets its real name
        wav.unlink()
        print(f"\r  audio: {ch['id']} done, {len(wave) / SAMPLE_RATE / 60:.1f} min -> {mp3.name}"
              f" ({tts.fixed_hits} fixed pronunciations so far)" + " " * 20)
        done.append((ch, mp3))
    # one audiobook file with chapter marks
    if done:
        lst = out / "list.txt"
        lst.write_text("".join(f"file '{p.name}'\n" for _, p in done), encoding="utf-8")
        marks, t0 = [";FFMETADATA1", f"title={title}", f"artist={meta.get('author_fa') or ''}", ""], 0
        for ch, p in done:
            dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                        "default=nw=1:nk=1", str(p)], capture_output=True, text=True).stdout or 0)
            marks += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={int(t0 * 1000)}", f"END={int((t0 + dur) * 1000)}",
                      f"title={(ch['label'] + ': ' if ch['label'] else '') + ch['title']}", ""]
            t0 += dur
        meta_f = out / "chapters.txt"
        meta_f.write_text("\n".join(marks), encoding="utf-8")
        m4b = out / f"{book.root.name}.m4b"
        _ffmpeg("-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(meta_f), "-map_metadata", "1",
                "-ac", "1", "-c:a", "aac", "-b:a", "64k", str(m4b))
        lst.unlink()
        meta_f.unlink()
        (out / "index.json").write_text(json.dumps(
            [{"id": ch["id"], "title": ch["title"], "file": p.name} for ch, p in done],
            ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  audio: {t0 / 3600:.1f} hours -> {m4b}")
