"""auto_pull_models must work with and without `start --wait`."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import airpods.launch as launch
from airpods import ollama
from airpods.cli import pull as pull_cli
from airpods.configuration import get_config
from airpods.configuration.schema import CLIConfig


@pytest.fixture
def ollama_spec():
    return SimpleNamespace(name="ollama")


@pytest.fixture
def auto_pull(monkeypatch):
    service = get_config().services["ollama"]
    monkeypatch.setattr(service, "auto_pull_models", ["llama3.2", "qwen3"])
    pulled: list[str] = []
    monkeypatch.setattr(
        pull_cli,
        "_pull_ollama_model_with_progress",
        lambda name, port, module: pulled.append(name),
    )
    monkeypatch.setattr(ollama, "list_models", lambda port: [{"name": "qwen3"}])
    monkeypatch.setattr(launch.time, "sleep", lambda _s: None)
    return pulled


def test_waits_for_ollama_then_pulls_missing(monkeypatch, ollama_spec, auto_pull):
    probes = iter([False, False, True])
    monkeypatch.setattr(
        ollama, "ensure_ollama_available", lambda port, timeout=2.0: next(probes)
    )

    launch._maybe_auto_pull_ollama_models(
        [ollama_spec], cli_config=CLIConfig(), verbose=False
    )

    assert auto_pull == ["llama3.2"]


def test_gives_up_after_startup_timeout(monkeypatch, ollama_spec, auto_pull, capsys):
    monkeypatch.setattr(
        ollama, "ensure_ollama_available", lambda port, timeout=2.0: False
    )
    clock = iter(range(0, 10_000, 50))
    monkeypatch.setattr(launch.time, "monotonic", lambda: next(clock))

    launch._maybe_auto_pull_ollama_models(
        [ollama_spec], cli_config=CLIConfig(), verbose=False
    )

    assert auto_pull == []


def test_skips_when_ollama_not_selected(monkeypatch, auto_pull):
    called = []
    monkeypatch.setattr(
        ollama,
        "ensure_ollama_available",
        lambda *a, **k: called.append(1) or True,
    )

    launch._maybe_auto_pull_ollama_models(
        [SimpleNamespace(name="comfyui")], cli_config=CLIConfig(), verbose=False
    )

    assert called == [] and auto_pull == []
