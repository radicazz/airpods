import pytest
import typer

from airpods import gguf
from airpods.cli.commands import start as start_cmd
from airpods.services import ServiceSpec


def _spec(name="llamacpp", command=None):
    return ServiceSpec(
        name=name, pod=name, container=name, image="img", command=command
    )


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(gguf, "gguf_models_dir", lambda: tmp_path)
    for n in ["a.gguf", "b.gguf", "vision-mmproj-f16.gguf", "big-00002-of-00002.gguf"]:
        (tmp_path / n).write_bytes(b"x")
    return tmp_path


def test_list_local_models_skips_mmproj_and_later_splits(store):
    assert gguf.list_local_models() == ["a.gguf", "b.gguf"]


def test_with_model_replaces_existing_arg():
    spec = start_cmd._with_llamacpp_model(
        _spec(command=["--model", "/models/a.gguf", "--port", "1"]), "b.gguf"
    )
    assert spec.command == ["--model", "/models/b.gguf", "--port", "1"]


def test_requested_model_selected(store):
    got = start_cmd._select_llamacpp_model(
        [_spec()], requested="b", sole_target=True, yes=False
    )
    assert got == "b.gguf"


def test_requested_missing_model_exits(store):
    with pytest.raises(typer.Exit):
        start_cmd._select_llamacpp_model(
            [_spec()], requested="nope.gguf", sole_target=True, yes=False
        )


def test_model_flag_without_llamacpp_exits(store):
    with pytest.raises(typer.Exit):
        start_cmd._select_llamacpp_model(
            [_spec("ollama")], requested="a.gguf", sole_target=True, yes=False
        )


def test_no_prompt_when_not_sole_target_or_yes(store):
    for kwargs in (
        {"sole_target": False, "yes": False},
        {"sole_target": True, "yes": True},
    ):
        assert (
            start_cmd._select_llamacpp_model([_spec()], requested=None, **kwargs)
            is None
        )
