"""Free AI providers for Pappu — one chat interface, fallback routing.

Eight free providers, no card needed anywhere (verified Nov-Dec 2026).
Gemini keeps its native SDK path (agent.py); every other provider
speaks the OpenAI-compatible /chat/completions API, except Cloudflare
Workers AI, which has its own small REST call.

NOT here on purpose: OpenAI and Claude (no free tier), Cerebras
(trial only, needs a card), GitHub Models (retired July 2026).

Keys are NEVER stored here and NEVER logged. The caller supplies keys
(from env vars in the single-user build, from the user's own encrypted
key store in the multi-user build) and this module only uses them for
the request in hand. No live model test is possible in this VM — real
keys live only on the owner's laptop / in users' Settings.

Stdlib only (urllib) — no new dependency.
"""

import json
import os
import time
import urllib.error
import urllib.request

# Browser-like user-agent: Groq sits behind Cloudflare, which blocks
# the default Python user-agent (error 1010). It is harmless elsewhere.
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/120.0 Safari/537.36")

# Fast failover: never hang on one slow provider. Every provider call
# gets 8 seconds to answer; on timeout the chain instantly tries the
# next provider. Groq's first token is normally under a second, so 8s
# is generous for a healthy provider and a hard stop for a stuck one.
FAST_TIMEOUT_S = 8

# Provider health cache: a (provider, model) that just failed is
# skipped for the next minute, so a bad key or a down provider is
# not retried on every single message. Failures are tracked per
# MODEL because free-tier rate limits are per model — a 429 on
# Groq 20b says nothing about Groq 120b on the same key. Health is
# also tracked per SCOPE: the single-user build uses one global
# scope; the multi-user build passes each user's id as the scope,
# so one user's bad key (or a failure on their account) never
# changes another user's routing. A cooldown never spends or reads
# anyone's key — it only skips.
COOLDOWN_SECONDS = 60
_FAILED_AT: dict = {}


def _cool_key(provider_id: str, scope=None, model=None):
    return (scope, provider_id, model)


def note_failure(provider_id: str, scope=None, model=None) -> None:
    """Mark a (provider, model) as just-failed (skip it briefly, for
    `scope` only — a user id in the multi-user build, None = the
    global scope). `model=None` records the provider's default-model
    entry."""
    _FAILED_AT[_cool_key(provider_id, scope, model)] = time.monotonic()


def is_cooling_down(provider_id: str, scope=None, model=None) -> bool:
    """True when the (provider, model) failed within the last minute
    (for `scope` only). With model=None, True when ANY model of the
    provider is cooling down."""
    now = time.monotonic()
    if model is not None:
        key = _cool_key(provider_id, scope, model)
        at = _FAILED_AT.get(key)
        if at is None:
            return False
        if now - at >= COOLDOWN_SECONDS:
            _FAILED_AT.pop(key, None)
            return False
        return True
    for k, at in list(_FAILED_AT.items()):
        if k[0] == scope and k[1] == provider_id:
            if now - at < COOLDOWN_SECONDS:
                return True
            _FAILED_AT.pop(k, None)
    return False


def clear_cooldown(provider_id: str = None, scope=None,
                   model=None) -> None:
    """Forget failures (tests / a key just fixed). No args clears
    everything; a scope clears only that scope's entries; a provider
    clears all its models in that scope; a model clears just that
    one entry."""
    if provider_id is None and scope is None and model is None:
        _FAILED_AT.clear()
        return
    for k in [k for k in _FAILED_AT
              if (provider_id is None or k[1] == provider_id)
              and k[0] == scope
              and (model is None or k[2] == model)]:
        _FAILED_AT.pop(k, None)


# ---------------------------------------------------------------------------
# Per-user provider status (v30) — the owner admin view's "is this
# user's key working?" signal. Written ONLY when a provider is
# actually used, in THAT user's own data dir (provider_status.json):
# {provider_id: {status: "ok"|"failing", last_used, calls, errors}}.
# The admin view reads this last-known status — it NEVER tests a key
# itself and never spends quota. No key value is ever written here.
# ---------------------------------------------------------------------------
_STATUS_FILE = "provider_status.json"


def _status_path(ctx=None):
    if ctx is not None:
        from pathlib import Path
        return Path(ctx.data_dir) / _STATUS_FILE
    from tools import app_dir
    return app_dir() / _STATUS_FILE


def record_provider_result(provider_id: str, ok: bool, ctx=None):
    """Record one real use of a provider for this user: ok=True when
    it answered, False when it failed. Increments calls (and errors
    on failure) and stamps last_used. Never raises — status recording
    must never break the chat it observes."""
    if not provider_id:
        return
    try:
        from datetime import datetime, timezone
        path = _status_path(ctx)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                data = {}
        except (OSError, ValueError):
            data = {}
        entry = data.get(provider_id) or {}
        entry["status"] = "ok" if ok else "failing"
        entry["last_used"] = datetime.now(timezone.utc).isoformat()
        entry["calls"] = int(entry.get("calls") or 0) + 1
        entry["errors"] = int(entry.get("errors") or 0) + (0 if ok else 1)
        data[provider_id] = entry
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    except Exception:
        pass


def load_provider_status(ctx=None) -> dict:
    """Last-known per-provider status for this user ({} when nothing
    was ever used). A provider absent from this dict is 'not used yet'.
    `ctx` may be a UserContext, or a data-dir path directly."""
    from pathlib import Path
    try:
        if isinstance(ctx, (str, Path)):
            path = Path(ctx) / _STATUS_FILE
        else:
            path = _status_path(ctx)
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}

# ---------------------------------------------------------------------------
# Registry. `env` is the single-user env var name; the multi-user build
# stores the same providers per user (keys.py) and never reads env vars
# for a user's chat. `model` is the default free model; every model can
# be overridden with the env var named in `model_env`.
# ---------------------------------------------------------------------------

PROVIDERS = {
    "gemini": {
        "name": "Gemini",
        "kind": "gemini",  # native google-genai SDK path in agent.py
        "model": os.environ.get("GEMINI_MODEL", "gemini-3.8-flash"),
        "model_env": "GEMINI_MODEL",
        "env": "GEMINI_API_KEY",
        "key_url": "https://aistudio.google.com",
        "free_limit": "Free tier; per-model limits shown in AI Studio",
        "best_for": "Best understanding (Telugu/Tanglish), tools, vision",
        # Hardest reasoning goes to 2.5 Pro (free tier, tight limits);
        # code and general chat use the fast Flash default above.
        "reasoning_model": "gemini-2.5-pro",
        "code_model": "gemini-3.8-flash",
    },
    "groq": {
        "name": "Groq",
        "kind": "openai",
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "model": os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b"),
        "model_env": "GROQ_MODEL",
        "env": "GROQ_API_KEY",
        "key_url": "https://console.groq.com/keys",
        "free_limit": "30 req/min, 1,000 req/day, 200K tokens/day",
        "best_for": "Fastest casual chat",
        "reasoning_model": "qwen/qwen3-32b",
        "code_model": "openai/gpt-oss-120b",
    },
    "openrouter": {
        "name": "OpenRouter",
        "kind": "openai",
        "url": "https://openrouter.ai/api/v1/chat/completions",
        # Free model; the :free roster changes often — if this model
        # stops being served, set OPENROUTER_MODEL to another :free one
        # (see https://openrouter.ai/models?max_price=0).
        "model": os.environ.get("OPENROUTER_MODEL",
                                "google/gemma-4-31b-it:free"),
        "model_env": "OPENROUTER_MODEL",
        "env": "OPENROUTER_API_KEY",
        "key_url": "https://openrouter.ai/keys",
        "free_limit": "20 req/min, 50 req/day (1,000/day after $10 "
                      "credits bought once)",
        "best_for": "Many free models behind one key",
        "reasoning_model": "deepseek/deepseek-r1:free",
        "code_model": "deepseek/deepseek-r1:free",
    },
    "nvidia": {
        "name": "NVIDIA NIM",
        "kind": "openai",
        "url": "https://integrate.api.nvidia.com/v1/chat/completions",
        "model": os.environ.get("NVIDIA_MODEL",
                                "nvidia/nemotron-3-ultra-550b-a55b"),
        "model_env": "NVIDIA_MODEL",
        "env": "NVIDIA_API_KEY",
        "key_url": "https://build.nvidia.com",
        "free_limit": "Free, rate-limited (limits shown in console)",
        "best_for": "Big open models (Llama, Kimi, DeepSeek, Nemotron)",
        "reasoning_model": "deepseek-ai/deepseek-r1",
        "code_model": "nvidia/nemotron-3-ultra-550b-a55b",
    },
    "mistral": {
        "name": "Mistral",
        "kind": "openai",
        "url": "https://api.mistral.ai/v1/chat/completions",
        "model": os.environ.get("MISTRAL_MODEL", "mistral-small-latest"),
        "model_env": "MISTRAL_MODEL",
        "env": "MISTRAL_API_KEY",
        "key_url": "https://console.mistral.ai/api-keys",
        "free_limit": "Free mode / trial credits (see console)",
        "best_for": "EU models, code",
        "reasoning_model": "mistral-small-latest",
        "code_model": "codestral-latest",
    },
    "sambanova": {
        "name": "SambaNova",
        "kind": "openai",
        "url": "https://api.sambanova.ai/v1/chat/completions",
        "model": os.environ.get("SAMBANOVA_MODEL", "DeepSeek-V3.1"),
        "model_env": "SAMBANOVA_MODEL",
        "env": "SAMBANOVA_API_KEY",
        "key_url": "https://cloud.sambanova.ai/apis",
        "free_limit": "20 req/min, 20 req/day, 200K tokens/day",
        "best_for": "DeepSeek + Llama free",
        "reasoning_model": "DeepSeek-R1",
        "code_model": "DeepSeek-V3.1",
    },
    "huggingface": {
        "name": "Hugging Face",
        "kind": "openai",
        "url": "https://router.huggingface.co/v1/chat/completions",
        "model": os.environ.get("HF_MODEL",
                                "meta-llama/Llama-3.1-8B-Instruct"),
        "model_env": "HF_MODEL",
        "env": "HF_TOKEN",
        "key_url": "https://huggingface.co/settings/tokens",
        "free_limit": "$0.10/month free credit — nearly useless, "
                      "testing only",
        "best_for": "Testing only — do not rely on it",
        "reasoning_model": "deepseek-ai/DeepSeek-R1",
        "code_model": "Qwen/Qwen2.5-Coder-32B-Instruct",
    },
    "cloudflare": {
        "name": "Cloudflare Workers AI",
        "kind": "cloudflare",
        # Needs BOTH an API token and the account ID (the account ID
        # is not a secret, it just identifies which account to bill
        # the free Neurons to). Stored together in Settings.
        "url_template": ("https://api.cloudflare.com/client/v4/"
                         "accounts/{account_id}/ai/run/{model}"),
        "model": os.environ.get("CLOUDFLARE_MODEL",
                                "@cf/meta/llama-3.1-8b-instruct"),
        "model_env": "CLOUDFLARE_MODEL",
        "env": "CLOUDFLARE_API_TOKEN",
        "env_account": "CLOUDFLARE_ACCOUNT_ID",
        "key_url": "https://dash.cloudflare.com",
        "free_limit": "10,000 Neurons/day (resets 00:00 UTC)",
        "best_for": "Serverless; prompts are not used for training",
        "reasoning_model": "@cf/deepseek-ai/deepseek-r1-distill-qwen-32b",
        "code_model": "@cf/qwen/qwen2.5-coder-32b-instruct",
    },
}

# BEST FREE DEFAULTS (chosen — "whatever is best for free and works
# fast, do that"): FAST = Groq openai/gpt-oss-20b (fastest free
# inference, short chat); SMART = Gemini 2.5 Pro free tier (strongest
# free frontier model — reasoning, Telugu/Tanglish understanding,
# hard tasks; the reasoning chain in agent.py tries it FIRST).
# Fallbacks: fast -> Groq 120b -> NVIDIA Nemotron 3 Ultra -> OpenRouter
# :free -> the rest -> Gemini Flash; smart -> DeepSeek R1 -> Qwen3
# -> Nemotron 3 Ultra -> Kimi K2 -> Gemini Flash. All 8 providers stay
# available as options/fallbacks; only the defaults are fixed.
# Paid frontier models (GPT-5, Claude Opus, etc.) are NOT free and
# are NOT included anywhere in this agent.
#
# Task-aware routing orders (best free model first). Gemini is the
# last resort in the fast chain and the FIRST step of the smart
# chain, reached through agent.py's Gemini fast stream — 2.5 Pro for
# the hardest reasoning, Flash for code/general chat — so it is NOT
# listed in these OpenAI-compatible / Cloudflare lists.
REASONING_ORDER = [
    ("openrouter", "deepseek/deepseek-r1:free"),
    ("nvidia", "deepseek-ai/deepseek-r1"),
    ("groq", "qwen/qwen3-32b"),
    # Qwen3-235B on OpenRouter :free — the :free roster changes
    # often; if it stops being served the chain falls through to
    # the next model (see https://openrouter.ai/models?max_price=0).
    ("openrouter", "qwen/qwen3-235b-a22b:free"),
    ("groq", "llama-3.3-70b-versatile"),
    ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"),
    ("nvidia", "moonshotai/kimi-k2-instruct"),
    ("groq", "moonshotai/kimi-k2-instruct"),
    ("sambanova", "DeepSeek-R1"),
    ("mistral", "mistral-small-latest"),
    ("huggingface", "deepseek-ai/DeepSeek-R1"),
    ("cloudflare", "@cf/deepseek-ai/deepseek-r1-distill-qwen-32b"),
]
CODE_ORDER = [
    ("mistral", "codestral-latest"),
    ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"),
    ("groq", "openai/gpt-oss-120b"),
    ("openrouter", "deepseek/deepseek-r1:free"),
    ("sambanova", "DeepSeek-V3.1"),
    ("huggingface", "Qwen/Qwen2.5-Coder-32B-Instruct"),
    ("cloudflare", "@cf/qwen/qwen2.5-coder-32b-instruct"),
]

# Fast-chat order: fastest / most generous free tier first. Gemini is
# NOT in this list — it is the understanding king, so the chat paths
# try it first (or last, as the final fallback) instead.
FAST_ORDER = ["groq", "openrouter", "nvidia", "mistral", "sambanova",
              "huggingface", "cloudflare"]

# DEFAULT FAST CHAIN (best free + fastest): Groq 20b first, then
# Groq 120b, NVIDIA Nemotron 3 Ultra, OpenRouter :free, then the rest.
# `model=None` means the provider's default free model. Gemini Flash
# is the final fallback (agent.py). Two Groq entries on purpose:
# 20b is the fastest; 120b is the bigger brain on the same key.
FAST_CHAIN_ORDER = [
    ("groq", "openai/gpt-oss-20b"),
    ("groq", "openai/gpt-oss-120b"),
    ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"),
    ("openrouter", None),
    ("mistral", None),
    ("sambanova", None),
    ("huggingface", None),
    ("cloudflare", None),
]

# Keys dict shape (see keys_from_env / agent.get_provider_keys):
#   {"gemini": key, "groq": key, ..., "huggingface": key,
#    "cloudflare_token": token, "cloudflare_account_id": account id}
KEY_FIELDS = ("gemini", "groq", "openrouter", "nvidia", "mistral",
              "sambanova", "huggingface", "cloudflare_token",
              "cloudflare_account_id")


class ProviderError(Exception):
    """A provider call failed. `status` is the HTTP status (or 0 for
    a network error); `provider` names the provider that failed."""

    def __init__(self, provider, message, status=0):
        super().__init__(message)
        self.provider = provider
        self.status = status


def get_provider(provider_id: str) -> dict:
    """Registry entry for one provider id, or None when unknown."""
    return PROVIDERS.get(provider_id)


def list_providers():
    """All providers as plain dicts (safe for docs/UI — no keys)."""
    out = []
    for pid, info in PROVIDERS.items():
        out.append({"id": pid, "name": info["name"], "kind": info["kind"],
                    "model": info["model"], "key_url": info["key_url"],
                    "free_limit": info["free_limit"],
                    "best_for": info["best_for"],
                    "reasoning_model": info.get("reasoning_model", ""),
                    "code_model": info.get("code_model", "")})
    return out


def keys_from_env() -> dict:
    """Provider keys from environment variables (single-user build,
    and the multi-user CLI). Missing keys come back as ""."""
    keys = {}
    for pid, info in PROVIDERS.items():
        if info["kind"] == "cloudflare":
            keys["cloudflare_token"] = os.environ.get(
                info["env"], "").strip()
            keys["cloudflare_account_id"] = os.environ.get(
                info["env_account"], "").strip()
        else:
            keys[pid] = os.environ.get(info["env"], "").strip()
    return keys


def available_fast_providers(keys: dict):
    """Fast-path provider ids, in speed order, that have what they
    need. Cloudflare needs both a token and an account ID."""
    out = []
    for pid in FAST_ORDER:
        if pid == "cloudflare":
            if keys.get("cloudflare_token") \
                    and keys.get("cloudflare_account_id"):
                out.append(pid)
        elif keys.get(pid):
            out.append(pid)
    return out


def _is_placeholder(key: str) -> bool:
    return (key or "").strip().lower().startswith(
        ("test", "dummy", "placeholder", "your_"))


def _clean_key(key: str) -> str:
    """Clean a pasted key before use (v36.3).

    Users often paste the whole 'Bearer sk-or-v1-...' string from a
    docs example, or the key with quotes / spaces around it. The
    Authorization header then becomes 'Bearer Bearer ...' and
    OpenRouter answers 401 'Missing Authentication header' — the
    header IS sent, but the token is malformed, so OpenRouter treats
    it as absent. Verified 7 Dec 2026 against the live OpenRouter
    API: a well-formed dummy key gives 'User not found.', a
    double-Bearer or a key without the sk-or- prefix gives 'Missing
    Authentication header', and no header at all gives 'No cookie
    auth credentials found'. Stripping the prefix here also fixes
    keys that were already saved with it, without the user
    re-pasting anything. No real provider key starts with the
    literal word 'Bearer', so this is safe for every provider.
    (keys.py has the same rule at save time; this copy covers keys
    already stored.)
    """
    key = (key or "").strip().strip("\"'").strip()
    while key.lower().startswith("bearer "):
        key = key[7:].strip().strip("\"'").strip()
    if key.lower() == "bearer":
        # Just the word "Bearer" on its own is not a key.
        key = ""
    return key


def require_key(provider_id: str, keys: dict) -> str:
    """The key for one provider, or raise ProviderError with a
    friendly 'get a free key here' message. Never returns a key to a
    caller that would log it — the message holds only the key URL."""
    info = PROVIDERS[provider_id]
    if provider_id == "cloudflare":
        token = (keys.get("cloudflare_token") or "").strip()
        account = (keys.get("cloudflare_account_id") or "").strip()
        if not token or not account:
            raise ProviderError(
                provider_id,
                "No Cloudflare API token + account ID saved yet. "
                "Both are free at https://dash.cloudflare.com — "
                "create an API token, copy your account ID from the "
                "dashboard URL, and save both in Settings.")
        if _is_placeholder(token):
            raise ProviderError(
                provider_id,
                "The saved Cloudflare token looks like a placeholder, "
                "not a real token.")
        return token
    key = _clean_key(keys.get(provider_id))
    if not key:
        raise ProviderError(
            provider_id,
            f"No {info['name']} key saved yet. Get a free key at "
            f"{info['key_url']} (free, no card needed) and save it.")
    if _is_placeholder(key):
        raise ProviderError(
            provider_id,
            f"The saved {info['name']} key looks like a placeholder, "
            f"not a real key. Get a free key at {info['key_url']}.")
    if provider_id == "openrouter" and not key.startswith("sk-or-v1-"):
        # v36.3: OpenRouter answers a malformed token with 401
        # 'Missing Authentication header', which reads like the app
        # forgot the header — it didn't. Catch it here, before a
        # doomed request, and say plainly what is wrong.
        raise ProviderError(
            provider_id,
            "The saved OpenRouter key doesn't look like an OpenRouter "
            "key — it should start with 'sk-or-v1-'. Re-paste just "
            "the key in Settings (without the word 'Bearer' in front "
            "of it). Get a free one at https://openrouter.ai/keys.")
    return key


def _headers(key: str, provider_id: str) -> dict:
    h = {"Content-Type": "application/json",
         "Authorization": f"Bearer {key}",
         "User-Agent": USER_AGENT}
    if provider_id == "openrouter":
        # OpenRouter asks callers to identify their app.
        h["HTTP-Referer"] = "https://pappu.local"
        h["X-Title"] = "Pappu"
    return h


def openai_chat_stream(provider_id: str, messages, key: str,
                       model: str = None, timeout: int = FAST_TIMEOUT_S):
    """Stream a reply from any OpenAI-compatible free provider.

    Yields text chunks as they arrive (SSE `data:` lines). Raises
    ProviderError on HTTP/network failure or an empty reply — never
    a raw traceback, never the key in the message.
    """
    info = PROVIDERS[provider_id]
    model = model or info["model"]
    payload = json.dumps({
        "model": model,
        "messages": list(messages),
        "temperature": 0.7,
        "stream": True,
    }).encode()
    req = urllib.request.Request(
        info["url"], data=payload,
        headers=_headers(key, provider_id), method="POST")
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        raise ProviderError(
            provider_id,
            f"{info['name']} call failed ({e.code}). "
            f"Check the key / free-tier limit. Detail: {detail}",
            status=e.code)
    except Exception as e:
        raise ProviderError(
            provider_id, f"{info['name']} call failed: {e}")
    total = 0
    try:
        for raw in resp:
            line = raw.decode(errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                delta = json.loads(data)["choices"][0]["delta"]
            except Exception:
                continue
            t = delta.get("content") or ""
            if t:
                total += len(t)
                yield t
    finally:
        try:
            resp.close()
        except Exception:
            pass
    if total == 0:
        raise ProviderError(
            provider_id, f"{info['name']} gave no reply.")


def cloudflare_chat(provider_id: str, messages, token: str,
                    account_id: str, model: str = None,
                    timeout: int = FAST_TIMEOUT_S) -> str:
    """One reply from Cloudflare Workers AI (non-streaming REST).

    Returns the reply text. Raises ProviderError on failure."""
    info = PROVIDERS[provider_id]
    model = model or info["model"]
    url = info["url_template"].format(account_id=account_id,
                                      model=model)
    payload = json.dumps({"messages": list(messages)}).encode()
    req = urllib.request.Request(
        url, data=payload,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {token}",
                 "User-Agent": USER_AGENT},
        method="POST")
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
        body = json.loads(resp.read().decode(errors="replace"))
        resp.close()
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        raise ProviderError(
            provider_id,
            f"Cloudflare call failed ({e.code}). Check the token / "
            f"account ID. Detail: {detail}",
            status=e.code)
    except Exception as e:
        raise ProviderError(provider_id, f"Cloudflare call failed: {e}")
    if not body.get("success", True):
        errors = body.get("errors") or []
        detail = "; ".join(str(er.get("message", er)) for er in errors)[:300]
        raise ProviderError(
            provider_id, f"Cloudflare call failed. {detail}")
    result = body.get("result") or {}
    text = (result.get("response") or "").strip()
    if not text:
        raise ProviderError(provider_id, "Cloudflare gave no reply.")
    return text
