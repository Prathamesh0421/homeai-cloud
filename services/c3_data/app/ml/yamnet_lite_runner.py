"""YAMNet Lite (TFLite) runner, the second model next to ``YamnetRunner``.

Same interface (``load``, ``warm_up``, ``classify``, ``class_names``). The TFLite model takes one
fixed window of samples and returns one row of 521 scores, so ``classify`` slides the window over
the clip with the same 0.48 s hop the label mapper uses for frame times.

TensorFlow is imported lazily, as in ``yamnet_runner``.
"""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

from app.ml.audio import SAMPLE_RATE
from app.ml.yamnet_runner import FRAME_HOP_SECONDS, NUM_CLASSES, YamnetRunner, load_class_names

WINDOW_SAMPLES = 15600  # the model's fixed input length (0.975 s)
HOP_SAMPLES = int(SAMPLE_RATE * FRAME_HOP_SECONDS)  # 7680
MODEL_FILE = "yamnet.tflite"


class YamnetLiteRunner:
    """Wraps a TFLite interpreter. Load once per process; reuse across clips and threads."""

    BUNDLED_SUBPATH = Path("yamnet-lite") / MODEL_FILE

    def __init__(self, model_dir: str | Path):
        model_dir = Path(model_dir)
        bundled = model_dir / self.BUNDLED_SUBPATH
        flat = model_dir / MODEL_FILE  # a local checkout keeps the file directly in models/
        self.model_path = flat if flat.exists() and not bundled.exists() else bundled
        # The 521 classes are the same as YAMNet's, so its class map CSV is reused.
        self.class_map_path = model_dir / YamnetRunner.BUNDLED_SUBPATH / "yamnet_class_map.csv"
        self._interpreter = None
        self._input_index = 0
        self._output_index = 0
        self._class_names: list[str] | None = None
        # An interpreter holds its tensors as shared state and is not thread safe.
        self._lock = threading.Lock()

    def load(self) -> None:
        import tensorflow as tf

        interpreter = tf.lite.Interpreter(model_path=str(self.model_path))
        interpreter.allocate_tensors()
        names = load_class_names(self.class_map_path)
        if len(names) != NUM_CLASSES:
            raise ValueError(f"expected {NUM_CLASSES} YAMNet classes, got {len(names)}")
        self._input_index = interpreter.get_input_details()[0]["index"]
        self._output_index = interpreter.get_output_details()[0]["index"]
        self._class_names = names
        self._interpreter = interpreter

    @property
    def class_names(self) -> list[str]:
        if self._class_names is None:
            raise RuntimeError("YamnetLiteRunner.load() not called")
        return self._class_names

    def classify(self, waveform: np.ndarray) -> np.ndarray:
        """Score a 16 kHz mono float32 waveform; return ``(frames, 521)``.

        A clip shorter than one window is padded with silence. A tail shorter than one hop after
        the last full window is not scored on its own.
        """
        if self._interpreter is None:
            raise RuntimeError("YamnetLiteRunner.load() not called")
        samples = np.asarray(waveform, dtype=np.float32)
        if len(samples) < WINDOW_SAMPLES:
            samples = np.pad(samples, (0, WINDOW_SAMPLES - len(samples)))

        frames = []
        with self._lock:
            for start in range(0, len(samples) - WINDOW_SAMPLES + 1, HOP_SAMPLES):
                self._interpreter.set_tensor(
                    self._input_index, samples[start : start + WINDOW_SAMPLES]
                )
                self._interpreter.invoke()
                # get_tensor returns a copy, so the row survives the next invoke.
                frames.append(self._interpreter.get_tensor(self._output_index)[0])
        return np.stack(frames)

    def warm_up(self) -> None:
        """Run 1 s of silence so the first real clip is not slow."""
        self.classify(np.zeros(SAMPLE_RATE, dtype=np.float32))
