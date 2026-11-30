# Dreamrunner Studio — CLI Auto-Install & Agent Deployment Playbook

**English** | **[简体中文](AGENT_INSTALL.zh-CN.md)**

This guide is designed for **autonomous CLI coding agents** (Claude Code, OpenAI Codex, Gemini CLI, OpenCode, Cursor, Antigravity) and DevOps engineers to fully deploy Dreamrunner Studio and pre-read / auto-match any user-provided ComfyUI workflow on first import.

---

## 1. Non-Interactive One-Command Deployment

From the repository root:

```bash
python dreamrunner_cli.py install \
  --non-interactive \
  --create-venv \
  --install-deps \
  --provider modelscope \
  --api-key "<USER_API_KEY>" \
  --model "Qwen/Qwen3.8-Flash-Next" \
  --comfyui-url "http://127.0.0.1:8188" \
  --lang en \
  --port 8090 \
  --json
```

### Supported `--provider` Presets

| `--provider` | Default Base URL | Default Model | Notes |
| :--- | :--- | :--- | :--- |
| `modelscope` | `https://api-inference.modelscope.cn/v1` | `Qwen/Qwen3.8-Flash-Next` | Supports `thinking_mode` + Serverless Image Edit (`Qwen/Qwen-Image-2.1-Turbo`) |
| `openai` | `https://api.openai.com/v1` | `gpt-4o` | Standard OpenAI API |
| `deepseek` | `https://api.deepseek.com/v1` | `deepseek-chat` | Use `deepseek-reasoner` with `--thinking` |
| `siliconflow` | `https://api.siliconflow.cn/v1` | `Qwen/Qwen3-235B-A22B` | High-speed Qwen / DeepSeek MaaS |
| `openrouter` | `https://openrouter.ai/api/v1` | `qwen/qwen3-235b-a22b` | Multi-vendor gateway |
| `ollama` | `http://127.0.0.1:11434/v1` | `qwen3:14b` | Local inference, no API key required |
| `custom` | User-specified `--base-url` | User-specified `--model` | Any OpenAI-compatible `/v1` server (vLLM, LM Studio, OneAPI) |

---

## 2. Pre-Flight Verification (`doctor`)

Always run `doctor --json` after installation:

```bash
.venv/Scripts/python.exe dreamrunner_cli.py doctor --sync-profiles --json   # Windows
.venv/bin/python dreamrunner_cli.py doctor --sync-profiles --json           # Linux / macOS
```

Key JSON fields an agent should verify:
- `python_ok`: must be `true` (Python >= 3.10)
- `packages_ok`: must be `true`
- `ffmpeg_ok`: must be `true` (via system `PATH` or `imageio-ffmpeg`)
- `api_key_configured`: `true` if key is set or local Ollama/vLLM is used
- `comfyui.reachable`: `true` if ComfyUI is currently running at `comfyui_url`
- `workflows`: confirms all bundled PIKA H3 Flex (`video_pika_h3_flex_*.json`) and `audio_ace_step1_5_xl_turbo.json` profiles are synced

If an API key was provided, verify live LLM connectivity:
```bash
python dreamrunner_cli.py test-api --json
```

---

## 3. First-Import ComfyUI Workflow Pre-Read & Input/Output Matching

When a user imports or points to a ComfyUI `.json` workflow for the first time, the agent MUST pre-read its nodes and match inputs/outputs before launching or shooting:

```bash
python dreamrunner_cli.py inspect-workflow /path/to/workflow.json --register --json
```

### What `inspect-workflow` Automatically Checks & Matches

1. **Format Check**:
   - `format == "api_prompt"`: Ready for execution.
   - `format == "ui_graph"`: Agent must inform the user that ComfyUI's UI save format cannot be queued directly via `/prompt`, and guide them to **ComfyUI Settings -> Enable Dev mode Options -> Save (API Format)**.
2. **Engine Family & Slot Detection**:
   - Detects `pika_minimax_h3`, `ace_step`, `wan`, `ltx`, `hunyuan`, `flux`, or `generic_ksampler`.
   - Infers `detected_slot`: `t2v`, `i2v`, `r2v`, `fl2v`, `music`, `t2i`, or `i2i`. Override with `--slot <slot>` if desired.
3. **Graph Link Tracing for Inputs**:
   - `positive_prompt`, `negative_prompt`
   - `seed`, `duration_s`, `frames`, `width`, `height`, `aspect_ratio`
   - `first_frame`, `last_frame`, `ref_image_1`, `ref_image_2`, `ref_audio`
   - `lyrics`, `bpm`, `keyscale` (for music workflows)
4. **Output Nodes & Required Models**:
   - Matches `SaveVideo`, `VHS_VideoCombine`, `SaveAudio*`, `SaveImage`.
   - Lists every `.safetensors` / `.ckpt` / `.gguf` file referenced by loader nodes (`UNETLoader`, `VAELoader`, `CLIPLoader`, `LoraLoaderModelOnly`) so the agent can verify against the user's ComfyUI `models/` directory!
5. **Profile Persistence**:
   - Saves `workflows/profiles/<stem>.profile.json`.
   - Registers the workflow in `config.json` (`custom_workflows` + `comfyui_workflow_<slot>` unless `--no-bind` is set).
   - If any input in `warnings` was not auto-matched, the agent can inspect the raw JSON and patch `workflows/profiles/<stem>.profile.json` directly:
     ```json
     "positive_prompt": { "node_id": "6", "field": "text", "class_type": "CLIPTextEncode" }
     ```

---

## 4. Starting the Studio Server

For headless / agent verification:
```bash
python run.py --no-browser --host 127.0.0.1 --port 8090
```
Health check:
```bash
curl http://127.0.0.1:8090/api/state
curl http://127.0.0.1:8090/api/workflows
```
