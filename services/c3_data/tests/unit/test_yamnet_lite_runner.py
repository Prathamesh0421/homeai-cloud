"""YAMNet Lite runner against the real TFLite model.

Skipped when TensorFlow, ``models/yamnet.tflite`` or the YAMNet class map CSV is missing (CI has
no ``models/``). To get the CSV: ``python scripts/download_yamnet.py --target models``.
"""

from __future__ import annotations

import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from app.ml.yamnet_lite_runner import YamnetLiteRunner
from app.ml.yamnet_runner import load_class_names

MODEL_DIR = Path(__file__).resolve().parents[4] / "models"
CLASS_MAP = MODEL_DIR / "yamnet" / "1" / "yamnet_class_map.csv"

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("tensorflow") is None
    or not (MODEL_DIR / "yamnet.tflite").exists()
    or not CLASS_MAP.exists(),
    reason="needs tensorflow, models/yamnet.tflite and the YAMNet class map CSV",
)


@pytest.fixture(scope="module")
def runner():
    lite = YamnetLiteRunner(MODEL_DIR)
    lite.load()
    lite.warm_up()
    return lite


def _noise(seconds: float, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.uniform(-0.5, 0.5, int(16000 * seconds)).astype(np.float32)


def test_six_second_clip_gives_eleven_frames(runner):
    assert runner.classify(_noise(6)).shape == (11, 521)


def test_clip_shorter_than_one_window_is_padded(runner):
    assert runner.classify(_noise(0.5)).shape == (1, 521)


def test_silence(runner):
    scores = runner.classify(np.zeros(16000 * 3, dtype=np.float32))
    assert scores.shape[1] == 521
    assert np.isfinite(scores).all()


def test_class_names_equal_the_csv(runner):
    assert runner.class_names == load_class_names(CLASS_MAP)


def test_eight_threads_classify_at_once(runner):
    clips = [_noise(6, seed) for seed in range(8)]
    expected = [runner.classify(clip) for clip in clips]
    with ThreadPoolExecutor(max_workers=8) as pool:
        for _ in range(5):
            for got, want in zip(pool.map(runner.classify, clips), expected, strict=True):
                np.testing.assert_array_equal(got, want)
