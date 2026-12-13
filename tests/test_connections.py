"""Opt-in wiring between services (services.<client>.connect)."""

from __future__ import annotations

from copy import deepcopy

import pytest
from pydantic import ValidationError

from airpods.config import _service_spec_from_config
from airpods.configuration.defaults import DEFAULT_CONFIG_DICT
from airpods.configuration.schema import AirpodsConfig
from airpods.connections import connect_targets, connection_env


def _config(**webui) -> AirpodsConfig:
    data = deepcopy(DEFAULT_CONFIG_DICT)
    data["services"]["open-webui"].update(webui)
    return AirpodsConfig.from_dict(data)


def _webui_env(config: AirpodsConfig) -> dict:
    return connection_env("open-webui", config.services["open-webui"], config)


def test_no_wiring_by_default():
    assert _webui_env(_config()) == {}


def test_connect_all_backends():
    env = _webui_env(_config(connect=["ollama", "llama.cpp", "comfy"]))
    assert env == {
        "OLLAMA_BASE_URL": "http://localhost:11434",
        "ENABLE_OPENAI_API": "True",
        "OPENAI_API_BASE_URL": "http://localhost:11435/v1",
        "OPENAI_API_KEY": "none",
        "ENABLE_IMAGE_GENERATION": "True",
        "IMAGE_GENERATION_ENGINE": "comfyui",
        "COMFYUI_BASE_URL": "http://localhost:8188",
    }


def test_disabled_backends_are_not_wired():
    data = deepcopy(DEFAULT_CONFIG_DICT)
    data["services"]["open-webui"]["connect"] = ["ollama", "llamacpp"]
    data["services"]["open-webui"]["auto_configure_ollama"] = True
    data["services"]["ollama"]["enabled"] = False
    config = AirpodsConfig.from_dict(data)
    env = _webui_env(config)
    assert "OLLAMA_BASE_URL" not in env
    assert env["OPENAI_API_BASE_URL"] == "http://localhost:11435/v1"


def test_llamacpp_api_key_is_forwarded():
    data = deepcopy(DEFAULT_CONFIG_DICT)
    data["services"]["open-webui"]["connect"] = ["llamacpp"]
    data["services"]["llamacpp"]["command_args"]["api_key"] = "secret"
    config = AirpodsConfig.from_dict(data)
    assert _webui_env(config)["OPENAI_API_KEY"] == "secret"


def test_legacy_flag_maps_to_ollama_target():
    config = _config(auto_configure_ollama=True, connect=["llamacpp", "ollama"])
    assert connect_targets("open-webui", config.services["open-webui"]) == [
        "ollama",
        "llamacpp",
    ]


def test_user_env_wins_over_injected_values():
    data = deepcopy(DEFAULT_CONFIG_DICT)
    data["services"]["open-webui"]["connect"] = ["ollama"]
    data["services"]["open-webui"]["env"]["OLLAMA_BASE_URL"] = "http://gpu-box:11434"
    config = AirpodsConfig.from_dict(data)
    spec = _service_spec_from_config(
        "open-webui", config.services["open-webui"], config
    )
    assert spec.env["OLLAMA_BASE_URL"] == "http://gpu-box:11434"


def test_comfyui_nodes_follow_backend_ports(monkeypatch):
    data = deepcopy(DEFAULT_CONFIG_DICT)
    data["services"]["llamacpp"]["ports"][0]["host"] = 9000
    data["services"]["ollama"]["enabled"] = False
    config = AirpodsConfig.from_dict(data)
    env = connection_env("comfyui", config.services["comfyui"], config)
    assert env == {"AIRPODS_LLAMACPP_URL": "http://localhost:9000/v1"}


@pytest.mark.parametrize(
    "service,targets,match",
    [
        ("ollama", ["llamacpp"], "not supported"),
        ("open-webui", ["webui"], "unsupported target"),
    ],
)
def test_invalid_connections_are_rejected(service, targets, match):
    data = deepcopy(DEFAULT_CONFIG_DICT)
    data["services"][service]["connect"] = targets
    with pytest.raises(ValidationError, match=match):
        AirpodsConfig.from_dict(data)


def test_start_hints_for_connected_backends_not_running(monkeypatch):
    from airpods.cli.commands import start as start_cmd
    from airpods.configuration import get_config
    from airpods.services import ServiceSpec

    webui = get_config().services["open-webui"]
    monkeypatch.setattr(webui, "connect", ["ollama", "llamacpp", "comfyui"])
    spec = ServiceSpec(name="open-webui", pod="open-webui", container="c", image="i")
    other = ServiceSpec(name="comfyui", pod="comfyui", container="c", image="i")

    hints = start_cmd._connection_hints(
        [spec, other], {"ollama": {"Status": "Running"}}
    )

    assert hints == [
        "open-webui is connected to llamacpp, which is not running; "
        "start it with 'airpods start llamacpp'."
    ]
