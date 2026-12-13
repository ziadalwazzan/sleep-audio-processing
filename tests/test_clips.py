"""Checks that every speech event keeps a playable clip even when speech-to-text is off, missing or broken.

  python -m unittest discover -s tests
Needs the synthetic night (tests/make_test_recording.py data/test/night.m4a) and a finished setup.sh; skipped otherwise.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NIGHT = ROOT / "data" / "test" / "night.m4a"
sys.path.insert(0, str(ROOT))


def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


@unittest.skipUnless(NIGHT.exists() and (ROOT / ".venv").exists(), "needs data/test/night.m4a and the venv")
class ClipIndependenceTests(unittest.TestCase):
    def run_process(self, *args, env_extra=None):
        tmp = Path(tempfile.mkdtemp(prefix="clip-test-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        env = dict(os.environ, SLEEP_DATA_DIR=str(tmp), **(env_extra or {}))
        p = subprocess.run([str(ROOT / "sleep-sounds"), "process", str(NIGHT), *args], env=env,
                           capture_output=True, text=True, timeout=900)
        self.assertEqual(p.returncode, 0, p.stderr[-1500:])
        reports = [d for d in (tmp / "reports").iterdir() if (d / "summary.json").exists()]
        self.assertEqual(len(reports), 1)
        return reports[0], json.loads((reports[0] / "summary.json").read_text()), p.stderr

    def assert_speech_clips(self, folder: Path, summary: dict, expect_transcripts: bool):
        talk = [e for e in summary["events"] if e["category"] == "Talking"]
        self.assertGreaterEqual(len(talk), 4, "expected the planted speech events to be labelled Talking")
        for e in summary["events"]:
            self.assertTrue(e["clip"], f"event {e['id']} has no clip")
            f = folder / e["clip"]
            self.assertTrue(f.exists() and f.stat().st_size > 200, f"clip missing/empty: {f}")
        for e in talk:   # decodable, and in a codec/container iPhone Safari plays (mp3, or AAC in .m4a)
            f = folder / e["clip"]
            info = probe(f)
            codec = info["streams"][0]["codec_name"]
            self.assertIn(codec, ("mp3", "aac"), f"{f.name}: codec {codec}")
            self.assertTrue(f.suffix in (".mp3", ".m4a"))
            self.assertGreater(float(info["format"]["duration"]), 0.5)
            dec = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-f", "s16le", "-"], capture_output=True)
            self.assertEqual(dec.returncode, 0)
            self.assertGreater(len(dec.stdout), 16000)
        html = (folder / "index.html").read_text()
        for e in talk:
            self.assertIn(f'src="{e["clip"]}"', html)
        if not expect_transcripts:
            self.assertFalse(any(e.get("transcript") for e in summary["events"]))

    def test_clips_exist_when_transcription_is_disabled(self):
        folder, s, _ = self.run_process("--no-transcribe")
        self.assert_speech_clips(folder, s, expect_transcripts=False)

    def test_clips_exist_when_whisper_is_missing(self):
        folder, s, err = self.run_process(env_extra={"WHISPER_BIN": "/nonexistent/whisper-cli"})
        self.assertIn("speech-to-text disabled", err)
        self.assert_speech_clips(folder, s, expect_transcripts=False)

    def test_clips_exist_when_whisper_fails(self):
        bad = Path(tempfile.mkdtemp(prefix="bad-whisper-")) / "whisper-cli"
        self.addCleanup(shutil.rmtree, bad.parent, True)
        bad.write_text("#!/bin/sh\necho 'simulated whisper crash' >&2\nexit 3\n")
        bad.chmod(0o755)
        folder, s, err = self.run_process(env_extra={"WHISPER_BIN": str(bad)})
        self.assert_speech_clips(folder, s, expect_transcripts=False)

    def test_clips_and_players_exist_with_transcription_on(self):
        folder, s, _ = self.run_process()
        self.assert_speech_clips(folder, s, expect_transcripts=True)
        html = (folder / "index.html").read_text()
        self.assertIn("<audio controls", html)
        self.assertIn('data-f="Talking"', html)        # "Talking only" quick filter
        self.assertIn('href="#ev-', html)               # timeline markers link to events
        self.assertIn("au.play()", html)                # ...and start the clip


if __name__ == "__main__":
    unittest.main()
