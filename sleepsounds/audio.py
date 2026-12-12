"""ffmpeg based streaming decoder: any input format -> 16 kHz mono int16, in chunks."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator

import numpy as np

from .util import get_tz


class DecodeError(RuntimeError):
    pass


def probe(path: Path) -> dict:
    cmd = ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    except FileNotFoundError as e:
        raise DecodeError("ffprobe/ffmpeg not found - run: sudo apt install ffmpeg") from e
    except subprocess.CalledProcessError as e:
        raise DecodeError(f"ffprobe could not read {path.name}: {e.stderr.strip()}") from e
    info = json.loads(out)
    fmt = info.get("format", {})
    streams = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    if not streams:
        raise DecodeError(f"{path.name} has no audio stream")
    dur = fmt.get("duration") or streams[0].get("duration")
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    return {
        "duration": float(dur) if dur else None,
        "creation_time": tags.get("creation_time"),
        "codec": streams[0].get("codec_name"),
        "format": fmt.get("format_name"),
    }


def stream_pcm(path: Path, sample_rate: int = 16000, chunk_seconds: float = 60.0,
               start_s: float = 0.0, duration_s: float | None = None) -> Iterator[np.ndarray]:
    """Yield int16 mono chunks. Never holds more than one chunk in memory."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error"]
    if start_s:
        cmd += ["-ss", f"{start_s:.3f}"]
    cmd += ["-i", str(path), "-vn", "-sn", "-ac", "1", "-ar", str(sample_rate)]
    if duration_s is not None:
        cmd += ["-t", f"{duration_s:.3f}"]
    cmd += ["-threads", "1", "-f", "s16le", "pipe:1"]
    chunk_bytes = int(chunk_seconds * sample_rate) * 2
    err = tempfile.TemporaryFile()
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, bufsize=0)
    except FileNotFoundError as e:
        raise DecodeError("ffmpeg not found - run: sudo apt install ffmpeg") from e
    produced = 0
    try:
        while True:
            buf = proc.stdout.read(chunk_bytes)
            if not buf:
                break
            while len(buf) < chunk_bytes:  # pipes may return short reads
                more = proc.stdout.read(chunk_bytes - len(buf))
                if not more:
                    break
                buf += more
            if len(buf) % 2:
                buf = buf[:-1]
            produced += len(buf)
            yield np.frombuffer(buf, dtype=np.int16)
    finally:
        proc.stdout.close()
        proc.wait()
        err.seek(0)
        msg = err.read().decode("utf8", "replace").strip()
        err.close()
    if proc.returncode != 0 and produced == 0:
        raise DecodeError(f"ffmpeg failed on {path.name}: {msg[-400:]}")


_NAME_RE = re.compile(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})[ _T-]+(\d{2})[.:\-_]?(\d{2})(?:[.:\-_]?(\d{2}))?")


def recording_start(path: Path, info: dict, tz_name: str | None, override: str | None):
    """Work out when the recording started (aware datetime in the chosen zone) and say how."""
    tz = get_tz(tz_name)
    if override:
        for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
            try:
                return datetime.strptime(override, f).replace(tzinfo=tz), "--start option"
            except ValueError:
                pass
        raise ValueError("--start must look like '2026-12-12 23:15'")
    ct = info.get("creation_time")
    if ct:
        try:
            dt = datetime.fromisoformat(ct.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            if dt.year >= 2010:
                return dt.astimezone(tz), "file metadata (creation_time)"
        except ValueError:
            pass
    m = _NAME_RE.search(path.name)
    if m:
        y, mo, d, h, mi, s = m.groups()
        try:
            return datetime(int(y), int(mo), int(d), int(h), int(mi), int(s or 0), tzinfo=tz), "file name"
        except ValueError:
            pass
    mt = datetime.fromtimestamp(path.stat().st_mtime, tz)
    if info.get("duration"):
        mt = mt - timedelta(seconds=info["duration"])
    return mt, "file modification time minus duration (copy may have changed it; use --start)"
