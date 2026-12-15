from __future__ import annotations

import json
from typing import Any

import requests
from django.conf import settings


def _api_key() -> str:
    return str(getattr(settings, "OPENAI_API_KEY", "") or "").strip()


def _base_url() -> str:
    return str(getattr(settings, "OPENAI_BASE_URL", "https://api.openai.com/v1") or "https://api.openai.com/v1").rstrip("/")


def _model() -> str:
    return str(getattr(settings, "OPENAI_MODEL", "gpt-6-luna") or "gpt-6-luna").strip()


def _headers() -> dict[str, str]:
    key = _api_key()
    if not key:
        raise ValueError("OPENAI_API_KEY is not configured.")
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def chat_completion(
    messages: list[dict[str, Any]],
    *,
    timeout: int = 120,
    json_mode: bool = False,
    max_tokens: int | None = None,
    reasoning_effort: str | None = "low",
) -> str:
    payload: dict[str, Any] = {
        "model": _model(),
        "messages": messages,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if max_tokens is not None:
        payload["max_completion_tokens"] = max_tokens
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    response = requests.post(
        f"{_base_url()}/chat/completions",
        headers=_headers(),
        json=payload,
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json() or {}
    content = (((data.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
    return content.strip()


def parse_json_object(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        data = json.loads(cleaned[start : end + 1])
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def chat_completion_json(
    messages: list[dict[str, Any]],
    *,
    timeout: int = 120,
    max_tokens: int | None = None,
    reasoning_effort: str | None = "low",
) -> dict[str, Any] | None:
    text = chat_completion(
        messages,
        timeout=timeout,
        json_mode=True,
        max_tokens=max_tokens,
        reasoning_effort=reasoning_effort,
    )
    return parse_json_object(text)


def stream_chat_completion(
    messages: list[dict[str, Any]],
    *,
    timeout: tuple[int, int] = (10, 300),
    reasoning_effort: str | None = "low",
):
    payload: dict[str, Any] = {
        "model": _model(),
        "messages": messages,
        "stream": True,
    }
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    with requests.post(
        f"{_base_url()}/chat/completions",
        headers=_headers(),
        json=payload,
        stream=True,
        timeout=timeout,
    ) as upstream:
        upstream.raise_for_status()
        for line in upstream.iter_lines(decode_unicode=True):
            if not line:
                continue
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                if data == "[DONE]":
                    break
                continue
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            delta = (((chunk.get("choices") or [{}])[0]).get("delta") or {})
            content = delta.get("content")
            if content:
                yield content
