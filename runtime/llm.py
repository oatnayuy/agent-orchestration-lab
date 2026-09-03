"""OpenAI-compatible LLM 封装，可选接入 Langfuse 回调。"""
from __future__ import annotations

from contextlib import nullcontext
from typing import Any

from config import load_llm_settings


def get_client(settings=None):
    settings = settings or load_llm_settings()
    if settings is None:
        raise RuntimeError("未配置 DEEPSEEK_API_KEY")
    if langfuse_enabled():
        from langfuse.openai import OpenAI
    else:
        from openai import OpenAI
    return OpenAI(api_key=settings.api_key, base_url=settings.base_url)


def chat(messages: list[dict[str, Any]], *, tools=None, temperature: float = 0.2, model: str | None = None):
    settings = load_llm_settings()
    if settings is None:
        raise RuntimeError("未配置 DEEPSEEK_API_KEY")
    client = get_client(settings)
    kwargs: dict[str, Any] = {
        "model": model or settings.model,
        "messages": messages,
        "temperature": temperature,
    }
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"
    return client.chat.completions.create(**kwargs)


def call_chat_text(messages: list[dict[str, Any]], *, temperature: float = 0.2) -> str:
    response = chat(messages, temperature=temperature)
    return response.choices[0].message.content or ""


def langfuse_enabled() -> bool:
    import os

    enabled = os.getenv("LANGFUSE_ENABLED", "").strip().lower()
    return enabled in {"1", "true", "yes", "on"} and bool(
        os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")
    )


def langfuse_callbacks() -> list:
    if not langfuse_enabled():
        return []
    from langfuse.langchain import CallbackHandler

    return [CallbackHandler()]


def trace_span(name: str, *, as_type: str = "span", **kwargs):
    if not langfuse_enabled():
        return nullcontext()
    from langfuse import get_client as get_langfuse_client

    return get_langfuse_client().start_as_current_observation(name=name, as_type=as_type, **kwargs)
