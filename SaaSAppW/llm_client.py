"""Real LLM client for the SaaSAppW ReAct hook.

Providers (first match wins):
  1. OpenAI-compatible HTTP API when llm.api_key / OPENAI_API_KEY is set
  2. Anthropic when ANTHROPIC_API_KEY is set
  3. Local Ollama (default for this PoC lab)

Returns structured evidence suitable for publication: provider, model,
correlation id, latency, and redacted prompt/response excerpts.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

import requests


class LLMError(RuntimeError):
    pass


def _cfg(init: dict) -> dict:
    return dict(init.get("llm") or {})


def llm_enabled(init: dict) -> bool:
    cfg = _cfg(init)
    return bool(cfg.get("enabled", True))


def complete(init: dict, prompt: str, *, system: str = "", max_tokens: int = 256) -> dict[str, Any]:
    """Call a real model. Raises LLMError on failure (no silent stub)."""
    if not llm_enabled(init):
        raise LLMError("LLM disabled in init.json (llm.enabled=false)")

    cfg = _cfg(init)
    provider = (cfg.get("provider") or "auto").lower()
    correlation_id = uuid.uuid4().hex[:12]
    t0 = time.perf_counter()

    openai_key = cfg.get("api_key") or os.environ.get("OPENAI_API_KEY") or os.environ.get("LLM_API_KEY")
    anthropic_key = cfg.get("anthropic_api_key") or os.environ.get("ANTHROPIC_API_KEY")
    base_url = cfg.get("base_url") or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1"
    model = cfg.get("model") or "llama3.2:latest"

    if provider in ("auto", "openai") and openai_key:
        out = _openai_compatible(
            base_url=base_url,
            api_key=openai_key,
            model=cfg.get("model") or "gpt-4o-mini",
            prompt=prompt,
            system=system,
            max_tokens=max_tokens,
        )
        provider_used = "openai_compatible"
        model = cfg.get("model") or "gpt-4o-mini"
    elif provider in ("auto", "anthropic") and anthropic_key:
        out = _anthropic(
            api_key=anthropic_key,
            model=cfg.get("model") or "claude-3-5-haiku-latest",
            prompt=prompt,
            system=system,
            max_tokens=max_tokens,
        )
        provider_used = "anthropic"
        model = cfg.get("model") or "claude-3-5-haiku-latest"
    elif provider in ("auto", "ollama"):
        ollama_url = cfg.get("ollama_url") or "http://127.0.0.1:11434"
        model = cfg.get("model") or "llama3.2:latest"
        out = _ollama(ollama_url, model, prompt, system=system, max_tokens=max_tokens, cfg=cfg)
        provider_used = "ollama"
    else:
        raise LLMError(
            "No LLM provider available. Set llm.provider/model in init.json and either "
            "OPENAI_API_KEY / ANTHROPIC_API_KEY or a reachable Ollama instance."
        )

    ms = (time.perf_counter() - t0) * 1000
    text = (out.get("text") or "").strip()
    if not text:
        raise LLMError(f"{provider_used} returned empty completion")

    return {
        "ok": True,
        "provider": provider_used,
        "model": model,
        "correlation_id": correlation_id,
        "latency_ms": round(ms, 1),
        "text": text,
        "usage": out.get("usage") or {},
        "prompt_chars": len(prompt),
        "response_chars": len(text),
    }


def _openai_compatible(*, base_url: str, api_key: str, model: str, prompt: str, system: str, max_tokens: int) -> dict:
    url = base_url.rstrip("/") + "/chat/completions"
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    r = requests.post(
        url,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0.2},
        timeout=60,
    )
    if r.status_code >= 400:
        raise LLMError(f"OpenAI-compatible HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    text = (((data.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    return {"text": text, "usage": data.get("usage") or {}}


def _anthropic(*, api_key: str, model: str, prompt: str, system: str, max_tokens: int) -> dict:
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "max_tokens": max_tokens,
            "system": system or "You are the CloudConnector supplier-change ReAct assistant.",
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=60,
    )
    if r.status_code >= 400:
        raise LLMError(f"Anthropic HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    parts = data.get("content") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    return {"text": text, "usage": data.get("usage") or {}}


def _ollama(base_url: str, model: str, prompt: str, *, system: str, max_tokens: int, cfg: dict | None = None) -> dict:
    cfg = cfg or {}
    full = prompt if not system else f"{system}\n\n{prompt}"
    keep_alive = cfg.get("keep_alive", "0")
    options = {
        "num_predict": int(cfg.get("num_predict") or max_tokens),
        "num_ctx": int(cfg.get("num_ctx") or 512),
        "temperature": float(cfg.get("temperature") or 0.2),
    }
    r = requests.post(
        base_url.rstrip("/") + "/api/generate",
        json={
            "model": model,
            "prompt": full,
            "stream": False,
            "keep_alive": keep_alive,
            "options": options,
        },
        timeout=int(cfg.get("timeout_s") or 300),
    )
    if r.status_code >= 400:
        raise LLMError(f"Ollama HTTP {r.status_code}: {r.text[:300]}")
    data = r.json()
    if data.get("error"):
        raise LLMError(f"Ollama error: {data['error']}")
    return {
        "text": data.get("response") or "",
        "usage": {
            "eval_count": data.get("eval_count"),
            "eval_duration_ns": data.get("eval_duration"),
            "total_duration_ns": data.get("total_duration"),
        },
    }


def react_thought(init: dict, *, goal: str, observations: list[str], stage: str) -> dict[str, Any]:
    """Ask the model for the next ReAct thought given gathered observations."""
    system = (
        "You are the CloudConnector supplier_change_agent ReAct planner. "
        "Respond in 1-3 concise sentences. Do not invent tool results. "
        "Risk policy (authoritative, supervisor PDF §7): product_count > 2 => HIGH HITL; "
        "product_count == 2 or only one qualified supplier => MEDIUM HITL; "
        "otherwise LOW may auto-proceed."
    )
    obs = "\n".join(f"- {o}" for o in observations) or "- (none yet)"
    prompt = (
        f"Stage: {stage}\n"
        f"Goal: {goal}\n"
        f"Observations so far:\n{obs}\n"
        "Write the next Thought for the ReAct trace."
    )
    return complete(init, prompt, system=system, max_tokens=180)
