#!/usr/bin/env python3
"""Make a synthetic 'night' for testing: quiet noise bed + spoken sentences + snoring/coughs/etc. + silence.

  python tests/make_test_recording.py data/test/night.m4a [--minutes 8]

Needs ffmpeg and espeak-ng (sudo apt install espeak-ng). Non-speech sounds come from the ESC-50 dataset
(https://github.com/karolpiczak/ESC-50, CC BY-NC, individual clips fetched on demand and cached in data/test/esc50;
for local testing only - they are NOT part of this repository). If they cannot be downloaded, crude synthetic
stand-ins are used instead (YAMNet may label those less convincingly). Writes <out>.truth.json with what was placed where.
"""
import argparse, json, subprocess, sys, tempfile, urllib.request, wave
from pathlib import Path
import numpy as np

SR = 16000
ESC = "https://raw.githubusercontent.com/karolpiczak/ESC-50/master/audio/"
ESC_CLASS = {"Snoring": "snoring", "Cough": "coughing", "Sneeze": "sneezing", "Laughing": "laughing",
             "Movement/Rustle": "footsteps", "Breathing/Gasp": "breathing"}
META = "https://raw.githubusercontent.com/karolpiczak/ESC-50/master/meta/esc50.csv"
SENTENCES = [
    ("en", "I forgot to turn off the oven."),
    ("en", "Please don't leave without me."),
    ("en", "Did you remember to call the doctor tomorrow morning?"),
    ("en", "No, no, put it back on the table."),
]
AR_SENTENCES = [   # Arabic sleep-talk, spoken by the offline Piper voice ar_JO-kareem-medium when available, else espeak-ng
    "أنا نسيت أن أغلق الفرن",
    "من فضلك لا تتركني وحدي هنا",
    "أين وضعت المفاتيح؟ أريد أن أنام الآن",
]
# Optional, more natural Arabic voice (not part of the repo). Point these at a piper install to use it:
#   PIPER_BIN=/path/to/piper  PIPER_AR_MODEL=/path/to/ar_JO-kareem-medium.onnx
import os, shutil
PIPER_BIN = os.environ.get("PIPER_BIN") or shutil.which("piper") or ("/tmp/piper-venv/bin/piper" if os.path.exists("/tmp/piper-venv/bin/piper") else None)
PIPER_AR_MODEL = os.environ.get("PIPER_AR_MODEL", "/tmp/piper-voices/ar_JO-kareem-medium.onnx")


def ffmpeg_to_f32(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


def trim_silence(x, thr=1e-3):
    idx = np.flatnonzero(np.abs(x) > thr)
    return x[idx[0]: idx[-1] + 1] if len(idx) else x


def lowpass(x, fc):
    X = np.fft.rfft(x); f = np.fft.rfftfreq(len(x), 1 / SR); X[f > fc] = 0
    return np.fft.irfft(X, len(x))


def synth(label, rng):
    t = np.arange(int(2.4 * SR)) / SR
    if label == "Snoring":      # rough, low buzzing breath with a slow envelope, twice
        out = np.zeros_like(t)
        for k in (0.1, 1.3):
            env = np.exp(-((t - k - 0.45) / 0.35) ** 2)
            pulses = (np.sin(2 * np.pi * 28 * t) > 0.6).astype(float)
            out += env * lowpass(rng.standard_normal(len(t)) * pulses + 0.3 * rng.standard_normal(len(t)), 900)
        return out / np.abs(out).max() * 0.5
    if label == "Cough":
        out = np.zeros_like(t)
        for k in (0.1, 0.55):
            env = np.exp(-(t - k).clip(0) / 0.07) * (t >= k)
            out += env * lowpass(rng.standard_normal(len(t)), 3500)
        return out / np.abs(out).max() * 0.6
    n = rng.standard_normal(len(t)) * np.exp(-((t - 1.0) / 0.5) ** 2)
    return lowpass(n, 5000) / 4


def esc_files(label, cache):
    cache.mkdir(parents=True, exist_ok=True)
    meta = cache / "esc50.csv"
    if not meta.exists():
        urllib.request.urlretrieve(META, meta)
    rows = [l.split(",") for l in meta.read_text().splitlines()[1:]]
    return [r[0] for r in rows if r[3] == ESC_CLASS.get(label)]


def get_clip(label, cache, rng, k=0):
    try:
        files = esc_files(label, cache)
        names = [files[(k + j) % len(files)] for j in range(3)]
    except Exception as e:
        print("  (ESC-50 list unavailable:", e, ")", file=sys.stderr)
        names = []
    for name in names:
        p = cache / name
        try:
            if not p.exists():
                cache.mkdir(parents=True, exist_ok=True)
                urllib.request.urlretrieve(ESC + name, p)
            x = trim_silence(ffmpeg_to_f32(p))
            return x / (np.abs(x).max() + 1e-9), "esc50:" + name
        except Exception as e:
            print("  (could not fetch", name, e, ")", file=sys.stderr)
    return synth(label, rng), "synthetic"


def speech(text, tmp, lang="en"):
    wav = Path(tmp) / "s.wav"
    if lang == "ar" and PIPER_BIN and os.path.exists(PIPER_AR_MODEL):
        subprocess.run([PIPER_BIN, "-m", PIPER_AR_MODEL, "-f", str(wav)], input=text.encode(), check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        speech.ar_engine = "piper " + Path(PIPER_AR_MODEL).stem
    elif lang == "ar":
        subprocess.run(["espeak-ng", "-v", "ar", "-s", "130", "-w", str(wav), text], check=True)
        speech.ar_engine = "espeak-ng ar"
    else:
        subprocess.run(["espeak-ng", "-v", "en-us", "-s", "135", "-p", "35", "-w", str(wav), text], check=True)
    x = ffmpeg_to_f32(wav)
    return x / np.abs(x).max()
speech.ar_engine = None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--minutes", type=float, default=8.0)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--auto", action="store_true", help="scatter many sounds (a clip every ~18-30 s, rotating through ESC-50 clips) instead of the fixed plan")
    ap.add_argument("--no-esc50", action="store_true", help="never download real clips; use synthetic stand-ins")
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    total = int(a.minutes * 60 * SR)
    # quiet bed: brown-ish noise (about -58 dBFS) + faint 50 Hz hum + slow drift
    white = rng.standard_normal(total).astype(np.float32)
    bed = np.cumsum(white); bed -= np.convolve(bed, np.ones(800) / 800, "same")
    bed = bed / bed.std() * 10 ** (-58 / 20)
    tt = np.arange(total) / SR
    bed += 10 ** (-66 / 20) * np.sin(2 * np.pi * 50 * tt)
    bed *= 1 + 0.15 * np.sin(2 * np.pi * tt / 90)
    mix = bed.astype(np.float32)
    cache = Path("data/test/esc50")
    truth, sources = [], {}

    def place(x, at_s, label, gain_db, text=None):
        x = x * 10 ** (gain_db / 20)
        s = int(at_s * SR)
        if s + len(x) > total:
            return
        mix[s: s + len(x)] += x.astype(np.float32)
        truth.append({"start_s": at_s, "end_s": round(at_s + len(x) / SR, 2), "label": label, "text": text})

    plan = [  # (second, label, level in dB of the peak)
        (30, "Talking", -24), (62, "Snoring", -20), (72, "Snoring", -20), (82, "Snoring", -22),
        (118, "Cough", -22), (125, "Cough", -24), (140, "Talking-ar", -24), (160, "Talking", -25), (205, "Sneeze", -22),
        (240, "Movement/Rustle", -26), (282, "Laughing", -24), (310, "Talking", -23),
        (330, "Talking-ar", -25),
        (350, "Snoring", -21), (360, "Snoring", -21), (370, "Snoring", -21), (381, "Snoring", -21),
        (400, "Talking-ar", -24),
        (425, "Breathing/Gasp", -26), (445, "Talking", -26),
    ]
    if a.auto:
        order = ["Snoring", "Cough", "Talking", "Sneeze", "Laughing", "Movement/Rustle", "Breathing/Gasp", "Snoring", "Talking-ar"]
        plan, t, i = [], 20.0, 0
        while t + 14 < a.minutes * 60:
            plan.append((round(t, 1), order[i % len(order)], float(rng.integers(-28, -20))))
            t += float(rng.uniform(18, 30)); i += 1
    counters = {}
    stexts = iter(SENTENCES * 40)
    artexts = iter(AR_SENTENCES * 40)
    with tempfile.TemporaryDirectory() as tmp:
        for at, label, db in plan:
            if at + 12 > a.minutes * 60:
                continue
            if label in ("Talking", "Talking-ar"):
                lang, text = ("ar", next(artexts)) if label == "Talking-ar" else next(stexts)
                place(speech(text, tmp, lang), at, "Talking", db, text)
                truth[-1]["lang"] = lang
            else:
                k = counters[label] = counters.get(label, -1) + 1
                x, src = get_clip(label, cache, rng, k) if not a.no_esc50 else (synth(label, rng), "synthetic")
                sources.setdefault(label, []).append(src)
                place(x, at, label, db)
        wavp = Path(tmp) / "night.wav"
        pcm = (np.clip(mix, -1, 1) * 32767).astype("<i2")
        with wave.open(str(wavp), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
        a.out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wavp), "-c:a", "aac", "-b:a", "64k", "-ar", "44100",
                        "-metadata", "creation_time=2026-12-11T20:15:00Z", str(a.out)], check=True)
    truth.sort(key=lambda t: t["start_s"])
    sources["arabic_tts"] = speech.ar_engine
    Path(str(a.out) + ".truth.json").write_text(json.dumps({"events": truth, "sources": sources}, indent=1, ensure_ascii=False))
    print(f"wrote {a.out} ({a.minutes} min, {len(truth)} planted sounds)")


if __name__ == "__main__":
    main()
