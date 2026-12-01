# Dreamrunner Studio

**English** | **[简体中文](README.zh-CN.md)**

> **An Autonomous AI Director & Continuous Narrative Video Production Studio**  
> Built upon **Showrunner** & **Wan2GP** by [**deepbeepmeep**](https://github.com/deepbeepmeep/Wan2GP), with MiniMax-H3 / PIKA H3 prompt & continuity architecture inspired by [**nanfeng-prompt-nodes-v15**](https://github.com/ggwwbb0310/nanfeng-prompt-nodes-v15) by [**ggwwbb0310**](https://github.com/ggwwbb0310).  
> Featuring **Bilingual Web UI (EN / 中文)**, **Universal OpenAI-Compatible Model APIs**, **PIKA H3 Original ComfyUI Workflows**, **AI Agent Auto-Install CLI**, and **First-Import ComfyUI Workflow Input/Output Auto-Matching**.

[![Python](https://img.shields.io/badge/Python-3.10%2B-00F0FF.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-10E8A0.svg)](https://fastapi.tiangolo.com/)
[![ComfyUI](https://img.shields.io/badge/ComfyUI-PIKA%20H3%20Ready-FF2E93.svg)](https://github.com/comfyanonymous/ComfyUI)
[![Bilingual](https://img.shields.io/badge/UI-English%20%7C%20%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-blue.svg)](README.zh-CN.md)
[![License](https://img.shields.io/badge/License-WanGP%20Community%202.0-green.svg)](LICENSE.txt)

---

## Table of Contents

1. [Core Innovations](#core-innovations)
2. [Supported PIKA H3 Original ComfyUI Workflows](#supported-pika-h3-original-comfyui-workflows)
3. [Quick Start (Manual & One-Click)](#quick-start)
4. [CLI Auto-Install & AI Agent Deployment Guide](#cli-auto-install--ai-agent-deployment-guide)
5. [How to Add Your Own Model API](#how-to-add-your-own-model-api)
6. [How to Add & Auto-Match Custom ComfyUI Workflows](#how-to-add--auto-match-custom-comfyui-workflows)
7. [Architecture](#architecture)
8. [Testing & Verification](#testing--verification)
9. [Acknowledgments & License](#acknowledgments--license)

---

## Core Innovations

1. **Two-Layer Separation of Concerns**:
   - **Cognitive Director Layer** (`backend/director.py`, `backend/director_plus/`, `backend/prompt_compiler.py`): Plans narrative spines, canonical spatial coordinate blueprints, 3-shot chops, Ozu pillow shots, and multi-subject `<Subject N>` / `<Picture N>` slot bindings.
   - **Engine & Assembly Layer** (`backend/comfyui_client.py`, `backend/assemble.py`): Executes PIKA H3 / custom ComfyUI graphs, FL2V boundary clamping, continuous music scoring, and multi-lane FFmpeg assembly.
2. **Decoupled Acoustic Staging & Continuous BGM (ACE-Step 1.5)**:
   - Video generation prompts enforce `non_diegetic_music: N/A` so diffusion models devote 100% of audio capacity to room tone, footsteps, foley, and synchronized speech (`<d>[Language] ...</d>`).
   - Continuous exact-duration musical scores are generated separately via `workflows/audio_ace_step1_5_xl_turbo.json` and sidechain-ducked (-6 to -10 dB) behind dialogue in FFmpeg.
3. **Kinetic Typography MCP (`backend/captions_mcp.py`)**:
   - Keeps raw video frames free of garbled diffusion text and renders crisp `.ass` vector subtitles with face-avoidance positioning.
4. **Bilingual Web UI (EN / 中文) & NEONCUT Glassmorphism Design**:
   - Switch instantly between English and Simplified Chinese from the top bar (`EN / 中文`), persisted in `config.json` (`ui_language`).
5. **Universal Model APIs + ComfyUI Workflow Pre-Reader**:
   - Connect any OpenAI-compatible LLM/VLM API (ModelScope, OpenAI, DeepSeek, SiliconFlow, OpenRouter, Ollama, vLLM, or custom endpoints).
   - Import any ComfyUI API-format `.json` workflow and let Dreamrunner (or your CLI AI agent) pre-read nodes and auto-match inputs/outputs on first import.

---

## Supported PIKA H3 Original ComfyUI Workflows

Dreamrunner Studio ships ready-to-run **PIKA H3 Flex (ComfyUI Core)** and **ACE-Step 1.5 XL Turbo** API workflows in `workflows/` (legacy `T2V PIKA H3.json` / `R2V PIKA H3.json` / `FL2V PIKA H3.json` / `ace-step-MUSIC.json` filenames are also automatically supported as fallbacks):

| Slot | Bundled File | Engine Family | Primary Inputs Auto-Matched | Output Node |
| :--- | :--- | :--- | :--- | :--- |
| **T2V** (Text-to-Video) | [`workflows/video_pika_h3_flex_t2v.json`](workflows/video_pika_h3_flex_t2v.json) | `pika_minimax_h3` | `positive_prompt`, `seed`, `aspect_ratio`, `megapixels`, `duration_s` | `SaveVideo` |
| **I2V** (Image-to-Video) | [`workflows/video_pika_h3_flex_fl2va.json`](workflows/video_pika_h3_flex_fl2va.json) *(auto-detaches `last_frame`)* | `pika_minimax_h3` | `positive_prompt`, `seed`, `duration_s`, `first_frame` | `SaveVideo` |
| **R2V** (Multi-Ref & Audio) | [`workflows/video_pika_h3_flex_ref2va.json`](workflows/video_pika_h3_flex_ref2va.json) | `pika_minimax_h3` | `positive_prompt`, `seed`, `aspect_ratio`, `duration_s`, `ref_image_1` (`<Picture 1>`), `ref_image_2` (`<Picture 2>`) | `SaveVideo` |
| **FL2V** (First-Last Frame) | [`workflows/video_pika_h3_flex_fl2va.json`](workflows/video_pika_h3_flex_fl2va.json) | `pika_minimax_h3` | `positive_prompt`, `seed`, `duration_s`, `first_frame`, `last_frame` | `SaveVideo` |
| **Music** (Continuous BGM) | [`workflows/audio_ace_step1_5_xl_turbo.json`](workflows/audio_ace_step1_5_xl_turbo.json) | `ace_step` | `positive_prompt` (`tags`), `lyrics`, `bpm`, `duration_s`, `keyscale`, `seed` | `SaveAudioAdvanced` |

### Required ComfyUI Models & Nodes for PIKA H3

Ensure your ComfyUI installation has the MiniMax-H3 / PIKA H3 nodes and model files referenced in the workflows:
- **Video / Audio VAEs**: `minimax_h3_video_vae_int8_convrot.safetensors`, `minimax_h3_audio_vae_fp32.safetensors`
- **Diffusion Model / CLIP / LoRA**: MiniMax-H3 UNET, CLIP, and optional Sage/Sparse attention nodes (`MiniMaxH3ImageToVideo`, `MiniMaxH3ReferenceToVideo`, `MiniMaxH3AddGuide`, `ResolutionSelector`)
- **Frame-Quantum Duration Rule**: PIKA H3 workflows quantize frame counts to `17k + 5` frames at 24 fps (`4.458s, 5.167s, 5.875s, 6.583s, 7.292s, 8.000s, 8.708s, 9.417s`). Dreamrunner clamps shot durations to `[4.0s, 10.0s]` automatically.

---

## Quick Start

### Prerequisites
- **Python 3.10+**
- **FFmpeg** (available on `PATH`, or provided automatically via `imageio-ffmpeg`)
- **LLM API Key** (e.g. [ModelScope](https://modelscope.cn/), OpenAI, DeepSeek, SiliconFlow, OpenRouter, or local Ollama)
- **ComfyUI** running at `http://127.0.0.1:8188` (optional during planning; required when shooting shots or generating ACE-Step music)

### Option A: Windows One-Click Setup & Launch
1. Double-click `setup_env.bat` (creates `.venv`, installs dependencies, copies `config.example.json` to `config.json`, runs `doctor`).
2. Double-click `Launch_Dreamrunner.bat` (opens `http://127.0.0.1:8090/`).
3. Click **Models & Workflows** (`⚡`) in the top bar to enter your API key and test connectivity.

### Option B: Linux / macOS Setup & Launch
```bash
chmod +x setup_env.sh launch.sh
./setup_env.sh
./launch.sh
```

---

## CLI Auto-Install & AI Agent Deployment Guide

Dreamrunner Studio includes `dreamrunner_cli.py` so both humans and autonomous CLI coding agents (**Claude Code, OpenAI Codex, Gemini CLI, OpenCode, Cursor, Antigravity**) can install, configure, verify, and map ComfyUI workflows in one pass.

### CLI Commands

```bash
# 1. Pre-flight check (Python, packages, FFmpeg, API config, ComfyUI, workflows)
python dreamrunner_cli.py doctor --sync-profiles

# 2. Non-interactive full auto-install (creates .venv, installs deps, writes config.json)
python dreamrunner_cli.py install --non-interactive --create-venv --install-deps \
  --provider modelscope \
  --api-key "YOUR_API_KEY" \
  --model "Qwen/Qwen3.8-Flash-Next" \
  --comfyui-url "http://127.0.0.1:8188" \
  --lang en

# 3. Pre-read & auto-match a newly imported ComfyUI workflow JSON
python dreamrunner_cli.py inspect-workflow path/to/my_workflow.json --register --json

# 4. Verify Model API connectivity
python dreamrunner_cli.py test-api
```

### Copy-Paste Prompt for Your AI Agent

Give this prompt to Claude Code, Gemini CLI, OpenCode, Codex, Cursor, or Antigravity inside the repository root:

> Clone the project [Dreamrunner-Studio] on Github, Read [`docs/AGENT_INSTALL.md`](docs/AGENT_INSTALL.md), deploy Dreamrunner Studio using `python dreamrunner_cli.py install --non-interactive --create-venv --install-deps --json`, run `python dreamrunner_cli.py doctor --json` to verify FFmpeg, Python packages, and ComfyUI connectivity, and if I provide a ComfyUI `.json` workflow file, run `python dreamrunner_cli.py inspect-workflow <file> --register --json` to pre-read and verify all input/output node bindings before launching `python run.py`.

See [`docs/AGENT_INSTALL.md`](docs/AGENT_INSTALL.md) for the complete agent schema, JSON flags, and UI-format vs API-format troubleshooting.

---

## How to Add Your Own Model API

You can plug in **any OpenAI-compatible LLM or VLM API** (ModelScope, OpenAI, DeepSeek, SiliconFlow, OpenRouter, Ollama, vLLM, LM Studio, or self-hosted gateways).

### Method 1: Web UI (Recommended)
1. Click **Models & Workflows** (`⚡`) in the top bar.
2. Under **Model API & Providers**, choose a preset (`ModelScope`, `OpenAI`, `DeepSeek`, `SiliconFlow`, `OpenRouter`, `Ollama (Local)`, or `Custom OpenAI-Compatible API`).
3. Enter your **Base URL** (e.g. `https://api.deepseek.com/v1`), **Director LLM Model ID**, optional **Vision Model ID**, and **API Key(s)** (one per line for automatic round-robin failover).
4. Click **Test Connection** to verify live completion, then **Save Model API**.

### Method 2: `config.json` or Environment Variables
Edit `config.json` (copied from `config.example.json`):
```json
{
  "api_provider": "deepseek",
  "llm_base_url": "https://api.deepseek.com/v1",
  "llm_model": "deepseek-chat",
  "vision_model": "deepseek-chat",
  "llm_api_keys": ["sk-your-key-1", "sk-your-key-2"],
  "thinking_mode": false
}
```
Or set environment variables in `.env`: `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, `VISION_MODEL`.

### Method 3: Register a Built-In Provider Preset in Code
Add an entry to `PROVIDER_PRESETS` in [`backend/model_providers.py`](backend/model_providers.py) so it appears permanently in the Web UI dropdown and CLI `--provider` choices.

For full examples (including Ollama local setup, VLM continuity audit, and multi-key polling), read [`docs/CUSTOM_MODEL_AND_WORKFLOW_GUIDE.md`](docs/CUSTOM_MODEL_AND_WORKFLOW_GUIDE.md).

---

## How to Add & Auto-Match Custom ComfyUI Workflows

Dreamrunner Studio works with PIKA H3 out of the box and supports importing **any custom ComfyUI workflow** (Wan2.2, LTX-2, HunyuanVideo, Flux, or modified PIKA H3 graphs).

### Step 1: Export Workflow in ComfyUI API Format
In ComfyUI Web UI:
1. Open **Settings** (gear icon) -> enable **Dev mode Options**.
2. Click **Save (API Format)** to download `my_workflow.json`.
   *(If you accidentally import a regular UI Graph `.json`, Dreamrunner's pre-reader immediately detects `"format": "ui_graph"` and warns you with exact instructions.)*

### Step 2: First-Import Pre-Read & Input/Output Auto-Matching
You can import via **Web UI**, **CLI**, or **AI Agent**:
- **Web UI**: Open **Models & Workflows** -> **ComfyUI Workflows** tab -> drop your `.json` file into the import box. Dreamrunner immediately parses the node graph and displays a **Pre-Read Input & Output Mapping Table**:
  - `positive_prompt`, `negative_prompt`
  - `seed`, `duration_s`, `frames`, `width`, `height`, `aspect_ratio`
  - `first_frame`, `last_frame`, `ref_image_1` (`<Picture 1>`), `ref_image_2` (`<Picture 2>`), `ref_audio`
  - Output nodes (`SaveVideo`, `VHS_VideoCombine`, `SaveAudio*`, `SaveImage`) and required model checkpoints
  - Select the target slot (`T2V`, `I2V`, `R2V`, `FL2V`, `Music`, `Custom`) and click **Import & Save Profile**.
- **CLI / Agent**:
  ```bash
  python dreamrunner_cli.py inspect-workflow my_workflow.json --slot r2v --register --json
  ```

### Step 3: How Runtime Injection Uses the Profile
Importing generates a profile file at `workflows/profiles/<name>.profile.json`. When shooting a shot, [`backend/comfyui_client.py`](backend/comfyui_client.py) reads that profile first to inject runtime prompts, seeds, dimensions, durations, reference images, and audio into the exact mapped `node_id` and `field`—meaning you never have to hardcode node IDs in Python. You can also hand-edit any `.profile.json` if your custom node uses non-standard field names.

See [`docs/CUSTOM_MODEL_AND_WORKFLOW_GUIDE.md`](docs/CUSTOM_MODEL_AND_WORKFLOW_GUIDE.md) for full details and node mapping schemas.

---

## Architecture

```
                 ┌───────────────────────────────────────────┐
                 │      Dreamrunner Studio Web UI (8090)     │
                 │  EN / 中文 Bilingual · NEONCUT Obsidian   │
                 └─────────────────────┬─────────────────────┘
                                       │ REST + WebSockets
                                       ▼
                 ┌───────────────────────────────────────────┐
                 │    FastAPI Standalone Backend (0MB VRAM)  │
                 └───┬──────────────┬─────────────┬──────────┘
                     │              │             │
        ┌────────────▼───┐   ┌──────▼──────┐   ┌──▼──────────────────┐
        │ OpenAI-Compat  │   │   ComfyUI   │   │  Local FFmpeg +     │
        │  Model APIs    │   │   Engine    │   │  Captions MCP       │
        │ (ModelScope,   │   │ (PIKA H3 /  │   │  (Sidechain Duck,   │
        │  OpenAI,       │   │  ACE-Step / │   │   ASS Vector Text)  │
        │  DeepSeek,     │   │  Custom WF) │   └─────────────────────┘
        │  Ollama, etc.) │   └─────────────┘
        └────────────────┘
```

---

## Testing & Verification

Run the offline unit test suite anytime:
```bash
pytest -q
```
This validates prompt compilation, continuity & pre-shoot audit gates, story grammar planning, volume/sidechain assembly, watermark integration, OpenAI-compatible provider presets, ComfyUI workflow pre-reading/auto-matching, and CLI commands.

---

## Acknowledgments & License

- **[deepbeepmeep](https://github.com/deepbeepmeep)** & **[Wan2GP / Showrunner](https://github.com/deepbeepmeep/Wan2GP)**: For the pioneering Showrunner studio data model, FFmpeg assembly pipeline, and SVG rasterization foundation.
- **[ggwwbb0310/nanfeng-prompt-nodes-v15](https://github.com/ggwwbb0310/nanfeng-prompt-nodes-v15)**: For the MiniMax-H3 / PIKA H3 multi-dimensional prompting architecture, `<Subject N>` / `<Picture N>` slot isolation, and continuity guidelines.

Licensed under the **WanGP Community License 2.0**. See [`LICENSE.txt`](LICENSE.txt).
