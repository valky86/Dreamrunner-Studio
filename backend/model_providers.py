# OpenAI-Compatible Model API Provider Presets & Registry for Dreamrunner Studio
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("model_providers")

PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "modelscope": {
        "id": "modelscope",
        "name": "ModelScope (MaaS)",
        "name_zh": "魔搭社区 ModelScope",
        "base_url": "https://api-inference.modelscope.cn/v1",
        "default_model": "Qwen/Qwen3.8-Flash-Next",
        "default_vision_model": "Qwen/Qwen3.8-27B",
        "requires_api_key": True,
        "supports_thinking": True,
        "supports_image_api": True,
        "models_url": "https://api-inference.modelscope.cn/v1/models",
        "suggested_models": [
            "Qwen/Qwen3.8-Flash-Next",
            "Qwen/Qwen3.8-27B",
            "Qwen/Qwen3.5-397B-A17B",
            "Qwen/Qwen3.5-122B-A10B",
            "deepseek-ai/DeepSeek-V4.1-Flash",
            "deepseek-ai/DeepSeek-V4-Pro",
            "ZhipuAI/GLM-5.2",
        ],
    },
    "openai": {
        "id": "openai",
        "name": "OpenAI",
        "name_zh": "OpenAI 官方接口",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o",
        "default_vision_model": "gpt-4o",
        "requires_api_key": True,
        "supports_thinking": False,
        "supports_image_api": False,
        "models_url": "https://api.openai.com/v1/models",
        "suggested_models": [
            "gpt-4o",
            "gpt-4o-mini",
            "gpt-4.1",
            "o3-mini",
        ],
    },
    "deepseek": {
        "id": "deepseek",
        "name": "DeepSeek",
        "name_zh": "DeepSeek 深度求索",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "default_vision_model": "deepseek-chat",
        "requires_api_key": True,
        "supports_thinking": True,
        "supports_image_api": False,
        "models_url": "https://api.deepseek.com/v1/models",
        "suggested_models": [
            "deepseek-chat",
            "deepseek-reasoner",
        ],
    },
    "siliconflow": {
        "id": "siliconflow",
        "name": "SiliconFlow",
        "name_zh": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "default_model": "Qwen/Qwen3-235B-A22B",
        "default_vision_model": "Qwen/Qwen2.5-VL-72B-Instruct",
        "requires_api_key": True,
        "supports_thinking": True,
        "supports_image_api": False,
        "models_url": "https://api.siliconflow.cn/v1/models",
        "suggested_models": [
            "Qwen/Qwen3-235B-A22B",
            "deepseek-ai/DeepSeek-V3",
            "deepseek-ai/DeepSeek-R1",
            "Qwen/Qwen2.5-VL-72B-Instruct",
        ],
    },
    "openrouter": {
        "id": "openrouter",
        "name": "OpenRouter",
        "name_zh": "OpenRouter 聚合网关",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "qwen/qwen3-235b-a22b",
        "default_vision_model": "google/gemini-2.5-flash",
        "requires_api_key": True,
        "supports_thinking": True,
        "supports_image_api": False,
        "models_url": "https://openrouter.ai/api/v1/models",
        "suggested_models": [
            "qwen/qwen3-235b-a22b",
            "openai/gpt-4o",
            "anthropic/claude-sonnet-4",
            "google/gemini-2.5-flash",
        ],
    },
    "ollama": {
        "id": "ollama",
        "name": "Ollama (Local)",
        "name_zh": "Ollama 本地模型",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen3:14b",
        "default_vision_model": "qwen2.5vl:7b",
        "requires_api_key": False,
        "supports_thinking": False,
        "supports_image_api": False,
        "models_url": "http://127.0.0.1:11434/v1/models",
        "suggested_models": [
            "qwen3:14b",
            "qwen3:32b",
            "qwen2.5vl:7b",
            "llama3.3:70b",
        ],
    },
    "custom": {
        "id": "custom",
        "name": "Custom OpenAI-Compatible API",
        "name_zh": "自定义 OpenAI 兼容接口",
        "base_url": "http://127.0.0.1:8000/v1",
        "default_model": "",
        "default_vision_model": "",
        "requires_api_key": False,
        "supports_thinking": False,
        "supports_image_api": False,
        "models_url": "",
        "suggested_models": [],
    },
}


def list_providers(custom_providers: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Return built-in provider presets merged with any user-saved custom providers."""
    providers = [dict(v) for v in PROVIDER_PRESETS.values()]
    for cp in custom_providers or []:
        if isinstance(cp, dict) and cp.get("id"):
            providers.append(dict(cp))
    return providers


def get_provider_preset(provider_id: str) -> dict[str, Any]:
    return dict(PROVIDER_PRESETS.get(provider_id or "modelscope", PROVIDER_PRESETS["custom"]))


def fetch_provider_models(
    base_url: str,
    api_key: str = "",
    provider_id: str = "modelscope",
    timeout: float = 5.0,
) -> list[str]:
    """Query an OpenAI-compatible `/models` endpoint, falling back to preset suggestions."""
    import requests

    preset = get_provider_preset(provider_id)
    url = f"{(base_url or preset['base_url']).rstrip('/')}/models"
    headers: dict[str, str] = {}
    if api_key and not api_key.startswith("YOUR_"):
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
        if resp.status_code == 200:
            payload = resp.json()
            ids = [
                m.get("id")
                for m in payload.get("data", [])
                if isinstance(m, dict) and m.get("id") and "image-edit" not in str(m.get("id")).lower()
            ]
            if ids:
                return ids
    except Exception as exc:
        logger.debug(f"Could not fetch /models from {url}: {exc}")
    return list(preset.get("suggested_models", []))


def test_provider_connection(
    base_url: str,
    api_key: str,
    model: str,
    provider_id: str = "custom",
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Verify an OpenAI-compatible LLM endpoint with a minimal completion ping."""
    from openai import OpenAI

    preset = get_provider_preset(provider_id)
    effective_base = (base_url or preset["base_url"]).rstrip("/")
    effective_key = api_key.strip() if api_key else ""
    if not effective_key and not preset.get("requires_api_key", True):
        effective_key = "ollama"
    if not effective_key:
        return {"ok": False, "error": "Missing API key for provider."}
    if not model:
        return {"ok": False, "error": "Missing model ID."}
    try:
        client = OpenAI(base_url=effective_base, api_key=effective_key)
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "Reply with OK"}],
            max_tokens=10,
            temperature=0.0,
            timeout=timeout,
        )
        content = (resp.choices[0].message.content or "").strip() if resp.choices else ""
        return {
            "ok": True,
            "base_url": effective_base,
            "model": model,
            "reply": content[:80] or "OK",
        }
    except Exception as exc:
        return {
            "ok": False,
            "base_url": effective_base,
            "model": model,
            "error": str(exc),
        }
