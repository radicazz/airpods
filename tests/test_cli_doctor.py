from __future__ import annotations

from unittest.mock import patch

from airpods.cli import app
from airpods.services import EnvironmentReport
from airpods.system import CheckResult


@patch("airpods.cli.commands.doctor.ui.show_environment")
@patch("airpods.cli.commands.doctor.manager")
def test_doctor_success(mock_manager, mock_show_env, runner):
    report = EnvironmentReport(checks=[], gpu_available=False, gpu_detail="n/a")
    mock_manager.report_environment.return_value = report

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    assert "doctor complete" in result.stdout.lower()
    mock_show_env.assert_called_once_with(report)


@patch("airpods.cli.commands.doctor.ui.show_environment")
@patch("airpods.cli.commands.doctor.manager")
def test_doctor_missing_dependency(mock_manager, mock_show_env, runner):
    report = EnvironmentReport(
        checks=[CheckResult(name="podman", ok=False, detail="not found")],
        gpu_available=False,
        gpu_detail="n/a",
    )
    mock_manager.report_environment.return_value = report

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 1
    assert "missing dependencies" in result.stdout.lower()


def test_doctor_help_uses_custom_renderer(runner):
    result = runner.invoke(app, ["doctor", "--help"])

    assert result.exit_code == 0
    assert "Usage" in result.stdout
    assert "  airpods doctor [OPTIONS]" in result.stdout


@patch("airpods.cli.commands.doctor.check_for_update", return_value=None)
@patch("airpods.cli.commands.doctor.ui.show_environment")
@patch("airpods.cli.commands.doctor.manager")
def test_doctor_works_with_llamacpp_disabled(mock_manager, _show, _upd, runner):
    from airpods.configuration import get_config

    mock_manager.report_environment.return_value = EnvironmentReport(
        checks=[], gpu_available=False, gpu_detail="n/a"
    )
    get_config().services["llamacpp"].enabled = False

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0, result.output
    assert "doctor complete" in result.stdout.lower()


def test_doctor_reports_connections_and_persisted_webui(capsys, tmp_path):
    from airpods.cli.commands.doctor import _report_connections
    import airpods.config as config_module
    from airpods.configuration import get_config

    config = get_config()
    config.services["open-webui"].connect = ["ollama", "llamacpp"]
    config.services["llamacpp"].enabled = False
    spec = config_module.REGISTRY.get("open-webui")
    data = next(m for m in spec.volumes if m.target == "/app/backend/data")
    from pathlib import Path

    Path(data.source).mkdir(parents=True, exist_ok=True)
    (Path(data.source) / "webui.db").write_bytes(b"")

    _report_connections(config)

    out = capsys.readouterr().out
    assert "ollama" in out and "http://localhost:11434" in out
    assert "not wired (service disabled)" in out
    assert "already initialized" in out
