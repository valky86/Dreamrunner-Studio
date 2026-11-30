# Configuration manager for Dreamrunner Standalone Studio
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

CONFIG_FILE = Path(__file__).resolve().parents[1] / "config.json"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = PROJECT_ROOT / "workflows"

_PLACEHOLDER_PREFIXES = ("YOUR_", "your_", "<YOUR_")

WORKFLOW_SLOT_CONFIG_KEYS: dict[str, str] = {
    "t2v": "comfyui_workflow_t2v",
    "i2v": "comfyui_workflow_i2v",
    "r2v": "comfyui_workflow_r2v",
    "fl2v": "comfyui_workflow_fl2v",
    "music": "scoring_comfyui_workflow",
}

WORKFLOW_SLOT_DEFAULTS: dict[str, str] = {
    "t2v": "workflows/video_pika_h3_flex_t2v.json",
    "i2v": "workflows/video_pika_h3_flex_fl2va.json",
    "r2v": "workflows/video_pika_h3_flex_ref2va.json",
    "fl2v": "workflows/video_pika_h3_flex_fl2va.json",
    "music": "workflows/audio_ace_step1_5_xl_turbo.json",
}

WORKFLOW_SLOT_FALLBACKS: dict[str, tuple[str, ...]] = {
    "t2v": ("video_pika_h3_flex_t2v.json", "T2V PIKA H3.json", "video_pika_h3_flex_fl2va.json", "I2V PIKA H3.json"),
    "i2v": ("video_pika_h3_flex_fl2va.json", "I2V PIKA H3.json", "FL2V PIKA H3.json"),
    "r2v": ("video_pika_h3_flex_ref2va.json", "R2V PIKA H3.json", "video_pika_h3_flex_fl2va.json", "I2V PIKA H3.json", "PIKA ref HD.json"),
    "fl2v": ("video_pika_h3_flex_fl2va.json", "FL2V PIKA H3.json", "FL2VA PIKA H3.json"),
    "music": ("audio_ace_step1_5_xl_turbo.json", "ace-step-MUSIC.json"),
}


def _is_real_key(val: str | None) -> bool:
    s = (val or "").strip()
    return bool(s) and not s.startswith(_PLACEHOLDER_PREFIXES)


DEFAULT_CONFIG: dict[str, Any] = {
    "server_host": "127.0.0.1",
    "server_port": 8090,
    "productions_root": str(PROJECT_ROOT / "productions"),
    "ui_language": "en",
    "first_run_completed": False,

    # Universal OpenAI-Compatible Model API Settings (ModelScope, OpenAI, DeepSeek, SiliconFlow, Ollama, Custom)
    "api_provider": "modelscope",
    "modelscope_tokens": [],
    "modelscope_base_url": "https://api-inference.modelscope.cn/v1",
    "modelscope_model": "Qwen/Qwen3.8-Flash-Next",
    "modelscope_vision_model": "Qwen/Qwen3.8-27B",
    "thinking_mode": True,
    "custom_providers": [],

    # ComfyUI Settings
    "comfyui_url": "http://127.0.0.1:8188",
    "comfyui_dir": "",
    "comfyui_auto_start": False,
    "comfyui_startup_script": "",
    "comfyui_workflow_t2v": WORKFLOW_SLOT_DEFAULTS["t2v"],
    "comfyui_workflow_i2v": WORKFLOW_SLOT_DEFAULTS["i2v"],
    "comfyui_workflow_r2v": WORKFLOW_SLOT_DEFAULTS["r2v"],
    "comfyui_workflow_fl2v": WORKFLOW_SLOT_DEFAULTS["fl2v"],
    "custom_workflows": {},

    # Generation & Scoring Mode
    "generation_backend": "comfyui",
    "scoring_backend": "ace_step",
    "scoring_comfyui_workflow": WORKFLOW_SLOT_DEFAULTS["music"],

    # Plan strategy: "story_grammar" (recommended) | "smooth_energy" | "energy" | "legacy"
    "plan_strategy": "story_grammar",
    "energy_strict_grounding": False,
    # Post-render VLM take inspection is off by default (interactive users evaluate takes directly;
    # enable only for unattended overnight batch rerolls).
    "enable_post_shoot_vlm_audit": False,
    "captions_mcp_enabled": True,
    "captions_default_style": "cinematic_gold_serif",
}


class Config:
    def __init__(self):
        self._data = dict(DEFAULT_CONFIG)
        self.load()

    def load(self):
        if CONFIG_FILE.is_file():
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                    self._data.update(saved)
            except Exception as e:
                print(f"[Config] Error loading config.json: {e}")
        else:
            example_file = Path(__file__).resolve().parents[1] / "config.example.json"
            if example_file.is_file():
                try:
                    with open(example_file, "r", encoding="utf-8") as f:
                        saved = json.load(f)
                        self._data.update(saved)
                except Exception:
                    pass
        self._normalize_aliases()

    def _normalize_aliases(self):
        """Keep generic LLM_* aliases and legacy modelscope_* keys synchronized."""
        if self._data.get("llm_base_url") and not self._data.get("modelscope_base_url"):
            self._data["modelscope_base_url"] = self._data["llm_base_url"]
        if self._data.get("llm_model") and not self._data.get("modelscope_model"):
            self._data["modelscope_model"] = self._data["llm_model"]
        if self._data.get("vision_model") and not self._data.get("modelscope_vision_model"):
            self._data["modelscope_vision_model"] = self._data["vision_model"]
        if self._data.get("llm_api_keys") and not self._data.get("modelscope_tokens"):
            self._data["modelscope_tokens"] = self._data["llm_api_keys"]

        # If a configured workflow path points to a missing file, gracefully map to the existing bundled workflow
        for slot, cfg_key in WORKFLOW_SLOT_CONFIG_KEYS.items():
            raw = self._data.get(cfg_key)
            if raw:
                p = Path(raw)
                abs_p = p if p.is_absolute() else PROJECT_ROOT / p
                if not abs_p.is_file():
                    resolved = resolve_workflow_for_slot(slot, cfg=self._data)
                    if resolved and resolved.is_file():
                        try:
                            self._data[cfg_key] = resolved.relative_to(PROJECT_ROOT).as_posix()
                        except ValueError:
                            self._data[cfg_key] = str(resolved)

    def save(self):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"[Config] Error saving config.json: {e}")

    def get(self, key: str, default: Any = None) -> Any:
        if key in ("modelscope_tokens", "llm_api_keys"):
            raw = self._data.get("modelscope_tokens") or self._data.get("llm_api_keys")
            if isinstance(raw, str):
                tokens = [t.strip() for t in raw.split(",") if _is_real_key(t)]
            elif isinstance(raw, list):
                tokens = [str(t).strip() for t in raw if _is_real_key(str(t))]
            else:
                single = self._data.get("modelscope_token")
                tokens = [str(single).strip()] if _is_real_key(single) else []

            for env_name in ("LLM_API_KEY", "MODELSCOPE_API_KEY", "MODELSCOPE_SDK_TOKEN", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
                env_val = os.environ.get(env_name)
                if _is_real_key(env_val) and env_val not in tokens:
                    tokens.insert(0, env_val.strip())

            # Local providers (e.g. Ollama / local vLLM) do not require a real API key
            if not tokens:
                provider = self._data.get("api_provider", "modelscope")
                base_url = str(self._data.get("modelscope_base_url", "") or "").lower()
                if provider in ("ollama", "custom") and any(h in base_url for h in ("127.0.0.1", "localhost", "0.0.0.0")):
                    return ["local-no-key"]
            return tokens or default

        if key in ("modelscope_base_url", "llm_base_url"):
            env_val = os.environ.get("LLM_BASE_URL")
            if env_val:
                return env_val.strip()
            return self._data.get("modelscope_base_url") or self._data.get("llm_base_url") or default

        if key in ("modelscope_model", "llm_model"):
            env_val = os.environ.get("LLM_MODEL")
            if env_val:
                return env_val.strip()
            return self._data.get("modelscope_model") or self._data.get("llm_model") or default

        if key in ("modelscope_vision_model", "vision_model"):
            env_val = os.environ.get("VISION_MODEL")
            if env_val:
                return env_val.strip()
            return self._data.get("modelscope_vision_model") or self._data.get("vision_model") or default

        if key == "comfyui_url":
            env_val = os.environ.get("COMFYUI_URL")
            if env_val:
                return env_val
        return self._data.get(key, default)

    def set(self, key: str, value: Any):
        self._data[key] = value
        self._sync_alias(key, value)
        self.save()

    def _sync_alias(self, key: str, value: Any):
        alias_pairs = {
            "llm_base_url": "modelscope_base_url",
            "modelscope_base_url": "llm_base_url",
            "llm_model": "modelscope_model",
            "modelscope_model": "llm_model",
            "vision_model": "modelscope_vision_model",
            "modelscope_vision_model": "vision_model",
            "llm_api_keys": "modelscope_tokens",
            "modelscope_tokens": "llm_api_keys",
        }
        other = alias_pairs.get(key)
        if other:
            self._data[other] = value

    def update(self, **kwargs):
        for k, v in kwargs.items():
            self._data[k] = v
            self._sync_alias(k, v)
        self.save()

    @property
    def data(self) -> dict[str, Any]:
        return dict(self._data)


def resolve_workflow_for_slot(
    slot: str,
    override: str | None = None,
    cfg: dict[str, Any] | None = None,
) -> Path | None:
    """Resolve an existing workflow file for a slot (`t2v`/`i2v`/`r2v`/`fl2v`/`music`), with Flex & legacy fallbacks."""
    slot_key = (slot or "").lower()
    candidates: list[Path] = []
    custom_map = (cfg if cfg is not None else config.data).get("custom_workflows") or {}

    if override:
        if override in custom_map and isinstance(custom_map[override], dict):
            cpath = custom_map[override].get("path", "")
            if cpath:
                cp = Path(cpath)
                candidates.append(cp if cp.is_absolute() else PROJECT_ROOT / cp)
        p = Path(override)
        candidates.extend([p, WORKFLOWS_DIR / override, PROJECT_ROOT / override])

    cfg_key = WORKFLOW_SLOT_CONFIG_KEYS.get(slot_key)
    if cfg_key:
        cfg_val = (cfg if cfg is not None else config.get(cfg_key))
        if isinstance(cfg, dict):
            cfg_val = cfg.get(cfg_key)
        if cfg_val:
            cp = Path(str(cfg_val))
            candidates.append(cp if cp.is_absolute() else PROJECT_ROOT / cp)

    for fname in WORKFLOW_SLOT_FALLBACKS.get(slot_key, ()):
        candidates.append(WORKFLOWS_DIR / fname)

    for cand in candidates:
        if cand and cand.is_file():
            return cand
    return None


config = Config()
