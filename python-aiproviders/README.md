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
```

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

# List models from configured providers
aiproviders models

# Install the default local Llama GGUF models
aiproviders llama_install

# Install one catalog model
aiproviders llama_install --name Qwen3-0.6B
```

## Configuration

Set API keys via environment variables with provider-specific prefixes:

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

## Services

Providers implement services such as:

- **prompt** – Agent loop: plan (intent + format) → execute → memory
- **run_llm_provider** – Low-level LLM dispatch (planner, generate, classify, etc.)
- **classify** – Intent classification with labels
- **generate** – Document generation with instruction, conversation, context
- **get_models** – List models from the provider API

## Project Structure

```
python-aiproviders/
├── src/aiproviders/
│   ├── providers/         # AI provider implementations
│   │   ├── actions/       # Action templates (planner, generate, classify...)
│   │   ├── formats/       # Output type configs (json, html, text, xml, csv)
│   │   └── schemas/       # JSON schemas for structured output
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

- [docs/purpose.md](docs/purpose.md) – Project purpose and goals
- [docs/structure.md](docs/structure.md) – Project structure
- [docs/agent.md](docs/agent.md) – Agent architecture (planner, loop, formats, schemas)
- [docs/development.md](docs/development.md) – Development guidelines
- [docs/AI.md](docs/AI.md) – AI assistant guidelines

## License

MIT
