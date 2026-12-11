"""Model Initialization File

Configures the LLM the example agent and the model-based tests run on (the guard itself needs no model).
Same format as CANAH's models.py, so a model line can be copied between the two.

Default: local Ollama, qwen3:30b-a3b-instruct (no API key, nothing leaves this machine).

═══════════════════════════════════════════════════════════════════════════
  Install the provider's package first:   pip install "asguard[ollama]"   (or anthropic, openai, all)
═══════════════════════════════════════════════════════════════════════════

  Provider              Extra                 Key (environment or .env)
  --------------------  --------------------  ---------------------------
  Ollama (default)      asguard[ollama]       -
  Anthropic             asguard[anthropic]    ANTHROPIC_API_KEY
  OpenAI                asguard[openai]       OPENAI_API_KEY
  OpenAI-compatible     asguard[openai]       OPENAI_COMPATIBLE_API_KEY (vLLM, LM Studio, a gateway)
  Google Gemini         pip install langchain-google-genai   GOOGLE_API_KEY
  Groq                  pip install langchain-groq           GROQ_API_KEY

To swap providers, either
  - set ASGUARD_MODEL="provider:model" (e.g. anthropic:claude-sonnet-5-5, openai:gpt-5.5, ollama:qwen2.5:7b), or
  - comment out the ACTIVE lines below and uncomment another section.
For an OpenAI-compatible server also set ASGUARD_BASE_URL=http://host:port/v1.

Three roles, as in CANAH:
  model          the agent: plans, calls tools, answers
  strong_model   harder steps (here: extracting the request scope)
  fast_model     small jobs

The model must support tool calling. Keep a cap on the reply length: a model that loops keeps writing until
its context is full.
"""

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=Path.cwd() / ".env", override=False)
except ImportError:  # python-dotenv is optional
    pass


def _ollama(name, base_url=None):
    from langchain_ollama import ChatOllama
    kw = {"base_url": base_url} if base_url else {}
    return ChatOllama(model=name, temperature=0, num_ctx=32768, num_predict=4096, keep_alive="24h",
                      reasoning=False, client_kwargs={"timeout": 300}, **kw)


# ═══ ACTIVE: local Ollama ════════════════════════════════════════════════════
# No key, no quota. Ollama must be running with the model pulled:
#   ollama pull qwen3:30b-a3b-instruct-2507-q4_K_M      (~18 GB)
# Another host: OLLAMA_HOST=http://host:11434
DEFAULT = "ollama:qwen3:30b-a3b-instruct-2507-q4_K_M"

# ═══ Anthropic ═══════════════════════════════════════════════════════════════
# Requires ANTHROPIC_API_KEY
# DEFAULT = "anthropic:claude-sonnet-5-5"

# ═══ OpenAI ══════════════════════════════════════════════════════════════════
# Requires OPENAI_API_KEY
# DEFAULT = "openai:gpt-5.5"

# ═══ Other local Ollama models ═══════════════════════════════════════════════
# Small models (7-8B) mis-call tools more often; keep strong_model on a larger one.
# DEFAULT = "ollama:qwen2.5:7b"
# DEFAULT = "ollama:llama3.1:8b-instruct-q4_K_M"

# ═══ OpenAI-compatible servers (vLLM, LM Studio, a gateway) ══════════════════
# DEFAULT = "openai_compatible:<model name>"    and set ASGUARD_BASE_URL


# ═════════════════════════════════════════════════════════════════════════════
# Below: how the rest of ASGuard reads these. No need to edit.
# ═════════════════════════════════════════════════════════════════════════════

PROVIDERS = {
    "ollama": {"package": "langchain_ollama", "key_env": "", "pip": "asguard[ollama]"},
    "anthropic": {"package": "langchain_anthropic", "key_env": "ANTHROPIC_API_KEY", "pip": "asguard[anthropic]"},
    "openai": {"package": "langchain_openai", "key_env": "OPENAI_API_KEY", "pip": "asguard[openai]"},
    "openai_compatible": {"package": "langchain_openai", "key_env": "OPENAI_COMPATIBLE_API_KEY",
                          "pip": "asguard[openai]"},
    "google_genai": {"package": "langchain_google_genai", "key_env": "GOOGLE_API_KEY", "pip": "langchain-google-genai"},
    "groq": {"package": "langchain_groq", "key_env": "GROQ_API_KEY", "pip": "langchain-groq"},
}

_ROLES = ("model", "strong_model", "fast_model")
_ENV = {"model": "ASGUARD_MODEL", "strong_model": "ASGUARD_STRONG_MODEL", "fast_model": "ASGUARD_FAST_MODEL"}
_built = {}


def installed(provider):
    import importlib.util
    spec = PROVIDERS.get(provider) or {}
    return bool(spec) and importlib.util.find_spec(spec["package"]) is not None


def make(spec, base_url=None):
    """A chat model from a "provider:model" string, capped and with a timeout."""
    spec = str(spec).strip()
    if ":" not in spec:
        raise ValueError(f"model {spec!r}: write it as provider:model, e.g. anthropic:claude-sonnet-5-5")
    provider, name = spec.split(":", 1)
    if provider in PROVIDERS and not installed(provider):
        raise ValueError(f"{provider} is not installed: pip install \"{PROVIDERS[provider]['pip']}\"")
    base_url = base_url or os.getenv("ASGUARD_BASE_URL") or None
    if provider == "ollama":
        return _ollama(name, base_url or os.getenv("OLLAMA_HOST"))
    from langchain.chat_models import init_chat_model
    if provider == "openai_compatible":
        if not base_url:
            raise ValueError("an OpenAI-compatible server needs ASGUARD_BASE_URL=http://host:port/v1")
        return init_chat_model(f"openai:{name}", base_url=base_url, temperature=0, max_tokens=4096, timeout=120,
                               max_retries=2, use_responses_api=False,
                               api_key=os.getenv("OPENAI_COMPATIBLE_API_KEY") or "not-needed")
    if provider == "openai":
        return init_chat_model(spec, temperature=0, max_tokens=4096, timeout=120, max_retries=2,
                               use_responses_api=False)
    if provider in ("anthropic", "groq"):
        return init_chat_model(spec, temperature=0, max_tokens=4096, timeout=120, max_retries=2)
    return init_chat_model(spec, temperature=0, timeout=120, max_retries=2)


def get(role="model"):
    """The model for a role: the environment override if set, else DEFAULT."""
    if role not in _ROLES:
        raise ValueError(f"a model role is one of {_ROLES}, not {role!r}")
    if role not in _built:
        spec = os.getenv(_ENV[role]) or os.getenv("ASGUARD_MODEL") or DEFAULT
        _built[role] = make(spec)
    return _built[role]


def describe():
    return {role: os.getenv(_ENV[role]) or os.getenv("ASGUARD_MODEL") or DEFAULT for role in _ROLES}
