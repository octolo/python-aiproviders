"""Local GGUF provider. llama.cpp is loaded only when a model is used."""

from __future__ import annotations

import json
import re
import threading
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import AIProviderBase
from .chat import StructuredChatMixin
from .http import validate_http_url

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_JSON_ACTIONS = {"planner", "classify", "skill_selector"}
_SPECIAL_TOKEN = re.compile(r"<\|[^|>]+?\|>")
_REPO_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$")
_GGUF_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,180}\.gguf$")
_LOAD_OPTIONS = {
    "model_path": "MODEL_PATH",
    "models_dir": "MODELS_DIR",
    "models": "MODELS",
    "default_model": "DEFAULT_MODEL",
    "revision": "REVISION",
    "n_ctx": "N_CTX",
    "n_gpu_layers": "N_GPU_LAYERS",
    "n_threads": "N_THREADS",
    "max_tokens": "MAX_TOKENS",
    "repeat_penalty": "REPEAT_PENALTY",
    "chat_format": "CHAT_FORMAT",
    "hf_token": "HF_TOKEN",
}
DEFAULT_GGUF_MODELS = {
    "SmolLM2-135M-Instruct": {
        "repo": "bartowski/SmolLM2-135M-Instruct-GGUF",
        "filename": "SmolLM2-135M-Instruct-Q4_K_M.gguf",
    },
    "LFM2-350M": {
        "repo": "LiquidAI/LFM2-350M-GGUF",
        "filename": "LFM2-350M-Q4_K_M.gguf",
    },
    "Qwen3-0.6B": {
        "repo": "unsloth/Qwen3-0.6B-GGUF",
        "filename": "Qwen3-0.6B-Q4_K_M.gguf",
    },
}


class LlamaProvider(StructuredChatMixin, AIProviderBase):
    """Run local GGUF models through a separately installed llama.cpp binding."""

    name = "llama"
    display_name = "Llama"
    description = "Local GGUF models through llama.cpp."
    required_packages = ["llama_cpp"]
    config_keys = [
        "MODEL_PATH",
        "MODELS_DIR",
        "MODELS",
        "DEFAULT_MODEL",
        "REVISION",
        "N_CTX",
        "N_GPU_LAYERS",
        "N_THREADS",
        "MAX_TOKENS",
        "REPEAT_PENALTY",
        "CHAT_FORMAT",
        "HF_TOKEN",
        "MODEL_LIGHT",
        "MODEL_BALANCED",
        "MODEL_HEAVY",
    ]
    config_prefix = "LLAMA"
    supported_formats = ["text"]
    model_tiers = {
        "light": "SmolLM2-135M-Instruct",
        "balanced": "SmolLM2-135M-Instruct",
        "heavy": "Qwen3-0.6B",
    }
    config_defaults = {
        "MODELS_DIR": str(Path.home() / ".cache" / "aiproviders" / "gguf"),
        "MODELS": DEFAULT_GGUF_MODELS,
        "DEFAULT_MODEL": "SmolLM2-135M-Instruct",
        "REVISION": "main",
        "N_CTX": "4096",
        "N_GPU_LAYERS": "0",
        "N_THREADS": "",
        "MAX_TOKENS": "256",
        "REPEAT_PENALTY": "1.15",
        "CHAT_FORMAT": "",
        "HF_TOKEN": "",
    }

    @property
    def available_formats(self) -> list[str]:
        return list(self.supported_formats)

    def capabilities(self) -> frozenset[str]:
        return frozenset({"chat"})

    def context_window_for(self, model_id: str) -> int | None:
        return self._int_option("N_CTX", 4096)

    def max_output_tokens_for(self, model_id: str) -> int | None:
        return self._int_option("MAX_TOKENS", 256)

    def get_model_spec(self, model_id: str | None = None):
        spec = super().get_model_spec(model_id)
        resolved = spec.model_id
        spec.available = (
            self._gguf_available(resolved) or resolved == self.default_model
        )
        spec.price = {
            "version": "local",
            "currency": "USD",
            "input_per_million": 0.0,
            "output_per_million": 0.0,
        }
        return spec

    def models_dir(self) -> Path:
        """Directory where downloaded GGUF files are stored."""
        raw = (
            self._get_config_or_env("MODELS_DIR") or self.config_defaults["MODELS_DIR"]
        )
        return Path(str(raw)).expanduser()

    def gguf_models(self) -> dict[str, dict[str, str]]:
        """Return the configured catalog, falling back to the built-in default."""
        raw = self._get_config_or_env("MODELS")
        if raw is None or raw == "":
            raw = DEFAULT_GGUF_MODELS
        if isinstance(raw, str):
            parsed = json.loads(raw)
        else:
            parsed = raw
        if not isinstance(parsed, dict) or not parsed:
            raise ValueError("MODELS must map a model name to repo and filename")
        revision = str(self._get_config_or_env("REVISION") or "main")
        models: dict[str, dict[str, str]] = {}
        for name, spec in parsed.items():
            if (
                not isinstance(spec, dict)
                or not spec.get("repo")
                or not spec.get("filename")
            ):
                raise ValueError(f"Incomplete GGUF model config: {name}")
            models[str(name)] = {
                "repo": str(spec["repo"]),
                "filename": str(spec["filename"]),
                "revision": str(spec.get("revision") or revision),
            }
        return models

    def install(self, name: str | None = None) -> list[Path]:
        """Download one configured model, or every model when name is omitted."""
        catalog = self.gguf_models()
        names = list(catalog) if name is None else [name]
        unknown = [item for item in names if item not in catalog]
        if unknown:
            known = ", ".join(catalog)
            raise ValueError(f"Unknown GGUF model: {unknown[0]}. Known models: {known}")
        paths = [
            self.download(
                catalog[item]["repo"],
                catalog[item]["filename"],
                revision=catalog[item]["revision"],
                select=False,
            )
            for item in names
        ]
        if name or not self._configured_model_path():
            selected = name or str(self._get_config_or_env("DEFAULT_MODEL") or "")
            index = names.index(selected) if selected in names else 0
            self.configure({"MODEL_PATH": str(paths[index])})
            self._drop_engine()
        return paths

    def download(
        self,
        repo: str,
        filename: str,
        *,
        revision: str = "main",
        select: bool = True,
    ) -> Path:
        """Download one GGUF file from Hugging Face and select it."""
        url = huggingface_gguf_url(repo, filename, revision=revision)
        destination = self.models_dir() / filename
        headers = {"user-agent": "aiproviders"}
        token = str(self._get_config_or_env("HF_TOKEN") or "")
        if token:
            headers["authorization"] = f"Bearer {token}"
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(".gguf.part")
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request) as response:  # nosec B310
                with temporary.open("wb") as handle:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        handle.write(chunk)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise
        temporary.replace(destination)
        if select:
            self.configure({"MODEL_PATH": str(destination)})
            self._drop_engine()
        return destination

    def load(self, engine: Any = None, **options: Any) -> Any:
        """Configure a GGUF model and create the llama.cpp engine.

        Pass ``engine`` to reuse a ``llama_cpp.Llama`` instance you created.
        """
        config = {}
        for key, value in options.items():
            mapped = _LOAD_OPTIONS.get(key)
            if mapped is None:
                raise TypeError(f"Unknown Llama option: {key}")
            if mapped == "MODELS" and not isinstance(value, str):
                config[mapped] = value
            else:
                config[mapped] = "" if value is None else str(value)
        if config:
            self.configure(config)
        if engine is not None:
            self._llama_model = engine
            self._llama_model_path = self._configured_model_path()
            return engine
        self._drop_engine()
        return self._engine()

    def get_models(self, **kwargs: Any) -> list[dict[str, Any]]:
        directory = self.models_dir()
        local = {}
        if directory.is_dir():
            local = {path.name: path for path in directory.glob("*.gguf")}
        configured = self._configured_model_path()
        if configured:
            path = Path(configured)
            if path.is_file():
                local.setdefault(path.name, path)
        models = []
        listed = set()
        for name, spec in self.gguf_models().items():
            filename = spec["filename"]
            path = local.get(filename, directory / filename)
            models.append(self._model_record(name, path, spec))
            listed.add(filename)
        for filename, path in sorted(local.items()):
            if filename in listed:
                continue
            models.append(self._model_record(filename, path))
        self._models_cache = models
        return models

    def _model_record(
        self,
        name: str,
        path: Path,
        spec: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return {
            "id": name,
            "object": "model",
            "owned_by": "llama",
            "created": None,
            "filename": spec["filename"] if spec else path.name,
            "repo": spec["repo"] if spec else "",
            "path": str(path) if path.is_file() else "",
        }

    @property
    def default_model(self) -> str:
        models = self._resolved_models()
        preferred = self._preferred_model(models)
        if preferred:
            return preferred
        configured = str(self._get_config_or_env("DEFAULT_MODEL") or "")
        if configured:
            return configured
        mapped = self.get_model_tiers().get("balanced")
        if mapped:
            return mapped
        return self._default_model_fallback

    def model_for(self, tier: str = "balanced") -> str:
        """Return a GGUF that can actually be loaded for *tier*."""
        resolved = tier if tier in {"light", "balanced", "heavy"} else "balanced"
        override = self._get_config_or_env(f"MODEL_{resolved.upper()}")
        mapped = str(override or self.get_model_tiers().get(resolved) or "")
        if mapped and self._gguf_available(mapped):
            return mapped
        selected = self.default_model
        if selected:
            return selected
        return mapped or super().model_for(tier)

    def _gguf_available(self, name: str) -> bool:
        path = self._gguf_path(name)
        return path is not None and path.is_file()

    def _gguf_path(self, name: str) -> Path | None:
        if not name:
            return None
        raw = Path(name)
        if raw.suffix.lower() == ".gguf" and raw.is_file():
            return raw
        catalog = self.gguf_models()
        spec = catalog.get(name)
        directory = self.models_dir()
        if spec:
            candidate = directory / spec["filename"]
            if candidate.is_file():
                return candidate
        filename = directory / name
        if filename.is_file():
            return filename
        configured = self._configured_model_path()
        if configured:
            path = Path(configured)
            if path.is_file() and (path.name == name or path.stem == name):
                return path
        return None

    def _select_gguf(self, name: str) -> None:
        path = self._gguf_path(name)
        if path is None:
            if self._configured_model_path():
                return
            raise FileNotFoundError(f"GGUF model not found: {name}")
        current = self._configured_model_path()
        if current and Path(current) == path:
            return
        self.configure({"MODEL_PATH": str(path)})
        self._drop_engine()

    def _preferred_model(self, models: list[dict[str, Any]]) -> str:
        configured = self._configured_model_path()
        if not configured:
            return ""
        filename = Path(configured).name
        for item in models:
            if item.get("id") == filename or item.get("filename") == filename:
                return str(item["id"])
        return ""

    def _chat_completion(
        self, name: str, schema_name: str | None = None, **kwargs: Any
    ) -> dict[str, Any]:
        output_type = str(kwargs.get("output_type", "json") or "json")
        if name not in _JSON_ACTIONS and output_type != "text":
            raise ValueError(
                f"Format {output_type} is not supported by llama for {name}. "
                "Use output_type='text'."
            )
        if name not in _JSON_ACTIONS:
            kwargs["output_type"] = "text"
            kwargs.pop("schema", None)
        return super()._chat_completion(name, schema_name=schema_name, **kwargs)

    def _complete_chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_schema: dict[str, Any] | None = None,
        schema_name: str = "Response",
        model: str | None = None,
        max_output_tokens: int | None = None,
    ) -> tuple[str, dict[str, Any] | None]:
        kwargs: dict[str, Any] = {
            "messages": messages,
            "temperature": 0.0,
            "max_tokens": (
                self._int_option("MAX_TOKENS", 256)
                if max_output_tokens is None
                else max_output_tokens
            ),
            "repeat_penalty": self._float_option("REPEAT_PENALTY", 1.15),
        }
        if json_schema:
            kwargs["response_format"] = {"type": "json_object"}
        with self._llama_lock():
            if model:
                self._select_gguf(model)
            response = self._engine().create_chat_completion(**kwargs)
        content = _readable_completion(
            response["choices"][0]["message"].get("content") or ""
        )
        raw_usage = response.get("usage") or {}
        usage = {
            "input_tokens": raw_usage.get("prompt_tokens", 0) or 0,
            "output_tokens": raw_usage.get("completion_tokens", 0) or 0,
            "total_tokens": raw_usage.get("total_tokens", 0) or 0,
            "total_cost": 0.0,
        }
        return content, usage

    def _engine(self) -> Any:
        path = self._model_path()
        cached = getattr(self, "_llama_model", None)
        if cached is not None and getattr(self, "_llama_model_path", None) == str(path):
            return cached
        engine = self._llama_class()(
            model_path=str(path),
            n_ctx=self._int_option("N_CTX", 4096),
            n_gpu_layers=self._int_option("N_GPU_LAYERS", 0),
            **self._optional_engine_kwargs(),
        )
        self._llama_model = engine
        self._llama_model_path = str(path)
        return engine

    def _optional_engine_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"verbose": False}
        threads = str(self._get_config_or_env("N_THREADS") or "")
        if threads:
            kwargs["n_threads"] = int(threads)
        chat_format = str(self._get_config_or_env("CHAT_FORMAT") or "")
        if chat_format:
            kwargs["chat_format"] = chat_format
        return kwargs

    def _llama_class(self) -> Any:
        try:
            from llama_cpp import Llama
        except ImportError as exc:
            raise ImportError(
                "llama.cpp bindings are not installed. "
                "Install them separately with: pip install llama-cpp-python"
            ) from exc
        return Llama

    def _model_path(self) -> Path:
        raw = self._configured_model_path()
        if not raw:
            raise ValueError("Missing MODEL_PATH for provider llama")
        path = Path(raw)
        if path.suffix.lower() != ".gguf":
            raise ValueError(f"MODEL_PATH must be a .gguf file: {path}")
        if not path.is_file():
            raise FileNotFoundError(f"GGUF model not found: {path}")
        return path

    def _configured_model_path(self) -> str | None:
        raw = self._get_config_or_env("MODEL_PATH")
        if raw is None or str(raw).strip() == "":
            return None
        return str(Path(str(raw)).expanduser())

    def _int_option(self, key: str, default: int) -> int:
        raw = self._get_config_or_env(key)
        if raw is None or str(raw).strip() == "":
            return default
        return int(raw)

    def _float_option(self, key: str, default: float) -> float:
        raw = self._get_config_or_env(key)
        if raw is None or str(raw).strip() == "":
            return default
        return float(raw)

    def _llama_lock(self) -> threading.Lock:
        lock = getattr(self, "_engine_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._engine_lock = lock
        return lock

    def _drop_engine(self) -> None:
        self._llama_model = None
        self._llama_model_path = None


def _readable_completion(content: str) -> str:
    """Drop reasoning blocks and chat special tokens from a local completion."""
    text = _THINK_BLOCK.sub("", content)
    lowered = text.lower()
    start = lowered.rfind("<think>")
    if start != -1:
        end = lowered.find("</think>", start)
        if end == -1:
            text = text[:start]
        else:
            text = text[:start] + text[end + len("</think>") :]
    return _collapse_repetition(_SPECIAL_TOKEN.sub("", text)).strip()


def _collapse_repetition(text: str) -> str:
    """Cut a completion that keeps repeating the same short fragment."""
    length = len(text)
    for size in range(1, 41):
        index = 0
        while index + size * 6 <= length:
            unit = text[index : index + size]
            count = 1
            while text[index + count * size : index + (count + 1) * size] == unit:
                count += 1
            if count >= 6:
                return text[: index + size * 2]
            index += 1
    return text


def huggingface_gguf_url(repo: str, filename: str, *, revision: str = "main") -> str:
    """Build a Hugging Face resolve URL for one GGUF file."""
    owner, _, name = repo.partition("/")
    if not _REPO_NAME.match(owner) or not _REPO_NAME.match(name):
        raise ValueError(f"Invalid Hugging Face repository: {repo}")
    if not _GGUF_NAME.match(filename) or "/" in filename or "\\" in filename:
        raise ValueError(f"Invalid GGUF filename: {filename}")
    if not _REPO_NAME.match(revision):
        raise ValueError(f"Invalid Hugging Face revision: {revision}")
    url = (
        "https://huggingface.co/"
        f"{quote(owner)}/{quote(name)}/resolve/{quote(revision)}/{quote(filename)}"
    )
    return validate_http_url(url)
