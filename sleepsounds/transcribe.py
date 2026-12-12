"""Optional speech-to-text through the whisper.cpp command line tool."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from .config import Config, REPO_ROOT

_JUNK = re.compile(r"^\s*([\[(*].*[\])*]|♪.*|\.+)\s*$")


def find_binary() -> str | None:
    for cand in (os.environ.get("WHISPER_BIN"), str(REPO_ROOT / "bin" / "whisper-cli"),
                 shutil.which("whisper-cli"), shutil.which("whisper-cpp")):
        if cand and Path(cand).exists() and os.access(cand, os.X_OK):
            return cand
    return None


def find_model(cfg: Config) -> Path | None:
    name = cfg.whisper_model
    for f in (f"ggml-{name}-q5_1.bin", f"ggml-{name}.bin", f"ggml-{name}-q8_0.bin"):
        p = cfg.models_dir / f
        if p.exists():
            return p
    return None


def clean(text: str) -> str:
    """Drop whisper's non-speech annotations such as [BLANK_AUDIO] or (snoring)."""
    parts = [p.strip() for p in text.replace("\n", " ").split("  ") if p.strip()]
    text = " ".join(parts).strip()
    text = re.sub(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*", "", text).strip()
    text = re.sub(r"\s+", " ", text)
    if _JUNK.match(text) or not re.search(r"\w", text):
        return ""
    return text


class Whisper:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.binary = find_binary()
        self.model = find_model(cfg)

    @property
    def available(self) -> bool:
        return bool(self.binary and self.model)

    def why_not(self) -> str:
        if not self.binary:
            return "whisper-cli binary not found (run ./setup.sh, or set WHISPER_BIN)"
        if not self.model:
            return f"whisper model '{self.cfg.whisper_model}' not found in {self.cfg.models_dir}"
        return ""

    def transcribe(self, wavs: list[Path], log=print) -> dict[Path, str]:
        """Transcribe 16 kHz mono wav files in batches (the model is loaded once per batch)."""
        results: dict[Path, str] = {}
        if not self.available:
            return results
        b = max(1, self.cfg.whisper_batch)
        for i in range(0, len(wavs), b):
            batch = wavs[i:i + b]
            cmd = [self.binary, "-m", str(self.model), "-t", str(self.cfg.whisper_threads),
                   "-l", self.cfg.whisper_language, "-nt", "-np", "-otxt", "-nf"]
            for w in batch:
                cmd += ["-f", str(w)]
            try:
                subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               timeout=3600, text=True)
            except subprocess.CalledProcessError as e:
                log(f"whisper failed on a batch: {(e.stderr or '')[-300:]}")
                continue
            except subprocess.TimeoutExpired:
                log("whisper timed out on a batch")
                continue
            for w in batch:
                t = Path(str(w) + ".txt")
                if t.exists():
                    results[w] = clean(t.read_text(errors="replace"))
        return results
