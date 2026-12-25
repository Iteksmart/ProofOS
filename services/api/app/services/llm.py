"""Generic OpenAI-compatible LLM client + provider factory.

ProofOS's AI copilot can talk to any gateway that exposes OpenAI-style
`POST {base}/chat/completions` and `GET {base}/models`:

- **OmniRoute** (https://github.com/cheaper-inference/OmniRoute) — a local/free
  AI gateway; base URL is `OMNIROUTE_URL` (root), endpoint under `/v1`.
- **OpenRouter** (https://openrouter.ai) — a hosted OpenAI-compatible API with
  free-tier models (the `:free` suffix); base URL already includes `/api/v1`.

Selected by `AI_PROVIDER` (heuristic | omniroute | openrouter). When no backend
is configured or a call fails, `app/services/ai.py` falls back to the
deterministic heuristic engine.
"""
from __future__ import annotations

import httpx

from app.core.config import get_settings

settings = get_settings()

SYSTEM_PROMPT = (
    "You are the ProofOS AI copilot for an RMM / IT-operations platform. "
    "Answer concisely and only from the provided live state. Never invent devices, "
    "tickets, or metrics that are not present in the context. Propose actions but "
    "always require human approval before any change is applied."
)


class AiUnavailable(RuntimeError):
    """The chosen model did not answer. Callers use their rule-based answer, or say the AI is unavailable."""


class OpenAICompatClient:
    """Thin OpenAI-compatible chat client (OmniRoute, OpenRouter, and similar)."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        model: str = "auto",
        provider: str = "",
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
        extra_headers: dict | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")  # full API base (already includes version path)
        self.api_key = api_key or ""
        self.model = model or "auto"
        self.provider = provider
        self.timeout = timeout
        self._transport = transport
        self.extra_headers = extra_headers or {}

    def is_configured(self) -> bool:
        # the bridge authenticates to NVIDIA itself, so it needs no key from us
        return bool(self.base_url) and (bool(self.api_key) or self.provider == "bridge")

    # which backend REALLY answered the last chat (bridge only: it can answer with other models when that is allowed)
    last_backend: str | None = None

    def identity(self) -> dict:
        """engine/model labels for API answers - truthful about fallbacks."""
        if self.provider == "bridge":
            if self.last_backend == "nvidia":
                return {"engine": "nemotron-via-bridge", "model": self.model}
            return {"engine": f"bridge-fallback-{self.last_backend or 'unknown'}", "model": "unknown (the bridge used a fallback model, not Nemotron)"}
        return {"engine": self.provider, "model": self.model}

    def _no_stand_in(self) -> bool:
        return self.provider == "bridge" and not settings.ai_bridge_allow_fallback

    def _check_backend(self, data: dict) -> None:
        """The bridge is asked not to use a stand-in model; an answer from one is refused as well, in case it did."""
        if self.provider != "bridge":
            return
        self.last_backend = (data.get("x_bridge") or {}).get("backend")
        if self._no_stand_in() and self.last_backend != "nvidia":
            raise AiUnavailable("Nemotron did not answer, and other models are not allowed to see workspace data")

    def _bridge_options(self) -> dict:
        """What only the bridge understands. The deadline makes it stop just before this client gives up, so it never
        holds a slot for an answer nobody reads, and its reason for failing still arrives."""
        if self.provider != "bridge":
            return {}
        return {"deadline_seconds": max(self.timeout - 5, 5), **({"no_fallback": True} if self._no_stand_in() else {})}

    def _raise_for_status(self, r: httpx.Response) -> None:
        """The bridge says why it refused (busy, too long, NVIDIA down); pass that on instead of a bare status code."""
        if self.provider == "bridge" and r.status_code >= 400:
            r.read()
            try:
                reason = str(r.json()["error"]["message"])[:300]
            except (ValueError, KeyError, TypeError):
                reason = f"the AI bridge returned HTTP {r.status_code}"
            raise AiUnavailable(reason)
        r.raise_for_status()

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        h.update(self.extra_headers)
        return h

    def chat(self, messages: list[dict], model: str | None = None, max_tokens: int | None = None) -> str:
        """Send a chat request and return the assistant's text. Raises on failure."""
        payload = {
            "model": model or self.model,
            # Nemotron reasons aloud unless told not to; that text used up the budget and leaked into answers.
            "messages": [{"role": "system", "content": ("detailed thinking off\n" if "nemotron" in (model or self.model).lower() else "") + SYSTEM_PROMPT}, *messages],
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        payload.update(self._bridge_options())
        with httpx.Client(transport=self._transport, timeout=self.timeout) as client:
            r = client.post(f"{self.base_url}/chat/completions", headers=self._headers(), json=payload)
            self._raise_for_status(r)
            data = r.json()
        self._check_backend(data)
        return data["choices"][0]["message"]["content"].strip()

    def chat_stream(self, messages: list[dict], model: str | None = None, max_tokens: int | None = None):
        """Yield the answer as it is generated (OpenAI-style server-sent events). Raises on failure."""
        import json as _json

        payload = {
            "model": model or self.model, "stream": True,
            "messages": [{"role": "system", "content": ("detailed thinking off\n" if "nemotron" in (model or self.model).lower() else "") + SYSTEM_PROMPT}, *messages],
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        payload.update(self._bridge_options())
        with httpx.Client(transport=self._transport, timeout=self.timeout) as client:
            with client.stream("POST", f"{self.base_url}/chat/completions", headers=self._headers(), json=payload) as r:
                self._raise_for_status(r)
                if "text/event-stream" not in r.headers.get("content-type", ""):
                    # The gateway ignored "stream": answer arrives whole.
                    data = _json.loads(r.read())
                    self._check_backend(data)
                    yield data["choices"][0]["message"]["content"]
                    return
                for line in r.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == "[DONE]":
                        break
                    try:
                        delta = (_json.loads(chunk).get("choices") or [{}])[0].get("delta", {}).get("content")
                    except ValueError:
                        continue
                    if delta:
                        yield delta

    def models(self) -> list[dict]:
        """List models the gateway can currently route to."""
        with httpx.Client(transport=self._transport, timeout=self.timeout) as client:
            r = client.get(f"{self.base_url}/models", headers=self._headers())
            r.raise_for_status()
            return r.json().get("data", [])


def get_llm_client() -> OpenAICompatClient | None:
    """Return the client for `AI_PROVIDER`, or None when disabled (heuristic)."""
    provider = settings.ai_provider.lower()
    if provider == "bridge":
        return OpenAICompatClient(
            base_url=f"{settings.ai_bridge_url.rstrip('/')}/v1",
            api_key="",
            model=settings.ai_bridge_model,
            provider="bridge",
            timeout=90.0,
        )
    if provider == "omniroute":
        return OpenAICompatClient(
            base_url=f"{settings.omniroute_url.rstrip('/')}/v1",
            api_key=settings.omniroute_key,
            model=settings.omniroute_model or "auto",
            provider="omniroute",
        )
    if provider == "openrouter":
        return OpenAICompatClient(
            base_url=settings.openrouter_url.rstrip("/"),
            api_key=settings.openrouter_api_key,
            model=settings.openrouter_model,
            provider="openrouter",
            extra_headers={"HTTP-Referer": settings.openrouter_referer, "X-Title": "ProofOS"},
        )
    return None


# ------------------------------------------------------------------ per-workspace providers
# Every provider below offers an OpenAI-compatible chat endpoint, so one client covers them all.
PROVIDERS = {
    "nemotron": {"label": "Nemotron (built in, default)", "base_url": "", "model": "", "needs_key": False},
    "anthropic": {"label": "Claude (Anthropic)", "base_url": "https://api.anthropic.com/v1", "model": "claude-sonnet-5-5", "needs_key": True},
    "openai": {"label": "ChatGPT (OpenAI)", "base_url": "https://api.openai.com/v1", "model": "", "needs_key": True},
    "gemini": {"label": "Gemini (Google)", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "", "needs_key": True},
    "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "needs_key": True},
    "mistral": {"label": "Mistral", "base_url": "https://api.mistral.ai/v1", "model": "", "needs_key": True},
    "groq": {"label": "Groq", "base_url": "https://api.groq.com/openai/v1", "model": "", "needs_key": True},
    "openrouter": {"label": "OpenRouter (many models)", "base_url": "https://openrouter.ai/api/v1", "model": "", "needs_key": True},
    "custom": {"label": "Other OpenAI-compatible endpoint (HTTPS)", "base_url": "", "model": "", "needs_key": True},
}


def client_for(provider: str, model: str, base_url: str, api_key: str) -> OpenAICompatClient:
    spec = PROVIDERS[provider]
    return OpenAICompatClient(base_url=(base_url or spec["base_url"]).rstrip("/"), api_key=api_key, model=model or spec["model"],
                              provider=provider, timeout=90.0)


def org_client(org_id: int) -> OpenAICompatClient | None:
    """The workspace's own provider, or None to use the platform default (Nemotron)."""
    from app.core import workspace
    from app.core.db import SessionLocal
    from app.models.models import AiProviderSetting
    from app.services import vault

    with SessionLocal() as db:
        workspace.bind(db, org_id)
        s = db.get(AiProviderSetting, org_id)
        if s is None or s.provider == "nemotron" or s.provider not in PROVIDERS or not s.key_enc:
            return None
        return client_for(s.provider, s.model, s.base_url, vault.decrypt(s.key_enc))


_platform_get_llm_client = get_llm_client


def get_llm_client(org_id: int | None = None) -> OpenAICompatClient | None:  # noqa: F811 - wraps the platform default
    """The AI client for a workspace: its own provider if an admin set one, otherwise the platform default."""
    if org_id is not None:
        try:
            c = org_client(org_id)
        except Exception:  # noqa: BLE001 - a broken workspace setting must not break AI for everyone
            c = None
        if c is not None:
            return c
    return _platform_get_llm_client()
