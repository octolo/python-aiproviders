import builtins
import io
import json

import pytest
from aiproviders.commands.llama import _llama_install_command
from aiproviders.commands.prompt import _answer_text, _prompt_command
from aiproviders.providers.llama import (
    DEFAULT_GGUF_MODELS,
    LlamaProvider,
    _readable_completion,
    huggingface_gguf_url,
)


def test_llama_chat_answers_in_plain_text(monkeypatch):
    provider = LlamaProvider()
    seen = {}

    def fake_complete(messages, **kwargs):
        seen["system"] = messages[0]["content"]
        seen["user"] = messages[1]["content"]
        seen["schema"] = kwargs.get("json_schema")
        return "Je m'appelle Llama.", {
            "input_tokens": 1,
            "output_tokens": 4,
            "total_tokens": 5,
            "total_cost": 0.0,
        }

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    result = provider._chat_completion(
        "chat",
        instruction="tu t'appelles comment",
        output_type="json",
    )

    assert seen["schema"] is None
    assert seen["user"] == "tu t'appelles comment"
    assert "plain text" in seen["system"].lower()
    assert result["content"] == "Je m'appelle Llama."


def test_llama_planner_keeps_json(monkeypatch):
    provider = LlamaProvider()
    seen = {}

    def fake_complete(messages, **kwargs):
        seen["schema"] = kwargs.get("json_schema")
        return '{"intent": "chat", "format": "text", "confidence": 0.9}', None

    monkeypatch.setattr(provider, "_complete_chat", fake_complete)
    result = provider._planner(
        instruction="bonjour",
        intents=["chat"],
        formats=["text", "json"],
    )

    assert result["intent"] == "chat"
    assert seen["schema"]["properties"]["intent"]["enum"] == ["chat"]


def test_readable_completion_drops_reasoning_and_special_tokens():
    raw = "<think>plan</think>\n<|im_start|>Bonjour.<|im_end|>"
    assert _readable_completion(raw) == "Bonjour."


def test_readable_completion_cuts_a_repetition_loop():
    raw = '{"country": "France"' + ", " + '"en_' * 80
    cleaned = _readable_completion(raw)
    assert cleaned.startswith('{"country": "France"')
    assert cleaned.count("en_") < 6


def test_prompt_command_can_skip_planning(monkeypatch, capsys):
    seen = {}

    class Provider:
        name = "llama"
        _usage = {"steps": []}

        def get_service_result(self, service_name):
            return {"content": "2"}

        def response(self, *args, **kwargs):
            return "raw table"

    def fake_prompt(*args, **kwargs):
        seen["instruction"] = args[0]
        seen.update(kwargs)
        return [{"provider": Provider(), "response_time": 0.1}]

    monkeypatch.setattr("aiproviders.commands.prompt.prompt", fake_prompt)
    assert _prompt_command(["--instruction", "1 + 1", "--chat", "--first"]) is True
    assert seen["instruction"] == "1 + 1"
    assert seen["intent"] == "chat"
    assert seen["output_type"] == "text"
    assert "2" in capsys.readouterr().out


def test_prompt_command_rejects_two_actions(capsys):
    assert _prompt_command(["--instruction", "1 + 1", "--chat", "--generate"]) is False
    assert "Conflicting choices" in capsys.readouterr().out


def test_prompt_command_prints_the_answer(monkeypatch, capsys):
    class Provider:
        name = "llama"
        _usage = {"steps": []}

        def get_service_result(self, service_name):
            return {
                "result": {"content": "Bonjour.", "usage": {"total_tokens": 3}},
                "steps": [{"result": {"debug": "hidden"}}],
                "memory": {"history": []},
            }

        def response(self, *args, **kwargs):
            return "raw table"

    monkeypatch.setattr(
        "aiproviders.commands.prompt.prompt",
        lambda *args, **kwargs: [{"provider": Provider(), "response_time": 0.2}],
    )
    assert _prompt_command(["--instruction", "Dis bonjour", "--first"]) is True
    output = capsys.readouterr().out
    assert "Bonjour." in output
    assert "raw table" not in output
    assert "hidden" not in output


def test_answer_text_reads_nested_json():
    payload = {"result": '{"message": "Bonjour."}'}
    assert _answer_text(payload) == "Bonjour."


def test_huggingface_url_accepts_a_gguf_file():
    url = huggingface_gguf_url(
        "org/model-gguf",
        "model-q4.gguf",
    )
    assert url == "https://huggingface.co/org/model-gguf/resolve/main/model-q4.gguf"


def test_huggingface_url_rejects_unsafe_names():
    with pytest.raises(ValueError):
        huggingface_gguf_url("../org/model", "model.gguf")
    with pytest.raises(ValueError):
        huggingface_gguf_url("org/model", "../model.gguf")
    with pytest.raises(ValueError):
        huggingface_gguf_url("org/model", "weights.bin")


def test_download_stores_the_gguf_and_selects_it(monkeypatch, tmp_path):
    provider = LlamaProvider()
    provider.configure({"MODELS_DIR": str(tmp_path), "HF_TOKEN": "secret"})
    captured = {}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request):
        captured["url"] = request.full_url
        captured["authorization"] = request.get_header("Authorization")
        return Response(b"GGUF")

    monkeypatch.setattr(
        "aiproviders.providers.llama.urllib.request.urlopen",
        fake_urlopen,
    )
    path = provider.download("org/model-gguf", "model-q4.gguf")

    assert path.read_bytes() == b"GGUF"
    assert provider._configured_model_path() == str(path)
    assert captured["url"].endswith("/model-q4.gguf")
    assert captured["authorization"] == "Bearer secret"
    assert any(item["id"] == "model-q4.gguf" for item in provider.get_models())


def test_default_catalog_can_be_installed(monkeypatch, tmp_path):
    provider = LlamaProvider()
    provider.configure({"MODELS_DIR": str(tmp_path)})
    urls = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request):
        urls.append(request.full_url)
        return Response(b"GGUF")

    monkeypatch.setattr(
        "aiproviders.providers.llama.urllib.request.urlopen",
        fake_urlopen,
    )
    paths = provider.install()

    assert [item for item in DEFAULT_GGUF_MODELS] == [
        "SmolLM2-135M-Instruct",
        "LFM2-350M",
        "Qwen3-0.6B",
    ]
    assert len(paths) == 3
    assert all(path.read_bytes() == b"GGUF" for path in paths)
    assert "SmolLM2-135M-Instruct-Q4_K_M.gguf" in urls[0]
    assert "LFM2-350M-Q4_K_M.gguf" in urls[1]
    assert "Qwen3-0.6B-Q4_K_M.gguf" in urls[2]
    assert provider.default_model == "SmolLM2-135M-Instruct"

    provider.install("Qwen3-0.6B")
    assert provider.default_model == "Qwen3-0.6B"
    with pytest.raises(ValueError, match="Unknown GGUF model"):
        provider.install("missing")


def test_catalog_config_replaces_the_default(monkeypatch, tmp_path):
    provider = LlamaProvider(
        config={
            "MODELS_DIR": str(tmp_path),
            "DEFAULT_MODEL": "Custom",
            "REVISION": "v2",
            "MODELS": {
                "Custom": {"repo": "org/custom-gguf", "filename": "custom-q8.gguf"},
            },
        }
    )
    urls = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(
        "aiproviders.providers.llama.urllib.request.urlopen",
        lambda request: urls.append(request.full_url) or Response(b"GGUF"),
    )
    paths = provider.install()

    assert list(provider.gguf_models()) == ["Custom"]
    assert paths[0].name == "custom-q8.gguf"
    assert urls[0].endswith("/resolve/v2/custom-q8.gguf")
    assert provider.default_model == "Custom"


def test_llama_install_command_uses_the_llama_provider(monkeypatch, capsys, tmp_path):
    calls = {}

    def fake_install(self, name=None):
        calls["name"] = name
        calls["models_dir"] = str(self.models_dir())
        calls["default_model"] = self._get_config_or_env("DEFAULT_MODEL")
        return [tmp_path / "custom-q8.gguf"]

    monkeypatch.setattr(
        "aiproviders.commands.llama.LlamaProvider.install",
        fake_install,
    )
    ok = _llama_install_command(
        ["--name", "Custom", "--models_dir", str(tmp_path), "--default_model", "Custom"]
    )

    assert ok is True
    assert calls == {
        "name": "Custom",
        "models_dir": str(tmp_path),
        "default_model": "Custom",
    }
    assert "custom-q8.gguf" in capsys.readouterr().out


def test_llama_install_command_reports_an_unknown_model(monkeypatch, capsys):
    def fail_install(self, name=None):
        raise ValueError(f"Unknown GGUF model: {name}")

    monkeypatch.setattr(
        "aiproviders.commands.llama.LlamaProvider.install",
        fail_install,
    )
    assert _llama_install_command(["missing"]) is False
    assert "Unknown GGUF model: missing" in capsys.readouterr().out


def test_load_reuses_a_caller_supplied_engine(tmp_path):
    model = tmp_path / "local.gguf"
    model.write_bytes(b"GGUF")
    engine = object()
    provider = LlamaProvider()

    loaded = provider.load(engine, model_path=model, n_ctx=2048, n_gpu_layers=2)

    assert loaded is engine
    assert provider._int_option("N_CTX", 0) == 2048
    assert provider._engine() is engine


def test_complete_chat_uses_the_configured_engine(tmp_path):
    model = tmp_path / "local.gguf"
    model.write_bytes(b"GGUF")
    provider = LlamaProvider()
    provider.configure({"MODEL_PATH": str(model)})
    calls = {}

    class Engine:
        def create_chat_completion(self, **kwargs):
            calls.update(kwargs)
            return {
                "choices": [
                    {"message": {"content": json.dumps({"intent": "chat"})}}
                ],
                "usage": {
                    "prompt_tokens": 2,
                    "completion_tokens": 1,
                    "total_tokens": 3,
                },
            }

    provider.load(Engine())
    content, usage = provider._complete_chat(
        [{"role": "user", "content": "hi"}],
        json_schema={"type": "object"},
    )

    assert json.loads(content)["intent"] == "chat"
    assert usage["total_tokens"] == 3
    assert calls["response_format"] == {"type": "json_object"}
    assert calls["max_tokens"] == 256
    assert calls["repeat_penalty"] == 1.15


def test_missing_binding_explains_the_separate_install(monkeypatch, tmp_path):
    model = tmp_path / "local.gguf"
    model.write_bytes(b"GGUF")
    provider = LlamaProvider()
    provider.configure({"MODEL_PATH": str(model)})
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "llama_cpp":
            raise ImportError("no module")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(ImportError, match="llama-cpp-python"):
        provider.load()
