# Custom Model APIs & ComfyUI Workflows Guide

**English** | **[简体中文](CUSTOM_MODEL_AND_WORKFLOW_GUIDE.zh-CN.md)**

---

## Part 1: Adding Your Own Model API

Dreamrunner Studio communicates with LLMs and Vision models through the standard OpenAI Chat Completions SDK (`openai.OpenAI`). Any service exposing `/v1/chat/completions` works seamlessly.

### 1.1 Configuration Keys (`config.json` & `.env`)

| Key (`config.json`) | Env Var | Description |
| :--- | :--- | :--- |
| `api_provider` | `API_PROVIDER` | Preset ID (`modelscope`, `openai`, `deepseek`, `siliconflow`, `openrouter`, `ollama`, `custom`) |
| `llm_base_url` | `LLM_BASE_URL` | Base URL ending in `/v1` |
| `llm_api_keys` | `LLM_API_KEY` | List of API keys for automatic round-robin failover |
| `llm_model` | `LLM_MODEL` | Primary Director & Storyboard model ID |
| `vision_model` | `VISION_MODEL` | Optional Vision model ID for cast image description & VLM audit |
| `thinking_mode` | — | `true` enables reasoning streams for models like Qwen3.8 / DeepSeek-R1; set `false` for OpenAI / standard chat models |

### 1.2 Adding a Local Ollama or vLLM Model
```json
{
  "api_provider": "ollama",
  "llm_base_url": "http://127.0.0.1:11434/v1",
  "llm_model": "qwen3:32b",
  "vision_model": "qwen2.5vl:7b",
  "llm_api_keys": [],
  "thinking_mode": false
}
```

### 1.3 Adding a Permanent Preset in Python
Open [`backend/model_providers.py`](../backend/model_providers.py) and add a key to `PROVIDER_PRESETS`:
```python
"my_gateway": {
    "id": "my_gateway",
    "name": "My Internal LLM Gateway",
    "name_zh": "自建大模型网关",
    "base_url": "https://llm.internal.example/v1",
    "default_model": "qwen3-coder-plus",
    "default_vision_model": "qwen2.5-vl-72b",
    "requires_api_key": True,
    "supports_thinking": False,
    "suggested_models": ["qwen3-coder-plus"],
}
```

---

## Part 2: Supporting PIKA H3 Original ComfyUI Workflows & Importing Custom Workflows

### 2.1 How PIKA H3 Flex Workflows Work in Dreamrunner
Dreamrunner supports PIKA H3 Flex (ComfyUI Core) and legacy PIKA H3 workflows natively:
- `workflows/video_pika_h3_flex_t2v.json`: Text-to-Video (`MiniMaxH3ImageToVideo` with no image inputs)
- `workflows/video_pika_h3_flex_fl2va.json`: First-Last Frame interpolation & Image-to-Video (`LoadImage` 148 first frame + `LoadImage` 147 last frame -> `MiniMaxH3ImageToVideo`; in I2V mode Dreamrunner automatically detaches node 147)
- `workflows/video_pika_h3_flex_ref2va.json`: Reference-to-Video (`MiniMaxH3ReferenceToVideo` with dynamic `<Picture 1>` / `<Picture 2>` slot isolation and optional `MiniMaxH3AddGuide` audio lip-sync)
- `workflows/audio_ace_step1_5_xl_turbo.json`: Continuous soundtrack generation (`TextEncodeAceStepAudio1.5` + `EmptyAceStep1.5LatentAudio` -> `SaveAudioAdvanced`)

### 2.2 Importing Any Custom ComfyUI Workflow (Wan2.2, LTX-2, HunyuanVideo, Flux, etc.)
1. **Export API Format from ComfyUI**: Enable *Dev mode Options* in ComfyUI Settings and click **Save (API Format)**.
2. **Pre-Read & Auto-Match**:
   - **In Web UI**: Top bar -> **Models & Workflows** -> **ComfyUI Workflows** -> drag & drop your `.json`.
   - **In CLI**: `python dreamrunner_cli.py inspect-workflow path/to/workflow.json --slot t2v --register`
3. **Inspect the Generated `.profile.json`**:
   Saved at `workflows/profiles/<name>.profile.json`:
   ```json
   {
     "workflow_name": "wan22_i2v",
     "format": "api_prompt",
     "engine_family": "wan",
     "detected_slot": "i2v",
     "inputs": {
       "positive_prompt": {"node_id": "6", "field": "text", "class_type": "CLIPTextEncode"},
       "negative_prompt": {"node_id": "7", "field": "text", "class_type": "CLIPTextEncode"},
       "seed": {"node_id": "3", "field": "seed", "class_type": "KSampler"},
       "width": {"node_id": "50", "field": "width", "class_type": "WanImageToVideo"},
       "height": {"node_id": "50", "field": "height", "class_type": "WanImageToVideo"},
       "frames": {"node_id": "50", "field": "length", "class_type": "WanImageToVideo"},
       "first_frame": {"node_id": "52", "field": "image", "class_type": "LoadImage"}
     },
     "outputs": {
       "primary": {"node_id": "60", "class_type": "VHS_VideoCombine", "kind": "video"}
     }
   }
   ```
   When Dreamrunner executes that workflow, `comfyui_client._inject_workflow_params()` injects every runtime parameter directly into the mapped `(node_id, field)` pair.
