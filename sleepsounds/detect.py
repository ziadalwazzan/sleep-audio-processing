"""Loudness metering, adaptive noise floor and event detection (all streaming / array-light)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Iterator

import numpy as np

from .config import Config


def frame_levels(chunks: Iterable[np.ndarray], frame_len: int) -> Iterator[np.ndarray]:
    """RMS level in dBFS for each frame_len-sample window. Yields one array per input chunk."""
    carry = np.zeros(0, dtype=np.int16)
    for ch in chunks:
        if len(carry):
            ch = np.concatenate([carry, ch])
        n = len(ch) // frame_len
        carry = ch[n * frame_len:].copy()
        if n == 0:
            continue
        x = ch[: n * frame_len].astype(np.float32).reshape(n, frame_len) * (1.0 / 32768.0)
        ms = np.einsum("ij,ij->i", x, x) / frame_len
        yield (10.0 * np.log10(ms + 1e-12)).astype(np.float32)
    if len(carry) >= frame_len // 2:  # last partial frame
        x = carry.astype(np.float32) * (1.0 / 32768.0)
        yield np.array([10.0 * np.log10(float(np.mean(x * x)) + 1e-12)], dtype=np.float32)


def noise_floor(db: np.ndarray, cfg: Config) -> np.ndarray:
    """Rolling percentile of the level, evaluated every few seconds and interpolated."""
    n = len(db)
    if n == 0:
        return db.copy()
    stride = max(1, int(round(5.0 / cfg.frame_s)))
    half = max(1, int(round(cfg.floor_window_s / 2 / cfg.frame_s)))
    centers = np.arange(0, n, stride)
    if centers[-1] != n - 1:
        centers = np.append(centers, n - 1)
    vals = np.empty(len(centers), dtype=np.float32)
    for i, c in enumerate(centers):
        vals[i] = np.percentile(db[max(0, c - half): c + half + 1], cfg.floor_percentile)
    floor = np.interp(np.arange(n), centers, vals).astype(np.float32)
    return np.maximum(floor, cfg.min_floor_db)


@dataclass
class Event:
    start_s: float        # padded clip start (seconds from the start of the recording)
    end_s: float          # padded clip end
    core_start_s: float   # where the sound really starts / ends
    core_end_s: float
    peak_db: float
    mean_db: float
    floor_db: float
    part: int = 0         # >0 when a very long sound was split


def _runs(mask: np.ndarray):
    """(start, end_exclusive) index pairs of True runs."""
    if not mask.any():
        return []
    d = np.diff(np.concatenate([[0], mask.view(np.int8), [0]]))
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))


def detect_events(db: np.ndarray, floor: np.ndarray, cfg: Config) -> list[Event]:
    fs = cfg.frame_s
    n = len(db)
    if n == 0:
        return []
    hi = db > floor + cfg.margin_db
    lo = db > floor + cfg.margin_db - cfg.hysteresis_db
    cs = np.concatenate([[0], np.cumsum(hi, dtype=np.int64)])
    segs = [(a, b) for a, b in _runs(lo) if cs[b] - cs[a] > 0]       # runs that contain a loud frame
    # merge nearby segments
    gap = int(round(cfg.merge_gap_s / fs))
    merged: list[list[int]] = []
    for a, b in segs:
        if merged and a - merged[-1][1] <= gap:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    min_frames = max(1, int(round(cfg.min_event_s / fs)))
    merged = [(a, b) for a, b in merged if (b - a) >= min_frames and db[a:b].max() >= cfg.min_peak_db]
    # pad, then merge anything that now overlaps
    pad = int(round(cfg.pad_s / fs))
    padded: list[list[int]] = []
    for a, b in merged:
        pa, pb = max(0, a - pad), min(n, b + pad)
        if padded and pa <= padded[-1][1]:
            padded[-1][1] = pb
            padded[-1][3] = b
        else:
            padded.append([pa, pb, a, b])
    events: list[Event] = []
    maxf = int(round(cfg.max_event_s / fs))
    for pa, pb, a, b in padded:
        pieces = []
        if (b - a) > maxf:
            s = a
            while s < b:
                e = min(b, s + maxf)
                if b - e < min_frames:   # avoid a tiny tail piece
                    e = b
                pieces.append((s, e))
                s = e
        else:
            pieces = [(a, b)]
        for k, (s, e) in enumerate(pieces):
            seg = db[s:e]
            events.append(Event(
                start_s=(pa if k == 0 else s) * fs,
                end_s=(pb if k == len(pieces) - 1 else e) * fs,
                core_start_s=s * fs, core_end_s=e * fs,
                peak_db=float(seg.max()), mean_db=float(10 * np.log10(np.mean(10 ** (seg / 10.0)))),
                floor_db=float(np.median(floor[s:e])), part=(k + 1 if len(pieces) > 1 else 0)))
    return events


def loudness_curve(db: np.ndarray, floor: np.ndarray, cfg: Config) -> dict:
    """Downsample the whole night to one point per curve_bin_s: loudest frame and floor."""
    k = max(1, int(round(cfg.curve_bin_s / cfg.frame_s)))
    n = len(db)
    m = int(np.ceil(n / k)) if n else 0
    pad = m * k - n
    d = np.concatenate([db, np.full(pad, db.min() if n else 0, dtype=np.float32)]).reshape(m, k) if m else db.reshape(0, 1)
    f = np.concatenate([floor, np.full(pad, floor[-1] if n else 0, dtype=np.float32)]).reshape(m, k) if m else floor.reshape(0, 1)
    return {
        "bin_s": cfg.curve_bin_s,
        "max_db": [round(float(x), 1) for x in d.max(axis=1)] if m else [],
        "floor_db": [round(float(x), 1) for x in f.mean(axis=1)] if m else [],
    }
