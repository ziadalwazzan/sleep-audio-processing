"""YAMNet (TFLite) sound classifier with graceful fallbacks."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .categories import GENERIC, LABELLED, build_class_to_category, load_class_map
from .config import Config

VOCAL = ("Laughing", "Cough", "Sneeze", "Groan/Cry", "Snoring")
PATCH = 15600  # 0.975 s at 16 kHz - the fixed input size of this YAMNet TFLite model


def _load_interpreter_class():
    """ai-edge-litert (new name) -> tflite-runtime (old name, has armv7 wheels) -> full tensorflow."""
    errors = []
    for mod, attr in (("ai_edge_litert.interpreter", "Interpreter"),
                      ("tflite_runtime.interpreter", "Interpreter")):
        try:
            m = __import__(mod, fromlist=[attr])
            return getattr(m, attr), mod.split(".")[0]
        except Exception as e:  # ImportError, or a broken native lib
            errors.append(f"{mod}: {e}")
    try:
        import tensorflow as tf  # type: ignore
        return tf.lite.Interpreter, "tensorflow"
    except Exception as e:
        errors.append(f"tensorflow: {e}")
    raise RuntimeError("no TFLite runtime available (" + "; ".join(errors) + ")")


class YamnetClassifier:
    name = "YAMNet (TFLite)"

    def __init__(self, cfg: Config):
        model = cfg.models_dir / "yamnet.tflite"
        cmap = cfg.models_dir / "yamnet_class_map.csv"
        if not model.exists() or not cmap.exists():
            raise FileNotFoundError(f"YAMNet model files missing in {cfg.models_dir} - run ./setup.sh")
        cls, self.runtime = _load_interpreter_class()
        try:
            self.interp = cls(model_path=str(model), num_threads=cfg.tflite_threads)
        except TypeError:
            self.interp = cls(model_path=str(model))
        self.interp.allocate_tensors()
        self._in = self.interp.get_input_details()[0]["index"]
        self._out = self.interp.get_output_details()[0]["index"]
        self.names = load_class_map(cmap)
        self.cls_cat = build_class_to_category(self.names)
        self.cat_idx = {c: np.array([i for i, x in enumerate(self.cls_cat) if x == c], dtype=np.int64)
                        for c in LABELLED}
        self.generic_idx = np.array([i for i, n in enumerate(self.names) if n in GENERIC], dtype=np.int64)
        self.cfg = cfg
        self.name = f"YAMNet TFLite via {self.runtime}"

    # ------------------------------------------------------------------
    def frame_scores(self, wave: np.ndarray) -> np.ndarray:
        """wave: float32 in [-1, 1]. Returns [patches, 521] class probabilities."""
        hop = int(self.cfg.patch_hop_s * 16000)
        if len(wave) < PATCH:
            wave = np.concatenate([wave, np.zeros(PATCH - len(wave), dtype=np.float32)])
        starts = list(range(0, len(wave) - PATCH + 1, hop))
        if starts[-1] != len(wave) - PATCH:
            starts.append(len(wave) - PATCH)
        out = np.empty((len(starts), len(self.names)), dtype=np.float32)
        for i, s in enumerate(starts):
            self.interp.set_tensor(self._in, np.ascontiguousarray(wave[s:s + PATCH], dtype=np.float32))
            self.interp.invoke()
            out[i] = self.interp.get_tensor(self._out)[0]
        return out

    def classify(self, pcm: np.ndarray) -> dict:
        wave = pcm.astype(np.float32) * (1.0 / 32768.0)
        peak = float(np.abs(wave).max()) if len(wave) else 0.0
        if peak > 1e-4:                         # YAMNet likes well-scaled input; very quiet clips get lifted
            wave = wave * min(0.7 / peak, 30.0)
        sc = self.frame_scores(wave)
        k = max(1, min(self.cfg.top_frames, -(-len(sc) * 34 // 100)))   # best ~third of the frames, at most top_frames

        def top_mean(col: np.ndarray) -> float:   # mean of the best k frames
            return float(np.sort(col)[-k:].mean())

        cat_scores = {c: top_mean(sc[:, idx].max(axis=1)) for c, idx in self.cat_idx.items() if len(idx)}
        best = max(cat_scores, key=cat_scores.get)
        relaxed = False
        # YAMNet fires "Breathing" together with "Snoring" (a snore is a loud breath); Snoring is the better label.
        snore = cat_scores.get("Snoring", 0.0)
        if best == "Breathing/Gasp" and snore >= 0.25 and snore >= 0.75 * cat_scores[best]:
            best = "Snoring"
        # YAMNet's "Speech" also fires on laughs, coughs, sneezes and groans. Clear speech scores > 0.8;
        # when it is the weaker call and a specific vocal sound is also present, trust the specific sound.
        if best == "Talking" and cat_scores["Talking"] < 0.8:
            vocal = {k: v for k, v in cat_scores.items() if k in VOCAL and v >= max(0.12, 0.2 * cat_scores["Talking"])}
            if vocal:
                best, relaxed = max(vocal, key=vocal.get), True
        conf = cat_scores[best]
        category = best if conf >= (0.12 if relaxed else self.cfg.min_confidence) else "Other noise"
        # top raw YAMNet labels (ignoring the vague ones) for the "why" column
        cls_scores = np.sort(sc, axis=0)[-k:].mean(axis=0)
        cls_scores[self.generic_idx] = 0
        top = np.argsort(cls_scores)[::-1][:3]
        return {
            "category": category,
            "confidence": round(conf if category != "Other noise" else max(conf, 0.0), 3),
            "top_labels": [{"label": self.names[i], "score": round(float(cls_scores[i]), 3)} for i in top],
            "category_scores": {c: round(v, 3) for c, v in sorted(cat_scores.items(), key=lambda x: -x[1])[:4]},
        }


class NullClassifier:
    """Used when no TFLite runtime/model is available: every event is 'Other noise'."""
    name = "none (no classifier available - all events are 'Other noise')"

    def classify(self, pcm: np.ndarray) -> dict:
        return {"category": "Other noise", "confidence": 0.0, "top_labels": [], "category_scores": {}}


def make_classifier(cfg: Config, log=print):
    try:
        return YamnetClassifier(cfg)
    except Exception as e:
        log(f"WARNING: YAMNet unavailable ({e}). Events will not be labelled. Run ./setup.sh and ./sleep-sounds doctor.")
        return NullClassifier()
