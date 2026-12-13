"""Opt-in wiring between airpods services.

Every service uses host networking, so connecting one service to another only
means telling the client the backend's ``http://localhost:<host-port>`` URL.
URLs are derived from each backend's configured first host port, so changing a
port in config keeps connected clients working.

Two kinds of wiring exist:

- ``services.open-webui.connect`` (opt-in) seeds Open WebUI connections for the
  listed backends. Open WebUI stores these settings in its database on first
  boot (``PersistentConfig``); later changes must be made in its admin UI.
- ComfyUI's bundled airpods nodes always receive backend URLs for enabled
  Ollama/llama.cpp services, since those variables only set node defaults.

User-provided ``env`` entries always win over injected values, and disabled
backends are never wired.
"""

from __future__ import annotations

from typing import Dict, List

from airpods.configuration.schema import AirpodsConfig, ServiceConfig

# Client service -> backends it knows how to connect to.
SUPPORTED_CONNECTIONS: Dict[str, tuple[str, ...]] = {
    "open-webui": ("ollama", "llamacpp", "comfyui"),
}

# ComfyUI's bundled nodes read these (see plugins/comfyui/.../README.md).
_COMFYUI_NODE_ENV = {
    "ollama": ("AIRPODS_OLLAMA_URL", ""),
    "llamacpp": ("AIRPODS_LLAMACPP_URL", "/v1"),
}


def backend_url(config: AirpodsConfig, name: str) -> str | None:
    """Return ``http://localhost:<port>`` for an enabled service, else None."""
    service = config.services.get(name)
    if service is None or not service.enabled or not service.ports:
        return None
    return f"http://localhost:{service.ports[0].host}"


def connect_targets(name: str, service: ServiceConfig) -> List[str]:
    """Backends a client service asked to be wired to, in order, de-duplicated."""
    targets = list(service.connect)
    if name == "open-webui" and service.auto_configure_ollama:
        targets.insert(0, "ollama")
    seen: set[str] = set()
    return [t for t in targets if not (t in seen or seen.add(t))]


def _llamacpp_api_key(config: AirpodsConfig) -> str:
    service = config.services.get("llamacpp")
    key = (service.command_args or {}).get("api_key") if service else None
    # llama.cpp ignores the key unless --api-key is set, but Open WebUI expects
    # a non-empty value for OpenAI-compatible connections.
    return str(key) if key else "none"


def _open_webui_env(config: AirpodsConfig, targets: List[str]) -> Dict[str, str]:
    env: Dict[str, str] = {}
    for target in targets:
        url = backend_url(config, target)
        if url is None:
            continue
        if target == "ollama":
            env["OLLAMA_BASE_URL"] = url
        elif target == "llamacpp":
            env["ENABLE_OPENAI_API"] = "True"
            env["OPENAI_API_BASE_URL"] = f"{url}/v1"
            env["OPENAI_API_KEY"] = _llamacpp_api_key(config)
        elif target == "comfyui":
            env["ENABLE_IMAGE_GENERATION"] = "True"
            env["IMAGE_GENERATION_ENGINE"] = "comfyui"
            env["COMFYUI_BASE_URL"] = url
    return env


def connection_env(
    name: str, service: ServiceConfig, config: AirpodsConfig
) -> Dict[str, str]:
    """Environment entries that wire ``name`` to its backends."""
    if name == "open-webui":
        return _open_webui_env(config, connect_targets(name, service))
    if name == "comfyui":
        env: Dict[str, str] = {}
        for target, (key, suffix) in _COMFYUI_NODE_ENV.items():
            url = backend_url(config, target)
            if url:
                env[key] = f"{url}{suffix}"
        return env
    return {}
