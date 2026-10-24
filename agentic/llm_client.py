"""Minimal synchronous JSON-mode LLM client shared by the offline LLM
roles — the research assistant (``agentic/research_assistant.py``) and
the daily summary (``monitoring/daily_summary.py``).

Separate from ``agentic/reviewer.py``'s async client on purpose: those
roles run from the command line, outside any event loop, and none of
them is on the order path. Same provider settings as the reviewer
(``config.yaml`` ``agent:`` block — an OpenAI-compatible endpoint such as
RouteLLM via ``api_base_url``; key from ``OPENAI_API_KEY``).

Callers depend on the ``JsonLLM`` protocol, not on this class, so tests
pass a fake and nothing in the test suite ever calls a real API.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any, Optional, Protocol


class LLMError(RuntimeError):
    """The model couldn't be reached or didn't return a JSON object."""


def http_client(async_: bool = False, timeout: float = 60.0):
    """An explicit ``httpx`` client for every OpenAI SDK client in this repo.

    Why not the SDK's default transport: this venv has ``pip_system_certs``
    installed, whose ``.pth`` hook replaces ``ssl.SSLContext`` with pip's
    vendored truststore class at interpreter start. The openai 3.x SDK's
    default ``httpx2``/``httpcore2`` transport then recurses forever in
    ``SSLContext.verify_mode`` and every call surfaces as an opaque
    "Connection error." — the LLM reviewer silently fell back to the
    rule engine on every call. Plain ``httpx`` handles the injected
    context fine (verified against the RouteLLM endpoint).
    """
    import httpx

    return httpx.AsyncClient(timeout=timeout) if async_ else httpx.Client(timeout=timeout)


class JsonLLM(Protocol):
    model: str

    def complete_json(self, system: str, user: str, *, max_tokens: int = 2000,
                      temperature: float = 0.2) -> dict[str, Any]:
        ...


@dataclass
class CallStats:
    calls: int = 0
    tokens: int = 0
    last_latency_ms: Optional[int] = None


class OpenAICompatibleClient:
    """Thin wrapper over ``openai.OpenAI`` chat completions in JSON mode."""

    def __init__(self, model: str, api_key: Optional[str] = None, base_url: Optional[str] = None,
                 timeout_seconds: float = 60.0):
        try:
            from openai import OpenAI
        except ImportError as e:  # pragma: no cover - dependency is in pyproject
            raise LLMError("openai package not installed") from e
        key = api_key or os.getenv("OPENAI_API_KEY")
        if not key:
            raise LLMError("no API key (set OPENAI_API_KEY)")
        kwargs: dict[str, Any] = {"api_key": key, "timeout": timeout_seconds,
                                  "http_client": http_client(async_=False, timeout=timeout_seconds)}
        if base_url or os.getenv("OPENAI_API_BASE_URL"):
            kwargs["base_url"] = base_url or os.getenv("OPENAI_API_BASE_URL")
        self._client = OpenAI(**kwargs)
        self.model = model
        self.stats = CallStats()

    def complete_json(self, system: str, user: str, *, max_tokens: int = 2000,
                      temperature: float = 0.2) -> dict[str, Any]:
        started = time.time()
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                temperature=temperature,
                max_tokens=max_tokens,
                response_format={"type": "json_object"},
            )
        except Exception as e:
            raise LLMError(f"LLM call failed: {e}") from e
        self.stats.calls += 1
        self.stats.last_latency_ms = int((time.time() - started) * 1000)
        if response.usage:
            self.stats.tokens += response.usage.total_tokens or 0
        content = response.choices[0].message.content if response.choices else None
        if not content:
            raise LLMError("empty response")
        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            raise LLMError(f"response was not JSON: {e}") from e
        if not isinstance(data, dict):
            raise LLMError("response JSON is not an object")
        return data


def client_from_config(config_path: Optional[str] = None, timeout_seconds: float = 90.0) -> OpenAICompatibleClient:
    """Build the client from ``config.yaml``'s ``agent:`` block. The
    reviewer's 10-30s timeout is sized for the order path; these offline
    roles get a longer one."""
    from pathlib import Path

    from dotenv import load_dotenv

    from orchestrator.config import Config

    load_dotenv(".env")
    cfg = Config.load_from_file(Path(config_path) if config_path else None).agent
    if cfg.llm_provider != "openai":
        raise LLMError(f"llm_provider {cfg.llm_provider!r} not supported by this client (OpenAI-compatible only)")
    return OpenAICompatibleClient(model=cfg.model, base_url=cfg.api_base_url, timeout_seconds=timeout_seconds)
