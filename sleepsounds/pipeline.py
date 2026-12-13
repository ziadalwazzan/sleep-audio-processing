"""The whole night: decode -> loudness -> events -> classify -> transcribe -> report."""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import time
import wave
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from . import audio, detect, report
from .classify import make_classifier
from .config import Config
from .transcribe import Whisper
from .util import fmt_dur, log, lower_priority, peak_rss_mb


@contextmanager
def processing_lock(cfg: Config):
    cfg.reports_dir.mkdir(parents=True, exist_ok=True)
    lockfile = open(cfg.reports_dir / ".lock", "w")
    try:
        try:
            fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("another recording is being processed; waiting for it to finish ...")
            fcntl.flock(lockfile, fcntl.LOCK_EX)
        yield
    finally:
        lockfile.close()


def _clip_encoder(fmt: str) -> tuple[str, str, list[str]]:
    """(extension, codec) that this ffmpeg can actually produce."""
    enc = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    if fmt == "mp3" and "libmp3lame" in enc:
        return "mp3", "libmp3lame", []
    return "m4a", "aac", ["-movflags", "+faststart"]


def _encode(pcm: np.ndarray, out: Path, codec: str, extra: list[str], bitrate: str, sr: int):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "s16le", "-ar", str(sr), "-ac", "1", "-i", "pipe:0",
           "-c:a", codec, "-b:a", bitrate, *extra, str(out)]
    subprocess.run(cmd, input=pcm.tobytes(), check=True)


def _write_clip(pcm: np.ndarray, out: Path, codec: str, extra: list[str], bitrate: str, sr: int) -> Path | None:
    """Write one clip; if the chosen encoder fails, fall back to AAC in .m4a (both play on iPhone Safari).
    Returns the path written, or None if no clip could be written (the event is still reported)."""
    try:
        _encode(pcm, out, codec, extra, bitrate, sr)
        return out
    except (subprocess.CalledProcessError, OSError):
        pass
    alt = out.with_suffix(".m4a")
    try:
        _encode(pcm, alt, "aac", ["-movflags", "+faststart"], bitrate, sr)
        return alt
    except (subprocess.CalledProcessError, OSError):
        return None


def _write_wav(pcm: np.ndarray, out: Path, sr: int):
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def _normalize(pcm: np.ndarray, max_gain_db: float = 24.0) -> np.ndarray:
    peak = int(np.abs(pcm.astype(np.int32)).max()) if len(pcm) else 0
    if peak < 50:
        return pcm
    gain = min(0.9 * 32767 / peak, 10 ** (max_gain_db / 20))
    if gain <= 1.05:
        return pcm
    return np.clip(pcm.astype(np.float32) * gain, -32768, 32767).astype(np.int16)


def _stream_events(path: Path, events, cfg: Config, handler):
    """Second decoding pass: hand each event's samples (padded) to handler(i, int16 array)."""
    sr = cfg.sample_rate
    bounds = [(int(e.start_s * sr), int(e.end_s * sr)) for e in events]
    parts: dict[int, list[np.ndarray]] = {}
    pos, first = 0, 0
    for chunk in audio.stream_pcm(path, sr, cfg.chunk_seconds):
        c0, c1 = pos, pos + len(chunk)
        pos = c1
        j = first
        while j < len(events):
            s, e = bounds[j]
            if s >= c1:
                break
            if e > c0:
                parts.setdefault(j, []).append(chunk[max(s, c0) - c0: min(e, c1) - c0])
            if e <= c1:
                handler(j, np.concatenate(parts.pop(j)) if j in parts else np.zeros(0, np.int16))
                if j == first:
                    first += 1
            j += 1
        if first >= len(events):
            break
    for j in sorted(parts):    # events cut short by the end of a truncated file
        handler(j, np.concatenate(parts[j]))


def process_file(path: Path, cfg: Config, transcribe: bool | None = None) -> Path:
    """Process one recording and return the report folder."""
    t_start = time.time()
    path = Path(path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(path)
    lower_priority(cfg.nice)
    do_transcribe = cfg.transcribe if transcribe is None else transcribe
    sr = cfg.sample_rate

    info = audio.probe(path)
    start_dt, start_how = audio.recording_start(path, info, cfg.tz, cfg.start_time)
    log(f"{path.name}: {fmt_dur(info['duration'] or 0)} ({info['codec']}), start {start_dt:%Y-%m-%d %H:%M} [{start_how}]")

    # ---- pass 1: loudness of the whole night (streamed) ---------------------------------
    t0 = time.time()
    frame_len = int(round(cfg.frame_s * sr))
    levels, nsamples, next_log = [], 0, 0
    def counted():
        nonlocal nsamples, next_log
        for ch in audio.stream_pcm(path, sr, cfg.chunk_seconds):
            nsamples += len(ch)
            if nsamples / sr >= next_log:
                next_log += 1800
                log(f"  pass 1: {fmt_dur(nsamples / sr)} decoded")
            yield ch
    for lv in detect.frame_levels(counted(), frame_len):
        levels.append(lv)
    if not levels:
        raise audio.DecodeError("the recording contains no audio")
    db = np.concatenate(levels)
    del levels
    duration = nsamples / sr
    floor = detect.noise_floor(db, cfg)
    events = detect.detect_events(db, floor, cfg)
    curve = detect.loudness_curve(db, floor, cfg)
    floor_median = float(np.median(floor))
    t_pass1 = time.time() - t0
    dropped = 0
    if len(events) > cfg.max_events:
        keep = sorted(sorted(range(len(events)), key=lambda i: -events[i].peak_db + events[i].floor_db)[:cfg.max_events])
        dropped = len(events) - len(keep)
        events = [events[i] for i in keep]
    log(f"  found {len(events)} candidate events (noise floor ~{floor_median:.0f} dBFS, pass 1 took {fmt_dur(t_pass1)})")

    # ---- pass 2: clips + classification --------------------------------------------------
    night = start_dt.strftime("%Y-%m-%d_%H%M")
    cfg.reports_dir.mkdir(parents=True, exist_ok=True)
    tmp_out = cfg.reports_dir / f".tmp-{night}"
    shutil.rmtree(tmp_out, ignore_errors=True)
    (tmp_out / "clips").mkdir(parents=True)
    ext, codec, extra = _clip_encoder(cfg.clip_format)
    clf = make_classifier(cfg, log)
    whisper = Whisper(cfg)
    if do_transcribe and not whisper.available:
        log(f"  speech-to-text disabled: {whisper.why_not()}")
        do_transcribe = False
    work = Path(tempfile.mkdtemp(prefix="sleepsounds-"))
    results: list[dict | None] = [None] * len(events)
    wavs: dict[int, Path] = {}
    t0 = time.time()

    def handle(i: int, pcm: np.ndarray):
        ev = events[i]
        if len(pcm) < 800:
            pcm = np.pad(pcm, (0, 800 - len(pcm)))
        res = clf.classify(pcm)
        clip_pcm = _normalize(pcm) if cfg.normalize_clips else pcm
        clip_name = f"clips/{i + 1:04d}.{ext}"
        written = _write_clip(clip_pcm, tmp_out / clip_name, codec, extra, cfg.clip_bitrate, sr)
        clip_name = f"clips/{written.name}" if written else None
        if written is None:
            log(f"  WARNING: could not write the clip for event {i + 1}")
        talk = res["category_scores"].get("Talking", 0.0)
        if do_transcribe and (res["category"] == "Talking" or talk >= 0.30):
            w = work / f"ev{i + 1:04d}.wav"
            _write_wav(_normalize(pcm, 30.0), w, sr)
            wavs[i] = w
        results[i] = {"clip": clip_name, **res}
        if (i + 1) % 25 == 0 or i + 1 == len(events):
            log(f"  pass 2: classified {i + 1}/{len(events)} events")

    if events:
        _stream_events(path, events, cfg, handle)
    t_pass2 = time.time() - t0

    # ---- speech to text -----------------------------------------------------------------
    transcripts: dict[int, str] = {}
    languages: dict[int, str | None] = {}
    t0 = time.time()
    if wavs:
        order = sorted(wavs)
        budget, chosen = cfg.max_transcribe_s, []
        for i in order:   # longest-first would be smarter, but time order is what people read
            d = events[i].end_s - events[i].start_s
            if budget - d < 0:
                break
            budget -= d
            chosen.append(i)
        log(f"  transcribing {len(chosen)} speech clips with whisper.cpp, {whisper.describe()} ...")
        try:
            out = whisper.transcribe([wavs[i] for i in chosen], log)
        except Exception as e:   # transcription is optional: the clips and the report must survive any failure
            log(f"  speech-to-text failed ({e}); the report is written without transcripts")
            out = {}
        for i in chosen:
            r_ = out.get(wavs[i]) or {}
            transcripts[i] = r_.get("text", "")
            languages[i] = r_.get("language")
    t_whisper = time.time() - t0
    shutil.rmtree(work, ignore_errors=True)

    # ---- assemble -----------------------------------------------------------------------
    ev_out = []
    for i, ev in enumerate(events):
        r = results[i] or {"clip": None, "category": "Other noise", "confidence": 0.0, "top_labels": [], "category_scores": {}}
        clock = start_dt + timedelta(seconds=ev.core_start_s)
        ev_out.append({
            "id": i + 1,
            "start_s": round(ev.core_start_s, 2), "end_s": round(ev.core_end_s, 2),
            "duration_s": round(ev.core_end_s - ev.core_start_s, 2),
            "clock": clock.strftime("%H:%M:%S"),
            "category": r["category"], "confidence": r["confidence"],
            "peak_db": round(ev.peak_db, 1), "above_floor_db": round(ev.peak_db - ev.floor_db, 1),
            "top_labels": r["top_labels"], "category_scores": r["category_scores"],
            "transcript": transcripts.get(i),
            "language": languages.get(i),
            "clip": r["clip"], "clip_start_s": round(ev.start_s, 2),
        })
    summary = report.build_summary(
        source=path.name, night=night, start_dt=start_dt, start_how=start_how, duration=duration,
        events=ev_out, curve=curve, floor_median=floor_median, dropped=dropped,
        classifier=clf.name, whisper=(whisper.describe() if do_transcribe else None),
        settings=cfg.to_dict(),
        runtime={"pass1_s": round(t_pass1, 1), "pass2_s": round(t_pass2, 1), "whisper_s": round(t_whisper, 1),
                 "total_s": round(time.time() - t_start, 1), "peak_rss_mb": round(peak_rss_mb(), 1)})
    (tmp_out / "summary.json").write_text(json.dumps(summary, indent=1))
    (tmp_out / "index.html").write_text(report.render_night(summary))

    final = cfg.reports_dir / night
    shutil.rmtree(final, ignore_errors=True)
    os.replace(tmp_out, final)
    report.write_index(cfg.reports_dir)
    log(f"done in {fmt_dur(time.time() - t_start)} (peak RAM of this process {peak_rss_mb():.0f} MB) -> {final}/index.html")
    return final
