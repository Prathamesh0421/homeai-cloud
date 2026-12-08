"""C3-04: model cache reloads only on model_id change; the model name picks the runner."""

from __future__ import annotations

import app.ml.model_cache as mc
import pytest


class _FakeRunner:
    loads = 0

    def __init__(self, model_dir):
        self.model_dir = model_dir
        self.class_names = ["Glass", "Dog"]

    def load(self):
        _FakeRunner.loads += 1

    def warm_up(self):
        pass


class _FakeLiteRunner(_FakeRunner):
    pass


def _patch(monkeypatch):
    _FakeRunner.loads = 0
    monkeypatch.setattr(mc, "YamnetRunner", _FakeRunner)
    monkeypatch.setattr(mc, "YamnetLiteRunner", _FakeLiteRunner)
    # LabelMapper just needs class_names; the real one is cheap/pure, keep it.


def test_first_ensure_loads_model(monkeypatch):
    _patch(monkeypatch)
    cache = mc.ModelCache("/models")
    reloaded = cache.ensure("m1", {"entries": []}, model_name="yamnet", warm_up=False)
    assert reloaded is True
    assert _FakeRunner.loads == 1
    assert cache.model_id == "m1"


def test_label_map_only_change_does_not_reload_tf(monkeypatch):
    _patch(monkeypatch)
    cache = mc.ModelCache("/models")
    cache.ensure("m1", {"entries": []}, model_name="yamnet", warm_up=False)
    reloaded = cache.ensure(
        "m1", {"entries": [{"home_label": "x"}]}, model_name="yamnet", warm_up=False
    )
    assert reloaded is False
    assert _FakeRunner.loads == 1  # no extra load
    assert cache.label_map["entries"] == [{"home_label": "x"}]


def test_model_id_change_reloads_tf(monkeypatch):
    _patch(monkeypatch)
    cache = mc.ModelCache("/models")
    cache.ensure("m1", {"entries": []}, model_name="yamnet", warm_up=False)
    reloaded = cache.ensure("m2", {"entries": []}, model_name="yamnet", warm_up=False)
    assert reloaded is True
    assert _FakeRunner.loads == 2
    assert cache.model_id == "m2"


@pytest.mark.parametrize(
    ("model_name", "runner_class"), [("yamnet", _FakeRunner), ("yamnet-lite", _FakeLiteRunner)]
)
def test_model_name_picks_the_runner(monkeypatch, model_name, runner_class):
    _patch(monkeypatch)
    cache = mc.ModelCache("/models")
    runner, mapper = cache.checkout("m1", {"entries": []}, model_name=model_name, warm_up=False)
    assert type(runner) is runner_class
    assert (runner, mapper) == (cache.runner, cache.mapper)


def test_unknown_model_name_raises_and_leaves_the_cache_unchanged(monkeypatch):
    _patch(monkeypatch)
    cache = mc.ModelCache("/models")
    cache.ensure("m1", {"version": "1"}, model_name="yamnet", warm_up=False)
    runner, mapper = cache.runner, cache.mapper

    with pytest.raises(mc.UnknownModelError):
        cache.ensure("m2", {"version": "2"}, model_name="whisper", warm_up=False)

    assert cache.model_id == "m1"
    assert cache.label_map == {"version": "1"}
    assert cache.runner is runner
    assert cache.mapper is mapper
    assert _FakeRunner.loads == 1


@pytest.mark.parametrize("method", ["ensure", "checkout"])
def test_a_caller_that_leaves_out_the_model_name_fails(monkeypatch, method):
    _patch(monkeypatch)
    cache = mc.ModelCache("/models")
    with pytest.raises(TypeError):
        getattr(cache, method)("m1", {"entries": []}, warm_up=False)
    assert _FakeRunner.loads == 0
