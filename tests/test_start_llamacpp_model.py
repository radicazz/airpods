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


def test_model_flag_warns_when_llamacpp_already_running(monkeypatch, runner):
    from unittest.mock import MagicMock

    from airpods.cli import app
    import airpods.launch as launch

    spec = _spec(command=["--model", "/models/a.gguf"])
    mgr = MagicMock()
    mgr.pod_status_rows.return_value = {"llamacpp": {"Status": "Running"}}
    mgr.runtime.container_inspect.return_value = {"State": {"Running": True}}
    mgr.gpu_device_flag = None
    monkeypatch.setattr(start_cmd, "manager", mgr)
    monkeypatch.setattr(start_cmd, "resolve_services", lambda names: [spec])
    monkeypatch.setattr(start_cmd, "ensure_runtime_available", lambda: None)
    monkeypatch.setattr(launch, "_maybe_sync_plugins", lambda *a, **k: (0, 0))
    monkeypatch.setattr(launch, "_maybe_prepare_custom_nodes", lambda *a, **k: ([], 0))
    monkeypatch.setattr(launch, "_maybe_import_webui_plugins", lambda *a, **k: None)
    monkeypatch.setattr(
        launch, "_maybe_install_custom_node_requirements", lambda *a, **k: None
    )
    monkeypatch.setattr("airpods.cli.status_view.render_status", lambda specs: None)

    def _no_picker(*args, **kwargs):  # pragma: no cover - must not run
        raise AssertionError("model picker must not run for a running server")

    monkeypatch.setattr(start_cmd, "_select_llamacpp_model", _no_picker)

    result = runner.invoke(app, ["start", "llamacpp", "--model", "b.gguf"])

    assert result.exit_code == 0, result.stdout
    assert "--model was not applied" in result.stdout
    mgr.start_service.assert_not_called()


def _llama_service(url="https://example/model.gguf"):
    from airpods.configuration.schema import ServiceConfig

    return ServiceConfig(
        image="ghcr.io/ggml-org/llama.cpp:server",
        pod="llamacpp",
        container="llamacpp-0",
        command_args={"model": "/models/m.gguf"},
        default_model_url=url,
    )


def test_ensure_model_noop_when_present(store):
    import airpods.launch as launch

    (store / "m.gguf").write_bytes(b"x")
    launch._ensure_llamacpp_model(_llama_service(), selected_model=None, yes=False)


def test_ensure_model_downloads_default_when_missing(store, monkeypatch):
    import airpods.launch as launch

    calls = []
    monkeypatch.setattr(
        gguf, "download_model", lambda url, name: calls.append((url, name))
    )
    launch._ensure_llamacpp_model(_llama_service(), selected_model=None, yes=True)
    assert calls == [("https://example/model.gguf", "m.gguf")]


def test_ensure_model_exits_without_download_url(store):
    import airpods.launch as launch

    with pytest.raises(typer.Exit):
        launch._ensure_llamacpp_model(
            _llama_service(url=None), selected_model=None, yes=True
        )


def test_ensure_model_skips_check_for_picked_model(store):
    import airpods.launch as launch

    launch._ensure_llamacpp_model(
        _llama_service(url=None), selected_model="a.gguf", yes=False
    )
