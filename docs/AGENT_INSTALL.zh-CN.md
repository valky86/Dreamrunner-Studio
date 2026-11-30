# Dreamrunner Studio — CLI 自动安装与 AI Agent 部署手册

**[English](AGENT_INSTALL.md)** | **简体中文**

本手册专供 **自主 CLI 编程 Agent**（Claude Code、OpenAI Codex、Gemini CLI、OpenCode、Cursor、Antigravity）及工程部署人员使用，用于一键自动化部署 Dreamrunner Studio，并在用户**首次导入 ComfyUI 工作流**时自动预读拓扑结构并完成输入/输出节点匹配。

---

## 1. 非交互式一键自动化安装

在项目根目录执行：

```bash
python dreamrunner_cli.py install \
  --non-interactive \
  --create-venv \
  --install-deps \
  --provider modelscope \
  --api-key "<USER_API_KEY>" \
  --model "Qwen/Qwen3.8-Flash-Next" \
  --comfyui-url "http://127.0.0.1:8188" \
  --lang zh \
  --port 8090 \
  --json
```

### 支持的 `--provider` 服务商预设

| `--provider` | 默认 Base URL | 默认模型 | 说明 |
| :--- | :--- | :--- | :--- |
| `modelscope` | `https://api-inference.modelscope.cn/v1` | `Qwen/Qwen3.8-Flash-Next` | 支持深度思考模式与无服务器图像编辑（`Qwen/Qwen-Image-2.1-Turbo`） |
| `openai` | `https://api.openai.com/v1` | `gpt-4o` | OpenAI 官方接口 |
| `deepseek` | `https://api.deepseek.com/v1` | `deepseek-chat` | 使用 `deepseek-reasoner` 时可加 `--thinking` |
| `siliconflow` | `https://api.siliconflow.cn/v1` | `Qwen/Qwen3-235B-A22B` | 硅基流动高速模型网关 |
| `openrouter` | `https://openrouter.ai/api/v1` | `qwen/qwen3-235b-a22b` | 多模型聚合网关 |
| `ollama` | `http://127.0.0.1:11434/v1` | `qwen3:14b` | 本地推理，无需 API Key |
| `custom` | 通过 `--base-url` 指定 | 通过 `--model` 指定 | 任意 OpenAI 兼容 `/v1` 服务（vLLM、LM Studio、OneAPI 等） |

---

## 2. 安装后环境体检（`doctor`）

安装完成后务必执行 `doctor --json` 校验环境：

```bash
.venv\Scripts\python.exe dreamrunner_cli.py doctor --sync-profiles --json   # Windows
.venv/bin/python dreamrunner_cli.py doctor --sync-profiles --json           # Linux / macOS
```

Agent 应检查以下 JSON 返回字段：
- `python_ok`：必须为 `true`（Python >= 3.10）
- `packages_ok`：必须为 `true`
- `ffmpeg_ok`：必须为 `true`（系统 `PATH` 或 `imageio-ffmpeg`）
- `api_key_configured`：配置密钥或本地模型后为 `true`
- `comfyui.reachable`：ComfyUI 是否已在 `comfyui_url` 在线
- `workflows`：确认内置 PIKA H3 Flex（`video_pika_h3_flex_*.json`）和 `audio_ace_step1_5_xl_turbo.json` 的映射档案已全部同步

如已填写 API Key，可执行连通性测试：
```bash
python dreamrunner_cli.py test-api --json
```

---

## 3. 首次导入 ComfyUI 工作流：自动预读与输入/输出匹配

当用户首次导入或指定自定义 ComfyUI `.json` 工作流时，Agent 应先执行预读匹配命令：

```bash
python dreamrunner_cli.py inspect-workflow /path/to/workflow.json --register --json
```

### `inspect-workflow` 自动完成的工作

1. **工作流格式检测**：
   - `format == "api_prompt"`：标准 ComfyUI API Prompt 格式，可直接提交执行。
   - `format == "ui_graph"`：普通画布 UI 格式，Agent 应提示用户在 ComfyUI 设置中开启 **Enable Dev mode Options** 并点击 **Save (API Format)** 重新导出。
2. **引擎家族与槽位识别**：
   - 自动识别 `pika_minimax_h3`、`ace_step`、`wan`、`ltx`、`hunyuan`、`flux` 或 `generic_ksampler`。
   - 自动推断 `detected_slot`（`t2v` / `i2v` / `r2v` / `fl2v` / `music` / `t2i` / `i2i`），也可通过 `--slot` 手动指定。
3. **上游连线回溯与输入节点匹配**：
   - `positive_prompt`、`negative_prompt`
   - `seed`、`duration_s`、`frames`、`width`、`height`、`aspect_ratio`
   - `first_frame`、`last_frame`、`ref_image_1`、`ref_image_2`、`ref_audio`
   - `lyrics`、`bpm`、`keyscale`（音乐生成工作流）
4. **输出节点与模型依赖扫描**：
   - 自动匹配 `SaveVideo`、`VHS_VideoCombine`、`SaveAudio*`、`SaveImage`。
   - 列出所有依赖的 `.safetensors` / `.ckpt` / `.gguf` 模型文件清单，便于 Agent 核对用户 ComfyUI `models/` 目录是否齐全。
5. **映射档案持久化**：
   - 生成 `workflows/profiles/<文件名>.profile.json` 并写入 `config.json`（`custom_workflows` 与对应槽位，如不想覆盖默认槽位可加 `--no-bind`）。
   - 若某些自定义节点未能自动匹配，Agent 可直接读取原 JSON 并微调 `.profile.json` 中的对应字段：
     ```json
     "positive_prompt": { "node_id": "6", "field": "text", "class_type": "CLIPTextEncode" }
     ```

---

## 4. 启动服务与健康检查

```bash
python run.py --no-browser --host 127.0.0.1 --port 8090
```
验证接口：
```bash
curl http://127.0.0.1:8090/api/state
curl http://127.0.0.1:8090/api/workflows
```
