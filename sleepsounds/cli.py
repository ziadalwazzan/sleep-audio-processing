from __future__ import annotations

import argparse
import shutil
import sys
import threading
from pathlib import Path

from .config import Config


def _common(p: argparse.ArgumentParser):
    g = p.add_argument_group("detection")
    g.add_argument("--margin-db", type=float, help="dB above the noise floor that counts as a sound (default 8; lower = more sensitive)")
    g.add_argument("--min-event", type=float, dest="min_event_s", help="drop sounds shorter than this many seconds (default 0.3)")
    g.add_argument("--merge-gap", type=float, dest="merge_gap_s", help="join sounds closer than this many seconds (default 1.5)")
    g.add_argument("--min-peak-db", type=float, help="ignore sounds that never exceed this level in dBFS (default -58)")
    g.add_argument("--min-confidence", type=float, help="below this score an event is 'Other noise' (default 0.20)")
    g.add_argument("--max-events", type=int)
    g = p.add_argument_group("speech to text")
    g.add_argument("--no-transcribe", action="store_true", help="skip whisper.cpp")
    g.add_argument("--max-transcribe", type=float, dest="max_transcribe_s", help="stop transcribing after this many seconds of speech clips (default 600)")
    g.add_argument("--whisper-model", help="tiny (default, multilingual, Arabic + English auto-detected) or tiny.en (English only); base is an optional upgrade")
    g.add_argument("--no-restrict-language", action="store_true", help="with --language auto, do not restrict detection to Arabic/English")
    g.add_argument("--language", dest="whisper_language", help="auto (default: detect per clip), en, ar, ...")
    g = p.add_argument_group("other")
    g.add_argument("--reports-dir", type=Path)
    g.add_argument("--tz", help="time zone of the recording, e.g. Asia/Kuwait (default: this machine's)")
    g.add_argument("--start", dest="start_time", help="recording start 'YYYY-MM-DD HH:MM' if the file has no usable timestamp")
    g.add_argument("--nice", type=int)


def _cfg(a: argparse.Namespace) -> Config:
    cfg = Config()
    for k, v in vars(a).items():
        if v is not None and hasattr(cfg, k) and k not in ("transcribe",):
            setattr(cfg, k, v)
    if getattr(a, "no_transcribe", False):
        cfg.transcribe = False
    if getattr(a, "no_restrict_language", False):
        cfg.whisper_restrict = False
    if getattr(a, "inbox", None):
        cfg.inbox_dir = a.inbox
    return cfg


def cmd_process(a):
    from .pipeline import process_file, processing_lock
    cfg = _cfg(a)
    with processing_lock(cfg):
        out = process_file(a.file, cfg)
    print(f"\nReport: {out / 'index.html'}")
    print("View it:  ./sleep-sounds serve")


def cmd_watch(a):
    from .watch import watch
    watch(_cfg(a), a.poll, a.stable_secs)


def cmd_serve(a):
    from .serve import serve
    serve(_cfg(a).reports_dir, a.port, a.bind)


def cmd_run(a):
    """watch + serve in one process (what the systemd unit runs)."""
    from .serve import make_server
    from .util import lan_ip, log
    from .watch import watch
    cfg = _cfg(a)
    srv = make_server(cfg.reports_dir, a.port, a.bind)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"reports at http://{lan_ip()}:{a.port}/  -  drop recordings into {cfg.inbox_dir}")
    watch(cfg, a.poll, a.stable_secs)


def cmd_index(a):
    from .report import write_index
    cfg = _cfg(a)
    print(write_index(cfg.reports_dir))


def cmd_summary(a):
    """Print a plain-text overview of a night (default: the newest) - handy for chat replies."""
    import json
    from .util import fmt_dur
    cfg = _cfg(a)
    nights = sorted(d for d in cfg.reports_dir.glob("*/summary.json"))
    if a.night:
        nights = [p for p in nights if p.parent.name == a.night]
    if not nights:
        print("no reports yet", file=sys.stderr)
        return 1
    s = json.loads(nights[-1].read_text())
    t = s["totals"]
    print(f"Night {s['night']}  ({s['start_time'][11:16]} -> {s['end_time'][11:16]}, {fmt_dur(s['duration_s'])} recorded)")
    print(f"{t['events']} sound events, {t['event_minutes']} min in total; snoring {t['snoring_minutes']} min; talking {t['talking_events']}x")
    for cat, v in s["categories"].items():
        print(f"  {cat:16s} {v['count']:4d} events  {v['minutes']:6.1f} min")
    for e in s["events"]:
        if e.get("transcript"):
            print(f"  {e['clock']}  said: \"{e['transcript']}\"")
    print("loudest:", ", ".join(f"{l['clock']} {l['category']} ({l['peak_db']:.0f} dBFS)" for l in s["loudest"][:3]))
    print(f"report: {nights[-1].parent / 'index.html'}")


def cmd_doctor(a):
    from .classify import _load_interpreter_class
    from .transcribe import Whisper
    cfg = _cfg(a)
    ok = True

    def line(name, good, detail=""):
        nonlocal ok
        ok = ok and good
        print(f"[{'ok' if good else '!!'}] {name}{': ' + detail if detail else ''}")
    for b in ("ffmpeg", "ffprobe"):
        line(b, bool(shutil.which(b)), shutil.which(b) or "missing - sudo apt install ffmpeg")
    try:
        import numpy
        line("numpy", True, numpy.__version__)
    except ImportError as e:
        line("numpy", False, str(e))
    try:
        _, rt = _load_interpreter_class()
        line("tflite runtime", True, rt)
    except Exception as e:
        line("tflite runtime", False, str(e))
    for f in ("yamnet.tflite", "yamnet_class_map.csv"):
        line(f, (cfg.models_dir / f).exists(), str(cfg.models_dir / f))
    w = Whisper(cfg)
    print(f"[{'ok' if w.available else '--'}] whisper.cpp (optional): {w.binary or 'not built'} / {w.model or 'no model'}")
    if w.available:
        print(f"     speech-to-text: {w.describe()}")
        print(f"[{'ok' if w.langdet else '--'}] language helper (optional): {w.langdet or 'not built - auto detection will not be restricted to Arabic/English'}")
    import platform
    print(f"machine: {platform.machine()}  python {platform.python_version()}  reports: {cfg.reports_dir}")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="sleepsounds", description="Find, label and transcribe the sounds in an all-night recording.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("process", help="analyse one recording file (any format ffmpeg reads)")
    p.add_argument("file", type=Path)
    _common(p)
    p.set_defaults(fn=cmd_process)

    for name, fn, hlp in (("watch", cmd_watch, "process new files that appear in the inbox folder"),
                          ("run", cmd_run, "watch the inbox AND serve the reports (one process)")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("--inbox", type=Path, help="folder to watch (default data/inbox)")
        p.add_argument("--poll", type=float, default=10.0)
        p.add_argument("--stable-secs", type=float, default=30.0, help="file size must be unchanged this long (default 30)")
        _common(p)
        if name == "run":
            p.add_argument("--port", type=int, default=8080)
            p.add_argument("--bind", default="0.0.0.0")
        p.set_defaults(fn=fn)

    p = sub.add_parser("serve", help="host the reports on the local network")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--bind", default="0.0.0.0")
    p.add_argument("--reports-dir", type=Path)
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("index", help="rebuild the list of all nights")
    p.add_argument("--reports-dir", type=Path)
    p.set_defaults(fn=cmd_index)

    p = sub.add_parser("summary", help="print a text overview of the newest (or a named) night")
    p.add_argument("night", nargs="?", help="folder name such as 2026-12-11_2315")
    p.add_argument("--reports-dir", type=Path)
    p.set_defaults(fn=cmd_summary)

    p = sub.add_parser("doctor", help="check that everything is installed")
    p.add_argument("--reports-dir", type=Path)
    p.set_defaults(fn=cmd_doctor)

    a = ap.parse_args(argv)
    try:
        return a.fn(a) or 0
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        from .audio import DecodeError
        if isinstance(e, (DecodeError, FileNotFoundError, ValueError)):
            msg = f"file not found: {e}" if isinstance(e, FileNotFoundError) else str(e)
            if "moov atom not found" in msg:
                msg += "\nhint: the file is incomplete (recording not stopped/saved yet, or the copy was cut short). Re-export it and copy it again."
            print(f"error: {msg}", file=sys.stderr)
            return 2
        raise
