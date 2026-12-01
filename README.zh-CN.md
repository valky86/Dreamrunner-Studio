# Dreamrunner Studio

**[English](README.md)** | **简体中文**

> **自主 AI 导演与长序列叙事视频制作工作室**  
> 基于 [**deepbeepmeep**](https://github.com/deepbeepmeep/Wan2GP) 开源的 **Showrunner** 与 **Wan2GP** 架构构建，并融合 [**ggwwbb0310**](https://github.com/ggwwbb0310) 的 [**nanfeng-prompt-nodes-v15**](https://github.com/ggwwbb0310/nanfeng-prompt-nodes-v15) MiniMax-H3 / PIKA H3 提示词与连续性规范。  
> 支持 **中英双语界面 (EN / 中文)**、**任意 OpenAI 兼容大模型 API**、**PIKA H3 原生 ComfyUI 工作流**、**CLI 与 AI Agent 全自动部署工具** 以及 **首次导入 ComfyUI 工作流自动预读与输入/输出节点匹配**。

[![Python](https://img.shields.io/badge/Python-3.10%2B-00F0FF.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-10E8A0.svg)](https://fastapi.tiangolo.com/)
[![ComfyUI](https://img.shields.io/badge/ComfyUI-PIKA%20H3%20Ready-FF2E93.svg)](https://github.com/comfyanonymous/ComfyUI)
[![Bilingual](https://img.shields.io/badge/UI-English%20%7C%20%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-blue.svg)](README.md)
[![License](https://img.shields.io/badge/License-WanGP%20Community%202.0-green.svg)](LICENSE.txt)

---

## 目录

1. [核心特性与创新](#核心特性与创新)
2. [原生支持的 PIKA H3 ComfyUI 工作流](#原生支持的-pika-h3-comfyui-工作流)
3. [快速开始（一键脚本与手动启动）](#快速开始)
4. [CLI 自动安装与 AI Agent 一键部署指南](#cli-自动安装与-ai-agent-一键部署指南)
5. [如何接入自定义大模型 API](#如何接入自定义大模型-api)
6. [如何导入并自动匹配自定义 ComfyUI 工作流](#如何导入并自动匹配自定义-comfyui-工作流)
7. [系统架构](#系统架构)
8. [测试与验证](#测试与验证)
9. [致谢与开源协议](#致谢与开源协议)

---

## 核心特性与创新

1. **导演认知层与视频引擎层解耦**：
   - **认知导演层**（`backend/director.py`、`backend/director_plus/`、`backend/prompt_compiler.py`）：负责叙事脊柱规划、空间坐标蓝图（防左右镜像翻转）、三镜头拆解、小津安二郎“枕词空镜”以及多角色 `<Subject N>` / `<Picture N>` 物理槽位隔离。
   - **引擎与合成层**（`backend/comfyui_client.py`、`backend/assemble.py`）：负责执行 PIKA H3 / 自定义 ComfyUI 工作流、首尾帧（FL2V）边界锁定、连续音乐配乐以及多轨道 FFmpeg 剪辑。
2. **声画分离与连续长篇配乐（ACE-Step 1.5）**：
   - 单个镜头生成提示词强制注入 `non_diegetic_music: N/A`，让视频扩散模型将全部音频潜空间集中于环境声、脚步声、物理拟音和精准对白（`<d>[Language] ...</d>`）。
   - 全片连续配乐通过 `workflows/audio_ace_step1_5_xl_turbo.json` 按精确总时长独立生成，并在最终剪辑阶段利用 FFmpeg 侧链压缩（Sidechain Ducking）在对白出现时自动压低 6–10 dB。
3. **动态字体排版 MCP 引擎（`backend/captions_mcp.py`）**：
   - 避免视频生成模型直接渲染出乱码文字，通过独立 `.ass` 矢量字幕引擎自动避让人脸并生成电影级动态字幕。
4. **中英双语界面（EN / 中文）与 NEONCUT 黑曜石霓虹玻璃视觉风格**：
   - 顶部栏提供一键语言切换按钮（`EN / 中文`），并自动同步保存至 `config.json`（`ui_language`）。
5. **通用大模型 API 接入 + ComfyUI 工作流首次导入自动预读匹配**：
   - 支持 ModelScope、OpenAI、DeepSeek、硅基流动 SiliconFlow、OpenRouter、本地 Ollama、vLLM 等任意 OpenAI 兼容接口。
   - 导入任意 ComfyUI API 格式 `.json` 工作流时，系统或 Agent 会自动预读节点连线并匹配输入/输出槽位。

---

## 原生支持的 PIKA H3 ComfyUI 工作流

项目 `workflows/` 目录内置开箱即用的 **PIKA H3 Flex（纯 comfy-core 节点）** 与 **ACE-Step 1.5 XL Turbo** 工作流（同时也兼容旧版 `T2V PIKA H3.json` / `R2V PIKA H3.json` / `FL2V PIKA H3.json` / `ace-step-MUSIC.json` 文件名自动回退）：

| 槽位 | 内置工作流文件 | 引擎家族 | 自动匹配的输入节点 | 输出节点 |
| :--- | :--- | :--- | :--- | :--- |
| **T2V**（文生视频） | [`workflows/video_pika_h3_flex_t2v.json`](workflows/video_pika_h3_flex_t2v.json) | `pika_minimax_h3` | `positive_prompt`、`seed`、`aspect_ratio`、`megapixels`、`duration_s` | `SaveVideo` |
| **I2V**（图生视频） | [`workflows/video_pika_h3_flex_fl2va.json`](workflows/video_pika_h3_flex_fl2va.json) *(自动剥离 `last_frame`)* | `pika_minimax_h3` | `positive_prompt`、`seed`、`duration_s`、`first_frame` | `SaveVideo` |
| **R2V**（多参考图+音频） | [`workflows/video_pika_h3_flex_ref2va.json`](workflows/video_pika_h3_flex_ref2va.json) | `pika_minimax_h3` | `positive_prompt`、`seed`、`aspect_ratio`、`duration_s`、`ref_image_1` (`<Picture 1>`)、`ref_image_2` (`<Picture 2>`) | `SaveVideo` |
| **FL2V**（首尾帧锁定） | [`workflows/video_pika_h3_flex_fl2va.json`](workflows/video_pika_h3_flex_fl2va.json) | `pika_minimax_h3` | `positive_prompt`、`seed`、`duration_s`、`first_frame`、`last_frame` | `SaveVideo` |
| **Music**（连续配乐） | [`workflows/audio_ace_step1_5_xl_turbo.json`](workflows/audio_ace_step1_5_xl_turbo.json) | `ace_step` | `positive_prompt` (`tags`)、`lyrics`、`bpm`、`duration_s`、`keyscale`、`seed` | `SaveAudioAdvanced` |

### ComfyUI 端模型与节点要求
- **视频 / 音频 VAE**：`minimax_h3_video_vae_int8_convrot.safetensors`、`minimax_h3_audio_vae_fp32.safetensors`
- **主模型与节点**：MiniMax-H3 UNET、CLIP 以及 `MiniMaxH3ImageToVideo`、`MiniMaxH3ReferenceToVideo`、`MiniMaxH3AddGuide`、`ResolutionSelector`、`SaveVideo` 等。
- **帧量子时长规范**：PIKA H3 在 24fps 下帧数严格量化为 `17k + 5`（对应 `4.458s ~ 9.417s` 档位），Dreamrunner 会自动约束单镜时长在 `4.0s ~ 10.0s` 之间。

---

## 快速开始

### 环境准备
- **Python 3.10+**
- **FFmpeg**（系统 `PATH` 或随 `imageio-ffmpeg` 自动提供）
- **大模型 API Key**（如 [魔搭社区 ModelScope](https://modelscope.cn/)、OpenAI、DeepSeek、硅基流动或本地 Ollama）
- **ComfyUI**（默认监听 `http://127.0.0.1:8188`，仅策划分镜时可选，拍摄视频和生成配乐时必需）

### 方式一：Windows 一键部署与启动
1. 双击运行 `setup_env.bat`（自动创建 `.venv` 虚拟环境、安装依赖、生成 `config.json` 并运行环境体检）。
2. 双击运行 `Launch_Dreamrunner.bat`（自动打开浏览器 `http://127.0.0.1:8090/`）。
3. 点击顶部栏 **模型与工作流**（`⚡`）填入 API Key 并测试连通性。

### 方式二：Linux / macOS 启动
```bash
chmod +x setup_env.sh launch.sh
./setup_env.sh
./launch.sh
```

---

## CLI 自动安装与 AI Agent 一键部署指南

项目根目录提供 `dreamrunner_cli.py`，支持开发者和各类 AI 编程 Agent（**Claude Code、OpenAI Codex、Gemini CLI、OpenCode、Cursor、Antigravity**）全自动完成环境检测、配置生成与工作流节点预读匹配。

### 常用 CLI 命令

```bash
# 1. 环境体检与工作流节点配置同步
python dreamrunner_cli.py doctor --sync-profiles

# 2. 非交互式一键安装与配置（适合 Agent 直接调用）
python dreamrunner_cli.py install --non-interactive --create-venv --install-deps \
  --provider modelscope \
  --api-key "你的API密钥" \
  --model "Qwen/Qwen3.8-Flash-Next" \
  --comfyui-url "http://127.0.0.1:8188" \
  --lang zh

# 3. 首次导入 ComfyUI 工作流：自动预读输入输出并注册绑定
python dreamrunner_cli.py inspect-workflow path/to/your_workflow.json --register --json

# 4. 测试大模型 API 连通性
python dreamrunner_cli.py test-api
```

### 给 AI Agent 的开箱即用提示词

在项目根目录中直接向 Claude Code、Gemini CLI、OpenCode、Codex、Cursor 或 Antigravity 发送以下指令：

> 请完整下载Github的项目【valky86/Dreamrunner-Studio/】，阅读 [`docs/AGENT_INSTALL.zh-CN.md`](docs/AGENT_INSTALL.zh-CN.md)，使用 `python dreamrunner_cli.py install --non-interactive --create-venv --install-deps --json` 自动完成 Dreamrunner Studio 部署，运行 `python dreamrunner_cli.py doctor --json` 验证 Python 依赖、FFmpeg 和 ComfyUI 连通性；当我提供自定义的 ComfyUI `.json` 工作流时，请执行 `python dreamrunner_cli.py inspect-workflow <文件路径> --register --json` 预读并核对所有输入输出节点映射，确认无误后启动 `python run.py`。

完整 Agent 参数规范与故障排查请查看 [`docs/AGENT_INSTALL.zh-CN.md`](docs/AGENT_INSTALL.zh-CN.md)。

---

## 如何接入自定义大模型 API

Dreamrunner 支持 **任意 OpenAI 兼容接口**（ModelScope、OpenAI、DeepSeek、硅基流动 SiliconFlow、OpenRouter、本地 Ollama、vLLM、LM Studio 或自定义中转网关）。

### 方法 1：通过 Web 界面配置（推荐）
1. 点击顶部栏的 **模型与工作流**（`⚡`）。
2. 在 **大模型 API 接口** 标签页选择服务商预设（或选 `自定义 OpenAI 兼容接口`）。
3. 填写 **Base URL**（如 `https://api.deepseek.com/v1`）、**导演主模型 ID**、可选 **视觉审计模型 ID** 及 **API Key 池**（每行一个 Key，支持自动轮询容灾）。
4. 点击 **测试连通性** 验证通过后，点击 **保存模型接口配置**。

### 方法 2：修改 `config.json` 或 `.env`
```json
{
  "api_provider": "deepseek",
  "llm_base_url": "https://api.deepseek.com/v1",
  "llm_model": "deepseek-chat",
  "vision_model": "deepseek-chat",
  "llm_api_keys": ["sk-key-1", "sk-key-2"],
  "thinking_mode": false
}
```
或在 `.env` 中配置 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`、`VISION_MODEL`。

### 方法 3：在代码中添加永久服务商预设
在 [`backend/model_providers.py`](backend/model_providers.py) 的 `PROVIDER_PRESETS` 中新增条目，即可永久出现在 Web UI 下拉框与 CLI `--provider` 参数中。

更多接入示例（如 Ollama 本地大模型、VLM 审片配置等）请参阅 [`docs/CUSTOM_MODEL_AND_WORKFLOW_GUIDE.zh-CN.md`](docs/CUSTOM_MODEL_AND_WORKFLOW_GUIDE.zh-CN.md)。

---

## 如何导入并自动匹配自定义 ComfyUI 工作流

除了开箱即用的 PIKA H3 原生工作流外，Dreamrunner 还能导入**任意第三方 ComfyUI 工作流**（如 Wan2.2、LTX-2、HunyuanVideo、Flux 或魔改版 PIKA H3）。

### 第 1 步：从 ComfyUI 导出 API 格式 JSON
在 ComfyUI 网页端：
1. 点击右上角 **设置（齿轮图标）** -> 开启 **Enable Dev mode Options（开发者模式）**。
2. 点击 **Save (API Format)** 导出 `.json` 文件。
   *（注：如果你误导出了普通画布 UI 格式，Dreamrunner 的预读分析器会立刻识别出 `ui_graph` 并提示你改用 API 格式导出。）*

### 第 2 步：首次导入自动预读与输入/输出节点匹配
- **Web 界面导入**：打开 **模型与工作流** -> **ComfyUI 工作流** 标签页 -> 将 `.json` 拖入虚线框。系统会自动解析拓扑连线并展示 **输入/输出映射预览表**：
  - 自动识别 `positive_prompt`、`negative_prompt`、`seed`、`duration_s`、`frames`、`width`/`height`、`aspect_ratio`、`first_frame`、`last_frame`、`ref_image_1`、`<Picture 2>` (`ref_image_2`)、`ref_audio`
  - 自动识别输出节点（`SaveVideo`、`VHS_VideoCombine`、`SaveAudio*`、`SaveImage`）及所需模型权重文件
  - 选择绑定槽位（`T2V` / `I2V` / `R2V` / `FL2V` / `Music` / `Custom`）并点击 **导入并保存节点映射**。
- **CLI / Agent 命令导入**：
  ```bash
  python dreamrunner_cli.py inspect-workflow my_workflow.json --slot r2v --register --json
  ```

### 第 3 步：运行时节点注入原理
导入后会在 `workflows/profiles/<文件名>.profile.json` 生成映射档案。实际渲染镜头时，[`backend/comfyui_client.py`](backend/comfyui_client.py) 会优先按 `.profile.json` 中记录的 `node_id` 和 `field` 精准注入提示词、种子、分辨率、时长和参考素材，无需修改 Python 代码。

详细节点映射结构与自定义字段调整方式请参阅 [`docs/CUSTOM_MODEL_AND_WORKFLOW_GUIDE.zh-CN.md`](docs/CUSTOM_MODEL_AND_WORKFLOW_GUIDE.zh-CN.md)。

---

## 系统架构

```
                 ┌───────────────────────────────────────────┐
                 │      Dreamrunner Studio Web UI (8090)     │
                 │     EN / 中文 双语 · NEONCUT 黑曜石界面    │
                 └─────────────────────┬─────────────────────┘
                                       │ REST + WebSockets
                                       ▼
                 ┌───────────────────────────────────────────┐
                 │    FastAPI 独立后端 (端口 8090, 0MB 显存)  │
                 └───┬──────────────┬─────────────┬──────────┘
                     │              │             │
        ┌────────────▼───┐   ┌──────▼──────┐   ┌──▼──────────────────┐
        │ OpenAI 兼容    │   │   ComfyUI   │   │  本地 FFmpeg +      │
        │ 大模型 API     │   │  视频引擎   │   │  Captions MCP       │
        │ (ModelScope,   │   │ (PIKA H3 /  │   │  (侧链避让混音,      │
        │  OpenAI,       │   │  ACE-Step / │   │   ASS 矢量动态字幕)  │
        │  DeepSeek,     │   │  自定义 WF) │   └─────────────────────┘
        │  Ollama 等)    │   └─────────────┘
        └────────────────┘
```

---

## 测试与验证

运行全量离线单元测试：
```bash
pytest -q
```
测试覆盖提示词编译、连续性与开拍前审片门禁、Story-Grammar 规划、音量侧链混音、水印合成、OpenAI 兼容服务商预设、ComfyUI 工作流自动预读匹配以及 CLI 工具链。

---

## 致谢与开源协议

- **[deepbeepmeep](https://github.com/deepbeepmeep)** 与 **[Wan2GP / Showrunner](https://github.com/deepbeepmeep/Wan2GP)**：感谢其开创性的 Showrunner 工作室数据模型、FFmpeg 精确合成管线与 SVG 渲染基础。
- **[ggwwbb0310/nanfeng-prompt-nodes-v15](https://github.com/ggwwbb0310/nanfeng-prompt-nodes-v15)**：感谢其提供的 MiniMax-H3 / PIKA H3 多维提示词规范、`<Subject N>` / `<Picture N>` 槽位隔离与连续性准则。

本项目遵循 **WanGP Community License 2.0** 协议，详见 [`LICENSE.txt`](LICENSE.txt)。
