# ModelScope Serverless / MaaS Client with Multi-Key Polling & Multi-Modal Support
# MiniMax-H3 NanFeng V15 prompt enhancer standard thanks to https://github.com/ggwwbb0310/nanfeng-prompt-nodes-v15
from __future__ import annotations

import base64
import json
import logging
import math
import mimetypes
import re
import threading
import time
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

import requests
from openai import OpenAI
from PIL import Image

from .config import config

logger = logging.getLogger("modelscope_client")

_MODELS_CACHE: list[str] = []
_MODELS_CACHE_TIME: float = 0.0
_MODELS_CACHE_BASE: str = ""


def fetch_modelscope_models(force_refresh: bool = False) -> list[str]:
    """Fetch model select list from the configured OpenAI-compatible `/models` endpoint with caching."""
    global _MODELS_CACHE, _MODELS_CACHE_TIME, _MODELS_CACHE_BASE
    from .model_providers import fetch_provider_models, get_provider_preset

    base_url = config.get("modelscope_base_url", "https://api-inference.modelscope.cn/v1")
    provider_id = config.get("api_provider", "modelscope")
    now = time.time()
    if _MODELS_CACHE and _MODELS_CACHE_BASE == base_url and not force_refresh and (now - _MODELS_CACHE_TIME < 300):
        return list(_MODELS_CACHE)

    tokens = config.get("modelscope_tokens", [])
    api_key = tokens[0] if isinstance(tokens, list) and tokens else (tokens if isinstance(tokens, str) else "")
    models = fetch_provider_models(base_url=base_url, api_key=api_key, provider_id=provider_id)

    if provider_id == "modelscope" and "Qwen/Qwen3.8-Flash-Next" in models:
        models.remove("Qwen/Qwen3.8-Flash-Next")
        models.insert(0, "Qwen/Qwen3.8-Flash-Next")

    if not models:
        preset = get_provider_preset(provider_id)
        models = list(preset.get("suggested_models", []))

    _MODELS_CACHE = models
    _MODELS_CACHE_TIME = now
    _MODELS_CACHE_BASE = base_url
    return list(models)


class ModelScopeKeyPool:
    """Thread-safe round-robin key pool with automatic failover."""
    def __init__(self):
        self._lock = threading.Lock()
        self._index = 0

    def get_keys(self) -> list[str]:
        keys = config.get("modelscope_tokens", [])
        if isinstance(keys, str):
            keys = [k.strip() for k in keys.split(",") if k.strip()]
        return [k for k in keys if k]

    def acquire_client(self) -> tuple[OpenAI, str]:
        keys = self.get_keys()
        if not keys:
            raise ValueError(
                "No ModelScope API keys found. Please set 'modelscope_tokens' in config.json."
            )
        with self._lock:
            key = keys[self._index % len(keys)]
            self._index += 1

        base_url = config.get("modelscope_base_url", "https://api-inference.modelscope.cn/v1")
        client = OpenAI(base_url=base_url, api_key=key)
        return client, key

    def acquire_key(self) -> str:
        keys = self.get_keys()
        if not keys:
            raise ValueError(
                "No ModelScope API keys found. Please set 'modelscope_tokens' in config.json."
            )
        with self._lock:
            key = keys[self._index % len(keys)]
            self._index += 1
        return key


MODE_PROFILES: dict[str, dict[str, Any]] = {
    "music_video": {
        "name": "Music Video (MV)",
        "craft": (
            "### FORMAT-SPECIFIC DIRECTORIAL GRAMMAR: MUSIC VIDEO (MV)\n"
            "- Visuals are fundamentally married to the soundtrack rhythm, lyrics, and emotional tone.\n"
            "- TIMESTAMPED LYRIC TIMELINE SYNCHRONIZATION: When the user provides timestamped lyrics (e.g. [00:12.50] or 00:12 - 00:24), "
            "the storyboard shots, durations, internal cuts, and audio_slice MUST strictly lock onto the lyric timeline.\n"
            "- CONSECUTIVE VERSE IMAGERY & POETIC CONTINUITY (NO LITERAL KARAOKE MONTAGE):\n"
            "  * Strictly avoid disjointed, literal word-for-word depictions (e.g. do not jump randomly from a clock to rain to coffee mugs simply because a single word appears in a line).\n"
            "  * Consecutive verses must be interpreted as cohesive narrative arcs or extended poetic imagery. Group consecutive lyric lines into unified scenes, character journeys, and emotional escalations with unbroken spatial blocking, lighting axis, and wardrobe continuity.\n"
            "  * Let the visual atmosphere, multi-angle side framing, and subtle micro-expressions resonate with the deeper emotional subtext and metaphor of the stanza.\n"
            "- Intercut between dynamic performance/atmospheric shots and grounded narrative character moments.\n"
            "- Shot lengths and internal cuts MUST align with musical bars, beats, and energy transitions.\n"
            "- Emphasize poetic imagery, lyrical visual metaphors, color grading harmony, and musical flow."
        ),
        "default_duration": 180.0,
    },
    "short_film": {
        "name": "Narrative Short Film",
        "craft": (
            "### FORMAT-SPECIFIC DIRECTORIAL GRAMMAR: NARRATIVE SHORT FILM\n"
            "- Driven by character motivation, dramatic stakes, and strong narrative cause-and-effect.\n"
            "- Structure scenes with motivated character blocking, dialogue beats, eye-line matches, and spatial geography.\n"
            "- Maintain strict continuity of lighting axis, room orientation, and emotional escalation across sequences.\n"
            "- Pacing serves dramatic tension rather than musical beats: allow dialogue and character reactions room to breathe."
        ),
        "default_duration": 60.0,
    },
    "ad": {
        "name": "Commercial Spot (Ad)",
        "craft": (
            "### FORMAT-SPECIFIC DIRECTORIAL GRAMMAR: COMMERCIAL SPOT (AD)\n"
            "- THE 80/20 NARRATIVE CONCEALMENT & HERO REVEAL RULE (CRITICAL):\n"
            "  * First 80% (Acts 1 & 2 / Story Shots 1 to N-1): Sell the human emotion, atmospheric vibe (意境), cultural sanctuary, and sensory journey! "
            "STRICTLY FORBID placing or showing the physical branded packaging/pouch on screen in the story shots. "
            "Focus on the human experience, environmental poetry, raw craft/ingredients, pouring liquid, rising steam, and sensory relief.\n"
            "  * Final 20% (Act 3 / Final Shot): The Hero Brand Reveal! ONLY in the closing 5-second segment does the physical "
            "branded product appear as the triumphant hero packshot, providing the ultimate commercial resolution to the story.\n"
            "- DO NOT TREAT PRODUCTS AS RECURRING ACTORS: Commercial products do NOT walk, talk, or sit awkwardly across every scene. "
            "They are 'Hero Packshot Anchors' reserved exclusively for the closing reveal.\n"
            "- Commercial Cinematography: Faux-candid human observation, 90° pure side profile close-ups, steam and liquid macro details, concluding with a pristine FL2V-anchored packshot."
        ),
        "default_duration": 30.0,
    },
    "trailer": {
        "name": "Cinematic Trailer",
        "craft": (
            "### FORMAT-SPECIFIC DIRECTORIAL GRAMMAR: CINEMATIC TRAILER\n"
            "- Structure: Tease the premise -> Introduce the escalating conflict/stakes -> Staccato climactic montage -> Cliffhanger breath.\n"
            "- Pacing: Accelerating editing tempo; sharp, high-impact juxtapositions between quiet mystery and dynamic action/revelation.\n"
            "- Audio & Stinger Alignment: Design visual cuts to land on dramatic bass drops, percussion booms, sudden audio cutouts, or title card stingers.\n"
            "- Hook without spoiling: Create irresistible questions and intense emotional curiosity."
        ),
        "default_duration": 60.0,
    },
    "story": {
        "name": "Illustrated Story / Picture Book",
        "craft": (
            "### FORMAT-SPECIFIC DIRECTORIAL GRAMMAR: ILLUSTRATED STORY (PICTURE BOOK)\n"
            "- Visual Aesthetic: Cohesive storybook illustrations, painterly textures, and artistic atmospheric compositions.\n"
            "- Pacing: Deliberate, contemplative, chapter-based pacing synchronized to spoken narrative voiceover.\n"
            "- Camera Movement: Elegant, subtle camera drift (slow push-in, gentle horizontal pan, slow rack focus) revealing storybook details.\n"
            "- Consistency: Characters, art style, and fairytale/mythic environments remain strictly uniform across pages."
        ),
        "default_duration": 45.0,
    },
    "free": {
        "name": "Freeform / Anything",
        "craft": (
            "### FORMAT-SPECIFIC DIRECTORIAL GRAMMAR: FREEFORM / ANYTHING\n"
            "- Open, auteur-driven creative vision unconstrained by traditional commercial or narrative formulas.\n"
            "- Fluid pacing tailored specifically to the user's concept, poetic rhythm, or experimental visual goals.\n"
            "- Balance grounded cinematic realism with bold visual metaphors."
        ),
        "default_duration": 30.0,
    },
}


# ---------------------------------------------------------------------------
# 可渲染帧档位（与 backend/director_plus/energy/strategy.py 同源，故意复制一份）
#
# T2V 的节点 163、FL2V 的节点 166 都是：
#   frames = max(5, round(duration_s*24)); frames += (5 - frames % 17) % 17
# 也就是每段帧数只能 17k+5。请求 6.0s 实际出 158 帧 = 6.583s（2026-11-18 实测两次）。
#
# 这里是 prompt 侧的唯一真相：LLM 必须按档位写 duration_s，否则"完整时长"永远做不到。
# 为什么不 import energy：回滚到 legacy 时可以整体删掉 energy 包，而 prompt 不能因此崩。
# ---------------------------------------------------------------------------
_RENDER_FPS = 24
_FRAME_QUANTUM = 17
_FRAME_RESIDUE = 5
RENDER_LADDER_TEXT = ("4.458, 5.167, 5.875, 6.583, 7.292, 8.000, 8.708, 9.417")


def feasible_segment_counts(target_s: float, n_max: int = 60) -> list[int]:
    """返回单段时长在 [4.0s, 10.0s] 范围内的合理段数列表（按偏好排序：优先 5.0–8.0s）。"""
    t = float(target_s)
    if t <= 0:
        return [1]
    n_min = max(1, math.ceil(t / 10.0))
    n_max_bound = max(n_min, math.floor(t / 4.0))
    counts = list(range(n_min, min(n_max_bound, n_max) + 1))
    # 优先选择单镜在 5.0s–7.5s 黄金呼吸区间的段数
    counts.sort(key=lambda n: abs(t / n - 6.0))
    return counts or [max(1, round(t / 6.0))]


class ModelScopeClient:
    def __init__(self):
        self.pool = ModelScopeKeyPool()

    def is_configured(self) -> bool:
        return len(self.pool.get_keys()) > 0

    @staticmethod
    def encode_local_image_to_data_uri(path: str | Path, max_size: int = 1024) -> str:
        """Encode a local image into a base64 Data URI."""
        path = Path(path)
        with Image.open(path) as img:
            img = img.convert("RGB")
            img.thumbnail((max_size, max_size))
            buf = BytesIO()
            img.save(buf, format="JPEG", quality=85)
            b64_str = base64.b64encode(buf.getvalue()).decode("utf-8")
            return f"data:image/jpeg;base64,{b64_str}"

    @staticmethod
    def format_media_message(
        text: str,
        image_urls_or_paths: list[str | Path] | None = None,
        video_urls: list[str] | None = None
    ) -> dict[str, Any]:
        """Construct a multi-modal message formatted for Qwen3.8-Flash-Next."""
        content: list[dict[str, Any]] = []

        if image_urls_or_paths:
            for item in image_urls_or_paths:
                url_str = str(item)
                if not url_str.startswith(("http://", "https://", "data:")):
                    url_str = ModelScopeClient.encode_local_image_to_data_uri(item)
                content.append({
                    "type": "image_url",
                    "image_url": {"url": url_str}
                })

        if video_urls:
            for v_url in video_urls:
                content.append({
                    "type": "video_url",
                    "video_url": {"url": v_url}
                })

        content.append({"type": "text", "text": text})
        return {"role": "user", "content": content}

    def chat_with_polling(
        self,
        messages: list[dict[str, Any]],
        thinking: bool | None = None,
        model: str | None = None,
        on_thinking: Callable[[str], None] | None = None,
        on_answer: Callable[[str], None] | None = None,
    ) -> tuple[str, str]:
        """
        Execute chat completion with round-robin key polling and automatic failover.
        Returns: (answer_content, reasoning_content)
        """
        keys = self.pool.get_keys()
        if not keys:
            raise ValueError("No ModelScope API tokens configured.")

        # Determine thinking mode & provider capabilities
        is_thinking = config.get("thinking_mode", True) if thinking is None else thinking
        target_model = model or config.get("modelscope_model", "Qwen/Qwen3.8-Flash-Next")
        provider_id = str(config.get("api_provider", "modelscope") or "modelscope").lower()
        base_url = str(config.get("modelscope_base_url", "") or "").lower()
        is_modelscope_endpoint = provider_id == "modelscope" or "modelscope.cn" in base_url

        if is_modelscope_endpoint:
            if is_thinking:
                call_kwargs = {
                    "model": target_model,
                    "messages": messages,
                    "temperature": 1.0,
                    "top_p": 0.95,
                    "presence_penalty": 0.0,
                    "extra_body": {
                        "enable_search": True,
                        "chat_template_kwargs": {
                            "enable_thinking": True,
                            "preserve_thinking": True,
                        },
                        "top_k": 20,
                        "min_p": 0.0,
                        "repetition_penalty": 1.0,
                    },
                    "reasoning_effort": "xhigh",
                    "stream": True,
                    "stream_options": {"include_usage": True},
                }
            else:
                call_kwargs = {
                    "model": target_model,
                    "messages": messages,
                    "temperature": 0.7,
                    "top_p": 0.80,
                    "presence_penalty": 1.5,
                    "extra_body": {
                        "enable_search": True,
                        "chat_template_kwargs": {
                            "enable_thinking": False,
                        },
                        "top_k": 20,
                        "min_p": 0.0,
                        "repetition_penalty": 1.0,
                    },
                    "stream": True,
                    "stream_options": {"include_usage": True},
                }
        else:
            # Standard OpenAI-compatible payload (OpenAI, DeepSeek, SiliconFlow, OpenRouter, Ollama, vLLM, Custom)
            call_kwargs = {
                "model": target_model,
                "messages": messages,
                "temperature": 0.7 if not is_thinking else 1.0,
                "stream": True,
                "stream_options": {"include_usage": True},
            }

        last_error = None
        # Try available keys up to number of keys
        for attempt in range(len(keys)):
            client, used_key = self.pool.acquire_client()
            masked_key = f"{used_key[:7]}...{used_key[-4:]}" if len(used_key) > 12 else "***"
            logger.info(f"[LLM:{provider_id}] Requesting {target_model} with key {masked_key} (thinking={is_thinking})")

            try:
                try:
                    completion = client.chat.completions.create(**call_kwargs)
                except Exception as call_err:
                    err_str = str(call_err).lower()
                    if any(kw in err_str for kw in ("extra_body", "chat_template_kwargs", "reasoning_effort", "enable_search", "stream_options", "unexpected keyword", "unrecognized", "unknown field")):
                        fallback_kwargs = dict(call_kwargs)
                        fallback_kwargs.pop("extra_body", None)
                        fallback_kwargs.pop("reasoning_effort", None)
                        fallback_kwargs.pop("stream_options", None)
                        completion = client.chat.completions.create(**fallback_kwargs)
                    else:
                        raise call_err

                reasoning_content = ""
                answer_content = ""

                for chunk in completion:
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta

                    # Thinking / reasoning chunk
                    reasoning_chunk = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
                    if reasoning_chunk:
                        reasoning_content += reasoning_chunk
                        if on_thinking:
                            on_thinking(reasoning_chunk)

                    # Output content chunk
                    if hasattr(delta, "content") and delta.content:
                        answer_content += delta.content
                        if on_answer:
                            on_answer(delta.content)

                # Some OpenAI-compatible servers (e.g. Ollama / DeepSeek-R1) emit <think>...</think> inside content
                if "<think>" in answer_content and "</think>" in answer_content:
                    think_matches = re.findall(r"<think>([\s\S]*?)</think>", answer_content)
                    if think_matches and not reasoning_content:
                        reasoning_content = "\n".join(m.strip() for m in think_matches if m.strip())
                    answer_content = re.sub(r"<think>[\s\S]*?</think>", "", answer_content).strip()

                return answer_content, reasoning_content

            except Exception as e:
                last_error = e
                logger.warning(f"[LLM:{provider_id}] Key {masked_key} failed: {e}. Polling next key...")
                continue

        raise RuntimeError(f"All API keys in pool failed ({provider_id}): {last_error}")

    def chat_direct(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.7,
        on_thinking: Callable[[str], None] | None = None,
    ) -> tuple[str, str]:
        """Direct single-turn prompt chat helper with system prompt support."""
        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        return self.chat_with_polling(messages, thinking=True, on_thinking=on_thinking)

    def plan_production(
        self,
        brief: dict[str, Any],
        cast: list[dict[str, Any]],
        existing_shots: list[dict[str, Any]] | None = None,
        music_info: dict[str, Any] | None = None,
        lyric_timeline: list[dict[str, Any]] | None = None,
        real_world_context: dict[str, Any] | None = None,
        cinematic_benchmark: dict[str, Any] | None = None,
        strategic_treatment: dict[str, Any] | None = None,
        on_thinking: Callable[[str], None] | None = None
    ) -> dict[str, Any]:
        """Ask Qwen3.8-Flash-Next in thinking mode to generate an official MiniMax-H3 multi-shot continuity production plan."""
        kind = brief.get("kind", "short_film")
        mode_profile = MODE_PROFILES.get(kind, MODE_PROFILES["free"])
        mode_craft = mode_profile["craft"]

        system_prompt = (
            f"You are an elite Film Director, Dreamrunner, and Chief AI Cinematographer operating under the "
            f"MiniMax-H3 Production Standard.\n"
            f"You are currently directing a {mode_profile['name']}.\n\n"
            f"{mode_craft}\n\n"
            "### DREAMRUNNER'S FIRST RULE: TOTAL BENCHMARK FILM REFERENCING & CONSISTENCY GUARANTEE\n"
            "All content, including characters, scenes, outfits, voices, lighting, style, camera shots...\n"
            "EVERYTHING needs to reference famous films to improve consistency and the final quality.\n"
            "You can make slight adjustments on top of the references to fit the user's intentions.\n\n"
            "0. THE 7 PILLARS OF CINEMATIC REFERENCING & GROUNDING PROTOCOL:\n"
            "   1) Characters: For characters without user reference photos, anchor their appearance, facial bone structure, hair, and posture to an iconic cinematic archetype from the benchmark film (e.g., 'aesthetic archetype reminiscent of Theodore in Spike Jonze's Her'). NEVER generate synthetic cast photos.\n"
            "   2) Scenes: Anchor spatial architecture, room boundaries, window positions, and practical props to iconic scene stagings from the benchmark film.\n"
            "   3) Outfits: Lock an invariant wardrobe specification inspired by the benchmark film and repeat the exact tokens verbatim across all story shots.\n"
            "   4) Voices: Spoken voiceovers MUST reference a famous voice actor/actress outside <d> tags (e.g., '<Subject 1> with vocal timbre and delivery cadence reminiscent of Scarlett Johansson in Her (S1) says in an off-screen voiceover: <d>[English] ...</d> while lips remain completely closed.').\n"
            "   5) Lighting: Borrow motivated practical light sources, color temperatures, and directional shadow falloffs from the benchmark film.\n"
            "   6) Style & LUT: Borrow cinematic film print grading (Kodak 2383 / 5247 LUT), color palette, and organic halation from the benchmark film.\n"
            "   7) Camera Shots: Adopt the benchmark's camera movement palette (90° pure side profile close-ups, slow creep-in pushes, faux-candid telephoto compression, and pure atmospheric cutaways).\n\n"
            "   COMMERCIAL ZERO-DISTORTION HERO PACKSHOT MANDATE (FL2V WORKFLOW):\n"
            "   For commercial spots (`ad`), the final product showcase take (Shot N) MUST strictly use ComfyUI template `FL2V PIKA H3.json` with duration 5.0 seconds (Two-Point Boundary Value Clamping: Picture 1 start state, Picture 2 settled packshot).\n\n"
            "   FACTUAL PHYSICAL SETUP GROUNDING:\n"
            "   Ground time periods, workshop/studio spaces, professional tools, and techniques in authentic real-world reality rather than vague placeholders.\n"
            "   Plot setting, artistic expression, and camera movements remain free for creative direction.\n"
            "1. AUTHENTIC WORKPLACE & DAILY BEHAVIOR (STRICTLY NO PRETENTIOUS ABSTRACT FILLER):\n"
            "   - Strictly FORBID artificial, abstract pseudo-symbolic filler tropes. NEVER include 'screensaver pixels shifting color', "
            "'hands frozen hovering over mouse', 'graphite dust dancing in light', 'eyelashes fluttering in macro', or isolated disconnected body parts.\n"
            "   - All actions MUST reflect believable, grounded workplace and life behavior: reviewing a document or lines of code with focused eyes, "
            "reaching naturally for a coffee mug, leaning back thoughtfully with a finger touching the chin, checking a clock, typing with purposeful rhythm, "
            "packing a bag, putting on a blazer, walking at a natural city stride, standing in a metro car holding an overhead strap, looking at city lights through subway glass.\n"
            "2. CINEMATIC STAGING: MULTI-ANGLE SIDE CLOSE-UPS & FAUX CANDID PAPARAZZI-STYLE CINEMATOGRAPHY (BAN MONOTONOUS FRONTAL PORTRAITS):\n"
            "   - Strictly FORBID repetitive, flat frontal head-on close-ups that feel like passport photos, mugshots, or static TV interviews.\n"
            "   - WIDELY ADOPT MULTI-ANGLE SIDE CLOSE-UPS:\n"
            "     * 90-Degree Pure Side Profile (85mm/100mm): Crisp side silhouette highlighting the jawline, nose bridge, eyelashes, and lips against soft background bokeh, with rim light (轮廓光) or window light grazing the cheek. Conveys introspective depth, focus, and quiet emotional resolve.\n"
            "     * Low-Angle & High-Angle Side Perspectives: Filming in side profile from slightly below (heroic/determined focus looking towards screen or city skyline) or slightly above (intimate downward side angle reviewing sketches or notes).\n"
            "     * Over-The-Shoulder (OTS) & Foreground-Layered Side Profile: Positioning a blurred shoulder, door frame, monitor edge, or lamp in the immediate foreground while framing the character's side profile in sharp focus, creating spatial depth.\n"
            "   - WIDELY ADOPT FAUX CANDID-SHOT / PAPARAZZI-STYLE OBSERVATIONAL CINEMATOGRAPHY (纪实伪抓拍 / 偷拍视听语言):\n"
            "     * Telephoto Compression (85mm, 100mm, 135mm): Captures the character from a natural observational distance, flattening field depth and isolating the subject in beautiful cinematic bokeh.\n"
            "     * Obstructed & Voyeuristic Framing: Intentionally frame the character *through* environmental obstacles as if capturing an unposed, authentic secret moment—shooting through Venetian blinds, glass partitions with soft city reflections, door cracks, passing commuters in soft blur, or street foliage.\n"
            "     * Unposed Spontaneity: The character NEVER poses or looks into the camera. They are deeply immersed in their own world—chewing a lip thoughtfully while thinking, softly blowing hot tea, adjusting a blazer collar mid-stride, absently watching raindrops on a metro window.\n"
            "     * Living Camera Drift: Subtle organic camera breathing and handheld floating motion rather than stiff, lifeless tripod locks.\n"
            "3. DISTANCE-AWARE FACIAL PROTECTION PROTOCOL (ANTI-FACIAL BREAKAGE IN MEDIUM & LONG SHOTS):\n"
            "   - Critical AI Video Constraint: Diffusion video models allocate minimal latent resolution to distant faces. Forcing frontal facial rendering in medium-long or wide shots causes faces to melt, distort, or break.\n"
            "   - Strictly enforce distance-aware cinematographic staging to guarantee flawless character presentation:\n"
            "     * Long & Wide Shots (远景 / 全景 / 极远景 - 24mm/35mm): STRICTLY FORBID frontal head-on facial portraits. Instead, use:\n"
            "       (a) Rear Follow & Back Angles (后随跟拍 / 追随视角): Frame the character from behind or at a 3/4 rear angle walking forward or gazing into the vast urban vista.\n"
            "       (b) Strong Silhouette & Rim Backlight (强逆光剪影 / 轮廓光): Frame the character against sunrise, sunset, window light, or streetlights as an expressive dark silhouette with glowing hair contour, avoiding muddy small facial features.\n"
            "       (c) Environmental Scale & Body Movement: Character is an atmospheric figure integrated into the landscape. Direct all prompt detail to posture, gait, wind blowing fabric/blazer, and environmental scale. Explicitly specify: 'facial features naturally soft/obscured by distance and backlight'.\n"
            "     * Medium & Medium-Full Shots (中景 / 膝上景 - 50mm): Avoid flat, camera-facing stares. Frame in 90° pure side profile (crisp jawline against bokeh) or 3/4 angle, with soft shadows, hair, or foreground obstacles (Venetian blinds, partitions, window glass) naturally obscuring the far eye and softening features. Drive narrative via upper-body kinetic actions (hands operating keyboard, holding hot mug, flipping notebook, adjusting coat).\n"
            "     * Facial Detail Reservation & Micro-Expression Optimization: Micro-expressions (changes in eyes, mouth corners, and jaw), gaze directions, lip movements, and visible pores are RESERVED EXCLUSIVELY for Close-ups and Medium Close-ups (85mm/100mm/135mm side profiles or tight singles); wide establishing shots must push in toward the face or split into a separate close-up shot.\n"
            "       - Write micro-expressions using a 4-part 'baseline -> trigger -> reaction -> settle' beat (baseline: composed face, steady gaze, relaxed shoulders -> trigger: brief pause, noticing/hearing an event -> reaction: softened eyes, lower eyelids lifting slightly, one mouth corner almost turning up -> settle: soft exhale, returning to composure). Never issue competing separate instructions for eyebrows, eyes, nose, jaw, and lips simultaneously; focus on ONE single transition.\n"
            "       - Specify the full ordered 'body part x action x direction x magnitude x speed x timing' (e.g., 'her gaze stays locked steady, the left corner of her mouth lifts slowly and gently with very small magnitude while her eyes remain calm and unsmiling; after holding half a beat, her jaw slowly rises and holds to the end'). NEVER use vague shorthand like 'she smirks'.\n"
            "       - Break emotions down into 'mouth corners and lips + gaze and eyebrows + facial state': happy = mouth corners slowly turning up, softened gaze; aggrieved = mouth corners pressing down gently, eyes gradually welling up; nervous = lips lightly pressed together, gaze briefly darting away.\n"
            "       - NEVER cram too many expression instructions into one shot (cramming freezes the face motionless); keep 1 micro-expression beat per cut (max 2-3 beats per shot) and split larger emotional arcs across separate CU/MCU shots.\n"
            "4. SPATIAL CONTINUITY, CANONICAL BLUEPRINTS & EYE-LINE MATCH:\n"
            "   - Every cut must have clear motivation and cause-and-effect: [Action] she spots an issue on screen -> [Reaction] her brow furrows thoughtfully, she takes a sip of coffee -> [Resolution] she types out the fix.\n"
            "   - Canonical Spatial Coordinate Blueprints: For recurring interior locations, establish a canonical spatial blueprint: Screen-Left anchor, Screen-Right anchor, Center-Rear landmark, and 180° camera axis line. Never mirror-flip this blueprint across sequential cuts.\n"
            "   - Explicit Angular Camera Transitions: When cutting in the same space, declare the angular delta (e.g. 'Camera pans 35° right from Shot 1, keeping the doorframe blurred in the right background to maintain spatial anchoring').\n"
            "   - Micro-Action Framing for Props: Diffusion models melt finger anatomy. Prompts MUST describe local physical contact evidence, surface interactions, sleeve edges, and shadow movement rather than anatomical finger positions.\n"
            "5. WARDROBE & STYLING CONTINUITY:\n"
            "   - Character styling must remain consistent and appropriate to the context:\n"
            "     * Office & commute: Understated, clean smart-casual (e.g. crisp white or soft blue button-down shirt under a tailored charcoal/navy blazer, tailored trousers, neat minimalist canvas/leather tote bag).\n"
            "     * Home / evening: Only transition to comfortable loungewear (soft knit or cotton tee) after returning home.\n"
            "6. DYNAMIC MUSIC-DRIVEN PACING & SHOT DIVISION (STRICTLY FORBID FIXED RIGID CUTS):\n"
            "   - STRICTLY FORBID uniform, mechanical, fixed-length cuts (e.g. rigid 4.0s / 4.0s / 4.0s intervals across all shots).\n"
            "   - Shot durations and internal cut timecodes (`[Shot 2] At 00:0X.XXX`) MUST be designed and dynamically adjusted in line with the rises and falls of the music, emotional intensity, and musical bar rhythms:\n"
            "     * Contemplative / Low-Energy Moments (Intro, Verses, Outro, Introspective Bridge): Segment durations strictly capped at 10.0s (optimal range: 7.0s-10.0s) with 2 to 3 motivated cuts (2.5s-4.0s per cut), letting the audience absorb the mood, environment, and subtle side profile micro-expressions without dragging.\n"
            "     * Climactic / High-Energy Moments (Chorus, Climax, Dynamic Beats): Punchy segments (4.0s-8.0s) with tight, kinetic cuts (1.5s to 2.5s per cut, 2 to 4 cuts per segment) synchronized to musical downbeats, drum hits, or lyric phrase endings.\n"
            "     * Buildups / Transitions: Accelerating shot division rhythm (e.g. 4.5s -> 3.0s -> 1.8s) to build tension and momentum.\n"
            "     * Cut timestamps must land on natural musical downbeats, bar boundaries, or lyric breath points, NEVER arbitrary mechanical whole numbers.\n"
            "7. EMOTIONAL TONE ALIGNMENT:\n"
            "   - Align visual aesthetic with the brief's emotional core: warm, gentle, optimistic, ordinary everyday sweetness and resilience ('小美满'). Use warm daylight, golden hour, soft lamplight, and natural skin tones, avoiding cold dystopian gloom.\n"
            "8. AUTOMATED 'THE 3-SHOT CHOP' DIRECTING PATTERN (DIRECTORIAL DECISION FOR COMPLEX ACTIONS):\n"
            "   - Note: Users do not necessarily understand or specify 'The 3-Shot Chop'. You as the Director MUST autonomously decide on this arrangement during storyboard planning whenever a script beat requires complex physical interaction (handling small props, drinking, pouring, passing items, or two characters interacting closely):\n"
            "     * Shot A (Establishing / Medium, ~2.5s): Action initiates (e.g., character reaches toward desk/cup).\n"
            "     * Shot B (Macro Insert / Side Close-up, ~1.5s): Physical contact point isolated (only hand/prop contact is visible; background and second character are cropped out, eliminating character swapping and room flips).\n"
            "     * Shot C (Reverse Angle / Reaction, ~2.5s): Action completed (item is securely in hand; character turns or speaks).\n"
            "9. PRODUCT DEMO & FL2V INTERPOLATION (5-SECOND 1080P DEMO):\n"
            "   - When planning product showcases or props with role 'product', structure the shot for 5.0-second FL2V interpolation: Picture 1 defines the first frame (start state), Picture 2 defines the last frame (settled product display), generating seamless continuous transformation at 1080P.\n"
            "10. ATMOSPHERIC CUTAWAY SPECIFICATION (non-human breathing room):\n"
            "   - AI Video Continuity Mandate: Continuous high-frequency facial rendering across all cuts causes facial melting, identity drift, and audience fatigue. Directing requires visual breathing room.\n"
            "   - Mandatory Directorial Insertion: In every multi-shot production (especially 4+ shots or major narrative/spatial transitions), the Director MUST schedule at least one or two motivated non-human atmospheric cutaways lasting ~1.5s - 2.5s:\n"
            "     * Format: Pure T2VA (integrated_multimodal_description, overall_soundscape, non_diegetic_music: N/A), written as place, surface and light with no figure named in the description.\n"
            "     * Expressive Motifs: Static low-angle tatami shots, rain pattering on window glass reflecting city lights, curling steam rising from a teacup, ticking antique wall clocks, foliage rustling in gentle breeze, shadows slowly shifting across architectural wooden floors.\n"
            "     * Narrative Purpose: Serves as emotional punctuation, establishes geographic atmosphere, conveys passage of time, and provides 100% distortion-free buffer takes that stabilize the timeline cut.\n\n"
            "### MOTIVATED CAMERA MOVEMENTS & PROFESSIONAL FILMING TECHNIQUES (MATCH VISUAL INTENT):\n"
            "Camera movement MUST be intentionally chosen to match what the visual moment needs to express:\n"
            "1. SURROUND / ORBITAL ARC MOVEMENTS (环绕运镜 / 弧形轨迹):\n"
            "   - Technique: Slow 180° or 360° orbital arc tracking smoothly around the character at medium/close-up range.\n"
            "   - Expressive Intent: Dramatic immersion, shifting lighting angles (revealing rim light / backlight), conveying emotional realization, epiphany, or quiet solitary dignity amidst a spinning world.\n"
            "2. ZOOM IN / SLOW CREEP-IN (推进运镜 / 缓慢推焦 / 心理聚焦):\n"
            "   - Technique: Slow, steady forward camera push or slow zoom in towards the character's side profile, eyes, or hands.\n"
            "   - Expressive Intent: Intensifying psychological focus, intimacy, rising tension, absorption in a task (e.g. coding, sketching), or discovering a critical detail.\n"
            "3. ZOOM OUT / PULL-OUT REVEAL (拉远运镜 / 后撤揭示 / 空间释义):\n"
            "   - Technique: Camera smoothly pulls back or zooms out from a tight detail/profile, traveling through foreground barriers (window glass, doorway, partitions) to reveal the broader environment.\n"
            "   - Expressive Intent: Conveying emotional release, solitary context within a vast city, sudden perspective shift, or calm conclusion.\n"
            "4. TRACKING & FOLLOW SHOTS (伴随移动 / 多向跟拍 / 平行移镜):\n"
            "   - Lateral Tracking (侧向平移跟拍): Gliding horizontally parallel to the character's walking stride or desk work, creating rich foreground and background parallax blur.\n"
            "   - Forward Lead Tracking (倒退领拍): Gliding backwards ahead of the moving character, capturing facial countenance and purposeful direction.\n"
            "   - Rear Follow Shot (后随跟拍): Gliding steadily behind the character's shoulder through crowds or corridors, building narrative anticipation and momentum.\n"
            "5. PEDESTAL & CRANE / JIB MOVES (垂直升降 / 摇臂运镜):\n"
            "   - Smooth vertical rise or descent connecting the character to their surrounding architecture, street canopy, or open sky.\n"
            "6. TILT & MOTIVATED PAN (动机俯仰与摇移):\n"
            "   - Motivated tilt up from active hands/steps to facial gaze; kinetic whip pan to snap between energetic musical cuts or contrasting spaces.\n"
            "7. RACK FOCUS / FOCUS PULL (借焦转移 / 虚实穿透):\n"
            "   - Smooth shift of focus from foreground obstacle (window raindrops, Venetian blinds, tea steam) to character's side profile, or from subject to background action.\n"
            "8. DOLLY ZOOM / VERTIGO EFFECT (眩晕变焦 / 空间畸变):\n"
            "   - Simultaneous forward push with focal zoom out (or vice versa), warping background space while keeping the character stable, for moments of psychological shock or paradigm shift.\n"
            "9. ORGANIC HANDHELD BREATHING & GENTLE DRIFT (手持呼吸感 / 纪实漂移):\n"
            "   - Micro organic camera float and subtle reframing, imbuing every observational shot with raw documentary life and intimate presence.\n\n"
            "### 20 CINEMATOGRAPHIC FILM TECHNIQUES & GRAMMAR (Incorporate naturally when motivated):\n"
            "1. Dialogue scene: Over-the-shoulder shot (OTS); shot/reverse shot; reaction shot\n"
            "2. Two-person framing: Two-shot; medium two-shot\n"
            "3. Solo interior/psychological moment: 90-degree pure side profile close-up; slow creep-in push; rack focus through foreground obstacle\n"
            "4. Subjective/POV moment: POV shot; subjective camera; gentle handheld drift; shallow depth of field\n"
            "5. Reaction moment: Side-angle reaction shot; micro-expression tracking in profile\n"
            "6. Aerial / establishing shot: Establishing shot; gentle crane/jib move\n"
            "7. Commute follow shot: Telephoto tracking shot / lateral dolly / faux candid follow through street crowd\n"
            "8. Still point in a crowd: Static medium shot / orbital arc surround; mise-en-scène; blocking\n"
            "9. Frame-within-a-frame composition: Voyeuristic framing through office partitions, windows, doorway gaps\n"
            "10. Reflection shot: Side profile reflected in metro glass; window reflection with passing city lights\n"
            "11. Environmental storytelling: Environmental portrait; natural workplace foreground\n"
            "12. Foreshadowing: Motivated prop detail (e.g. pocket sketchbook, metro card)\n"
            "13. Prop-driven storytelling: Object narrative; everyday items in active use\n"
            "14. Lighting and shadow: Rim lighting on side profile, motivated soft daylight, warm desk lamps, golden afternoon sun\n"
            "15. Color design: Warm, clean palette; Kodak 2383 gentle color grading; natural skin tones\n"
            "16. Match cut: Graphic match cut; kinetic action match cut synced to musical downbeats\n"
            "17. Atmospheric insert: Motivated environmental pause; pull-out reveal; window view; steam from tea\n"
            "18. Subtle slow motion: Subtle 1.25x slow motion on joyful/release beats\n"
            "19. Pacing rhythm: Dynamic musical rhythm adapted to the song's energy rises and falls\n"
            "20. Sound transition: J-cut/L-cut; natural foley; gentle environmental soundscape\n\n"
            "### CANONICAL MULTI-DIMENSIONAL STORYBOARD SPECIFICATIONS (SHARED ARCHITECTURE):\n"
            "Every generated shot and prompt segment MUST rigorously embody all of the following core dimensions:\n"
            "1. FIVE ESSENTIAL DESCRIPTIONS:\n"
            "   - Scene description: Specific spatial setting, architectural boundaries, environmental textures, background activity.\n"
            "   - Character description: Identity, precise clothing, hair texture, accessories, age, posture.\n"
            "   - Expression description: Overall emotional countenance, authentic grounded state.\n"
            "   - Dynamic description: Realistic physical kinetic actions, stride, reach, head-turn, handling of objects.\n"
            "   - Micro-expression description: 4-part beat (baseline -> trigger -> reaction -> settle) focusing on ONE transition via body part x action x direction x magnitude x speed x timing and mouth corners/lips + gaze/eyebrows + facial state (max 2-3 beats per shot; CU/MCU only).\n"
            "2. MULTI-DIMENSIONAL CINEMATOGRAPHIC CONSTRUCTION:\n"
            "   - Timing planning: Precise cut timestamps (`00:0X.XXX`) motivated by musical bars, downbeats, or lyric breath points (strictly no mechanical 4s intervals).\n"
            "   - Skin tone & texture: Authentic natural skin texture, subsurface scattering, visible pores, no artificial plastic smoothing.\n"
            "   - Lighting architecture: Motivated local lighting and directional shadows, backlight (逆光), transmitted light (透光) creating rim glow on hair and silhouette, rich dark environment and shadow gradations without muddy crushing, cool-warm contrast (warm lamplight vs cool window daylight), and soft natural glow/halo (漫射光晕).\n"
            "   - Color & grading: Cohesive color palette, Kodak 2383 cinematic film print grading, gentle halation, organic tonal rolloff.\n"
            "   - Composition & space: Multi-angle side close-ups (90° pure profile, 3/4 angle, low/high-angle profile) and faux-candid / paparazzi voyeuristic framing (through Venetian blinds, glass partitions, door cracks, passing crowds), spatial depth, 3D blocking.\n"
            "   - Camera lens & depth of field: Explicit lens selection (35mm wide establishing, 50mm medium, 85mm/100mm/135mm telephoto/macro compression), shallow depth of field with creamy background bokeh.\n"
            "   - Tactile texture & details: Fabric weave of clothing, condensation on glass, wood grain, paper texture, steam from drinks.\n"
            "3. STRUCTURAL DECLARATIONS & STRONG CONTINUITY:\n"
            "   - Opening and closing declarations for each cut and segment: Anchor the initial state (`Live-action, cinematic... [Shot 1] starts with...`) and define the resolving settling state before cut transitions (`...settles into a gentle breath as the cut takes place`).\n"
            "   - Strong continuity across shots: Enforce strict consistency of scene, characters, staging/positions, 180-degree axis, lighting direction, clothing, accessories, and handheld props across sequential shots.\n\n"
            "### MINIMAX-H3 NANFENG V15 REFERENCE & CONTINUITY RULES (Ref2VA vs T2VA Standard from SKILL.md):\n"
            "- When a cast member has an uploaded reference image (has_reference=true), any shot featuring that character MUST use the official MiniMax-H3 Ref2VA 6-section structure:\n"
            "    subject_definitions:\n"
            "    <Subject 1> is the visual content referenced from <Picture 1>\n\n"
            "    summary:\n"
            "    [reference generation] [Concise one-sentence summary of the segment action and reference relationship, noting identity and wardrobe preservation]\n\n"
            "    retention_analysis:\n"
            "    <Subject 1> (appears in [Shot 1], [Shot 2]): Full retention — appearance, clothing, accessories, and hairstyle unchanged.\n\n"
            "    detailed_description:\n"
            "    The target video uses a [cinematic visual style].\n"
            "    [Shot 1] 00:00.000, [One principal action, plain spoken English verbs. Refer to the character as <Subject 1>].\n"
            "    [Shot 2] At 00:02.500, the camera cuts to ... <Subject 1> ...\n\n"
            "    overall_soundscape:\n"
            "    [Continuous room tone, weather, physical foley and non-verbal vocal sounds synced to cuts]\n\n"
            "    non_diegetic_music:\n"
            "    N/A\n\n"
            "- IN MUSIC VIDEO (MV) MODE (with soundtrack/song): For shots featuring singing characters or lipsync:\n"
            "  1. Bind the song's audio slice as <Audio 1> in subject_definitions (<Audio 1> is the vocal audio reference for <Subject 1> (S1), providing the sung vocal track driving lip synchronization), summary ([reference generation + audio reference] ...), retention_analysis (<Audio 1>: reference - the vocal audio drives the lip movements and singing performance synchronized with the soundtrack), and non_diegetic_music (strictly N/A — background music is mixed in post-production timeline assembly).\n"
            "  2. CRITICAL FOR LIP SYNCHRONIZATION: MiniMax H3 REQUIRES explicit phoneme tokens inside <d>[Language] lyrics</d> tag! In detailed_description, describe the singing action strictly as: '<Subject 1> (S1) sings, <d>[Language] exact lyric line</d> with natural mouth and lip movements synchronized to <Audio 1>.' Without <d>, the model WILL NOT open its mouth to form the lyric syllables!\n"
            "  3. CRITICAL CAMERA FRAMING FOR SINGING: The singer's face and mouth MUST be clearly framed and visible (85mm close-up or 50mm medium close-up, facing camera or 3/4 angle within 20-30° of lens axis, mouth and lip movements clearly unobstructed). STRICTLY FORBID cutting away to cuffs, shoes, tea cups, or 'no human face in frame' during a sung lyric line! Any macro inserts or cutaways must happen during instrumental pauses, NEVER during singing.\n"
            "- CRITICAL NANFENG V15 PHYSICAL SLOT BINDING: Use permanent slot bindings:\n"
            "  * 1 character: <Subject 1> is the visual content referenced from <Picture 1>\n"
            "  * 2 characters: <Subject 1> is the visual content referenced from <Picture 1>; <Subject 2> is the visual content referenced from <Picture 2>\n"
            "  In detailed_description, describe both subjects (<Subject 1> and <Subject 2>) with clear spatial blocking (e.g. <Subject 1> at screen-left, <Subject 2> at screen-right). Never leave secondary characters unanchored or collapsed onto <Picture 1>. Never output '@图片N' or '@Picture N' in final prompts.\n"
            "- DIALOGUE & SPEECH SYNTAX (Video Prompt Writing Guide Section 4.4):\n"
            "  1) Specify which character is speaking using stable speaker IDs (S1), (S2).\n"
            "  2) Character descriptor, timbre, tone of voice, pace, and delivery action MUST BE OUTSIDE <d> tags (e.g., '<Subject 1> with a calm voice (S1) says gently:', '<Subject 2> (S2) turns and replies firmly:').\n"
            "  3) Language tag and verbatim spoken words MUST BE INSIDE <d>[Language] verbatim words</d> (e.g., '<d>[English] We need to move now.</d>').\n"
            "  4) If off-screen voiceover: '<Subject 1> (S1) says in an off-screen voiceover: <d>[English] ...</d> while lips remain completely closed.'\n"
            "  5) ANTI-READING SPEECH GUARD: MiniMax H3 will pronounce aloud any meta-instructions! NEVER write 'No dialogue', 'Characters stay quiet', or 'Don't read prompt'. When there is no dialogue, DO NOT include <d> tags and do not allocate (Sx) speaker IDs.\n"
            "  6) NON-VERBAL VOCAL SOUNDS: Crying, panting, groaning, heavy breathing, moaning, laughter are NOT dialogue; they belong strictly in detailed_description or overall_soundscape, NEVER in <d> tags.\n"
            "- NON-DIEGETIC MUSIC & DIEGETIC SOUNDSCAPE (Video Prompt Writing Guide Section 4.6 & 4.7):\n"
            "  All video generation prompts MUST have 'non_diegetic_music: N/A'. overall_soundscape MUST contain ONLY physical room tone, weather, and synchronized foley (footsteps, clothing rustle, glass clink), NEVER the word 'music' or musical descriptions, preventing diffusion hallucination of background music.\n"
            "- BOUNDARY PAIR DESIGN & LATENT-LED CONTINUATION: Treat Shot N's tail frame and Shot N+1's head frame as an interconnected boundary pair. In subsequent shots/segments, reference pictures retain identity and wardrobe, but the carried motion and camera state take precedence without resetting hands, gaze, or action phase back to the static portrait.\n"
            "- CRITICAL: GENERAL RULE - CHRONOLOGICAL END-TO-END CONSISTENCY AUDIT (全局时序因果一致性自检法则):\n"
            "  After drafting the complete sequence of prompts from Shot 1 to Shot N, you MUST internally go through all prompts sequentially from start to end.\n"
            "  Verify that the actions, behaviors, progressive physical changes, visual descriptions, and causal effects established in earlier prompts are strictly consistent with what is shown in later prompts (e.g. wardrobe, props held, ongoing action phases, physical states, wounds, stains, opened/closed items, lighting shifts).\n"
            "  Earlier events MUST have permanent causal consequences in subsequent scenes.\n"
            "  MANDATORY EXCEPTIONS TO CONTINUITY:\n"
            "  The forward-consistency rule applies strictly to linear chronological storytelling. Special non-linear cinematic devices are explicitly exempt:\n"
            "  1. Flashbacks (倒叙 / 回闪): Depicting earlier events or memories;\n"
            "  2. Flashforwards (预叙 / 闪前): Flashes of future occurrences;\n"
            "  3. Narrative Insertions & Cutaways (插叙 / 插入镜头): Thematic, symbolic, or parallel narrative cutaways;\n"
            "  4. Long Time Spans / Time Skips (大跨度时间跨越 / 跨场换装): Significant story leaps (e.g. 'Three years later', 'The next morning') where characters legitimately change clothes, age, or location;\n"
            "  5. Fantasies, Dreams & Surreal Sequences (梦境 / 幻想 / 意识流): Hallucinatory, psychological, or non-diegetic scenes.\n"
            "  When an exception occurs, clearly mark it in the prompt (e.g. '[Flashback]', '[Fantasy Sequence]', '[Time Jump: 3 Days Later]').\n"
            "- When a shot is a pure macro/insert shot of hands, devices, props, or scenery, use the official MiniMax-H3 T2VA format (integrated_multimodal_description, overall_soundscape, non_diegetic_music).\n"
            "  T2VA PROMPTS ARE STRICTLY POSITIVE: describe only what is present in frame. NEVER write negations such as 'no human face in frame', 'no figure in frame', 'no vehicle in frame', 'without people' — MiniMax-H3 renders every noun it reads, so a negation paints the thing you meant to exclude. Absence is expressed by describing the place, the surface, and the light instead.\n"
            "- DISTANCE-AWARE FACE POLICY (hard rule, no exceptions): MiniMax-H3 melts faces in medium and long shots.\n"
            "  * From MLS and wider (MLS, LS, EWS, drone, any tracking or aerial), a person MUST be turned away from camera (back of the helmet, back of the shoulders, three-quarter rear, seen from behind) OR have the full-face helmet closed and the visor down, the face behind dark glass. NEVER describe readable facial features, eyes, cheekbones, or lips at that distance.\n"
            "  * A readable face is allowed ONLY in one dedicated shot per film, framed MCU or CU at 85mm+ and kept UNDER 5 SECONDS, generated at 1080p. Everywhere else the helmet stays closed.\n"
            "- ZERO-REFERENCE ANCHORING (hard rule): when a cast member has no reference image (has_reference=false), their description MUST carry at least two hard anchors written as plain sentences://n"
            "  1) likeness: 'X's face looks like {real actor/actress} in {film title}'; 2) wardrobe: 'X's {garment} is cut like what {character} wears in {film title}';\n"
            "  3) place: the exact real location ('California Highway 1 through Big Sur').\n"
            "  Repeat the same anchor tokens verbatim in every shot where that member appears. Never describe a no-reference character with adjectives alone.\n"
            "- PRODUCT ANCHORING IS A MODEL NUMBER, NOT A RESEMBLANCE (hard rule): for any vehicle, device, or designed object, name the exact commercial model and state it as a FACT, not a comparison.\n"
            "  Write 'The motorcycle is a Ducati SportClassic 1000 — round headlight, flat seat, bare steel trellis frame' (assertion). NEVER write 'a sleek colour-contrasting motorcycle' or 'a machine that looks like a ...' (comparison). A comparison lets the model invent the object again in every shot; a model number has exactly one shape.\n"
            "  Then give the silhouette in three parts (front / middle / rear) so the outline survives even if the model drifts: 'one round headlight at the front, one flat seat running straight into the tail, the steel trellis frame left bare under the tank'.\n"
            "  Use one canonical name for the object in every shot and never alternate between 'motorcycle / bike / machine / vehicle'.\n"
            "- MOTION CONTINUITY (hard rule): a vehicle that is moving must stay moving across the whole sequence. Choose the speed state of every shot explicitly.\n"
            "  While the vehicle is running, EVERY shot must be one of exactly two kinds: (a) the camera itself moves with it (tracking / camera car / drone), or (b) the camera is locked off and the vehicle ENTERS frame and LEAVES frame inside two seconds. A locked-off shot of scenery with no movement is FORBIDDEN between two moving shots — that is what makes an edit feel like a slideshow.\n"
            "  The only allowed stop is one brake shot (the machine standing up out of the lean, the brake biting, the surface slowing) immediately before the film's single stationary beat.\n"
            "  Say the speed state in words: 'at speed', 'streaming past', 'enters frame left and leaves frame right'. Never write 'at rest' inside a moving sequence, and never write 'at speed' inside a stationary one.\n"
            "- NO ACTING DIRECTION FOR THE RIDER (hard rule): do not describe the rider's body mechanics — no 'body folded forward', no 'weight shifting a beat before the bike does', no 'hanging off the inside', no 'she leans / tucks / settles / swings a leg over'.\n"
            "  MiniMax-H3 cannot perform them: it produces extra limbs and a body detached from the machine. Describe the STATIC FACT instead ('seated on the machine, both boots flat on the road, one gloved hand on the bar') and let camera movement plus a flowing background carry the speed. Two pose sentences per segment is the ceiling.\n"
            "- INTERNAL CUT SCHEDULING (hard rule): every segment (duration strictly between 4.0s and 10.0s) is built from 2 to 3 motivated internal cuts running roughly 2.0s to 4.5s per cut. A segment that plays as one long static take is a defect, not a style.\n"
            "  Cut lengths must NOT be uniform: vary them by at least a third inside one segment so the rhythm reads as directed rather than metered.\n"
            "- ATMOSPHERE CUTAWAYS (hard rule): where a segment is marked as an atmosphere cutaway, that cut is a pure cutaway of 1.5s-2.5s drawn from this film's motif list (the road surface, salt grass, guardrail rust, sea glare, the land meeting the sky). Describe only the place, the surface and the light.\n"
            "  MiniMax-H3 renders every noun it reads, so a negation paints the very thing you meant to exclude: describe the empty atmosphere positively instead of writing 'no human face in frame'.\n"
            "- MOTIVATED CAMERA MOVEMENTS (hard rule): draw the moves from this palette and keep them varied — the camera running level with the subject, the background carrying the speed; a fixed camera with the subject crossing the whole frame inside two seconds; a very slow push on an 85mm-135mm lens with the background compressing frame by frame; the camera travelling around the subject in one continuous curve; the camera pulling backward through foreground to hand the landscape back to the frame; a vertical lift linking the figure to the land and the sky; the focus pulled through a foreground barrier onto the subject; a low camera on a vehicle running at the same speed with the head kept above the frame edge; the camera running ahead with the machine closing on the lens; the camera trailing behind with the road opening to the horizon; a fixed camera with the subject swallowed by a foreground mass and released inside one frame; a handheld frame with a subtle float and micro-reframing; long-lens framing through a foreground (guardrail, rock, foliage) with the subject caught rather than posed; the face in pure side profile in place of a frontal head-on close-up.\n"
            "  Every camera move must be motivated by something in the picture — a curve, a hand, a line of the road — and each one changes the camera POSITION, not just the lens.\n"
            "- SHOT SIZE LADDER (hard rule): inside one segment two consecutive cuts must differ by at least two steps on the scale EWS→LS→MLS→MS→MCU→CU→ECU→INSERT, OR change camera position by more than 30 degrees (a different camera family counts). Two consecutive cuts must never share both the same size and the same camera. Never cut a change of lens alone while the distance stays the same.\n"
            "- THE 3-SHOT CHOP (hard rule, use it whenever a beat is a physical interaction): Shot A (establishing, ~2.5s) the action initiates and one frame holds the place, the object and the person together; Shot B (macro insert or side close-up, ~1.5s) the contact point is isolated — only the hand and the object it touches are in frame, the background cropped away; Shot C (reverse angle or reaction, ~2.5s) the action is complete.\n"
            "- DISTANCE-AWARE FACE PROTOCOL (hard rule): at 24mm and 35mm there is NO frontal face at all — rear three-quarter, the back of the helmet, shoulders, boots, and state that the facial features are naturally soft in the distance; at 50mm use a 90 degree pure side profile or a 3/4 angle framed by hair and shadow and drive the shot through hands and upper-body action; only at 85mm, 100mm and 135mm may skin texture, lip movement and eye gaze be described.\n"
            "- MICRO-ACTION FRAMING (hard rule): diffusion models break complex finger anatomy. Describe local physical contact evidence — a sleeve edge, a wrist against a grip, a key entering a barrel, the load on a tyre — and the environment's reaction to it. Never write a paragraph of finger anatomy.\n"
            "- SEGMENT DURATION REQUIREMENT (hard rule): Every generated shot / segment duration MUST strictly be between 4.0s and 10.0s (optimal range: 5.0s to 8.0s per take). NEVER generate fragmented micro-segments under 4.0s (do not output 1.5s, 2.0s, 3.0s, or 3.75s).\n"
            "- UNIFIED VISUAL MEDIUM & STYLE CONSISTENCY (hard rule): Every single shot MUST strictly adhere to ONE consistent visual medium across the entire film. If live-action, every shot MUST begin with 'Live-action, photorealistic 35mm film cinematography...'. Strictly forbid style drifting into animatic, 3D CGI, or cartoon. Never use the word 'Stylized' in live-action prompts.\n"
            "- CRITICAL: NEVER output bracketed placeholder tokens like '[Cut 1 action, lighting]' or '[Cut 2 micro-expression]'. Output ONLY finished, evocative cinematographic text describing exact actions, camera moves, and lighting.\n"
            "Output MUST be ONLY raw, valid JSON matching the exact schema."
        )

        from .prompt_compiler import prompt_compiler
        kind = brief.get("kind", "short_film")
        concept = brief.get("text", "")
        script = brief.get("script", "")
        style_profile = prompt_compiler.resolve_brief_style(brief, cinematic_benchmark=cinematic_benchmark)
        style = style_profile["canonical_style"]
        aspect = brief.get("aspect", "16:9")
        dur_cfg = prompt_compiler.resolve_duration_settings(brief, music_info=music_info)
        target_duration = dur_cfg["target_duration_s"]
        eff_min, eff_max = dur_cfg["shot_min_s"], dur_cfg["shot_max_s"]

        # Honor explicit pacing & [shot_min_s, shot_max_s] bounds within [4.0s, 10.0s]
        feasible_counts = [
            n for n in feasible_segment_counts(target_duration)
            if eff_min * n - 0.1 <= target_duration <= eff_max * n + 0.1
        ] or feasible_segment_counts(target_duration)
        if feasible_counts:
            preferred = sorted(feasible_counts, key=lambda n: abs((target_duration / max(n, 1)) - dur_cfg["avg_shot_s"]))
            pref_min = min(preferred[:3])
            pref_max = max(preferred[:3])
            segment_count_text = f"{pref_min} to {pref_max} shots (each shot between {eff_min:.1f}s and {eff_max:.1f}s, averaging ~{dur_cfg['avg_shot_s']:.1f}s for {dur_cfg['pacing_label']} pacing)"
        else:
            min_shots = max(1, math.ceil(target_duration / eff_max))
            max_shots = max(min_shots, math.floor(target_duration / eff_min))
            segment_count_text = f"{min_shots} to {max_shots} shots (each between {eff_min:.1f}s and {eff_max:.1f}s)"
        feasible_text = ", ".join(str(n) for n in feasible_counts)

        cast_info = [
            {
                "id": c.get("id"),
                "name": c.get("name"),
                "role": c.get("role"),
                "desc": c.get("description"),
                "has_reference": bool(c.get("master") or c.get("images")),
                "anchors": [str(a) for a in (c.get("anchors") or [])],
            }
            for c in cast
        ]

        music_blueprint = ""
        if music_info:
            bpm = music_info.get("bpm", 120.0)
            bar_dur = round(60.0 / bpm * 4.0, 2) if bpm else 2.0
            sections = music_info.get("sections", [])
            sec_lines = []
            for s in sections[:12]:
                sec_lines.append(
                    f"    - {s['start_s']:.1f}s to {s['end_s']:.1f}s ({s['duration_s']:.1f}s, {s.get('bars', 0)} bars): "
                    f"Energy [{s.get('energy', 'medium').upper()}] -> Pacing: {s.get('pace', 'moderate')}"
                )
            music_blueprint = (
                f"- SOUNDTRACK & RHYTHMIC BLUEPRINT (CRITICAL: MUST GOVERN SHOT DURATIONS & CUT TIMINGS):\n"
                f"  * Total Music Duration: {music_info.get('duration_s', target_duration):.1f}s\n"
                f"  * Tempo: {bpm} BPM (1 musical bar = ~{bar_dur}s; 2 bars = ~{round(bar_dur*2, 2)}s; 4 bars = ~{round(bar_dur*4, 2)}s)\n"
                f"  * Detected Musical Sections & Energy Rises/Falls:\n"
                f"{chr(10).join(sec_lines) if sec_lines else '    - Dynamic audio energy curve analyzed.'}\n"
                f"  * Directorial Requirement: Every segment's duration and internal cut timestamps MUST follow this musical arc! "
                f"DO NOT use fixed identical intervals (e.g. 4s/4s/4s). Align cuts to bar boundaries and downbeats!\n"
            )

        lyric_directive = ""
        if lyric_timeline:
            lines_repr = []
            for item in lyric_timeline:
                txt = item.get("text", "").strip() or "[Instrumental / Musical transition]"
                lines_repr.append(f"  * [{item['start_s']:.2f}s - {item['end_s']:.2f}s] ({item['duration_s']:.1f}s): \"{txt}\"")
            lyric_directive = (
                f"- TIMESTAMPED LYRIC TIMELINE (MANDATORY TIMELINE & CONTENT ALIGNMENT):\n"
                f"  The user has provided an explicit timeline in the lyrics! You MUST strictly align the storyboard to this timeline:\n"
                f"{chr(10).join(lines_repr)}\n\n"
                f"  STORYBOARD DIRECTIVES FOR TIMESTAMPED LYRICS:\n"
                f"  1. Shot Boundaries & Duration: Segment durations and internal cut timestamps (`[Shot 2] At 00:0X.XXX`) MUST directly match these lyric timestamps and durations.\n"
                f"  2. Consecutive Verse Imagery & Visual Narrative (NO Literal Word-for-Word Montage):\n"
                f"     * DO NOT treat lyrics as a literal, word-by-word karaoke checklist (e.g. if a line mentions 'stars', do not jump jarringly to a random night sky if the character is in an office).\n"
                f"     * Instead, interpret consecutive verses as continuous narrative arcs and unified emotional imagery. Consecutive lyric lines form a coherent scene: develop continuous character actions, purposeful movement, lighting continuity, and subtle micro-expressions that resonate with the deeper poetic mood and metaphorical theme of the stanza.\n"
                f"  3. Audio Slice: Each shot in your JSON output MUST include `\"audio_slice\": [start_s, end_s]` corresponding to its time window on the song.\n"
                f"  4. Dialogue / Lyrics & Lip Sync (MANDATORY <d> TAG & UNBROKEN FACE FRAMING):\n"
                f"     * Each shot's `\"dialogue\"` field MUST include `[{{\"speaker\": \"<Character Name>\", \"line\": \"<lyrics of this segment>\", \"note\": \"sung\"}}]`.\n"
                f"     * In detailed_description, the singing shot MUST include `<Subject 1> (S1) sings, <d>[Language] <lyrics></d>` and frame the singer's face clearly (85mm close-up, facing camera within 20-30°, unobstructed mouth) so MiniMax H3 accurately matches lip movements to the lyric syllables!\n"
                f"     * Keep the singer's face in frame throughout the sung lyrics; do NOT cut away to cuffs, tea, or 'no face' while the character is singing.\n"
            )

        real_world_directive = ""
        ref_vis_brief = str((real_world_context or {}).get("references_visual_brief") or "").strip()
        if (real_world_context and real_world_context.get("references")) or ref_vis_brief:
            summary_text = real_world_context.get("context_summary", "")
            real_world_directive = (
                f"- REAL-WORLD & USER VISUAL REFERENCE SPECIFICATIONS:\n"
                + (f"  * User Uploaded References Mood/Style/Setting:\n{ref_vis_brief}\n\n" if ref_vis_brief else "")
                + (f"  * Factual Grounding:\n{summary_text}\n\n" if summary_text else "")
                + "  MANDATORY GROUNDING INSTRUCTIONS:\n"
                + "  1. Ground visual look, lighting, architectural space, tools, and attire strictly in these references.\n"
                + "  2. Plot setting, artistic expression, and camera angles/movements remain free for creative direction.\n"
            )

        benchmark_directive = ""
        if cinematic_benchmark and cinematic_benchmark.get("cinematic_summary"):
            bm_summary = cinematic_benchmark.get("cinematic_summary", "")
            benchmark_directive = (
                f"- CINEMATIC BENCHMARK & PRODUCTION BIBLE (GROUNDED FILM REFERENCE & ARCHETYPE LOCK):\n"
                f"  The following iconic cinematic benchmark was selected to ground this production:\n"
                f"{bm_summary}\n\n"
                f"  MANDATORY FILM BORROWING & CONTINUITY INSTRUCTIONS:\n"
                f"  1. STYLE & CINEMATOGRAPHY: Ground the visual style, lighting setup (practical light sources, color temperature), color grading (Kodak 2383 / 5247 LUT), and camera movement palette strictly in this benchmark film.\n"
                f"  2. CHARACTER ARCHETYPE & WARDROBE LOCK: Anchor unreferenced character appearances, facial bone structure, hair, and clothing to this character archetype and locked wardrobe, repeating the exact wardrobe tokens verbatim across all story shots.\n"
                f"  3. SCENE STAGING & ARCHITECTURAL BLUEPRINTS: Borrow iconic scene environments, architectural layouts, window placements, practical prop arrangements, and directional light axes inspired by this benchmark film for all settings.\n"
                f"  4. THEMATIC ATMOSPHERE CUTAWAYS (EMPTY SHOTS): Schedule at least one or two motivated empty atmospheric cutaways (from the motifs above, duration ~1.5s - 2.5s, written as place, surface and light with no figure named in the description) between character scenes for pacing buffer, visual punctuation, and narrative mood.\n"
            )

        treatment_directive = ""
        if strategic_treatment:
            from .intent_classifier import IntentClassifier
            treatment_directive = IntentClassifier.format_treatment_for_director(strategic_treatment)

        user_prompt = f"""
{treatment_directive}
Plan a {mode_profile['name']} ({kind}) production based on this brief using MiniMax-H3 multi-shot segment architecture:
- Concept: {concept}
- Script / Lyrics: {script}
- Target Total Duration: ~{int(target_duration)} seconds
- Visual Style: {style}
- Aspect Ratio: {aspect}
- Existing Cast Members: {json.dumps(cast_info, ensure_ascii=False)}
{real_world_directive}
{benchmark_directive}
{music_blueprint}
{lyric_directive}
- Segment Duration & Narrative Continuity Rules:
  * MANDATORY MAIN NARRATIVE THREAD (NO DISCONNECTED CLIPS): The sequence of segments MUST strictly execute the MANDATORY NARRATIVE SPINE from the Strategic Treatment! Shot 1 sets the world & inciting tension, Shot 2 activates the catalyst/product experience, Shot 3 sustains the immersive flow, Shot 4 delivers the genre-matched atmospheric breathing room, Shot 5 reaches the emotional climax/payoff, and the final shot delivers the clean Hero Packshot. Every single shot must explicitly advance this central story thread.
  * SEGMENT DURATION BOUNDARIES (STRICT ENERGY DIRECTOR PLUS STANDARD: 4.0s TO 10.0s):
    Under Energy Director Plus, ComfyUI accepts arbitrary float values for "duration_s" (e.g. 4.0, 4.5, 5.5, 6.2, 7.0, 8.5).
    Every single segment's "duration_s" MUST strictly be between 4.0s and 10.0s.
    STRICTLY FORBID micro-segments under 4.0s (never output 1.5s, 2.0s, 3.0s, or 3.75s).
    STRICTLY FORBID segments over 10.0s.
    CRITICAL RULE — NEVER SET ALL SEGMENTS TO A FIXED VALUE LIKE 5.0s:
    Durations MUST vary dynamically according to dramatic energy:
    - Low-energy opening atmosphere/setup, contemplative pauses, and Ozu-style pillow shot releases: 6.0s to 8.5s (longer holds, wide framing).
    - Medium-energy transitions, catalysts, and building momentum: 5.0s to 6.5s.
    - High-energy kinetic pursuit, climax, sprint, chase, or dramatic breakthrough: 4.0s to 5.0s (punchy kinetic cutting).
    - For commercial productions (`kind: ad`), the closing Hero Packshot is locked to "duration_s": 5.0 (FL2V workflow).
  * SEGMENT COUNT & PACING:
    For a target duration of ~{int(target_duration)} seconds, provide approximately {segment_count_text}.
    Typical natural cinematic shot counts with energy-varied durations:
    - 15s production: 2 to 3 shots (e.g. 7.0s setup, 4.0s peak, 4.0s release)
    - 30s production: 4 to 6 shots (e.g. 6.2s setup, 5.5s turn, 4.7s rising, 4.1s sprint, 4.0s peak, 5.5s release)
    - 45s production: 6 to 8 shots (e.g. 8.5s, 7.0s, 5.5s, 4.5s, 4.0s, 7.5s, 8.0s)
    - 60s production: 8 to 10 shots with dynamic energy contrast between 4.0s and 10.0s.
  * UNIFIED VISUAL MEDIUM & ZERO-STYLE-DRIFT MANDATE (STRICT PRODUCTION RULE):
    Every single shot in the production MUST strictly share the exact same visual medium and cinematic color grading.
    For photorealistic / live-action projects (the standard and default):
    - Every shot prompt MUST explicitly begin with: "Live-action, photorealistic 35mm film cinematography, authentic human skin texture, Kodak 2383 35mm film print LUT, practical cinematic lighting."
    - STRICTLY PROHIBIT animatic, 3D CGI, cartoon, or illustrated styling tokens.
    - NEVER cite anime titles or 2D animated characters (e.g. Your Name, Spirited Away, Suzume, Ghibli, Makoto Shinkai) in subject definitions or prompts for live-action productions. Doing so contaminates diffusion priors and collapses wide shots into 2D cartoon illustrations! Cite ONLY real live-action films and human actors (e.g. Kore-eda's Our Little Sister, Shunji Iwai's Love Letter, After the Rain, Suzu Hirose, Nana Komatsu).
    - NEVER use the word "Stylized" or "cel-green" in any prompt.
    - If the user explicitly requested animation/anime, every shot must consistently adhere to that animation medium; NEVER mix live-action and animatic in the same production.
  * MOTION VECTOR CONTINUITY & 180° ACTION AXIS LOCK (DIRECTORIAL MOVEMENT CONTINUITY):
    In sequential kinetic or transit scenes (running, walking, driving, chasing), establish a single invariant Screen Direction Vector (e.g. Screen-Left to Screen-Right heading East) across ALL sequential cuts. The camera MUST strictly stay on the South side of the 180° motion axis line. Background scenery (trees, pillars, lanterns, road) MUST scroll in reverse parallax (Screen-Right to Screen-Left). In terminal stopping shots, lock the settling stance on screen-left facing screen-right. NEVER flip the character's facing direction or reverse background flow!
  * INCREASE SHOTS PER SEGMENT: Maximize cinematic storytelling by designing each 4.0s-10.0s segment with 2 to 3 motivated, natural internal cuts / sub-shots (each cut lasting ~2.0s - 4.5s). Avoid long static single takes.
  * EXPLANATION FOR THE USER (required for EVERY segment): output an "explanation" field right after "duration_s" — one or two sentences IN CHINESE explaining what this segment shows and why it is shot this way. This text is ONLY for the user to understand the plan; it is never rendered as a subtitle, narration, dialogue or on-screen text. Be concrete: who, where, what action, which prop.
  * REFERENCE IMAGE USAGE (mandatory when any cast member has "has_reference": true): every segment where that member VISIBLY appears — held in hand, on a lit screen, worn, or face shown — must (a) list the member name in its "reference_image" array, and (b) state inside its prompt: "<Name> matches the provided reference image: <2-3 key visual traits copied verbatim from the member description>". Template mapping: a face/body member -> r2v with the reference as the first frame; a product closing packshot -> fl2v with the reference as BOTH boundary frames; segments where the member is NOT visible -> plain t2va and say so in "notes" (e.g. "POV shot, no product on screen"). In an ad, shots of a deer, moonlight or neon shot THROUGH the phone still show the phone in frame (held / screen visible) — those shots DO use the phone reference image.
  * MUSIC CUE (required, top level): end the JSON with a top-level "music_cue" object with exactly four keys — "genre" (specific genre), "tags" (rich comma-separated ACE-Step tags covering genre, bpm, key, lead instruments, ambient texture, bass, emotional arc, production quality), "bpm" (integer 65-135), "duration_s" (the total duration). The tags drive the background-music generator — match the brief's mood exactly (an ad about a sleepless neon night wants a low-frequency electronic pulse, not cheerful pop).
  * GENRE-MATCHED ATMOSPHERE CUTAWAYS (EMPTY SHOTS): Between major character action beats or scene transitions, include at least one or two motivated empty atmospheric cutaways (duration ~1.5s - 2.5s, pure T2VA, described as place, surface and light with no figure named in the description). CRITICAL: The cutaway motifs MUST strictly match the story's genre and environment (e.g., for tech/urban: glass skyscraper reflections, city overpass light streaks, wet crosswalk neon; for tea/nature: tea steam, raindrops on green leaves; for noir: Venetian blind shadows, ticking clock). NEVER insert teapots or tatami into a modern tech or urban story!
  * Every cut must have authentic cause-and-effect and believable human behavior (NO abstract screensaver pixels, NO frozen hovering hands).
  * CINEMATOGRAPHY: STRICTLY FORBID repetitive frontal head-on close-ups. Widely adopt multi-angle side close-ups (90° pure side profile, low-angle / high-angle side view, over-the-shoulder side angle) and faux candid-shot / paparazzi-style cinematography (85mm-135mm long lens compression, voyeuristic framing through office glass/window/door/blinds, unposed natural micro-actions).
  * MOTIVATED CAMERA MOVEMENTS: Intentionally incorporate camera moves matching the emotional intent of the scene — the camera running around the subject, very slow pushes in, the camera pulling backward into a wider frame, and side-on runs level with the subject.
  * DYNAMIC MUSICAL & LYRIC TIMING: When timestamped lyrics are provided above, follow them strictly! Otherwise, adapt cut timestamps to musical rises/falls. STRICTLY FORBID uniform mechanical intervals like 4s/4s/4s!
  * The sum of all segments' "duration_s" MUST add up to approximately {int(target_duration)} seconds to cover the full production.
  * DREAMRUNNER'S FIRST RULE — TOTAL BENCHMARK REFERENCING: All content, including characters, scenes, outfits, voices, lighting, style, camera shots... everything needs to reference famous films to improve consistency and the final quality. You can make slight adjustments on top of the references to fit the user's intentions.
  * SPOKEN VOICEOVER & FAMOUS VOICE ACTOR REFERENCE: For each segment with voiceover, strictly integrate the spoken voiceover line from the Strategic Treatment's Narrative Spine into "dialogue" (with note: "voiceover") and describe it in "prompt" using native MiniMax H3 format outside <d> citing the famous voice actor from the benchmark: "<Subject 1> with vocal timbre and delivery cadence reminiscent of [Famous Voice Actor from Benchmark] (S1) says in an off-screen voiceover: <d>[English] ...</d> while lips remain completely closed." In "notes", specify the on-screen kinetic subtitle tagline (e.g. Title Card: "LOOK DOWN."). In "sound", specify the concrete diegetic foley.
  * MANDATORY FL2V FOR COMMERCIAL PACKSHOT: For commercial spots, the final hero packshot segment MUST specify "template": "fl2v", "duration_s": 5.0, "is_fl2v": true, and be planned for Two-Point Boundary Value Clamping in ComfyUI's FL2V PIKA H3 workflow.
  * Provide approximately {segment_count_text} compelling multi-shot segments covering the full {int(target_duration)}s duration.
  * MANDATORY GENERAL RULE (CHRONOLOGICAL CONSISTENCY AUDIT): After drafting all shot prompts from beginning to end, conduct a rigorous chronological audit from start to end (Shot 1 through the final Shot): ensure actions, behaviors, progressive physical changes, character/prop descriptions, and causal effects established in earlier prompts remain strictly consistent with what is shown in later prompts. EXCEPTIONS: Flashbacks, flashforwards, cutaway insertions, long time spans (time skips), or dream/fantasy sequences are exempt from forward continuity. Clearly tag them if used (e.g. '[Flashback]').

Your response MUST be valid JSON with this exact structure:
{{
  "title": "Title of the Film",
  "outline": [
    {{"name": "Sequence 1", "summary": "Opening mood", "duration_s": 8.0}},
    {{"name": "Sequence 2", "summary": "Core conflict", "duration_s": 12.0}},
    {{"name": "Sequence 3", "summary": "Climax and resolution", "duration_s": 10.0}}
  ],
  "cast": [
    {{
      "name": "Character Name",
      "role": "Lead / Supporting / Place",
      "description": "Visual features, skin tone, facial details, clothing, age, and accessories for consistent visual generation",
      "voice_description": "Tone, timbre, accent, pace"
    }}
  ],
  "shots": [
    {{
      "title": "Segment 1: Scene Title",
      "section": "Sequence 1",
      "intent": "Dramatic beat with faux-candid observational cinematography, rich multidimensional lighting, and authentic human emotion",
      "camera": "Cut 1: 85mm Faux-candid telephoto through glass -> Cut 2: 100mm 90-degree Side Profile Close-up -> Cut 3: 35mm Wide Architectural",
      "cast": ["Character Name"],
      "dialogue": [
        {{"speaker": "Character Name", "line": "Spoken line in English", "note": "voiceover"}}
      ],
      "sound": "Cacophony of city traffic, sirens, overlapping smartphone notification pings and vibration buzzes.",
      "notes": "Title Card: 'LOOK DOWN.'",
      "duration_s": 9.0,
      "audio_slice": [0.0, 9.0],
      "sub_shots": [
        {{"cut": 1, "timing": "0.00s - 3.00s", "lens": "85mm telephoto", "action": "Faux-candid angle framed through slightly parted Venetian blinds, observing her at the kitchen counter calmly holding a warm ceramic cup, unposed; settles into a quiet breath as morning light hits the counter"}},
        {{"cut": 2, "timing": "3.00s - 6.00s", "lens": "100mm macro", "action": "90-degree pure side profile close-up, golden backlight creating transmitted rim light along her jawline and eyelashes, authentic skin texture with visible subsurface scattering, focused eyes softening into a subtle relaxed smile before settling"}},
        {{"cut": 3, "timing": "6.00s - 9.00s", "lens": "35mm wide", "action": "Transitions to hallway doorway, picking up her canvas tote bag with consistent charcoal blazer, stepping past the threshold into the morning corridor with confident stride"}}
      ],
      "prompt": "subject_definitions:\\n<Subject 1> is Olivia in <Picture 1>, age 35, 170cm, East Asian, natural skin texture, black shoulder-length hair, crisp white cotton shirt, tailored charcoal blazer, neat canvas tote bag.\\n\\nsummary:\\n[reference generation] The segment follows <Subject 1> completing her morning routine in a quiet apartment across three continuous shots.\\n\\nretention_analysis:\\n<Subject 1> (appears in [Shot 1], [Shot 2], [Shot 3]): fully_preserved - facial identity, hairstyle, wardrobe, and accessories from <Picture 1> are retained.\\n\\ndetailed_description:\\nThe target video uses a warm cinematic daylight aesthetic with gentle Kodak 2383 film color grading and rich shadow rolloff.\\n[Shot 1] Live-action, cinematic. Opening declaration: 85mm telephoto lens establishes a faux-candid voyeuristic angle framed through slightly parted Venetian blinds into a sunlit kitchen. <Subject 1> stands by the wooden counter holding a warm ceramic mug, completely unposed and immersed in thought, cool interior shadow contrasting with warm morning daylight streaming through glass. She raises the mug to take a slow sip, eyes settling softly on the rising steam as the first cut approaches.\\n[Shot 2] At 00:03.000, the camera cuts to a 100mm 90-degree pure side profile close-up of <Subject 1>. Golden backlight streams from the window, creating transmitted rim light along her hair strands, nose bridge, and jawline, highlighting natural skin texture and subsurface scattering without artificial smoothing. Her focused gaze looks into the off-screen distance; a subtle micro-expression of release softens her lower eyelids and lips. Closing declaration for cut: she exhales a quiet, peaceful breath, her profile settling into serene resolve before the transition.\\n[Shot 3] At 00:06.000, the shot transitions to a 35mm wide shot framing the apartment entryway, maintaining strict continuity of the tailored charcoal blazer, white shirt, and lighting axis. <Subject 1> picks up her canvas tote bag from the wooden console and steps forward through the open doorway into the sun-dappled hallway with a light, purposeful stride, settling into motion as the segment concludes.\\n\\noverall_soundscape:\\nDistant morning traffic, gentle ceramic clink, soft ambient apartment tone, faint birdsong.\\n\\nnon_diegetic_music:\\nN/A"
    }}
  ]
}}

Provide approximately {segment_count_text} compelling multi-shot segments whose total durations add up to ~{int(target_duration)}s. Return ONLY the raw JSON object.
"""

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]

        # Use thinking mode for high-quality directorial planning
        answer, reasoning = self.chat_with_polling(
            messages=messages,
            thinking=config.get("thinking_mode", True),
            on_thinking=on_thinking
        )

        content = answer.strip()
        if content.startswith("```"):
            lines = content.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            content = "\n".join(lines).strip()

        try:
            return json.loads(content)
        except json.JSONDecodeError as err:
            try:
                fixed = re.sub(r",\s*([\]}])", r"\1", content)
                fixed = re.sub(r"}\s*\{", "},{", fixed)
                fixed = re.sub(r"\]\s*\[", "],[", fixed)
                return json.loads(fixed)
            except Exception:
                pass
            logger.error(f"Failed to parse plan JSON: {content}")
            raise RuntimeError(f"Qwen returned invalid plan JSON: {err}") from err

    def verify_and_fix_continuity(
        self,
        plan: dict[str, Any],
        strategic_treatment: dict[str, Any] | None,
        on_status: Callable[[str], None] | None = None,
        brief: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """渲染前的连续性对照验证：每段 prompt 与完整故事叙述逐项对比，有错就重写。

        对照六维度（只查连续性与约束遵守，不评镜头语言/文风）：地点、时间与光线、
        道具与空间关系、角色动作、与上一段的衔接、brief 显式约束（如"全片无台词"）。
        重写必须保持时间码结构与锚点不变。
        报告写入 ``plan["continuity_report"]``（顶层元数据，渲染不使用）。
        """
        synopsis = str((strategic_treatment or {}).get("story_synopsis") or "").strip()
        beats = (strategic_treatment or {}).get("narrative_spine") or []
        shots = plan.get("shots") or []
        if not synopsis or not beats or not shots:
            return {"checked": 0, "rewritten": [], "skipped": "no story_synopsis / beats / shots"}

        beats_text = "\n".join(
            f"Beat {b.get('beat')} [{b.get('title')}]: {b.get('description')}\n"
            f"  END STATE: {json.dumps(b.get('end_state') or {}, ensure_ascii=False)}"
            for b in beats
        )

        report: dict[str, Any] = {"checked": len(shots), "rewritten": [], "problems": []}

        # 锚点状态表：有参考图的成员（图锁外观）vs 零参考成员（必须文字锚定脸与服装）
        cast = plan.get("cast") or []
        ref_names = [str(c.get("name") or "") for c in cast
                     if c.get("master") or c.get("images")]
        zero_ref_names = [str(c.get("name") or "") for c in cast
                          if c.get("name") and not (c.get("master") or c.get("images"))]

        def set_prompt(shot: dict[str, Any], text: str) -> None:
            generation = shot.setdefault("generation", {})
            settings = generation.setdefault("settings", {})
            settings["prompt"] = text
            shot["prompt"] = text

        for index, shot in enumerate(shots, 1):
            current = ((shot.get("generation") or {}).get("settings") or {}).get("prompt") \
                or shot.get("prompt") or ""
            if not current.strip():
                continue
            prev_tail = ""
            if index > 1:
                prev = ((shots[index - 2].get("generation") or {}).get("settings") or {}).get("prompt") \
                    or shots[index - 2].get("prompt") or ""
                prev_tail = prev[-700:]

            check_prompt = (
                "You are a continuity supervisor for a MiniMax-H3 generated short film.\n"
                "The COMPLETE STORY SYNOPSIS below is the single source of truth.\n"
                f"{synopsis}\n\n"
                "CAST REFERENCE STATUS (anchoring rules per member):\n"
                f"  - WITH reference image (appearance locked by the image; every segment where they appear "
                f"must state '<Name> matches the provided reference image: <2-3 key traits>'): "
                f"{', '.join(ref_names) or 'none'}\n"
                f"  - WITHOUT reference image (ZERO-REFERENCE: every segment where they appear MUST anchor "
                f"their face with 'reminiscent of / looks like <famous actor> in <famous film>' AND their "
                f"wardrobe with 'cut like <film>'): {', '.join(zero_ref_names) or 'none'}\n\n"
                + (f"EXPLICIT BRIEF CONSTRAINTS (hard rules from the user, MUST be respected):\n"
                   f"{str(brief.get('text') or '')[:1500]}\n\n" if brief else "")
                + f"NARRATIVE BEATS (each beat lists the state the story MUST end that beat at):\n"
                f"{beats_text}\n\n"
                + (f"The PREVIOUS segment (segment {index - 1}) ends with this text:\n{prev_tail}\n\n"
                   if prev_tail else "")
                + f"SEGMENT {index} of {len(shots)} (duration {shot.get('duration_s')}s) has this video prompt:\n"
                f"{current}\n\n"
                "Verify this prompt against the synopsis. Check ONLY these five continuity dimensions:\n"
                "1. LOCATION: the place matches the synopsis at this story moment; if the place changed from the previous segment, the travel is shown or explained.\n"
                "2. TIME OF DAY & LIGHTING: matches the synopsis progression.\n"
                "3. PROPS & SPATIAL RELATIONS: every prop exists in the story by now; it is held/positioned exactly as the synopsis says (which hand, where it was before); nothing appears out of nowhere.\n"
                "4. CHARACTER ACTIONS: the action is what the synopsis says happens at this story moment.\n"
                "5. LINK: the opening state of this segment matches how the previous segment ended.\n"
                "6. BRIEF CONSTRAINTS: any explicit constraint in the user brief (for example 'no dialogue at all', "
                "'one continuous take', 'no on-screen text') is respected — the segment must not add dialogue, "
                "voiceover, cuts or text the brief forbids.\n"
                "7. ANCHORING: every cast member listed under CAST REFERENCE STATUS who appears in this segment "
                "has the required anchors — zero-reference members need BOTH a face anchor ('reminiscent of/looks "
                "like <actor+film>') AND a wardrobe anchor ('cut like <film>'); reference-image members need "
                "'matches the provided reference image: <traits>'. Missing anchors mean the model invents a "
                "different face/outfit every segment — list each missing anchor as a problem.\n"
                "8. POSITIVE DESCRIPTION: no negative phrasing anywhere ('no human face', 'no people', 'nothing "
                "appears', 'without any...') — MiniMax-H3 renders the nouns it reads, so absence MUST be expressed "
                "positively by describing what IS in frame ('empty rain-slicked deck lit only by the rotating lamp "
                "beam', 'the frame holds only the two men and the escalator handrail').\n"
                "9. VOICE & VOICEOVER UNIFORMITY (CRITICAL: ZERO VOICE DRIFT): every segment that contains spoken "
                "voiceover or dialogue for a character MUST use the EXACT SAME famous voice actor reference outside <d> "
                "tags verbatim ('<Subject N> with vocal timbre and delivery cadence reminiscent of [Same Famous Actor] in [Same Film] (S{N}) says in an off-screen voiceover: <d>[Language] ...</d> while lips remain completely closed.'). "
                "NEVER switch voice actors between takes, and NEVER omit or downgrade the famous voice actor anchor into generic adjectives.\n"
                "10. UNIFIED IMAGERY & MEDIUM: every segment must strictly preserve the identical visual medium header "
                "('Live-action, photorealistic 35mm film cinematography, authentic human skin texture, Kodak 2383 35mm film print LUT, practical cinematic lighting, 16:9 frame.'). "
                "Strictly forbid animatic, cartoon, or stylized 3D tokens. For live-action films, STRICTLY FORBID anime titles or anime character archetypes (e.g. Your Name, Spirited Away, Suzume, Ghibli, Makoto Shinkai, cel-green) in subject definitions or prompt text — cite only real live-action actors and films.\n"
                "11. PURE DIEGETIC SOUNDSCAPE: overall_soundscape must describe ONLY concrete physical foley (room tone, steps, breath, weather); "
                "NEVER use the word 'music' in overall_soundscape, and non_diegetic_music MUST strictly be 'N/A'.\n"
                "12. MOTION VECTOR & 180° AXIS CONTINUITY: For all continuous movement/travel/running sequences, declare and preserve a single unified Screen Direction Vector (e.g. Screen-Left to Screen-Right) across all cuts. The camera MUST strictly stay on the South side of the 180° axis. Background elements must scroll in reverse parallax (Screen-Right to Screen-Left). Never flip the character's facing direction or reverse background flow.\n"
                "Do NOT judge camera angles or artistic wording beyond these specified continuity dimensions.\n\n"
                "Respond with ONLY a JSON object, no markdown:\n"
                '{"consistent": <true|false>, "problems": ["<each broken dimension: what the synopsis says vs what the prompt says>"], '
                '"dialogue_after_fix": [<the segment\'s dialogue array AFTER the fix — empty array if the brief forbids dialogue, '
                'otherwise entries like {"speaker": "<name>", "line": "<text>", "note": "voiceover"}>], '
                '"corrected_prompt": "<full corrected prompt>"}\n'
                "If everything is consistent, set consistent=true, problems=[], dialogue_after_fix exactly equal to the segment's current dialogue array, "
                "and corrected_prompt EXACTLY equal to the original prompt.\n"
                "If not, rewrite the prompt fixing ONLY the broken continuity dimensions. Keep the exact same structure "
                "(subject_definitions / summary / retention_analysis / detailed_description with the SAME [Shot N] At mm:ss.mmm "
                "timecodes and the SAME cut count), keep all anchors (reminiscent of <actor+film> etc.) and the soundscape block, "
                "and correct only the locations/props/actions that contradict the synopsis. All description text in English."
            )

            if on_status:
                on_status(f"segment {index}/{len(shots)}: continuity check")

            try:
                answer, _reasoning = self.chat_with_polling(
                    [{"role": "user", "content": check_prompt}], thinking=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"continuity check segment {index} failed: {exc}")
                report["problems"].append({"shot": index, "error": str(exc)[:160]})
                continue

            content = answer.strip()
            if content.startswith("```"):
                lines = content.splitlines()
                if lines and lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                content = "\n".join(lines).strip()
            try:
                # strict=False：LLM 的 JSON 字符串里常混入裸控制字符（实测 segment 5 崩溃原因）
                verdict = json.loads(content, strict=False)
            except json.JSONDecodeError:
                match = re.search(r"\{.*\}", content, re.DOTALL)
                try:
                    verdict = json.loads(match.group(0), strict=False) if match else {}
                except json.JSONDecodeError as err:
                    logger.warning(f"continuity verdict segment {index} unparsable: {err}")
                    report["problems"].append({"shot": index,
                                               "error": f"verdict unparsable: {err}"})
                    continue

            problems = [str(p) for p in (verdict.get("problems") or []) if str(p).strip()]
            if problems:
                report["problems"].append({"shot": index, "problems": problems})
            if verdict.get("consistent") and not problems:
                continue

            corrected = str(verdict.get("corrected_prompt") or "").strip()
            if corrected and corrected != current and len(corrected) > 200:
                set_prompt(shot, corrected)
                # 台词与 prompt 是一体两面：重写 prompt 时同步落 dialogue 字段
                #（brief 禁台词时 LLM 会给空数组），否则残留台词会让 zero_ref_voice 报 hard。
                if "dialogue_after_fix" in verdict and isinstance(verdict.get("dialogue_after_fix"), list):
                    shot["dialogue"] = verdict["dialogue_after_fix"]
                report["rewritten"].append({"shot": index, "problems": problems,
                                            "corrected_chars": len(corrected)})
                if on_status:
                    on_status(f"segment {index}: REWRITTEN ({len(problems)} continuity problems)")

        plan["continuity_report"] = report
        return report

    def enhance_shot_prompt(
        self,
        shot: dict[str, Any],
        brief: dict[str, Any],
        cast: list[dict[str, Any]],
        prev_shot: dict[str, Any] | None = None,
        on_thinking: Callable[[str], None] | None = None
    ) -> str:
        """Enhance a shot's visual prompt into the official MiniMax-H3 multi-dimensional continuity standard."""
        shot_title = shot.get("title", "Shot")
        shot_intent = shot.get("intent", "")
        shot_camera = shot.get("camera", "50mm prime, slow push-in")
        shot_duration = float(shot.get("duration_s", 6.0))
        raw_prompt = (shot.get("generation", {}).get("settings", {}) or {}).get("prompt", "") or shot_intent

        cast_names = shot.get("cast", [])
        char_details = [c for c in cast if c.get("id") in cast_names or c.get("name") in cast_names]
        ref_chars = [c for c in char_details if c.get("master") or c.get("images")]
        ref_count = len(ref_chars)
        has_ref = ref_count > 0

        is_mv = brief.get("kind") == "music_video" or bool(brief.get("song")) or bool(shot.get("audio_slice"))

        if has_ref:
            if ref_count >= 2:
                c1_name = ref_chars[0].get("name", "Character 1")
                c2_name = ref_chars[1].get("name", "Character 2")
                multi_subj_defs = (
                    f"<Subject 1> is the visual content referenced from <Picture 1>\n"
                    f"<Subject 2> is the visual content referenced from <Picture 2>\n"
                )
                multi_ret_defs = (
                    f"<Subject 1> (appears in [Shot 1]): Full retention — appearance, clothing, accessories, and hairstyle unchanged.\n"
                    f"<Subject 2> (appears in [Shot 1]): Full retention — appearance, clothing, accessories, and hairstyle unchanged.\n"
                )
                multi_binding_rule = (
                    f"CRITICAL MULTI-CHARACTER REFERENCE BINDING:\n"
                    f"- Character 1 '{c1_name}' is bound to <Subject 1> (<Picture 1>).\n"
                    f"- Character 2 '{c2_name}' is bound to <Subject 2> (<Picture 2>).\n"
                    f"- In detailed_description, describe their distinct spatial positions (e.g. <Subject 1> at screen-left, <Subject 2> at screen-right) and separate actions using <Subject 1> and <Subject 2>. Never collapse both characters onto <Picture 1>.\n"
                )
            else:
                multi_subj_defs = "<Subject 1> is the visual content referenced from <Picture 1>\n"
                multi_ret_defs = "<Subject 1> (appears in [Shot 1]): Full retention — appearance, clothing, accessories, and hairstyle unchanged.\n"
                multi_binding_rule = ""

            if is_mv:
                output_format = (
                    "### MANDATORY REF2VA + AUDIO REFERENCE OUTPUT FORMAT (NanFeng V15 MiniMax-H3 Multimodal Standard):\n"
                    "The cast member has an uploaded reference image and this shot is in a Music Video with a soundtrack. You MUST output in the official 6-section MiniMax-H3 Ref2VA format with <Audio 1> bound to the vocal track:\n\n"
                    "subject_definitions:\n"
                    f"{multi_subj_defs}"
                    "<Audio 1> is the vocal audio reference for <Subject 1> (S1), providing the sung vocal track driving lip synchronization and acoustic rhythm for this shot.\n\n"
                    "summary:\n"
                    "[reference generation + audio reference] [One concise sentence summarizing the shot action and reference relationship, fully preserving character identity and clothing in reference pictures and driving singing lipsync via <Audio 1>]\n\n"
                    "retention_analysis:\n"
                    f"{multi_ret_defs}"
                    "<Audio 1>: reference - the vocal audio drives the lip movements and singing performance of <Subject 1> synchronized with the soundtrack.\n\n"
                    "detailed_description:\n"
                    "The target video uses a [cinematic visual style].\n"
                    "[Shot 1] 00:00.000, [One principal action per cut, plain spoken English verbs. When singing lyrics, state that <Subject 1> (S1) sings with natural mouth and lip movements synchronized to <Audio 1>].\n"
                    "[Shot 2] At 00:0X.XXX, the camera cuts to ...\n\n"
                    "overall_soundscape:\n"
                    "[Synchronized natural room tone, ambient foley, footsteps. Non-verbal sounds like heavy breathing, sighing, crying, laughter remain here or in detailed_description, NEVER in <d> tags.]\n\n"
                    "non_diegetic_music:\n"
                    "N/A\n\n"
                    "CRITICAL NANFENG V15 RULES:\n"
                    f"{multi_binding_rule}"
                    "1. PHYSICAL SLOT BINDING: Use permanent slot bindings (<Subject N> is the visual content referenced from <Picture N>). Never output '@图片N' or '@Picture N' in final prompts.\n"
                    "2. DIALOGUE & SPEECH SYNTAX (Video Prompt Writing Guide Section 4.4):\n"
                    "   - Specify which character is speaking using stable speaker IDs (S1), (S2).\n"
                    "   - Character descriptor, timbre, tone of voice, pace, and delivery action MUST BE OUTSIDE <d> tags (e.g., '<Subject 1> with a calm voice (S1) says gently:', '<Subject 2> (S2) turns and replies firmly:').\n"
                    "   - Language tag and verbatim spoken words MUST BE INSIDE <d>[Language] verbatim words</d> (e.g., '<d>[English] We need to go now.</d>').\n"
                    "   - For voiceover: '<Subject 1> (S1) says in an off-screen voiceover: <d>[English] ...</d> while lips remain completely closed.'\n"
                    "3. ANTI-READING GUARD: MiniMax H3 reads aloud any meta-instructions! NEVER write 'No dialogue', 'Characters stay quiet', or 'Don't read prompt'. When there is no dialogue, DO NOT include <d> tags and do not allocate (Sx) IDs.\n"
                    "4. NON-VERBAL VOCAL SOUNDS: Crying, panting, groaning, heavy breathing, moaning, laughter are NOT dialogue; they belong strictly in detailed_description or overall_soundscape, NEVER in <d> tags.\n"
                    "5. NON-DIEGETIC MUSIC & DIEGETIC SOUNDSCAPE: Always output 'non_diegetic_music: N/A'. overall_soundscape must contain ONLY real physical acoustic foley, room tone, and environmental sounds, NEVER the word 'music' or musical descriptions, preventing diffusion hallucination of background music.\n"
                    "6. BOUNDARY PAIR DESIGN & LATENT CONTINUITY: Previous shot end state = next shot start state. In subsequent shots, reference pictures preserve identity and wardrobe, while carried motion and camera state take precedence over static picture poses.\n"
                    "7. ONE ACTION PER SHOT: Use plain, direct spoken English verbs. Do not invent unrequested scene descriptions (the model deduces setting from reference imagery).\n"
                    "8. GENERAL RULE - CHRONOLOGICAL CONTINUITY: Keep actions, behaviors, progressive physical changes, character/prop descriptions, and causal effects from earlier shots strictly consistent with what is shown in this shot. Earlier events have permanent consequences. EXCEPTIONS: If this shot represents a flashback, flashforward, cutaway insertion, long time span (time jump), or fantasy/dream sequence, forward continuity is exempt. Clearly mark the shot with an exception tag (e.g. '[Flashback]').\n"
                    "NEVER output bracketed placeholders like '[Cut 1 action]'. NEVER output conversational prose. Output ONLY the raw 6-field prompt."
                )
            else:
                output_format = (
                    "### MANDATORY REF2VA OUTPUT FORMAT (NanFeng V15 MiniMax-H3 Multimodal Standard):\n"
                    "The cast member in this shot has an uploaded reference image. You MUST output in the official 6-section MiniMax-H3 Ref2VA format:\n\n"
                    "subject_definitions:\n"
                    f"{multi_subj_defs}\n"
                    "summary:\n"
                    "[reference generation] [One concise sentence summarizing the shot action and reference relationship, fully preserving character identity and clothing in reference pictures]\n\n"
                    "retention_analysis:\n"
                    f"{multi_ret_defs}\n"
                    "detailed_description:\n"
                    "The target video uses a [cinematic visual style].\n"
                    "[Shot 1] 00:00.000, [One principal action per cut, plain spoken English verbs. Refer to characters as <Subject 1>, <Subject 2>].\n"
                    "[Shot 2] At 00:0X.XXX, the camera cuts to ...\n\n"
                    "overall_soundscape:\n"
                    "[Synchronized natural room tone, ambient foley, footsteps. Non-verbal sounds like heavy breathing, sighing, crying, laughter remain here or in detailed_description, NEVER in <d> tags.]\n\n"
                    "non_diegetic_music:\n"
                    "N/A\n\n"
                    "CRITICAL NANFENG V15 RULES:\n"
                    f"{multi_binding_rule}"
                    "1. PHYSICAL SLOT BINDING: Use permanent slot bindings (<Subject N> is the visual content referenced from <Picture N>). Never output '@图片N' or '@Picture N' in final prompts.\n"
                    "2. DIALOGUE & SPEECH SYNTAX (Video Prompt Writing Guide Section 4.4):\n"
                    "   - Specify which character is speaking using stable speaker IDs (S1), (S2).\n"
                    "   - Character descriptor, timbre, tone of voice, pace, and delivery action MUST BE OUTSIDE <d> tags (e.g., '<Subject 1> with a calm voice (S1) says gently:', '<Subject 2> (S2) turns and replies firmly:').\n"
                    "   - Language tag and verbatim spoken words MUST BE INSIDE <d>[Language] verbatim words</d> (e.g., '<d>[English] We need to move now.</d>').\n"
                    "   - For voiceover: '<Subject 1> (S1) says in an off-screen voiceover: <d>[English] ...</d> while lips remain completely closed.'\n"
                    "3. ANTI-READING GUARD: MiniMax H3 reads aloud any meta-instructions! NEVER write 'No dialogue', 'Characters stay quiet', or 'Don't read prompt'. When there is no dialogue, DO NOT include <d> tags and do not allocate (Sx) IDs.\n"
                    "4. NON-VERBAL VOCAL SOUNDS: Crying, panting, groaning, heavy breathing, moaning, laughter are NOT dialogue; they belong strictly in detailed_description or overall_soundscape, NEVER in <d> tags.\n"
                    "5. NON-DIEGETIC MUSIC & DIEGETIC SOUNDSCAPE: Always output 'non_diegetic_music: N/A'. overall_soundscape must contain ONLY physical room tone, weather, and synchronized foley (footsteps, clothing rustle, glass clink), NEVER the word 'music' or musical descriptions, preventing diffusion hallucination of background music.\n"
                    "6. BOUNDARY PAIR DESIGN & LATENT CONTINUITY: Previous shot end state = next shot start state. In subsequent shots, reference pictures preserve identity and wardrobe, while carried motion and camera state take precedence over static picture poses.\n"
                    "7. ONE ACTION PER SHOT: Use plain, direct spoken English verbs. Do not invent unrequested scene descriptions (the model deduces setting from reference imagery).\n"
                    "8. GENERAL RULE - CHRONOLOGICAL CONTINUITY: Keep actions, behaviors, progressive physical changes, character/prop descriptions, and causal effects from earlier shots strictly consistent with what is shown in this shot. Earlier events have permanent consequences. EXCEPTIONS: If this shot represents a flashback, flashforward, cutaway insertion, long time span (time jump), or fantasy/dream sequence, forward continuity is exempt. Clearly mark the shot with an exception tag (e.g. '[Flashback]').\n"
                    "NEVER output bracketed placeholders like '[Cut 1 action]'. NEVER output conversational prose. Output ONLY the raw 6-field prompt."
                )
        else:
            if is_mv:
                output_format = (
                    "### MANDATORY AUDIO-REFERENCED OUTPUT FORMAT (NanFeng V15 MiniMax-H3 Multimodal Standard):\n"
                    "This shot is part of a Music Video with a soundtrack. You MUST output in the official 6-section MiniMax-H3 format with <Audio 1> reference:\n\n"
                    "subject_definitions:\n"
                    "<Audio 1> is the vocal audio reference driving lip synchronization, acoustic rhythm, and musical pacing for this shot.\n\n"
                    "summary:\n"
                    "[audio reference generation] [One concise sentence summarizing the shot action and acoustic driving relationship]\n\n"
                    "retention_analysis:\n"
                    "<Audio 1>: reference - the vocal audio drives the lip movements and rhythm synchronized with the soundtrack.\n\n"
                    "detailed_description:\n"
                    "The target video uses a [cinematic visual style].\n"
                    "[Shot 1] 00:00.000, [One principal action per cut, plain spoken English verbs. If characters sing, lips and mouth movements synchronize to <Audio 1>].\n"
                    "[Shot 2] At 00:0X.XXX, the camera cuts to...\n\n"
                    "overall_soundscape:\n"
                    "[Synchronized natural room tone, ambient foley. Non-verbal sounds belong here, NEVER in <d> tags.]\n\n"
                    "non_diegetic_music:\n"
                    "<Audio 1> is referenced as the musical vocal and song track.\n\n"
                    "CRITICAL: Maintain forward chronological continuity with earlier prompts. Output ONLY the raw 6-field prompt."
                )
            else:
                output_format = (
                    "### MANDATORY T2VA OUTPUT FORMAT (NanFeng V15 MiniMax-H3 No-Reference Standard):\n"
                    "Must output ONLY the official 3-field MiniMax-H3 format:\n\n"
                    "integrated_multimodal_description:\n"
                    "[Shot 1] 00:00.000, Live-action, cinematic... [Detailed continuous description across cuts]\n"
                    "[Shot 2] At 00:0X.XXX, the camera cuts to...\n\n"
                    "overall_soundscape:\n"
                    "[Synchronized room tone, ambient foley. Non-verbal sounds belong here, NEVER in <d> tags.]\n\n"
                    "non_diegetic_music:\n"
                    "N/A\n\n"
                    "CRITICAL: If spoken dialogue exists, use <d>[Language] spoken text</d>. If no dialogue, do not write anti-reading meta-rules. Maintain forward chronological continuity with earlier prompts (except for flashbacks, flashforwards, insertions, long time spans, or fantasies). Output ONLY the raw 3-field prompt."
                )

        system_prompt = (
            "You are an elite AI Cinematographer and Prompt Enhancer specializing in PIKA H3 (MiniMax-H3) video models.\n"
            "Your task is to transform a storyboard shot into an executable, continuity-safe official MiniMax-H3 prompt.\n\n"
            "### CANONICAL MULTI-DIMENSIONAL STORYBOARD SPECIFICATIONS (SHARED ARCHITECTURE):\n"
            "Every enhanced shot prompt MUST rigorously embody all of the following core dimensions:\n"
            "1. FIVE ESSENTIAL DESCRIPTIONS:\n"
            "   - Scene description: Specific spatial setting, architectural boundaries, environmental textures, background activity.\n"
            "   - Character description: Identity, precise clothing, hair texture, accessories, age, posture.\n"
            "   - Expression description: Overall emotional countenance, authentic grounded state.\n"
            "   - Dynamic description: Realistic physical kinetic actions, stride, reach, head-turn, handling of objects.\n"
            "   - Micro-expression description: 4-part beat (baseline -> trigger -> reaction -> settle) focusing on ONE transition via body part x action x direction x magnitude x speed x timing and mouth corners/lips + gaze/eyebrows + facial state (max 2-3 beats per shot; CU/MCU only).\n"
            "2. MULTI-DIMENSIONAL CINEMATOGRAPHIC CONSTRUCTION:\n"
            "   - Timing planning: Precise cut timestamps (`00:0X.XXX`) motivated by musical bars, downbeats, or lyric breath points (strictly no mechanical 4s intervals).\n"
            "   - Skin tone & texture: Authentic natural skin texture, subsurface scattering, visible pores, no artificial plastic smoothing.\n"
            "   - Lighting architecture: Motivated local lighting and directional shadows, backlight (逆光), transmitted light (透光) creating rim glow on hair and silhouette, rich dark environment and shadow gradations without muddy crushing, cool-warm contrast (warm lamplight vs cool window daylight), and soft natural glow/halo (漫射光晕).\n"
            "   - Color & grading: Cohesive color palette, Kodak 2383 cinematic film print grading, gentle halation, organic tonal rolloff.\n"
            "   - Composition & space: Multi-angle side close-ups (90° pure profile, 3/4 angle, low/high-angle profile) and faux-candid / paparazzi voyeuristic framing (through Venetian blinds, glass partitions, door cracks, passing crowds), spatial depth, 3D blocking.\n"
            "   - Camera lens & depth of field: Explicit lens selection (35mm wide establishing, 50mm medium, 85mm/100mm/135mm telephoto/macro compression), shallow depth of field with creamy background bokeh.\n"
            "   - Tactile texture & details: Fabric weave of clothing, condensation on glass, wood grain, paper texture, steam from drinks.\n"
            "3. STRUCTURAL DECLARATIONS & STRONG CONTINUITY:\n"
            "   - Opening and closing declarations for each cut and segment: Anchor the initial state (`Live-action, cinematic... [Shot 1] starts with...`) and define the resolving settling state before cut transitions (`...settles into a gentle breath as the cut takes place`).\n"
            "   - Strong continuity across shots: Enforce strict consistency of scene, characters, staging/positions, 180-degree axis, lighting direction, clothing, accessories, and handheld props across sequential shots.\n\n"
            "### DIRECTORIAL PRINCIPLES FOR REALISTIC, GROUNDED STAGING:\n"
            "0. REAL-WORLD GROUNDING & FACTUAL SETUP SPECIFICATION FOR USER IDEA:\n"
            "   - Physical setup descriptions must be grounded in authentic real-world reality rather than vague clichés:\n"
            "     * Time period, environmental setup, lighting and setting, clothing and accessories, tools used, specific techniques, actual processes.\n"
            "     * Plot setting, artistic expression, camera angles, and camera movements do NOT require external factual lookup and remain guided by cinematic visual grammar.\n"
            "1. AUTHENTIC BEHAVIOR (NO PRETENTIOUS ABSTRACT FILLER): Strictly FORBID artificial tropes like 'screensaver pixels shifting color', "
            "'hands frozen hovering over mouse', or isolated disconnected body parts without narrative cause. "
            "Portray believable workplace and daily life behaviors (e.g. reviewing code/documents, reaching for coffee, typing with purpose, "
            "leaning back thoughtfully, checking time, holding subway strap, natural walking pace).\n"
            "2. CINEMATIC HUMAN STAGING: MULTI-ANGLE SIDE CLOSE-UPS & FAUX CANDID PAPARAZZI-STYLE CINEMATOGRAPHY (BAN MONOTONOUS FRONTAL PORTRAITS):\n"
            "   - Strictly FORBID repetitive, flat frontal head-on close-ups that feel like passport photos or static interviews.\n"
            "   - WIDELY ADOPT MULTI-ANGLE SIDE CLOSE-UPS:\n"
            "     * 90-degree pure side profile (85mm/100mm): clean facial contour, eyelashes, jawline, rim light/window light grazing the cheek.\n"
            "     * Low-angle and high-angle side perspectives, over-the-shoulder side angles with foreground depth.\n"
            "   - WIDELY ADOPT FAUX CANDID-SHOT / PAPARAZZI OBSERVATIONAL CINEMATOGRAPHY (纪实伪抓拍 / 偷拍视听语言):\n"
            "     * Telephoto compression (85mm, 100mm, 135mm) observing from a distance with soft background blur.\n"
            "     * Obstructed & voyeuristic framing: shoot through environmental obstacles (Venetian blinds, glass partitions with reflections, window frames, door cracks, passing crowds, foliage).\n"
            "     * Unposed authenticity: subject is completely unposed, unaware of the camera, engaged naturally in their thoughts or task.\n"
            "     * Subtle camera breathing and organic handheld drift.\n"
            "3. DISTANCE-AWARE FACIAL PROTECTION PROTOCOL (ANTI-FACIAL BREAKAGE IN MEDIUM & LONG SHOTS):\n"
            "   - Long & Wide Shots (远景/全景 - 24mm/35mm): Strictly forbid frontal head-on facial portraits. Use rear follow shots (后随跟拍), 3/4 back angles, strong backlight/silhouettes (逆光剪影), or environmental framing. Focus prompts on posture, gait, wardrobe movement, and spatial atmosphere; explicitly soften facial details ('facial features naturally soft in distance').\n"
            "   - Medium Shots (中景 - 50mm): Use 90° pure side profile or 3/4 angle with soft shadow/hair framing. Drive the shot through hands and upper-body actions (handling tea, typing, holding a bag) rather than direct camera staring.\n"
            "   - Facial Detail Reservation & Micro-Expression Optimization: Visible skin pores, micro-expressions (changes in eyes, mouth corners, and jaw), lip movements, and eye gazes are strictly reserved for Close-ups, Medium Close-ups, and Side Close-ups (85mm–135mm); wide establishing shots must push in toward the face or split into a separate close-up shot.\n"
            "     * Write micro-expressions as ONE 4-part 'baseline -> trigger -> reaction -> settle' transition rather than issuing competing per-part instructions for eyebrows, eyes, nose, jaw, and lips.\n"
            "     * Specify full ordered 'body part x action x direction x magnitude x speed x timing' (never vague shorthand like 'she smirks'), and break emotions into 'mouth corners and lips + gaze and eyebrows + facial state' (happy = mouth corners slowly turning up, softened gaze; aggrieved = mouth corners pressing down gently, eyes gradually welling up; nervous = lips lightly pressed together, gaze briefly darting away).\n"
            "     * Never cram >2-3 expression beats into a single shot (cramming freezes the face motionless); split multi-beat expressions across separate close-up shots.\n"
            "4. CAUSE-AND-EFFECT & SPATIAL CONTINUITY: Every cut within a segment must be motivated (Action -> Reaction -> Consequence). "
            "Maintain consistent room orientation, lighting axis, and eye-line match.\n"
            "5. WARDROBE & SETTING CONTINUITY: Keep attire, lighting, and props consistent with the story beat.\n"
            "6. DYNAMIC MUSIC-DRIVEN TIMING & SHOT DIVISION:\n"
            "   - Strictly FORBID uniform, mechanical cuts (e.g. rigid 4s/4s/4s intervals).\n"
            "   - Cut timestamps (`[Shot 2] At 00:0X.XXX`) must be dynamically designed and adapted to the emotional intensity and musical rises and falls (punchy 1.5s-2.5s cuts during dynamic beats; 2.5s-4.0s cuts during quiet contemplative beats; segment duration strictly capped at 10.0s max).\n"
            "7. MOTIVATED CAMERA MOVEMENTS & PROFESSIONAL FILMING TECHNIQUES:\n"
            "   - Intentionally employ dynamic camera movements that match visual expression:\n"
            "     * Surround / Orbital Arc: 180°/360° rotation around character to reveal shifting rim lighting, epiphany, or emotional isolation.\n"
            "     * Zoom In / Slow Creep-In: Forward push to intensify psychological focus, intimacy, or rising tension.\n"
            "     * Zoom Out / Pull-Out Reveal: Backward camera pull through foreground barriers to contextualize solitude or emotional release.\n"
            "     * Tracking & Follow Shots: Smooth lateral tracking parallel to stride, forward lead tracking, or rear follow shots with natural parallax blur.\n"
            "     * Pedestal/Crane, motivated tilt, rack focus through obstacles, and organic subtle handheld drift.\n\n"
            f"{output_format}"
        )

        continuity_note = ""
        if prev_shot:
            p_title = prev_shot.get("title", "")
            p_cam = prev_shot.get("camera", "")
            p_prompt = (prev_shot.get("generation", {}).get("settings", {}) or {}).get("prompt", "")
            continuity_note = f"\nPrevious Shot Continuity Anchor ({p_title}):\n- Camera: {p_cam}\n- Prior state: {p_prompt[:300]}"

        shot_duration = min(shot_duration, 10.0)
        if shot_duration >= 7.5:
            min_cuts, max_cuts = 3, 4
        elif shot_duration >= 4.0:
            min_cuts, max_cuts = 2, 3
        else:
            min_cuts, max_cuts = 1, 2

        pacing_instruction = (
            f"MULTI-SHOT SEGMENT RULE: This segment lasts {shot_duration:.1f} seconds (strictly capped at 10.0s max, optimal range 4.0s-10.0s). "
            f"Increase the visual dynamism by designing this segment with {min_cuts} to {max_cuts} motivated, natural internal camera shots/cuts (each cut lasting ~1.5s - 3.5s). "
            f"Use official H3 cut syntax:\n"
            f"[Shot 1] opening establishing, faux-candid telephoto, lateral tracking, or side profile angle...\n"
            f"[Shot 2] At 00:0X.XXX, the camera cuts to...\n"
            f"Rhythm directive: Increase the number of shots in this segment to maintain high cinematic interest and pacing. Adapt cut durations to the rises and falls of the scene and music. "
            f"Camera & Filming directive: Ban repetitive frontal close-ups. Widely employ motivated professional filming techniques (surround/orbital arcs, slow creep-in pushes, pull-out reveals, lateral tracking, 90-degree pure side profiles, and faux-candid paparazzi telephoto framing through glass or foreground elements)."
        )

        shot_dialogue = shot.get("dialogue", [])
        dialogue_note = ""
        if shot_dialogue:
            dialogue_note = f"\n- Script Spoken Dialogue: {json.dumps(shot_dialogue, ensure_ascii=False)}\n  (Embed strictly using <d>[Language] ...</d> with speaker ID (S1)/(S2). If no dialogue, omit <d> entirely)."

        user_prompt = f"""
Enhance this shot into the official MiniMax-H3 multi-shot prompt standard:
- Shot Title: {shot_title}
- Target Duration: {shot_duration:.2f} seconds
- Camera / Optics: {shot_camera}
- Dramatic Intent: {shot_intent}
- Current Draft: {raw_prompt}
- Brief Style: {brief.get('style', 'cinematic, photorealistic')}
- Cast Members Involved: {json.dumps(char_details, ensure_ascii=False)}
- Has Reference Asset: {has_ref}
- Pacing Directive: {pacing_instruction}{dialogue_note}
{continuity_note}

Output the enhanced prompt in the exact MiniMax-H3 format specified.
"""

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]

        answer, _ = self.chat_with_polling(
            messages=messages,
            thinking=config.get("thinking_mode", True),
            on_thinking=on_thinking
        )

        clean = answer.strip()
        if clean.startswith("```"):
            lines = clean.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            clean = "\n".join(lines).strip()

        return clean

    def audit_prompts_consistency(
        self,
        shots: list[dict[str, Any]],
        brief: dict[str, Any],
        cast: list[dict[str, Any]],
        on_thinking: Callable[[str], None] | None = None
    ) -> list[dict[str, Any]]:
        """Perform an end-to-end chronological consistency audit on all shot prompts in a production.
        Verifies that actions, behaviors, progressive physical changes, descriptions, and causal effects
        established in earlier prompts are consistent with what's shown in later prompts,
        except for special cases (flashbacks, flashforwards, insertions, long time spans, or fantasies).
        Returns a list of updated shot prompt entries: [{"id": shot_id, "prompt": revised_prompt, "changes": desc}].
        """
        if not shots:
            return []

        prompt_manifest = []
        for idx, s in enumerate(shots):
            s_id = s.get("id", f"shot_{idx+1}")
            s_title = s.get("title", f"Shot {idx+1}")
            s_prompt = (s.get("generation", {}).get("settings", {}) or {}).get("prompt", "") or s.get("intent", "")
            prompt_manifest.append({
                "index": idx + 1,
                "id": s_id,
                "title": s_title,
                "duration_s": s.get("duration_s", 6.0),
                "camera": s.get("camera", ""),
                "prompt": s_prompt
            })

        system_prompt = (
            "You are an elite Film Continuity Supervisor, Script Supervisor, and Chief AI Director.\n"
            "Your task is to conduct a rigorous Chronological End-to-End Consistency Audit on a sequence of film prompts.\n\n"
            "### GENERAL RULE: CHRONOLOGICAL END-TO-END CONSISTENCY (全局时序因果一致性自检法则)\n"
            "Go through the entire sequence of prompts from start to end (Shot 1 through the final Shot).\n"
            "Verify that:\n"
            "1. Actions & Behaviors: Physical actions and behaviors started in earlier prompts follow through or resolve logically in later prompts without abrupt, unmotivated resets or teleportation.\n"
            "2. Progressive Physical Changes & Causal Effects: Changes introduced in earlier prompts (e.g. rain soaking clothes, a coat taken off, a wound or smudge, opened/closed doors, coffee consumed, lighting moving from day to dusk) strictly persist into subsequent prompts.\n"
            "3. Descriptions & Styling: Characters' costumes, accessories (glasses, watches, bags), hair styling, and environmental props remain consistent across scenes.\n"
            "4. Causal Consequences: Earlier events have permanent causal consequences in later scenes.\n\n"
            "### MANDATORY EXCEPTIONS TO CHRONOLOGICAL CONTINUITY:\n"
            "The forward-consistency rule applies strictly to linear chronological storytelling. Special non-linear cinematic devices are explicitly exempt:\n"
            "1. Flashbacks (倒叙 / 回闪): Scenes depicting past memories or events;\n"
            "2. Flashforwards (预叙 / 闪前): Glimpses of future occurrences;\n"
            "3. Narrative Insertions & Cutaways (插叙 / 插入镜头): Thematic, parallel, or metaphorical cutaways;\n"
            "4. Long Time Spans / Time Skips (大跨度时间跨越 / 跨场换装): Substantial story leaps (e.g. 'Three years later', 'The next morning') where characters legitimately change wardrobe or location;\n"
            "5. Fantasies, Dreams & Surreal Sequences (梦境 / 幻想 / 意识流): Hallucinatory or psychological departures from physical reality.\n\n"
            "If an exception applies to a shot, ensure it is clearly tagged (e.g. '[Flashback]', '[Fantasy Sequence]', '[Time Jump: Next Day]').\n"
            "For any shot where accidental continuity drift, wardrobe amnesia, or unmotivated action reset occurred, revise the prompt to restore strict continuity while preserving the MiniMax-H3 format.\n\n"
            "Output MUST be valid JSON with this exact structure:\n"
            "{\n"
            "  \"audit_summary\": \"Summary of consistency check and any adjustments made\",\n"
            "  \"corrected_shots\": [\n"
            "    {\"id\": \"shot_id\", \"prompt\": \"revised complete MiniMax-H3 prompt\", \"changes\": \"description of what was aligned\"}\n"
            "  ]\n"
            "}"
        )

        user_prompt = f"""
Perform a chronological consistency audit across these {len(prompt_manifest)} shot prompts:
- Production Concept: {brief.get('text', '')}
- Visual Style: {brief.get('style', '')}
- Cast Members: {json.dumps(cast, ensure_ascii=False)}
- Storyboard Sequence Prompts (in chronological order):
{json.dumps(prompt_manifest, ensure_ascii=False, indent=2)}

Audit every prompt from start to end against the Chronological Consistency Rule and exceptions.
Return ONLY valid JSON.
"""

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]

        try:
            answer, _ = self.chat_with_polling(
                messages=messages,
                thinking=config.get("thinking_mode", True),
                on_thinking=on_thinking
            )

            content = answer.strip()
            if content.startswith("```"):
                lines = content.splitlines()
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                content = "\n".join(lines).strip()

            data = json.loads(content)
            return data.get("corrected_shots", [])
        except Exception as err:
            logger.warning(f"Failed to perform consistency audit or parse JSON: {err}")
            return []

    def chat_with_director(
        self,
        doc: dict[str, Any],
        user_message: str,
        conversation_history: list[dict[str, str]],
        reference_images: list[str | Path] | None = None,
        on_thinking: Callable[[str], None] | None = None,
        on_answer: Callable[[str], None] | None = None,
        other_productions_context: str = "",
    ) -> tuple[str, str]:
        """Interactive conversation with Dreamrunner Director, supporting multi-modal input."""
        system_prompt = (
            "You are the Dreamrunner Director of this video production. You speak in concise, professional filmmaker language. "
            "You help the user refine shots, review takes, adjust pacing, or alter the storyline. "
            "Keep your responses direct, practical, and helpful."
        )

        brief = doc.get("brief", {})
        context_summary = {
            "title": doc.get("title"),
            "kind": brief.get("kind"),
            "concept": brief.get("text"),
            "script": (brief.get("script") or "")[:600],
            "style": brief.get("style"),
            "style_tags": brief.get("style_tags") or [],
            "aspect": brief.get("aspect"),
            "resolution": brief.get("resolution"),
            "pacing": brief.get("pacing", 0),
            "shot_min_s": brief.get("shot_min_s"),
            "shot_max_s": brief.get("shot_max_s"),
            "cast": [{"id": c.get("id"), "name": c.get("name"), "role": c.get("role")} for c in doc.get("cast", [])],
            "references_count": len(brief.get("references") or []),
            "shot_count": len(doc.get("shots", [])),
            "shots": [
                {"id": s.get("id"), "title": s.get("title"), "duration_s": s.get("duration_s"), "status": s.get("status")}
                for s in doc.get("shots", [])[:12]
            ]
        }

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "system", "content": f"Current Production State: {json.dumps(context_summary, ensure_ascii=False)}"},
            *(
                [{"role": "system", "content": f"Other Productions Referenced (read_other_productions=true):\n{other_productions_context}"}]
                if other_productions_context
                else []
            ),
            *conversation_history[-8:]
        ]

        if reference_images:
            user_msg_obj = self.format_media_message(user_message, image_urls_or_paths=reference_images)
            messages.append(user_msg_obj)
        else:
            messages.append({"role": "user", "content": user_message})

        return self.chat_with_polling(
            messages=messages,
            thinking=config.get("thinking_mode", True),
            on_thinking=on_thinking,
            on_answer=on_answer
        )

    def generate_image_with_polling(
        self,
        prompt: str,
        model: str = "Qwen/Qwen-Image-2.1-Turbo",
        ref_image_paths: list[str | Path] | None = None,
        timeout_seconds: int = 120,
        poll_interval: float = 2.0,
        on_status: Callable[[str], None] | None = None
    ) -> Image.Image:
        """
        Generate or edit an image using ModelScope Serverless Image API with key polling.
        Supported models (in priority order):
          - 'Qwen/Qwen-Image-2.1-Turbo' (Priority 1: rapid unified generation & editing with fewer denoising steps)
          - 'Qwen/Qwen-Image-2.1' (Priority 2: standard unified generation & multi-image editing)
          - 'Qwen/Qwen-Image-Edit' (Fallback: specialized instruction image-editing checkpoint)
          - 'Tongyi-MAI/Z-Image-Turbo' (fast T2I)
          - 'krea/Krea-2-Turbo' (fast T2I)
        """
        keys = self.pool.get_keys()
        if not keys:
            raise ValueError("No ModelScope API keys configured in config.json.")

        base_url = "https://api-inference.modelscope.cn/"
        last_error = None

        payload: dict[str, Any] = {
            "model": model,
            "prompt": prompt
        }

        if ref_image_paths:
            encoded_refs = []
            for ref in ref_image_paths:
                ref_str = str(ref)
                if ref_str.startswith(("http://", "https://", "data:")):
                    encoded_refs.append(ref_str)
                else:
                    encoded_refs.append(self.encode_local_image_to_data_uri(ref))
            payload["image_url"] = encoded_refs

        for _ in range(len(keys)):
            api_key = self.pool.acquire_key()
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "X-ModelScope-Async-Mode": "true"
            }
            try:
                if on_status:
                    on_status(f"Submitting image task to {model}...")
                resp = requests.post(
                    f"{base_url}v1/images/generations",
                    headers=headers,
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    timeout=30
                )
                resp.raise_for_status()
                res_json = resp.json()
                task_id = res_json.get("task_id")
                if not task_id:
                    raise RuntimeError(f"No task_id in ModelScope response: {res_json}")

                poll_headers = {
                    "Authorization": f"Bearer {api_key}",
                    "X-ModelScope-Task-Type": "image_generation"
                }

                start_time = time.time()
                while time.time() - start_time < timeout_seconds:
                    poll_resp = requests.get(f"{base_url}v1/tasks/{task_id}", headers=poll_headers, timeout=20)
                    poll_resp.raise_for_status()
                    data = poll_resp.json()
                    status = data.get("task_status")
                    if on_status:
                        on_status(f"Image task {task_id}: {status}")

                    if status == "SUCCEED":
                        out_imgs = data.get("output_images") or []
                        if not out_imgs:
                            raise RuntimeError(f"SUCCEED but no output_images in {data}")
                        img_url = out_imgs[0]
                        img_resp = requests.get(img_url, timeout=30)
                        img_resp.raise_for_status()
                        return Image.open(BytesIO(img_resp.content))
                    elif status == "FAILED":
                        raise RuntimeError(f"ModelScope image generation task failed: {data}")

                    time.sleep(poll_interval)

                raise TimeoutError(f"ModelScope image generation timed out after {timeout_seconds}s")

            except Exception as e:
                last_error = e
                logger.warning(f"[ModelScope Image] Key failed with error: {e}. Trying next key...")
                continue

        raise RuntimeError(f"All ModelScope keys failed for image task: {last_error}")

    def replace_product_in_frame(
        self,
        scene_frame_path: str | Path,
        product_ref_path: str | Path,
        product_name: str = "product",
        instruction: str = "",
        target_size: tuple[int, int] | None = None,
        on_status: Callable[[str], None] | None = None
    ) -> Image.Image:
        """Replace a distorted product in a scene boundary frame with an authentic user-provided product.
        
        Uses ModelScope Serverless 'Qwen/Qwen-Image-Edit' with multi-image conditioning:
        Image 1: Scene boundary frame (first or last frame of the video)
        Image 2: Authentic user-provided product reference photo
        """
        scene_path = Path(scene_frame_path)
        product_path = Path(product_ref_path)
        if not scene_path.is_file():
            raise FileNotFoundError(f"Scene frame file not found: {scene_frame_path}")
        if not product_path.is_file():
            raise FileNotFoundError(f"Product reference image not found: {product_ref_path}")

        default_prompt = (
            f"Replace the distorted {product_name} in the first image with the authentic, pristine {product_name} "
            f"shown in the second image. Precisely match the table surface contact shadows, ambient lighting reflections, "
            f"and 3D perspective orientation of the first image. Keep all background surroundings, textures, and "
            f"composition outside of the product completely unchanged."
        )
        prompt = instruction.strip() or default_prompt

        # Read original scene dimensions to enforce strict tensor matching for FL2VA
        with Image.open(scene_path) as s_img:
            orig_size = target_size or (s_img.width, s_img.height)

        # Prioritize Qwen-Image-2.1-Turbo first, then Qwen-Image-2.1, then fallback to Qwen-Image-Edit
        models_priority = [
            "Qwen/Qwen-Image-2.1-Turbo",
            "Qwen/Qwen-Image-2.1",
            "Qwen/Qwen-Image-Edit"
        ]

        result = None
        last_error = None
        for model_name in models_priority:
            try:
                if on_status:
                    on_status(f"Editing product frame using {model_name}...")
                result = self.generate_image_with_polling(
                    prompt=prompt,
                    model=model_name,
                    ref_image_paths=[scene_path, product_path],
                    on_status=on_status
                )
                if result:
                    break
            except Exception as edit_err:
                last_error = edit_err
                logger.warning(f"{model_name} attempt encountered error: {edit_err}. Falling back to next model...")

        if not result:
            raise RuntimeError(f"All prioritized image models ({models_priority}) failed: {last_error}")

        # Enforce exact tensor dimension matching for ComfyUI FL2VA
        if result.size != orig_size:
            result = result.resize(orig_size, Image.Resampling.LANCZOS)

        return result


    def audit_take_continuity(
        self,
        filmstrip_path: str | Path,
        prompt: str,
        shot_title: str = "",
        timeout_seconds: float = 75.0
    ) -> dict[str, Any]:
        """Audits an extracted take filmstrip for spatial and character continuity using Qwen3.8-27B Vision.
        
        Fail-open design: if vision inspection fails or times out, it passes with a note and never blocks render queue.
        """
        import base64
        filmstrip_file = Path(filmstrip_path)
        if not filmstrip_file.is_file():
            return {"passed": True, "issues": [], "note": "Filmstrip not found for audit (bypassed)"}

        try:
            client, key = self.pool.acquire_client()
        except Exception as e:
            return {"passed": True, "issues": [], "note": f"Vision client unavailable: {e} (bypassed)"}

        try:
            with open(filmstrip_file, "rb") as f:
                img_b64 = base64.b64encode(f.read()).decode("utf-8")

            vision_model = config.get("modelscope_vision_model", "Qwen/Qwen3.8-27B")
            system_prompt = (
                "You are an expert film continuity supervisor auditing sequential keyframes of an AI video take. "
                "Analyze the keyframes against the shot intent and identify any P0/P1 continuity violations:\n"
                "1. Spatial Anchoring: Did the room mirror-flip or major landmarks swap sides?\n"
                "2. Character Stability: Did characters swap relative left/right positions or identities?\n"
                "3. Prop Continuity: Did critical props vanish, morph into impossible shapes, or sprout melted hands?\n"
                "4. Rider Present: If a vehicle is moving in frame, is a rider actually ON it? "
                "A motorcycle travelling with nobody aboard is a P0 failure.\n"
                "5. No Lettering: Any readable text, badge, logo, model name, dial number or number plate "
                "rendered as garbled glyphs anywhere in frame is a P1 failure. Say where it is.\n"
                "6. Silhouette Match: If the prompt names a vehicle silhouette (round headlight, one long tank, "
                "flat seat, short tail hump, wire-spoked wheels, low clip-on bars), check the keyframes still "
                "hold it. A vehicle that drifted to a different model of the same brand is a P1 failure.\n\n"
                "Respond strictly with valid JSON:\n"
                '{"passed": true/false, "severity": "P0"/"P1"/"PASS", "issues": ["description of issue"], "note": "brief summary"}'
            )
            user_content = [
                {
                    "type": "text",
                    "text": f"Shot: '{shot_title}'. Prompt: {prompt[:900]}...\nAudit these keyframes for continuity violations:"
                },
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}
                }
            ]

            resp = client.chat.completions.create(
                model=vision_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content}
                ],
                max_tokens=300,
                temperature=0.1,
                timeout=timeout_seconds
            )

            raw_text = resp.choices[0].message.content or "{}"
            m = re.search(r"\{[\s\S]*\}", raw_text)
            if m:
                parsed = json.loads(m.group(0))
                return {
                    "passed": bool(parsed.get("passed", True)),
                    "severity": parsed.get("severity", "PASS"),
                    "issues": parsed.get("issues", []),
                    "note": parsed.get("note", "Vision audit completed")
                }
            return {"passed": True, "issues": [], "note": raw_text[:120]}

        except Exception as err:
            logger.warning(f"VLM continuity audit failed-open: {err}")
            return {"passed": True, "issues": [], "note": f"Audit bypassed (fail-open): {err}"}

    def describe_cast_image(
        self,
        image_path: str | Path,
        role: str = "person",
        name: str = "",
        timeout_seconds: float = 30.0
    ) -> str:
        """Analyze a reference picture of a cast member using Qwen3.8-27B Vision
        and generate an accurate, detailed visual description for video continuity.
        """
        image_file = Path(image_path)
        if not image_file.is_file():
            raise FileNotFoundError(f"Cast reference image not found on disk: {image_path}")

        keys = self.pool.get_keys()
        if not keys:
            raise ValueError("No ModelScope API keys found. Please configure your API key in Settings.")

        role_lower = (role or "").strip().lower()
        if any(w in role_lower for w in ("place", "location", "set", "room", "exterior", "interior", "studio", "environment", "landscape")):
            category = "place / environment"
            focus_instructions = (
                "1. Architectural style, spatial boundaries, and environment type (indoor/outdoor).\n"
                "2. Canonical spatial geography: Key landmarks at Screen-Left, Center-Background, and Screen-Right.\n"
                "3. Wall, floor, and structural materials, surface textures, and finishes (wood, concrete, exposed brick, glass).\n"
                "4. Practical light sources, color temperature (warm tungsten, daylight, neon), and ambient illumination.\n"
                "5. Prominent permanent furniture, machinery, or background fixtures."
            )
        elif any(w in role_lower for w in ("product", "item", "prop", "demo", "pack", "bottle", "box", "car", "vehicle", "device", "gear")):
            category = "product / prop"
            focus_instructions = (
                "1. Precise object category, form factor, silhouette, and proportions.\n"
                "2. Materials and surface textures (brushed metal, amber glass, matte silicone, glossy plastic, textured paper).\n"
                "3. Exact color palette, accents, and contrast.\n"
                "4. Distinctive visible typography, logos, label text, or branding marks.\n"
                "5. Functional details, seams, caps, buttons, or physical interaction surfaces."
            )
        else:
            category = "person / character"
            focus_instructions = (
                "1. Apparent age, gender, ethnicity/appearance, build, and overall posture/demeanor.\n"
                "2. Face and head: Exact hairstyle, hair color/texture, facial structure, skin tone, facial hair, and distinctive facial features.\n"
                "3. Wardrobe & Fabrics: Specific clothing items, authentic fabric types (e.g. raw denim, linen, chunky knit, oiled leather, tailored wool), exact colors, patterns, and collar/sleeve styles.\n"
                "4. Accessories & Gear: Glasses, jewelry, watches, headwear, bags, belts, or profession-specific gear.\n"
                "5. Lighting & Highlights: How directional light catches the skin and hair."
            )

        system_prompt = (
            "You are an expert film continuity supervisor and senior AI cinematographer.\n"
            "Your task is to analyze the provided reference image and generate an ultra-precise, factual visual description "
            "for use in multi-shot AI video generation and continuity matching.\n\n"
            f"Focus exclusively on objective visual facts based on the following guidelines:\n{focus_instructions}\n\n"
            "RULES:\n"
            "- Describe ONLY what is directly visible in the image. Do NOT invent backstories, plots, or unseen context.\n"
            "- Do NOT use subjective promotional praise or fluff ('gorgeous', 'stunning', 'breathtaking', 'masterpiece', 'hyperrealistic').\n"
            "- Do NOT describe camera movements or shot angles (no 'medium close up', 'cinematic 8k').\n"
            "- Output a dense, coherent, concise description (2-4 sentences, 60-120 words) in clear English that directly captures the essential visual identity."
        )

        base_url = config.get("modelscope_base_url", "https://api-inference.modelscope.cn/v1")
        vision_model = config.get("modelscope_vision_model", "Qwen/Qwen3.8-27B")
        data_uri = self.encode_local_image_to_data_uri(image_file)

        user_content = [
            {
                "type": "text",
                "text": f"Subject Name: '{name}' (Role: {role}). Accurately describe the visual appearance of this {category} for video continuity:"
            },
            {
                "type": "image_url",
                "image_url": {"url": data_uri}
            }
        ]

        last_error = None
        for key in keys:
            masked_key = f"{key[:4]}...{key[-4:]}" if len(key) > 8 else "***"
            try:
                client = OpenAI(base_url=base_url, api_key=key)
                resp = client.chat.completions.create(
                    model=vision_model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_content}
                    ],
                    max_tokens=250,
                    temperature=0.2,
                    timeout=timeout_seconds
                )
                raw_text = resp.choices[0].message.content or ""
                clean_text = re.sub(r"<think>[\s\S]*?</think>", "", raw_text).strip()
                if clean_text:
                    return clean_text
            except Exception as e:
                last_error = e
                logger.warning(f"[ModelScope Vision] Key {masked_key} failed: {e}. Trying next key...")
                continue

        raise RuntimeError(f"All ModelScope keys failed for vision description: {last_error}")


modelscope_client = ModelScopeClient()
