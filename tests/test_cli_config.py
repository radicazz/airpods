from __future__ import annotations

import os
from pathlib import Path

from airpods.cli import app
from airpods.configuration import reload_config
from airpods.configuration.loader import locate_config_file

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover
    import tomli as tomllib


def test_config_help_lists_subcommands(runner):
    """config --help enumerates subcommands without redundant hints."""
    result = runner.invoke(app, ["config", "--help"])

    assert result.exit_code == 0
    assert "Commands" in result.stdout
    assert "init" in result.stdout
    assert "show" in result.stdout
    assert "edit          --help" not in result.stdout


def test_config_init_creates_file(runner):
    home = Path(os.environ["AIRPODS_HOME"])
    result = runner.invoke(app, ["config", "init", "--force"])
    assert result.exit_code == 0
    assert (home / "configs" / "config.toml").exists()


def test_config_set_updates_value(runner):
    home = Path(os.environ["AIRPODS_HOME"])
    runner.invoke(app, ["config", "init", "--force"])
    locate_config_file.cache_clear()
    reload_config()
    result = runner.invoke(
        app, ["config", "set", "cli.stop_timeout", "45", "--type", "int"]
    )
    assert result.exit_code == 0
    data = tomllib.loads((home / "configs" / "config.toml").read_text())
    assert data["cli"]["stop_timeout"] == 45


def test_config_set_rejects_invalid_values(runner):
    home = Path(os.environ["AIRPODS_HOME"])
    runner.invoke(app, ["config", "init", "--force"])
    before = (home / "configs" / "config.toml").read_text()
    result = runner.invoke(
        app, ["config", "set", "cli.stop_timeout", "0", "--type", "int"]
    )
    assert result.exit_code != 0
    assert (home / "configs" / "config.toml").read_text() == before


def test_config_get_missing_key_shows_help(runner):
    result = runner.invoke(app, ["config", "get"])
    combined = result.stdout or ""
    assert result.exit_code != 0
    assert "Missing argument" in combined
    # Should suggest --help, not print full help
    assert "Try 'airpods config get --help' for more information" in combined
    assert "Print a specific configuration value" not in combined


def test_config_init_only_enables_selected_services(runner):
    home = Path(os.environ["AIRPODS_HOME"])
    result = runner.invoke(
        app, ["config", "init", "--force", "--only", "ollama,comfy", "--only", "ollama"]
    )
    assert result.exit_code == 0, result.stdout
    data = tomllib.loads((home / "configs" / "config.toml").read_text())
    enabled = {name for name, svc in data["services"].items() if svc["enabled"]}
    assert enabled == {"ollama", "comfyui"}
    assert "Enabled services: ollama, comfyui" in result.stdout


def test_config_init_only_rejects_unknown_service(runner):
    home = Path(os.environ["AIRPODS_HOME"])
    result = runner.invoke(app, ["config", "init", "--force", "--only", "olama"])
    assert result.exit_code != 0
    assert "unknown service" in result.output
    assert not (home / "configs" / "config.toml").exists()


def test_first_start_with_named_service_enables_only_that_service(runner, monkeypatch):
    import typer

    from airpods.cli.commands import start as start_cmd

    def _stop_after_bootstrap(names):
        raise typer.Exit(code=0)

    monkeypatch.setattr(start_cmd, "resolve_services", _stop_after_bootstrap)
    home = Path(os.environ["AIRPODS_HOME"])

    result = runner.invoke(app, ["start", "llama"])

    assert result.exit_code == 0, result.output
    data = tomllib.loads((home / "configs" / "config.toml").read_text())
    enabled = {name for name, svc in data["services"].items() if svc["enabled"]}
    assert enabled == {"llamacpp"}
    assert "Enabled only: llamacpp" in result.output


def test_first_start_without_names_enables_everything(runner, monkeypatch):
    import typer

    from airpods.cli.commands import start as start_cmd

    monkeypatch.setattr(
        start_cmd,
        "resolve_services",
        lambda names: (_ for _ in ()).throw(typer.Exit(code=0)),
    )
    home = Path(os.environ["AIRPODS_HOME"])

    result = runner.invoke(app, ["start"])

    assert result.exit_code == 0, result.output
    data = tomllib.loads((home / "configs" / "config.toml").read_text())
    assert all(svc["enabled"] for svc in data["services"].values())


def test_listen_warnings_flag_port_mismatch_and_exposure():
    from copy import deepcopy

    from airpods.cli.commands.config import _listen_warnings
    from airpods.configuration.resolver import resolve_templates
    from airpods.configuration.defaults import DEFAULT_CONFIG_DICT
    from airpods.configuration.schema import AirpodsConfig

    config = resolve_templates(AirpodsConfig.from_dict(deepcopy(DEFAULT_CONFIG_DICT)))
    for name in ("ollama", "llamacpp"):
        assert _listen_warnings(name, config.services[name]) == []

    legacy = deepcopy(DEFAULT_CONFIG_DICT)
    legacy["services"]["ollama"]["env"]["OLLAMA_HOST"] = "0.0.0.0"
    legacy["services"]["ollama"]["ports"][0]["host"] = 12000
    config = AirpodsConfig.from_dict(legacy)
    warnings = _listen_warnings("ollama", config.services["ollama"])
    assert any("listens on port 11434 but ports.0.host is 12000" in w for w in warnings)
    assert any("all interfaces" in w for w in warnings)


def test_first_prefetch_with_names_keeps_all_services_enabled(runner, monkeypatch):
    import typer

    from airpods.cli.commands import start as start_cmd

    monkeypatch.setattr(
        start_cmd,
        "resolve_services",
        lambda names: (_ for _ in ()).throw(typer.Exit(code=0)),
    )
    home = Path(os.environ["AIRPODS_HOME"])

    result = runner.invoke(app, ["start", "--pre-fetch", "comfyui"])

    assert result.exit_code == 0, result.output
    data = tomllib.loads((home / "configs" / "config.toml").read_text())
    assert all(svc["enabled"] for svc in data["services"].values())
