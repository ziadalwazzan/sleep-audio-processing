"""Watch an inbox folder; process each new recording once it has finished copying."""
from __future__ import annotations

import shutil
import time
import traceback
from pathlib import Path

from .config import Config
from .pipeline import process_file, processing_lock
from .util import log

AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".caf", ".mp4", ".mov", ".ogg", ".oga", ".opus", ".flac", ".amr",
             ".3gp", ".aif", ".aiff", ".wma", ".webm", ".mkv", ".m4b", ".qta"}


def _candidates(inbox: Path):
    for p in sorted(inbox.iterdir()):
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in AUDIO_EXT \
                and not p.name.endswith((".part", ".tmp", ".crdownload")):
            yield p


def process_and_file_away(p: Path, cfg: Config, transcribe=None) -> bool:
    try:
        with processing_lock(cfg):
            process_file(p, cfg, transcribe)
    except Exception as e:  # keep watching no matter what
        log(f"FAILED {p.name}: {e}")
        traceback.print_exc()
        cfg.failed_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(cfg.failed_dir / p.name))
        (cfg.failed_dir / (p.name + ".log")).write_text(traceback.format_exc())
        return False
    cfg.processed_dir.mkdir(parents=True, exist_ok=True)
    dest = cfg.processed_dir / p.name
    if dest.exists():
        dest = cfg.processed_dir / f"{p.stem}-{int(time.time())}{p.suffix}"
    shutil.move(str(p), str(dest))
    return True


def watch(cfg: Config, poll_s: float = 10.0, stable_s: float = 30.0, transcribe=None, stop=lambda: False):
    cfg.inbox_dir.mkdir(parents=True, exist_ok=True)
    log(f"watching {cfg.inbox_dir} (a file is processed once its size has been unchanged for {stable_s:.0f}s)")
    seen: dict[Path, tuple[int, float]] = {}   # path -> (size, time the size last changed)
    while not stop():
        now = time.time()
        current = set()
        for p in _candidates(cfg.inbox_dir):
            current.add(p)
            try:
                size = p.stat().st_size
            except FileNotFoundError:
                continue
            old = seen.get(p)
            if old is None or old[0] != size:
                seen[p] = (size, now)
                continue
            if size > 0 and now - old[1] >= stable_s:
                log(f"new recording ready: {p.name} ({size / 1e6:.0f} MB)")
                process_and_file_away(p, cfg, transcribe)
                seen.pop(p, None)
        for gone in set(seen) - current:
            seen.pop(gone, None)
        time.sleep(poll_s)
