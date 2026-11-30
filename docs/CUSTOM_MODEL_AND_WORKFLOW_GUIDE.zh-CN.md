# 自定义大模型 API 与 ComfyUI 工作流接入完全指南

**[English](CUSTOM_MODEL_AND_WORKFLOW_GUIDE.md)** | **简体中文**

---

## 第一部分：接入自定义大模型 API

Dreamrunner Studio 基于标准 OpenAI SDK (`openai.OpenAI`) 发起对话与视觉分析请求，因此任何提供 `/v1/chat/completions` 的云端或本地推理引擎均可直接接入。

### 1.1 配置字段说明（`config.json` 与 `.env`）

| `config.json` 字段 | 环境变量 | 说明 |
| :--- | :--- | :--- |
| `api_provider` | `API_PROVIDER` | 服务商预设 ID（`modelscope`、`openai`、`deepseek`、`siliconflow`、`openrouter`、`ollama`、`custom`） |
| `llm_base_url` | `LLM_BASE_URL` | 以 `/v1` 结尾的接口地址 |
| `llm_api_keys` | `LLM_API_KEY` | API 密钥列表（支持多 Key 自动轮询容灾） |
| `llm_model` | `LLM_MODEL` | 负责策划与分镜编译的导演主模型 ID |
| `vision_model` | `VISION_MODEL` | 可选：用于角色图片描述与成片审片的视觉模型 ID |
| `thinking_mode` | — | `true` 为 Qwen3.8 / DeepSeek-R1 开启推理思考流；OpenAI 等非思考模型建议设为 `false` |

### 1.2 接入本地 Ollama / vLLM 示例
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

### 1.3 在代码中添加内置预设
编辑 [`backend/model_providers.py`](../backend/model_providers.py)，向 `PROVIDER_PRESETS` 字典追加一项即可让其出现在 Web 下拉框和 CLI `--provider` 选项中。

---

## 第二部分：PIKA H3 原生工作流与第三方 ComfyUI 工作流接入

### 2.1 Dreamrunner 内置的 PIKA H3 Flex 原生工作流机制
- `workflows/video_pika_h3_flex_t2v.json`：文生视频（`MiniMaxH3ImageToVideo` 无参考图模式）
- `workflows/video_pika_h3_flex_fl2va.json`：首尾帧插值与图生视频（节点 148 首帧 + 节点 147 尾帧 -> 5s 商业产品防变形锁定；I2V 单图模式下自动剥离节点 147）
- `workflows/video_pika_h3_flex_ref2va.json`：角色/物体多图参考与口型同步（`MiniMaxH3ReferenceToVideo` 动态挂载 `<Picture 1>` / `<Picture 2>` 与 `MiniMaxH3AddGuide`）
- `workflows/audio_ace_step1_5_xl_turbo.json`：连续无接缝长篇配乐（`TextEncodeAceStepAudio1.5` -> `SaveAudioAdvanced`）

### 2.2 导入并自动匹配任意第三方 ComfyUI 工作流（Wan2.2、LTX-2、HunyuanVideo、Flux 等）
1. **导出 API 格式 JSON**：在 ComfyUI 设置中勾选 *Enable Dev mode Options*，点击 **Save (API Format)** 导出 `.json`。
2. **首次导入自动预读匹配**：
   - **Web 界面**：顶部栏 **模型与工作流** -> **ComfyUI 工作流** -> 拖入 `.json` 文件，系统即时列出所有自动匹配的输入输出节点。
   - **CLI / Agent**：`python dreamrunner_cli.py inspect-workflow path/to/workflow.json --slot t2v --register`
3. **查看或微调映射档案（`.profile.json`）**：
   生成于 `workflows/profiles/<文件名>.profile.json`：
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
   每次执行拍摄时，[`backend/comfyui_client.py`](../backend/comfyui_client.py) 都会优先读取 `.profile.json` 中的 `(node_id, field)` 精准注入运行时参数。
