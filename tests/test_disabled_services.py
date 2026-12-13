"""Disabled services must stay reachable by inspection/teardown commands."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import typer

from airpods.cli import app
from airpods.cli import common
from airpods.cli.common import refresh_cli_context


def _write_config(text: str) -> None:
    path = Path(os.environ["AIRPODS_HOME"]) / "configs" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    from airpods.configuration.loader import locate_config_file

    locate_config_file.cache_clear()
    refresh_cli_context()


@pytest.fixture
def llamacpp_disabled():
    _write_config(
        "[dependencies]\nskip_checks = true\n[services.llamacpp]\nenabled = false\n"
    )


def test_start_rejects_disabled_service(llamacpp_disabled):
    with pytest.raises(typer.BadParameter, match="disabled in config"):
        common.resolve_services(["llama"])


def test_teardown_commands_resolve_disabled_service_by_alias(llamacpp_disabled):
    specs = common.resolve_services(["ollama", "llama"], allow_disabled=True)
    assert [spec.name for spec in specs] == ["ollama", "llamacpp"]
    assert specs[1].container == "llamacpp-0"


def test_existing_disabled_pods_are_included(llamacpp_disabled, monkeypatch):
    specs = common.resolve_services(None)
    assert "llamacpp" not in [spec.name for spec in specs]

    fake = MagicMock()
    fake.pod_status_rows.return_value = {"llamacpp": {"Status": "Running"}}
    monkeypatch.setattr(common, "_MANAGER", fake)
    extended = common.with_existing_disabled_services(specs)
    assert extended[-1].name == "llamacpp"


def test_absent_disabled_pods_are_not_included(llamacpp_disabled, monkeypatch):
    specs = common.resolve_services(None)
    fake = MagicMock()
    fake.pod_status_rows.return_value = {}
    monkeypatch.setattr(common, "_MANAGER", fake)
    extended = common.with_existing_disabled_services(specs)
    assert [spec.name for spec in extended] == [spec.name for spec in specs]


@patch("airpods.cli.commands.stop.manager")
@patch("airpods.cli.commands.stop.ensure_runtime_available")
def test_stop_by_name_stops_disabled_running_service(
    mock_ensure, mock_manager, llamacpp_disabled, runner
):
    mock_manager.pod_status_rows.return_value = {
        "llamacpp": {"Name": "llamacpp", "Status": "Running"}
    }
    mock_manager.runtime.pod_exists.return_value = True
    mock_manager.stop_service.return_value = True

    result = runner.invoke(app, ["stop", "llamacpp"])

    assert result.exit_code == 0, result.stdout
    stopped = mock_manager.stop_service.call_args[0][0]
    assert stopped.name == "llamacpp"
