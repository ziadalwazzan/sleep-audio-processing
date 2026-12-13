"""Optional speech-to-text through the whisper.cpp command line tool.

Default: the multilingual tiny model with automatic language detection, restricted to Arabic and English.
whisper-cli only reports the single most likely language, so when that is neither Arabic nor English we ask the
small helper bin/whisper-langdet (built by setup.sh) for the probability of every language and re-transcribe the
clip with whichever of Arabic / English scored higher. Without the helper such clips keep whisper's own choice.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from .config import Config, REPO_ROOT

_JUNK = re.compile(r"^\s*([\[(*].*[\]*)]|♪.*|\.+)\s*$")
ALLOWED = ("ar", "en")          # languages a restricted auto-detect may end up with


def find_binary() -> str | None:
    if os.environ.get("WHISPER_BIN"):        # explicit choice: no silent fallback to another binary
        cand = os.environ["WHISPER_BIN"]
        return cand if Path(cand).exists() and os.access(cand, os.X_OK) else None
    for cand in (str(REPO_ROOT / "bin" / "whisper-cli"), shutil.which("whisper-cli"), shutil.which("whisper-cpp")):
        if cand and Path(cand).exists() and os.access(cand, os.X_OK):
            return cand
    return None


def find_langdet() -> str | None:
    for cand in (os.environ.get("WHISPER_LANGDET_BIN"), str(REPO_ROOT / "bin" / "whisper-langdet")):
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


def choose_language(top: str, probs: dict[str, float], allowed=ALLOWED) -> str:
    """Keep whisper's detected language if it is allowed, otherwise the allowed language with the higher probability."""
    if top in allowed:
        return top
    return max(allowed, key=lambda l: probs.get(l, 0.0))


class Whisper:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.binary = find_binary()
        self.model = find_model(cfg)
        self.langdet = find_langdet()

    @property
    def available(self) -> bool:
        return bool(self.binary and self.model)

    @property
    def multilingual(self) -> bool:
        return not self.cfg.whisper_model.endswith(".en")

    @property
    def restricted_auto(self) -> bool:
        """auto language on a multilingual model: detect per clip and keep the result within Arabic / English."""
        return self.multilingual and self.cfg.whisper_language == "auto" and bool(self.cfg.whisper_restrict)

    def why_not(self) -> str:
        if not self.binary:
            return "whisper-cli binary not found (run ./setup.sh, or set WHISPER_BIN)"
        if not self.model:
            return f"whisper model '{self.cfg.whisper_model}' not found in {self.cfg.models_dir}"
        return ""

    def describe(self) -> str:
        lang = self.cfg.whisper_language if self.multilingual else "en"
        s = f"{self.cfg.whisper_model} ({'auto language detection' if lang == 'auto' else 'language ' + lang}"
        if self.restricted_auto:
            s += ", restricted to Arabic/English" + ("" if self.langdet else "; helper missing, plain auto")
        return s + ")"

    # ------------------------------------------------------------------ internals
    def _run(self, wavs: list[Path], language: str, log) -> dict[Path, tuple[str, str | None]]:
        """Transcribe with a fixed language (or 'auto'). Returns {wav: (text, language whisper used)}."""
        results: dict[Path, tuple[str, str | None]] = {}
        b = max(1, self.cfg.whisper_batch)
        for i in range(0, len(wavs), b):
            batch = wavs[i:i + b]
            cmd = [self.binary, "-m", str(self.model), "-t", str(self.cfg.whisper_threads),
                   "-l", language, "-nt", "-np", "-oj", "-nf"]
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
            except OSError as e:
                log(f"whisper could not be started: {e}")
                continue
            for w in batch:
                j = Path(str(w) + ".json")
                if not j.exists():
                    continue
                try:
                    d = json.loads(j.read_text(errors="replace"))
                    text = clean(" ".join(seg.get("text", "") for seg in d.get("transcription", [])))
                    used = (d.get("result") or {}).get("language") or (None if language == "auto" else language)
                except (ValueError, AttributeError):
                    text, used = "", None
                results[w] = (text, used)
        return results

    def _detect(self, wavs: list[Path], log) -> dict[Path, tuple[str, dict[str, float]]]:
        """{wav: (top language, {language: probability})} from the helper; empty if it is unavailable or fails."""
        if not (self.langdet and wavs):
            return {}
        out: dict[Path, tuple[str, dict[str, float]]] = {}
        b = max(1, self.cfg.whisper_batch)
        for i in range(0, len(wavs), b):
            batch = wavs[i:i + b]
            try:
                p = subprocess.run([self.langdet, str(self.model), "-t", str(self.cfg.whisper_threads), *map(str, batch)],
                                   capture_output=True, text=True, timeout=3600)
            except (OSError, subprocess.TimeoutExpired) as e:
                log(f"language detection helper failed: {e}")
                continue
            for line in p.stdout.splitlines():
                parts = line.split("\t")
                if len(parts) < 4 or parts[1] == "ERROR":
                    continue
                probs = {}
                for kv in parts[3:]:
                    k, _, v = kv.partition("=")
                    try:
                        probs[k] = float(v)
                    except ValueError:
                        pass
                out[Path(parts[0])] = (parts[1], probs)
        return out

    # ------------------------------------------------------------------ public
    def transcribe(self, wavs: list[Path], log=print) -> dict[Path, dict]:
        """Transcribe 16 kHz mono wav files. Returns {wav: {"text": str, "language": str | None}}."""
        if not self.available or not wavs:
            return {}
        lang = self.cfg.whisper_language if self.multilingual else "en"
        first = self._run(wavs, lang, log)
        results = {w: {"text": t, "language": used} for w, (t, used) in first.items()}
        if self.restricted_auto:
            odd = [w for w in wavs if w in results and results[w]["language"] not in ALLOWED]
            if odd and self.langdet:
                det = self._detect(odd, log)
                redo: dict[str, list[Path]] = {}
                for w in odd:
                    if w in det:
                        top, probs = det[w]
                        redo.setdefault(choose_language(top, probs), []).append(w)
                for target, group in redo.items():
                    log(f"  {len(group)} clip(s) detected as another language -> re-transcribing as '{target}'")
                    for w, (t, used) in self._run(group, target, log).items():
                        results[w] = {"text": t, "language": target}
            elif odd:
                log(f"  {len(odd)} clip(s) detected as neither Arabic nor English; language helper missing, keeping whisper's choice")
        return results
