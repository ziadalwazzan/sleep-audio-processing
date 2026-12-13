"""Settings shared by the whole pipeline. Defaults are tuned for a Raspberry Pi 3B."""
from __future__ import annotations

import os
from dataclasses import dataclass, field, asdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    return Path(os.environ.get("SLEEP_DATA_DIR", REPO_ROOT / "data")).expanduser()


@dataclass
class Config:
    # ---- paths -------------------------------------------------------------
    models_dir: Path = REPO_ROOT / "models"
    reports_dir: Path = field(default_factory=lambda: data_dir() / "reports")
    inbox_dir: Path = field(default_factory=lambda: data_dir() / "inbox")
    processed_dir: Path = field(default_factory=lambda: data_dir() / "processed")
    failed_dir: Path = field(default_factory=lambda: data_dir() / "failed")

    # ---- decoding ----------------------------------------------------------
    sample_rate: int = 16000
    chunk_seconds: float = 60.0          # streaming chunk size (~1.9 MB of int16)

    # ---- event detection ---------------------------------------------------
    frame_s: float = 0.1                 # loudness window
    margin_db: float = 8.0               # event = this many dB above the noise floor
    hysteresis_db: float = 3.0           # an event keeps going until it falls within margin - this
    floor_percentile: float = 20.0       # noise floor = this percentile ...
    floor_window_s: float = 300.0        # ... of a rolling window this long
    min_floor_db: float = -70.0          # never let the floor go below this (digital silence)
    min_peak_db: float = -58.0           # ignore events that never get louder than this (dBFS)
    merge_gap_s: float = 1.5             # segments closer than this are one event
    min_event_s: float = 0.3             # shorter segments are dropped
    pad_s: float = 0.5                   # padding kept around each event
    max_event_s: float = 30.0            # longer events are split into pieces of this size
    max_events: int = 1500               # safety cap (loudest events are kept)
    curve_bin_s: float = 10.0            # resolution of the whole-night loudness curve

    # ---- classification ----------------------------------------------------
    patch_hop_s: float = 0.5             # YAMNet patch hop (0.975 s patches)
    min_confidence: float = 0.20         # below this an event becomes "Other noise"
    top_frames: int = 3                  # event score = mean of the best N frames
    tflite_threads: int = 2

    # ---- speech to text ----------------------------------------------------
    transcribe: bool = True
    whisper_model: str = field(default_factory=lambda: os.environ.get("SLEEP_WHISPER_MODEL", "tiny"))  # multilingual tiny (default, Arabic+English auto) or tiny.en (English only)
    whisper_language: str = field(default_factory=lambda: os.environ.get("SLEEP_WHISPER_LANGUAGE", "auto"))  # "auto" (default), "en", "ar", ...; English-only models always use en
    whisper_restrict: bool = field(default_factory=lambda: os.environ.get("SLEEP_WHISPER_RESTRICT", "1") != "0")  # with auto: keep results within Arabic/English
    whisper_threads: int = 2
    whisper_batch: int = 16              # clips per whisper process (model is loaded once per batch)
    max_transcribe_s: float = 600.0      # stop transcribing after this many seconds of speech

    # ---- clips -------------------------------------------------------------
    clip_format: str = "mp3"             # mp3 plays everywhere (iOS Safari included)
    clip_bitrate: str = "40k"
    normalize_clips: bool = True         # lift quiet clips so they are audible on a phone

    # ---- misc --------------------------------------------------------------
    tz: str | None = field(default_factory=lambda: os.environ.get("SLEEP_TZ") or None)  # e.g. "Asia/Kuwait"; default = system zone
    start_time: str | None = None        # override recording start, "YYYY-MM-DD HH:MM[:SS]" local
    nice: int = 10                       # lower our CPU priority (the Pi also runs an agent)

    def to_dict(self) -> dict:
        d = asdict(self)
        return {k: (str(v) if isinstance(v, Path) else v) for k, v in d.items()}
