# ComfyUI Workflow Pre-Reader & Input/Output Auto-Matcher
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

WORKFLOWS_DIR = Path(__file__).resolve().parents[1] / "workflows"
PROFILES_DIR = WORKFLOWS_DIR / "profiles"

_MODEL_EXTS = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".onnx")
_OUTPUT_CLASS_KINDS: dict[str, str] = {
    "SaveVideo": "video",
    "VHS_VideoCombine": "video",
    "SaveAnimatedWEBP": "video",
    "SaveAnimatedPNG": "video",
    "SaveAudio": "audio",
    "SaveAudioMP3": "audio",
    "SaveAudioFLAC": "audio",
    "SaveAudioAdvanced": "audio",
    "SaveImage": "image",
    "PreviewImage": "image",
}


def detect_workflow_format(data: Any) -> str:
    """Return 'api_prompt', 'ui_graph', or 'unknown'."""
    if not isinstance(data, dict):
        return "unknown"
    if isinstance(data.get("nodes"), list) and isinstance(data.get("links"), list):
        return "ui_graph"
    if data and all(isinstance(v, dict) and "class_type" in v for v in data.values()):
        return "api_prompt"
    return "unknown"


def _trace_upstream_node(
    wf: dict[str, dict[str, Any]],
    link_val: Any,
    target_classes: tuple[str, ...] | None = None,
    max_depth: int = 8,
) -> tuple[str, dict[str, Any]] | None:
    """Follow ComfyUI [node_id, slot_idx] links upstream until matching class_type or leaf."""
    visited: set[str] = set()
    cur = link_val
    for _ in range(max_depth):
        if not (isinstance(cur, list) and cur and str(cur[0]) in wf):
            return None
        nid = str(cur[0])
        if nid in visited:
            return None
        visited.add(nid)
        node = wf[nid]
        ct = str(node.get("class_type", ""))
        if target_classes and ct in target_classes:
            return nid, node
        # Check common pass-through inputs
        inputs = node.get("inputs") or {}
        next_link = None
        for key in ("image", "values.a", "a", "value", "samples", "conditioning", "guider", "audio"):
            if isinstance(inputs.get(key), list):
                next_link = inputs[key]
                break
        if next_link is None:
            return (nid, node) if target_classes is None else None
        cur = next_link
    return None


def _binding(
    node_id: str,
    field: str,
    node: dict[str, Any],
    confidence: str = "high",
    reason: str = "",
) -> dict[str, Any]:
    return {
        "node_id": str(node_id),
        "field": field,
        "class_type": str(node.get("class_type", "")),
        "title": str((node.get("_meta") or {}).get("title", "")),
        "confidence": confidence,
        "reason": reason,
    }


def _detect_engine_family(class_types: set[str]) -> str:
    joined = " ".join(class_types)
    if any(ct.startswith("MiniMaxH3") for ct in class_types):
        return "pika_minimax_h3"
    if any("AceStep" in ct for ct in class_types):
        return "ace_step"
    if "Wan" in joined:
        return "wan"
    if "LTX" in joined:
        return "ltx"
    if "HunyuanVideo" in joined:
        return "hunyuan"
    if "Flux" in joined or "DualCLIPLoader" in class_types:
        return "flux"
    if "KSampler" in class_types or "SamplerCustomAdvanced" in class_types:
        return "generic_ksampler"
    return "custom"


def _infer_slot(
    wf: dict[str, dict[str, Any]],
    inputs_map: dict[str, Any],
    outputs_list: list[dict[str, Any]],
    engine: str,
    filename_hint: str = "",
) -> str:
    hint = filename_hint.lower()
    out_kinds = {o["kind"] for o in outputs_list}
    if engine == "ace_step" or out_kinds == {"audio"} or "music" in hint or "audio" in hint:
        return "music"
    if out_kinds == {"image"}:
        return "i2i" if ("first_frame" in inputs_map or "ref_image_1" in inputs_map) else "t2i"
    if "fl2v" in hint:
        return "fl2v"
    if "i2v" in hint:
        return "i2v"
    if "r2v" in hint or "ref2v" in hint:
        return "r2v"
    if "t2v" in hint:
        return "t2v"
    if "first_frame" in inputs_map and "last_frame" in inputs_map:
        return "fl2v"
    if "ref_image_1" in inputs_map or any(n.get("class_type") == "MiniMaxH3ReferenceToVideo" for n in wf.values()):
        return "r2v"
    if "first_frame" in inputs_map:
        return "i2v"
    if out_kinds == {"video"}:
        return "t2v"
    return "custom"


def _analyze_ui_graph(data: dict[str, Any], workflow_name: str) -> dict[str, Any]:
    nodes = data.get("nodes") or []
    summary_nodes = []
    class_types: set[str] = set()
    for n in nodes:
        if not isinstance(n, dict):
            continue
        ct = str(n.get("type", ""))
        if ct:
            class_types.add(ct)
        summary_nodes.append({
            "id": str(n.get("id", "")),
            "class_type": ct,
            "title": str(n.get("title", "")),
        })
    return {
        "schema_version": 1,
        "workflow_name": workflow_name,
        "format": "ui_graph",
        "api_ready": False,
        "engine_family": _detect_engine_family(class_types),
        "detected_slot": "unknown",
        "inputs": {},
        "outputs": {"all": []},
        "required_models": [],
        "node_types": sorted(class_types),
        "node_count": len(summary_nodes),
        "nodes_preview": summary_nodes[:30],
        "warnings": [
            "This file is in ComfyUI UI Graph format (nodes/links), not ComfyUI API Prompt format.",
            "In ComfyUI, enable Settings -> Enable Dev mode Options, then click 'Save (API Format)' to export the API JSON for automated execution.",
        ],
    }


def analyze_workflow(data: dict[str, Any], workflow_name: str = "custom_workflow") -> dict[str, Any]:
    """Pre-read any ComfyUI workflow JSON and automatically match inputs, outputs, models, and slot."""
    fmt = detect_workflow_format(data)
    if fmt == "ui_graph":
        return _analyze_ui_graph(data, workflow_name)
    if fmt != "api_prompt":
        return {
            "schema_version": 1,
            "workflow_name": workflow_name,
            "format": "unknown",
            "api_ready": False,
            "engine_family": "unknown",
            "detected_slot": "unknown",
            "inputs": {},
            "outputs": {"all": []},
            "required_models": [],
            "node_types": [],
            "node_count": 0,
            "warnings": ["Unrecognized JSON structure: expected a ComfyUI API Prompt dict mapping node IDs to {class_type, inputs}."],
        }

    wf: dict[str, dict[str, Any]] = {str(k): v for k, v in data.items() if isinstance(v, dict)}
    class_types = {str(n.get("class_type", "")) for n in wf.values() if n.get("class_type")}
    engine = _detect_engine_family(class_types)

    inputs_map: dict[str, Any] = {}
    outputs_list: list[dict[str, Any]] = []
    required_models: list[dict[str, str]] = []
    warnings: list[str] = []

    # 1. Outputs & required models scan
    for nid, node in wf.items():
        ct = str(node.get("class_type", ""))
        title = str((node.get("_meta") or {}).get("title", ""))
        inp = node.get("inputs") or {}

        if ct in _OUTPUT_CLASS_KINDS:
            outputs_list.append({
                "node_id": nid,
                "class_type": ct,
                "title": title,
                "kind": _OUTPUT_CLASS_KINDS[ct],
            })

        for k, v in inp.items():
            if isinstance(v, str) and v.lower().endswith(_MODEL_EXTS):
                required_models.append({
                    "node_id": nid,
                    "class_type": ct,
                    "input": k,
                    "model_file": v,
                })

    # 2. Positive & negative prompt matching
    # 2a. MiniMaxH3 nodes or TextEncodeAceStepAudio
    for nid, node in wf.items():
        ct = str(node.get("class_type", ""))
        inp = node.get("inputs") or {}
        if ct in ("MiniMaxH3ImageToVideo", "MiniMaxH3ReferenceToVideo"):
            prompt_val = inp.get("prompt")
            if isinstance(prompt_val, str):
                inputs_map["positive_prompt"] = _binding(nid, "prompt", node, "high", f"Direct prompt input on {ct}")
            elif isinstance(prompt_val, list):
                src = _trace_upstream_node(wf, prompt_val, ("PrimitiveStringMultiline", "PrimitiveString", "CLIPTextEncode"))
                if src:
                    snid, snode = src
                    sfield = "value" if "value" in (snode.get("inputs") or {}) else "text"
                    inputs_map["positive_prompt"] = _binding(snid, sfield, snode, "high", f"Linked to {ct}.prompt")
        elif "AceStep" in ct and "tags" in inp:
            if isinstance(inp.get("tags"), str):
                inputs_map["positive_prompt"] = _binding(nid, "tags", node, "high", f"Music tags on {ct}")
            if isinstance(inp.get("lyrics"), str):
                inputs_map["lyrics"] = _binding(nid, "lyrics", node, "high", f"Lyrics input on {ct}")
            if isinstance(inp.get("bpm"), (int, float)):
                inputs_map["bpm"] = _binding(nid, "bpm", node, "high", f"BPM on {ct}")
            if isinstance(inp.get("duration"), (int, float)):
                inputs_map["duration_s"] = _binding(nid, "duration", node, "high", f"Audio duration on {ct}")
            if isinstance(inp.get("keyscale"), str):
                inputs_map["keyscale"] = _binding(nid, "keyscale", node, "high", f"Key signature on {ct}")

    # 2b. Standard KSampler / SamplerCustomAdvanced / BasicGuider / CLIPTextEncode tracing
    if "positive_prompt" not in inputs_map:
        _text_encoders = ("CLIPTextEncode", "CLIPTextEncodeFlux", "TextEncodeQwenImageEdit", "PrimitiveStringMultiline", "PrimitiveString")
        for nid, node in wf.items():
            ct = str(node.get("class_type", ""))
            inp = node.get("inputs") or {}
            if ct in ("KSampler", "KSamplerAdvanced", "SamplerCustom", "CFGGuider"):
                if "positive" in inp and isinstance(inp["positive"], list):
                    src = _trace_upstream_node(wf, inp["positive"], _text_encoders)
                    if src:
                        snid, snode = src
                        sfield = "text" if "text" in (snode.get("inputs") or {}) else ("value" if "value" in (snode.get("inputs") or {}) else "prompt")
                        inputs_map["positive_prompt"] = _binding(snid, sfield, snode, "high", f"Traced from {ct}.positive")
                if "negative" in inp and isinstance(inp["negative"], list):
                    src = _trace_upstream_node(wf, inp["negative"], _text_encoders)
                    if src:
                        snid, snode = src
                        sfield = "text" if "text" in (snode.get("inputs") or {}) else "value"
                        inputs_map["negative_prompt"] = _binding(snid, sfield, snode, "high", f"Traced from {ct}.negative")
            elif ct in ("SamplerCustomAdvanced", "BasicGuider"):
                link = inp.get("guider") if ct == "SamplerCustomAdvanced" else inp.get("conditioning")
                if isinstance(link, list):
                    src = _trace_upstream_node(wf, link, _text_encoders)
                    if src:
                        snid, snode = src
                        sfield = "text" if "text" in (snode.get("inputs") or {}) else ("value" if "value" in (snode.get("inputs") or {}) else "prompt")
                        inputs_map["positive_prompt"] = _binding(snid, sfield, snode, "high", f"Traced from {ct}")

    # 2c. Fallback scan for PrimitiveStringMultiline / CLIPTextEncode
    if "positive_prompt" not in inputs_map:
        for nid, node in wf.items():
            ct = str(node.get("class_type", ""))
            inp = node.get("inputs") or {}
            title = str((node.get("_meta") or {}).get("title", "")).lower()
            if ct == "PrimitiveStringMultiline" and "value" in inp:
                inputs_map["positive_prompt"] = _binding(nid, "value", node, "medium", "First PrimitiveStringMultiline node")
                break
            if ct == "CLIPTextEncode" and isinstance(inp.get("text"), str):
                if "neg" in title or "negative" in inp["text"].lower():
                    inputs_map.setdefault("negative_prompt", _binding(nid, "text", node, "medium", "Negative CLIPTextEncode"))
                else:
                    inputs_map.setdefault("positive_prompt", _binding(nid, "text", node, "medium", "CLIPTextEncode node"))

    # 3. Seed matching
    for nid, node in wf.items():
        ct = str(node.get("class_type", ""))
        inp = node.get("inputs") or {}
        if ct == "RandomNoise" and "noise_seed" in inp:
            if isinstance(inp["noise_seed"], list):
                src = _trace_upstream_node(wf, inp["noise_seed"], ("PrimitiveInt", "Seed"))
                if src:
                    inputs_map["seed"] = _binding(src[0], "value", src[1], "high", "Linked to RandomNoise.noise_seed")
            else:
                inputs_map["seed"] = _binding(nid, "noise_seed", node, "high", "RandomNoise.noise_seed")
            if "seed" in inputs_map:
                break
        if "seed" in inp:
            if isinstance(inp["seed"], list):
                src = _trace_upstream_node(wf, inp["seed"], ("PrimitiveInt", "Seed"))
                if src:
                    inputs_map["seed"] = _binding(src[0], "value", src[1], "high", f"Linked to {ct}.seed")
            elif isinstance(inp["seed"], int):
                inputs_map["seed"] = _binding(nid, "seed", node, "high", f"{ct}.seed")
            if "seed" in inputs_map:
                break

    # 4. Duration / Frames / Resolution matching
    for nid, node in wf.items():
        ct = str(node.get("class_type", ""))
        inp = node.get("inputs") or {}
        title = str((node.get("_meta") or {}).get("title", "")).lower()
        if ct == "PrimitiveFloat" and "value" in inp and ("duration" in title or engine == "pika_minimax_h3"):
            inputs_map.setdefault("duration_s", _binding(nid, "value", node, "high", "Duration float primitive"))
        elif ct == "EmptyAceStep1.5LatentAudio" and "seconds" in inp:
            inputs_map.setdefault("audio_seconds", _binding(nid, "seconds", node, "high", "ACE-Step latent duration"))
        elif ct == "ResolutionSelector":
            inputs_map.setdefault("aspect_ratio", _binding(nid, "aspect_ratio", node, "high", "ResolutionSelector aspect_ratio"))
            if "megapixels" in inp:
                inputs_map.setdefault("megapixels", _binding(nid, "megapixels", node, "high", "ResolutionSelector megapixels"))
        elif ct in ("EmptyLatentImage", "EmptySD3LatentImage", "EmptyHunyuanLatentVideo", "WanImageToVideo"):
            if isinstance(inp.get("width"), int):
                inputs_map.setdefault("width", _binding(nid, "width", node, "high", f"{ct}.width"))
            if isinstance(inp.get("height"), int):
                inputs_map.setdefault("height", _binding(nid, "height", node, "high", f"{ct}.height"))
            if isinstance(inp.get("length"), int):
                inputs_map.setdefault("frames", _binding(nid, "length", node, "high", f"{ct}.length"))

    # 5. Image & Audio reference slots
    for nid, node in wf.items():
        ct = str(node.get("class_type", ""))
        inp = node.get("inputs") or {}
        if ct == "MiniMaxH3ImageToVideo":
            if isinstance(inp.get("first_frame"), list):
                src = _trace_upstream_node(wf, inp["first_frame"], ("LoadImage", "LoadImageMask"))
                if src:
                    inputs_map["first_frame"] = _binding(src[0], "image", src[1], "high", "Traced from MiniMaxH3ImageToVideo.first_frame")
            if isinstance(inp.get("last_frame"), list):
                src = _trace_upstream_node(wf, inp["last_frame"], ("LoadImage", "LoadImageMask"))
                if src:
                    inputs_map["last_frame"] = _binding(src[0], "image", src[1], "high", "Traced from MiniMaxH3ImageToVideo.last_frame")
        elif ct == "MiniMaxH3ReferenceToVideo":
            if isinstance(inp.get("ref_images.ref_image_0"), list):
                src = _trace_upstream_node(wf, inp["ref_images.ref_image_0"], ("LoadImage",))
                if src:
                    inputs_map["ref_image_1"] = _binding(src[0], "image", src[1], "high", "Traced from ref_images.ref_image_0 (<Picture 1>)")
            if isinstance(inp.get("ref_images.ref_image_1"), list):
                src = _trace_upstream_node(wf, inp["ref_images.ref_image_1"], ("LoadImage",))
                if src:
                    inputs_map["ref_image_2"] = _binding(src[0], "image", src[1], "high", "Traced from ref_images.ref_image_1 (<Picture 2>)")

    # Fallback LoadImage & LoadAudio detection
    load_images = [(nid, node) for nid, node in wf.items() if node.get("class_type") in ("LoadImage", "LoadImageMask")]
    for nid, node in load_images:
        title = str((node.get("_meta") or {}).get("title", "")).lower()
        if "last" in title or "end" in title or nid in ("147", "last_frame"):
            inputs_map.setdefault("last_frame", _binding(nid, "image", node, "medium", "Matched LoadImage by title/ID for end frame"))
        elif "picture 2" in title or "subject 2" in title or "second" in title:
            inputs_map.setdefault("ref_image_2", _binding(nid, "image", node, "medium", "Matched LoadImage by title for <Picture 2>"))
        elif "first" in title or "start" in title or nid in ("148", "first_frame"):
            inputs_map.setdefault("first_frame", _binding(nid, "image", node, "medium", "Matched LoadImage by title/ID for first frame"))
        else:
            if "first_frame" not in inputs_map and "ref_image_1" not in inputs_map:
                inputs_map["ref_image_1"] = _binding(nid, "image", node, "medium", "Primary LoadImage node")

    for nid, node in wf.items():
        if node.get("class_type") == "LoadAudio":
            inputs_map.setdefault("ref_audio", _binding(nid, "audio", node, "high", "LoadAudio reference audio input"))
            break

    if not outputs_list:
        warnings.append("No SaveVideo / VHS_VideoCombine / SaveAudio / SaveImage output node detected.")
    if "positive_prompt" not in inputs_map:
        warnings.append("Could not auto-detect positive_prompt node; you can bind it manually in the mapping profile.")

    slot = _infer_slot(wf, inputs_map, outputs_list, engine, workflow_name)
    primary_out = next((o for o in outputs_list if o["kind"] in ("video", "audio")), outputs_list[0] if outputs_list else None)

    return {
        "schema_version": 1,
        "workflow_name": workflow_name,
        "format": "api_prompt",
        "api_ready": True,
        "engine_family": engine,
        "detected_slot": slot,
        "inputs": inputs_map,
        "outputs": {
            "primary": primary_out,
            "all": outputs_list,
        },
        "required_models": required_models,
        "node_types": sorted(class_types),
        "node_count": len(wf),
        "warnings": warnings,
    }


def analyze_workflow_file(path: str | Path) -> dict[str, Any]:
    p = Path(path).resolve()
    data = json.loads(p.read_text(encoding="utf-8"))
    report = analyze_workflow(data, workflow_name=p.stem)
    repo_root = WORKFLOWS_DIR.parent.resolve()
    try:
        report["source_path"] = p.relative_to(repo_root).as_posix()
    except ValueError:
        report["source_path"] = p.name
    return report


def profile_path_for(workflow_path: str | Path) -> Path:
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(workflow_path).stem).strip("_") or "workflow"
    return PROFILES_DIR / f"{stem}.profile.json"


def save_workflow_profile(workflow_path: str | Path, profile: dict[str, Any]) -> Path:
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    out = profile_path_for(workflow_path)
    out.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def load_workflow_profile(workflow_path: str | Path) -> dict[str, Any] | None:
    p = profile_path_for(workflow_path)
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None
