"""Install local GGUF models for the Llama provider."""

from __future__ import annotations

from typing import Any

from clicommands.commands.args import parse_args_from_config
from clicommands.commands.base import Command

from aiproviders.providers.llama import LlamaProvider

_ARG_CONFIG = {
    "name": {"type": str, "default": ""},
    "models_dir": {"type": str, "default": ""},
    "models": {"type": str, "default": ""},
    "default_model": {"type": str, "default": ""},
    "revision": {"type": str, "default": ""},
    "hf_token": {"type": str, "default": ""},
}
_CONFIG_KEYS = {
    "models_dir": "MODELS_DIR",
    "models": "MODELS",
    "default_model": "DEFAULT_MODEL",
    "revision": "REVISION",
    "hf_token": "HF_TOKEN",
}


def _llama_config(parsed: dict[str, Any]) -> dict[str, Any]:
    return {
        target: parsed.get(source)
        for source, target in _CONFIG_KEYS.items()
        if parsed.get(source)
    }


def _llama_name(parsed: dict[str, Any]) -> str:
    name = str(parsed.get("name") or "")
    if name:
        return name
    positionals = parsed.get("args") or []
    if positionals:
        return str(positionals[0])
    return ""


def _llama_install_command(args: list[str]) -> bool:
    parsed = parse_args_from_config(args, _ARG_CONFIG, prog="llama_install")
    provider = LlamaProvider()
    config = _llama_config(parsed)
    if config:
        provider.configure(config)
    try:
        paths = provider.install(_llama_name(parsed) or None)
    except (OSError, ValueError) as exc:
        print(exc)
        return False
    for path in paths:
        print(path)
    return True


llama_install_command = Command(
    _llama_install_command,
    "Install the local Llama GGUF models",
)
