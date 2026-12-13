"""Fast checks that need no models: python -m unittest discover -s tests"""
import sys, unittest
from pathlib import Path
from datetime import datetime

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sleepsounds import detect, audio                         # noqa: E402
from sleepsounds.categories import load_class_map, build_class_to_category  # noqa: E402
from sleepsounds.config import Config                          # noqa: E402
from sleepsounds.transcribe import clean                       # noqa: E402


class DetectTests(unittest.TestCase):
    def setUp(self):
        self.cfg = Config()

    def levels(self, n=3000, seed=0):
        rng = np.random.default_rng(seed)
        return (-60 + rng.normal(0, 0.7, n)).astype(np.float32)   # 100 ms frames, 5 minutes of quiet

    def test_finds_loud_segments_and_ignores_blips(self):
        db = self.levels()
        db[500:530] = -30        # 3 s sound
        db[1000:1002] = -35      # 0.2 s blip: too short
        db[2000:2010] = -40      # two bursts 1 s apart -> merged
        db[2020:2030] = -40
        floor = detect.noise_floor(db, self.cfg)
        ev = detect.detect_events(db, floor, self.cfg)
        self.assertEqual(len(ev), 2)
        self.assertAlmostEqual(ev[0].core_start_s, 50.0, delta=0.2)
        self.assertAlmostEqual(ev[0].core_end_s, 53.0, delta=0.4)
        self.assertAlmostEqual(ev[0].start_s, 49.5, delta=0.2)    # 0.5 s padding
        self.assertAlmostEqual(ev[1].core_end_s - ev[1].core_start_s, 3.0, delta=0.4)

    def test_floor_follows_a_rising_background(self):
        db = np.concatenate([self.levels(1500), self.levels(1500, 1) + 20])   # fan switches on
        floor = detect.noise_floor(db, self.cfg)
        self.assertLess(floor[100], -55)
        self.assertGreater(floor[-100], -45)
        # the switch-on itself is flagged until the floor has caught up (a few minutes), then it is background
        ev = detect.detect_events(db, floor, self.cfg)
        self.assertTrue(all(e.core_start_s >= 149 and e.end_s < 150 + 200 for e in ev), [(e.start_s, e.end_s) for e in ev])

    def test_long_sound_is_split(self):
        db = self.levels()
        db[500:1300] = -25       # 80 s
        floor = detect.noise_floor(db, self.cfg)
        ev = detect.detect_events(db, floor, self.cfg)
        self.assertTrue(all(e.core_end_s - e.core_start_s <= self.cfg.max_event_s + 1 for e in ev))
        self.assertGreaterEqual(len(ev), 3)

    def test_frame_levels_streaming_matches_one_shot(self):
        rng = np.random.default_rng(1)
        x = (rng.normal(0, 3000, 16000 * 7 + 123)).astype(np.int16)
        one = np.concatenate(list(detect.frame_levels([x], 1600)))
        parts = np.concatenate(list(detect.frame_levels([x[:50001], x[50001:90000], x[90000:]], 1600)))
        self.assertTrue(np.allclose(one[:70], parts[:70], atol=1e-4))


class MiscTests(unittest.TestCase):
    def test_every_friendly_category_has_classes(self):
        names = load_class_map(Path(__file__).resolve().parent.parent / "models" / "yamnet_class_map.csv") \
            if (Path(__file__).resolve().parent.parent / "models" / "yamnet_class_map.csv").exists() else None
        if not names:
            self.skipTest("run setup.sh first")
        m = build_class_to_category(names)
        self.assertEqual(m[names.index("Snoring")], "Snoring")
        self.assertEqual(m[names.index("Speech")], "Talking")
        self.assertEqual(m[names.index("Cough")], "Cough")
        self.assertEqual(m[names.index("Dog")], "Animal")

    def test_whisper_text_cleanup(self):
        self.assertEqual(clean(" [BLANK_AUDIO]\n"), "")
        self.assertEqual(clean("(snoring)"), "")
        self.assertEqual(clean(" I forgot the keys. [laughs]"), "I forgot the keys.")

    def test_start_time_from_file_name(self):
        dt, how = audio.recording_start(Path(__file__), {"creation_time": "2026-12-11T20:15:00.000000Z"}, "Asia/Kuwait", None)
        self.assertEqual(dt.strftime("%Y-%m-%d %H:%M"), "2026-12-11 23:15")
        dt, _ = audio.recording_start(Path(__file__), {}, "Asia/Kuwait", "2026-12-12 01:30")
        self.assertEqual(dt, datetime(2026, 12, 12, 1, 30, tzinfo=dt.tzinfo))


class LanguageChoiceTests(unittest.TestCase):
    def test_restricted_choice(self):
        from sleepsounds.transcribe import choose_language
        self.assertEqual(choose_language("ar", {"ar": 0.9, "en": 0.05}), "ar")
        self.assertEqual(choose_language("en", {"ar": 0.2, "en": 0.6}), "en")
        self.assertEqual(choose_language("fr", {"fr": 0.9, "ar": 0.01, "en": 0.05}), "en")
        self.assertEqual(choose_language("fa", {"fa": 0.5, "ar": 0.3, "en": 0.05}), "ar")
        self.assertEqual(choose_language("ur", {"ur": 0.5, "ar": 0.2, "en": 0.2}), "ar")   # tie -> Arabic (first allowed)

    def test_defaults_and_overrides(self):
        import os
        from sleepsounds.config import Config
        saved = {k: os.environ.pop(k, None) for k in ("SLEEP_WHISPER_MODEL", "SLEEP_WHISPER_LANGUAGE")}
        try:
            c = Config()
            self.assertEqual((c.whisper_model, c.whisper_language), ("tiny", "auto"))
            os.environ["SLEEP_WHISPER_MODEL"] = "tiny.en"
            os.environ["SLEEP_WHISPER_LANGUAGE"] = "en"
            c = Config()
            self.assertEqual((c.whisper_model, c.whisper_language), ("tiny.en", "en"))
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
