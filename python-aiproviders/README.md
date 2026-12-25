# aiproviders

Python library for AI provider management. Provides a unified interface to multiple AI providers using [ProviderKit](https://github.com/hicinformatic/python-providerkit).

## Installation

```bash
pip install aiproviders
```

## Requirements

- Python >= 3.10
- [providerkit](https://github.com/hicinformatic/python-providerkit)
- [clicommands](https://github.com/hicinformatic/python-clicommands)
- [openai](https://github.com/openai/openai-python) (used by the OpenAI, Scaleway, Mistral, Meta, Groq, Grok, and DeepSeek providers)
- [boto3](https://github.com/boto/boto3) (used by the Bedrock provider, installed separately)

## Quick Start

```python
from aiproviders.helpers import get_ai_providers, prompt

# List available providers
providers = get_ai_providers()

# Run prompt task across providers
results = prompt("Your instruction here", first=True)

# Restrict fallback to an explicit allowlist
results = prompt(
    "Your instruction here",
    first=True,
    allowed_providers=["scaleway", "llama"],
)
```

`first=True` retries the next allowed provider only after a recoverable error (missing token, quota, timeout). Programming and input errors are not retried. `AIPROVIDERS_ALLOWED_PROVIDERS` can also set the allowlist; when both are present, the intersection is used. The same allowlist applies to `Agent`, an explicit Router, compare, tools under a run, and Django conversations.

## CLI

```bash
# List commands
aiproviders

# List providers
aiproviders provider --list

# Run prompt with an instruction (plans the action first)
aiproviders prompt --instruction "Your instruction"

# Ask directly, without planning. Same for the other actions.
aiproviders prompt --instruction "1 + 1" --chat

# Choose the action and the answer format explicitly
aiproviders prompt --instruction "1 + 1" --intent chat --output text

# Resolve a business assistant from JSON definitions
aiproviders prompt --instruction "Analyze this contract" --assistant-profile legal_assistant --skill contract_analysis --skill-input ./contract.json

# List models from configured providers
aiproviders models

# Install the default local Llama GGUF models
aiproviders llama_install

# Install one catalog model
aiproviders llama_install --name Qwen3-0.6B
```

## Configuration

Copy [`.env.example`](../.env.example) and fill the providers you use. Set API
keys via environment variables with provider-specific prefixes:

| Provider   | Variable                | Example              |
|------------|-------------------------|----------------------|
| OpenAI     | `OPENAI_API_KEY`        | Your OpenAI API key  |
| Scaleway   | `SCALEWAY_API_SECRET_KEY`    | Your Scaleway key |
| Scaleway   | `SCALEWAY_BASE_URL`     | `https://api.scaleway.ai/v1` (default) |
| Anthropic  | `ANTHROPIC_API_KEY`     | Your Anthropic API key |
| Google     | `GOOGLE_API_KEY`        | Your Google AI API key |
| Mistral    | `MISTRAL_API_KEY`       | Your Mistral API key |
| Mistral    | `MISTRAL_BASE_URL`      | `https://api.mistral.ai/v1` (default) |
| Groq       | `GROQ_API_KEY`          | Your Groq API key |
| Groq       | `GROQ_BASE_URL`         | `https://api.groq.com/openai/v1` (default) |
| Grok       | `GROK_API_KEY`          | Your xAI Grok API key |
| Grok       | `GROK_BASE_URL`         | `https://api.x.ai/v1` (default) |
| DeepSeek   | `DEEPSEEK_API_KEY`      | Your DeepSeek API key |
| DeepSeek   | `DEEPSEEK_BASE_URL`     | `https://api.deepseek.com` (default) |
| Bedrock    | `BEDROCK_API_KEY`       | Your Amazon Bedrock API key |
| Bedrock    | `BEDROCK_REGION`        | `us-east-1` (default) |
| Bedrock    | `BEDROCK_ACCESS_KEY_ID` | AWS access key, if no Bedrock API key |
| Bedrock    | `BEDROCK_SECRET_ACCESS_KEY` | AWS secret key, if no Bedrock API key |
| Meta       | `META_API_KEY`          | Your Meta Llama API key |
| Meta       | `META_BASE_URL`         | `https://api.llama.com/compat/v1` (default) |
| Llama      | `LLAMA_MODEL_PATH`      | Path to a local `.gguf` file |
| Llama      | `LLAMA_MODELS_DIR`      | Download directory (default `~/.cache/aiproviders/gguf`) |
| Llama      | `LLAMA_N_CTX`           | Context size (default `4096`) |
| Llama      | `LLAMA_N_GPU_LAYERS`    | GPU layers (default `0`) |

## Supported Providers

Implemented:

- **OpenAI** – GPT models
- **Scaleway** – Generative APIs (Llama, Mistral, Qwen, etc.)
- **Anthropic** – Claude models
- **Google** – Gemini models
- **Mistral** – Mistral models
- **Groq** – Groq-hosted models
- **Grok** – xAI Grok models
- **DeepSeek** – DeepSeek models
- **AWS Bedrock** – Amazon Bedrock models through the Converse API
- **Meta** – Llama models
- **Llama** – local GGUF files through a separately installed llama.cpp binding

The Bedrock provider does not install boto3. Install it yourself:

```bash
pip install boto3
```

Set `BEDROCK_API_KEY`, or `BEDROCK_ACCESS_KEY_ID` and `BEDROCK_SECRET_ACCESS_KEY`. Standard `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_PROFILE`, and `AWS_BEARER_TOKEN_BEDROCK` are also accepted.

A Bedrock API key is bound to that provider instance through a dedicated boto3 session. Two instances can use different keys in the same process. The provider no longer writes `AWS_BEARER_TOKEN_BEDROCK`. Cached clients are rebuilt when the region or credentials change.

The Llama provider does not install llama.cpp. Install the binding yourself, then point the provider at a GGUF file:

```bash
pip install llama-cpp-python
```

```python
from aiproviders.providers.llama import LlamaProvider

llama = LlamaProvider()
llama.install()  # SmolLM2-135M-Instruct, LFM2-350M, Qwen3-0.6B
llama.load(n_ctx=4096, n_gpu_layers=0)
```

`install("Qwen3-0.6B")` downloads one catalog model. `download(repo, filename)` still accepts any other Hugging Face GGUF file. Replace the catalog with `LLAMA_MODELS` or `configure({"MODELS": {...}})`. Each entry needs `repo` and `filename`, and can set `revision`. `LLAMA_DEFAULT_MODEL` chooses which installed model is selected.

`load(engine=...)` accepts a `llama_cpp.Llama` instance you created yourself. `LLAMA_CHAT_FORMAT`, `LLAMA_N_THREADS`, and `LLAMA_HF_TOKEN` are optional.

The local llama.cpp engine is not reentrant. Calls on one `LlamaProvider` instance are serialized. Use a separate instance, with its own loaded engine, for concurrent local generation.

## Services

Providers implement services such as:

- **prompt** – Agent loop: plan (intent + format) → execute → memory
- **run_llm_provider** – Low-level LLM dispatch (planner, generate, classify, etc.)
- **classify** – Intent classification with labels
- **generate** – Document generation with instruction, conversation, context
- **get_models** – List models from the provider API

`prompt()` keeps the historical dictionary (`result`, `steps`, `memory`, `usage`) and now also returns ordered `traces` for each LLM or tool call.

Concurrent `prompt()` calls on the same provider instance keep independent usage, memory, and traces. A standalone `run_llm_provider()` call still writes usage on the instance. The local llama.cpp engine remains serialized per instance.

Each cloud provider exposes `model_tiers` for `light` / `balanced` / `heavy`. `provider.models` and `get_models()` list discovered models. During the transition, `get_model_tiers()` still reads a legacy `models` dict if `model_tiers` is empty.

Cloud providers report `total_cost: None` when the API does not return a real price. The local Llama provider reports `0.0` because it has no cloud invoice.

Multi-provider routing inside one run is opt-in. `prompt(..., first=True)` still retries the next allowed provider after a recoverable error. To send planner, analysis, and generation to different providers, construct an `Agent` with a `Router` and an explicit allowlist:

```python
from aiproviders.agent import Agent
from aiproviders.contracts import RunRequest
from aiproviders.routing import Route, Router, RoutingPolicy

policy = RoutingPolicy(
    allowed_providers={"scaleway", "openai"},
    routes={
        "planner": Route(provider="scaleway", tier="light"),
        "analyze": Route(provider="openai", tier="heavy"),
        "generate": Route(provider="scaleway", tier="balanced"),
    },
)
result = Agent(
    scaleway,
    router=Router([scaleway, openai], policy),
    policy=policy,
).run(RunRequest(instruction="Analyze then generate"))
```

A provider outside `allowed_providers` is never called. An explicit model is not replaced by a route. A strict `max_cost` budget refuses the next call when the accumulated cost is unknown.

Business roles, skills, and assistant profiles can be loaded from JSON and resolved without calling a provider:

```python
from aiproviders.definitions import FilesystemRegistry, ProfileResolver

registry = FilesystemRegistry()
resolved = ProfileResolver(registry).resolve(
    assistant_profile="legal_assistant",
    skill="contract_analysis",
)
```

See [docs/DEFINITIONS.md](docs/DEFINITIONS.md), [docs/agent.md](docs/agent.md),
[docs/CONVERSATIONS.md](docs/CONVERSATIONS.md), and
[docs/COMPAT_0.6.0.md](docs/COMPAT_0.6.0.md).

## Project Structure

```
python-aiproviders/
├── src/aiproviders/
│   ├── providers/         # AI provider implementations
│   │   ├── actions/       # Action templates (planner, generate, classify...)
│   │   ├── formats/       # Output type configs (json, html, text, xml, csv)
│   │   └── schemas/       # JSON schemas for structured output
│   ├── agent.py           # Agent, planner, executor
│   ├── definitions/       # Role, skill, and profile contracts
│   ├── policy.py          # Effective allowlists and numeric ceilings
│   ├── routing.py         # Router and routing policy
│   ├── skills/            # Skill selection and workflow execution
│   ├── tools.py           # Tool registry
│   ├── commands/         # CLI commands
│   └── helpers.py         # get_ai_providers, prompt, etc.
├── docs/
├── pyproject.toml
└── README.md
```

## Adding a Provider

1. Create `src/aiproviders/providers/your_provider.py`
2. Inherit from `AIProviderBase` (and `OpenAICompatMixin` for OpenAI-compatible APIs)
3. Define `name`, `display_name`, `config_keys`
4. Implement `_run_llm_provider_impl`, or reuse the mixin planner/classify/generate path

## Documentation

- [docs/README.md](docs/README.md) – Documentation index
- [docs/purpose.md](docs/purpose.md) – Project purpose and goals
- [docs/structure.md](docs/structure.md) – Project structure
- [docs/agent.md](docs/agent.md) – Agent architecture (planner, loop, formats, schemas)
- [docs/DEFINITIONS.md](docs/DEFINITIONS.md) – Role, skill, and assistant profile JSON
- [docs/CONVERSATIONS.md](docs/CONVERSATIONS.md) – Django conversation API
- [docs/COMPAT_0.6.0.md](docs/COMPAT_0.6.0.md) – Role, skill, and security notes
- [docs/STABILIZATION.md](docs/STABILIZATION.md) – FIX-01 to FIX-10 status and limits
- [docs/development.md](docs/development.md) – Development guidelines
- [docs/AI.md](docs/AI.md) – AI assistant guidelines

## License

MIT
