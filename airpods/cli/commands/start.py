"""Start command implementation for launching Podman containers."""

from __future__ import annotations

from typing import Optional

import typer

from airpods import ui
from airpods.logging import console, status_spinner
from airpods.system import detect_gpu, detect_cuda_compute_capability
from airpods.cuda import select_cuda_version, get_cuda_info_display
from airpods.services import ServiceSpec
from airpods.configuration import get_config
from airpods import gguf

from ..common import (
    COMMAND_CONTEXT,
    ensure_runtime_available,
    is_verbose_mode,
    manager,
    print_volume_status,
    print_config_info,
    refresh_cli_context,
    resolve_services,
    get_cli_config,
)
from ..completions import service_name_completion
from ..help import command_help_option, maybe_show_command_help
from ..type_defs import CommandMap

from .. import pull as _pull
import airpods.launch as _launch


def _configured_llamacpp_model() -> Optional[str]:
    cfg = get_config().services.get("llamacpp")
    arg = (cfg.command_args or {}).get("model") if cfg else None
    if isinstance(arg, str) and arg.startswith("/models/"):
        return arg[len("/models/") :]
    return None


def _with_llamacpp_model(spec: ServiceSpec, filename: str):
    from dataclasses import replace

    command = list(spec.command or [])
    target = f"/models/{filename}"
    if "--model" in command and command.index("--model") + 1 < len(command):
        command[command.index("--model") + 1] = target
    else:
        command += ["--model", target]
    return replace(spec, command=command)


def _select_llamacpp_model(
    specs: list[ServiceSpec], *, requested: Optional[str], sole_target: bool, yes: bool
) -> Optional[str]:
    """Pick the GGUF for this launch: --model, else a prompt when several exist."""
    if not any(s.name == "llamacpp" for s in specs):
        if requested:
            console.print("[error]--model only applies to llamacpp.[/]")
            raise typer.Exit(code=1)
        return None
    available = gguf.list_local_models()
    if requested:
        name = requested if requested.endswith(".gguf") else f"{requested}.gguf"
        match = next((m for m in available if m == requested or m == name), None)
        if match is None:
            console.print(f"[error]GGUF not found in store: {requested}[/]")
            console.print(
                "[info]Available: " + (", ".join(available) or "none") + "[/]"
            )
            console.print("[info]Run `airpods gguf list` or `airpods gguf pull`.[/]")
            raise typer.Exit(code=1)
        return match
    if not sole_target or yes or len(available) < 2:
        return None
    import sys

    if not sys.stdin.isatty():
        return None
    current = _configured_llamacpp_model()
    default = available.index(current) if current in available else 0
    labels = [f"{m} [muted](default)[/]" if m == current else m for m in available]
    console.print("[bold]Multiple GGUF models available:[/]")
    return available[ui.choose_option("Model to launch", labels, default=default)]


def _connection_hints(specs: list[ServiceSpec], pod_rows: dict) -> list[str]:
    """Name connected backends that are enabled but neither requested nor running."""
    from airpods.connections import connect_targets

    config = get_config()
    requested = {spec.name for spec in specs}
    hints: list[str] = []
    for spec in specs:
        service = config.services.get(spec.name)
        if service is None:
            continue
        for target in connect_targets(spec.name, service):
            backend = config.services.get(target)
            if backend is None or not backend.enabled or target in requested:
                continue
            row = pod_rows.get(backend.pod) or {}
            if str(row.get("Status", "")).lower().startswith("running"):
                continue
            hints.append(
                f"{spec.name} is connected to {target}, which is not running; "
                f"start it with 'airpods start {target}'."
            )
    return hints


def register(app: typer.Typer) -> CommandMap:
    @app.command(context_settings=COMMAND_CONTEXT)
    def start(
        ctx: typer.Context,
        help_: bool = command_help_option(),
        service: Optional[list[str]] = typer.Argument(
            None,
            help="Services to start (default: all).",
            metavar="service",
            shell_complete=service_name_completion,
        ),
        force_cpu: bool = typer.Option(
            False, "--cpu", help="Force CPU even if GPU is present."
        ),
        sequential: bool = typer.Option(
            False,
            "--sequential",
            help="Pull images sequentially (overrides cli.max_concurrent_pulls).",
        ),
        pre_fetch: bool = typer.Option(
            False,
            "--pre-fetch",
            help="Download service images without starting containers.",
        ),
        wait: bool = typer.Option(
            False,
            "--wait",
            help="Wait for HTTP health checks before returning (may take a while for some services).",
        ),
        model: Optional[str] = typer.Option(
            None,
            "--model",
            "-m",
            help="llama.cpp only: GGUF filename in the model store to launch (overrides default_model for this start).",
        ),
        yes: bool = typer.Option(
            False,
            "--yes",
            "-y",
            help="Skip confirmation prompts (auto-confirm service start and downloads).",
        ),
    ) -> None:
        """Start pods for specified services."""
        maybe_show_command_help(ctx, help_)

        # Ensure user config exists
        from airpods.configuration import locate_config_file
        from airpods.state import configs_dir
        import tomlkit
        from airpods.paths import detect_repo_root

        user_config_path = configs_dir() / "config.toml"
        repo_root = detect_repo_root()

        config_path = locate_config_file()
        if not user_config_path.exists():
            should_create = config_path is None
            if not should_create and repo_root and config_path:
                should_create = config_path.is_relative_to(repo_root)
            if should_create:
                # A first `airpods start <service...>` says which services the
                # user wants: enable only those instead of every service.
                from airpods.configuration.defaults import default_config_dict
                from ..common import canonical_service_name

                # --pre-fetch only downloads images, so it does not imply intent
                # to use just those services.
                requested = (
                    [canonical_service_name(name) for name in service]
                    if service and not pre_fetch
                    else None
                )
                try:
                    initial = default_config_dict(requested)
                except ValueError as exc:
                    raise typer.BadParameter(str(exc)) from exc
                user_config_path.parent.mkdir(parents=True, exist_ok=True)
                document = tomlkit.document()
                document.update(initial)
                user_config_path.write_text(tomlkit.dumps(document), encoding="utf-8")
                console.print(f"[ok]Created default config at {user_config_path}[/]")
                if requested:
                    console.print(
                        f"[info]Enabled only: {', '.join(dict.fromkeys(requested))}. "
                        "Enable others with 'airpods config set services.<name>.enabled true'.[/]"
                    )
                refresh_cli_context()
                config_path = user_config_path

        if config_path is None:
            config_path = locate_config_file()

        # Check verbose mode from context
        verbose = is_verbose_mode(ctx)
        print_config_info(config_path, verbose=verbose)

        specs = resolve_services(service)
        ensure_runtime_available()

        # Enable CUDA logging during startup flows
        import airpods.config as config_module

        config_module.ENABLE_COMFY_CUDA_LOG = True

        cli_config = get_cli_config()
        yes = yes or bool(getattr(cli_config, "auto_confirm", False))
        max_concurrent_pulls = 1 if sequential else cli_config.max_concurrent_pulls

        gpu_available, gpu_detail = detect_gpu()
        specs = config_module.effective_service_specs(
            specs,
            force_cpu=force_cpu,
            gpu_available=gpu_available,
            gpu_passthrough_ready=manager.gpu_device_flag is not None,
        )

        if pre_fetch and model:
            console.print("[warn]--model is ignored with --pre-fetch.[/]")

        if pre_fetch:
            specs_for_download: list[ServiceSpec] = []
            for spec in specs:
                exists = manager.runtime.image_exists(spec.image)
                if exists is True:
                    continue
                specs_for_download.append(spec)
            if not specs_for_download:
                if verbose:
                    console.print("[ok]All requested images are already present[/]")
                return
            # Check for images that need to be downloaded and confirm with user
            if not yes:
                if not _pull._confirm_image_downloads(specs_for_download):
                    console.print("[warn]Download cancelled by user[/]")
                    raise typer.Exit(code=0)
            _pull._pull_images_with_progress(
                specs_for_download,
                max_concurrent=max_concurrent_pulls,
            )
            return

        if not specs:
            console.print(
                "[warn]No services are enabled for this configuration; nothing to start.[/]"
            )
            return

        # Check what's already running first
        pod_rows = manager.pod_status_rows() or {}
        already_running = []
        needs_start = []

        for spec in specs:
            row = pod_rows.get(spec.pod)
            if row and row.get("Status") == "Running":
                # Verify the container is actually running
                inspect = manager.runtime.container_inspect(spec.container) or {}
                container_state = inspect.get("State") or {}
                if (
                    container_state.get("Running") is True
                    or container_state.get("Status") == "running"
                ):
                    already_running.append(spec)
                else:
                    needs_start.append(spec)
            else:
                needs_start.append(spec)

        for hint in _connection_hints(specs, pod_rows):
            console.print(f"[info]{hint}[/]")

        # Pick the llama.cpp model only for a fresh start: a running server keeps
        # its model, so say so instead of silently ignoring --model.
        selected_model = None
        if any(spec.name == "llamacpp" for spec in already_running):
            if model:
                console.print(
                    "[warn]llamacpp is already running, so --model was not applied. "
                    "Run 'airpods stop llamacpp' and start it again to switch models.[/]"
                )
        else:
            selected_model = _select_llamacpp_model(
                specs, requested=model, sole_target=len(specs) == 1, yes=yes
            )
        if selected_model:
            specs = [
                _with_llamacpp_model(s, selected_model) if s.name == "llamacpp" else s
                for s in specs
            ]
            needs_start = [
                _with_llamacpp_model(s, selected_model) if s.name == "llamacpp" else s
                for s in needs_start
            ]

        # Sync plugins even if services are already running.
        from airpods import plugins  # noqa: F401
        from airpods import custom_nodes as custom_nodes_module

        custom_nodes_list = (
            custom_nodes_module.get_custom_node_specs()
            if any(spec.name == "comfyui" for spec in specs)
            else []
        )
        custom_nodes_keep = custom_nodes_module.custom_nodes_keep_entries(
            custom_nodes_list
        )

        synced_webui, synced_comfyui = _launch._maybe_sync_plugins(
            specs, verbose=verbose, keep_custom_nodes=custom_nodes_keep
        )
        custom_nodes_list, custom_nodes_prepared = _launch._maybe_prepare_custom_nodes(
            specs, nodes=custom_nodes_list, verbose=verbose
        )

        # If everything is already running, still auto-import Open WebUI plugins and exit.
        if not needs_start:
            _launch._maybe_import_webui_plugins(
                specs, cli_config=cli_config, verbose=verbose
            )
            _launch._maybe_install_custom_node_requirements(
                specs, nodes=custom_nodes_list, verbose=verbose
            )
            if synced_comfyui > 0:
                console.print(
                    "[warn]ComfyUI is already running; restart is required to load updated custom nodes.[/]"
                )
            if custom_nodes_prepared > 0:
                console.print(
                    "[warn]ComfyUI is already running; restart is required to load newly installed custom nodes.[/]"
                )

            console.print("[ok]All services already running[/]")
            from airpods.cli.status_view import render_status

            if wait:
                _launch.perform_start(
                    [],
                    cli_config=cli_config,
                    verbose=verbose,
                    wait=True,
                    force_cpu=force_cpu,
                    yes=yes,
                    max_concurrent_pulls=max_concurrent_pulls,
                    custom_nodes_list=custom_nodes_list,
                    manager=manager,
                    gpu_available=gpu_available,
                    already_running=specs,
                )
            else:
                _launch._maybe_auto_pull_ollama_models(
                    specs, cli_config=cli_config, verbose=verbose
                )
                render_status(specs)
            return

        # Report what's already running
        if already_running:
            running_names = ", ".join(spec.name for spec in already_running)
            console.print(f"Already running: [ok]{running_names}[/]")

        # Only process services that need to be started
        specs_to_start = needs_start
        config = get_config()

        # Show GPU status (verbose only)
        if verbose:
            if gpu_available:
                console.print(f"GPU: [ok]enabled[/] ({gpu_detail})")
            else:
                console.print(f"GPU: [muted]not detected[/] ({gpu_detail})")
            if gpu_available and manager.gpu_device_flag is None:
                console.print(
                    "[warn]GPU passthrough not configured for the current runtime. "
                    "Set up NVIDIA CDI or force CPU.[/]"
                )

            # Show CUDA detection info if ComfyUI is being started
            comfyui_specs = [s for s in specs_to_start if s.name == "comfyui"]
            if comfyui_specs:
                has_gpu_cap, gpu_name_cap, compute_cap = (
                    detect_cuda_compute_capability()
                )
                if has_gpu_cap and compute_cap:
                    selected_cuda = select_cuda_version(compute_cap)
                    cuda_info = get_cuda_info_display(
                        has_gpu_cap, gpu_name_cap, compute_cap, selected_cuda
                    )
                    console.print(f"CUDA: [ok]{cuda_info}[/]")
                else:
                    cuda_info = get_cuda_info_display(
                        has_gpu_cap, gpu_name_cap, compute_cap, "cu126"
                    )
                    console.print(f"CUDA: [muted]{cuda_info}[/]")
        with status_spinner("Ensuring volumes"):
            volume_results = manager.ensure_volumes(specs_to_start)
        print_volume_status(volume_results, verbose=verbose)

        for spec in specs_to_start:
            if spec.name == "comfyui":
                _launch._ensure_comfyui_user_dirs(spec)

        # Plugins were already synced above for all requested services.

        # Simple log-based startup process
        specs_for_download: list[ServiceSpec] = []
        for spec in specs_to_start:
            exists = manager.runtime.image_exists(spec.image)
            if exists is True:
                continue
            specs_for_download.append(spec)

        # Validate llama.cpp model presence before pulling images.
        if any(spec.name == "llamacpp" for spec in specs_to_start):
            _launch._ensure_llamacpp_model(
                config.services.get("llamacpp"),
                selected_model=selected_model,
                yes=yes,
            )

        # Final user confirmation before any image pulls or pod/container
        # launch. This is deliberately placed after *all* checks and
        # validations:
        #   - runtime/dependency checks
        #   - already-running pod+container detection
        #   - plugin/custom-node sync + prepare (best-effort)
        #   - volume ensure + status reporting
        #   - comfyui user dir pre-creation
        #   - GPU/CUDA detection + display
        #   - llama.cpp GGUF model presence validation (incl. its own prompt)
        # The prompt is skipped with --yes (or cli.auto_confirm).
        # We still allow the (more detailed) image-download confirmation to
        # follow when pulls are required; cancelling the start confirm here
        # avoids unnecessary work and secondary prompts.
        if not yes and specs_to_start:
            console.print()
            console.print("[bold]Services to start:[/]")
            for spec in specs_to_start:
                console.print(f"  [accent]{spec.name}[/]")
            console.print()
            if not ui.confirm_action("Proceed to start?", default=True):
                console.print("[warn]Start cancelled by user[/]")
                raise typer.Exit(code=0)

        if specs_for_download:
            # Check for images that need to be downloaded and confirm with user
            if not yes:
                if not _pull._confirm_image_downloads(specs_for_download):
                    console.print("[warn]Download cancelled by user[/]")
                    raise typer.Exit(code=0)

            # Pull images with live progress so long pulls don't feel like a hang.
            _pull._pull_images_with_progress(
                specs_for_download, max_concurrent=max_concurrent_pulls, verbose=verbose
            )
        elif verbose:
            console.print("[info]Images already present; skipping pulls[/]")

        _launch.perform_start(
            specs_to_start,
            cli_config=cli_config,
            verbose=verbose,
            wait=wait,
            force_cpu=force_cpu,
            yes=yes,
            max_concurrent_pulls=max_concurrent_pulls,
            custom_nodes_list=custom_nodes_list,
            manager=manager,
            gpu_available=gpu_available,
            already_running=already_running,
        )

    return {"start": start}
