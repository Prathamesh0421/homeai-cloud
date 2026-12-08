"""Process-level model cache (C3-04, docs §5).

Holds the loaded runner and the current label map. Keyed by ``model_id``: changing the id
triggers a model reload; the label map can be swapped without one (every version of a model name
uses the same bundled weights — only the label map differs). The model name picks the runner.
``LabelMapper`` is rebuilt from the runner's class names on model load.

Threads share one cache (API request threads, the worker's heartbeat), so a caller that is about
to run inference takes the runner and mapper together from ``checkout``.
"""

from __future__ import annotations

import threading
from typing import Any

from app.ml.label_mapper import LabelMapper
from app.ml.yamnet_lite_runner import YamnetLiteRunner
from app.ml.yamnet_runner import YamnetRunner

Runner = YamnetRunner | YamnetLiteRunner


class UnknownModelError(ValueError):
    """No runner exists for this model name."""

    def __init__(self, model_name: str):
        self.model_name = model_name
        super().__init__(f"no runner for model name {model_name!r}")


def _runner_class(model_name: str) -> type[Runner]:
    # Looked up per call so tests can replace the runner classes in this module.
    runners = {"yamnet": YamnetRunner, "yamnet-lite": YamnetLiteRunner}
    if model_name not in runners:
        raise UnknownModelError(model_name)
    return runners[model_name]


class ModelCache:
    def __init__(self, model_dir: str):
        self._model_dir = model_dir
        self._runner: Runner | None = None
        self._mapper: LabelMapper | None = None
        self._model_id: str | None = None
        self._label_map: dict[str, Any] | None = None
        self._lock = threading.RLock()

    @property
    def model_id(self) -> str | None:
        return self._model_id

    @property
    def runner(self) -> Runner:
        if self._runner is None:
            raise RuntimeError("ModelCache.ensure() not called")
        return self._runner

    @property
    def mapper(self) -> LabelMapper:
        if self._mapper is None:
            raise RuntimeError("ModelCache.ensure() not called")
        return self._mapper

    @property
    def label_map(self) -> dict[str, Any]:
        if self._label_map is None:
            raise RuntimeError("ModelCache.ensure() not called")
        return self._label_map

    def ensure(
        self,
        model_id: str,
        label_map: dict[str, Any],
        *,
        model_name: str = "yamnet",
        warm_up: bool = True,
    ) -> bool:
        """Make the cache reflect ``model_id`` + ``label_map``.

        Loads (or reloads) the model only when ``model_id`` changes. A label-map-only change
        updates the stored map without touching TensorFlow. Returns True if the model was
        (re)loaded, False if only the label map changed or nothing changed. Raises
        ``UnknownModelError`` for a name with no runner, leaving the cache as it was.
        """
        runner_class = _runner_class(model_name)
        with self._lock:
            reloaded = False
            if self._runner is None or model_id != self._model_id:
                runner = runner_class(self._model_dir)
                runner.load()
                if warm_up:
                    runner.warm_up()
                self._runner = runner
                self._mapper = LabelMapper(runner.class_names)
                self._model_id = model_id
                reloaded = True
            self._label_map = label_map
            return reloaded

    def checkout(
        self,
        model_id: str,
        label_map: dict[str, Any],
        *,
        model_name: str = "yamnet",
        warm_up: bool = True,
    ) -> tuple[Runner, LabelMapper]:
        """``ensure`` the model and return its runner and mapper as one consistent pair."""
        with self._lock:
            self.ensure(model_id, label_map, model_name=model_name, warm_up=warm_up)
            return self.runner, self.mapper
