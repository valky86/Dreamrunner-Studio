"""Tests for Dreamrunner Studio OSS extensions: workflow analyzer, model providers, CLI & API routes."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import create_app
from backend.comfyui_client import comfyui_client
from backend.model_providers import get_provider_preset, list_providers
from backend.workflow_analyzer import analyze_workflow, analyze_workflow_file


def test_bundled_pika_and_acestep_workflows_pre_read():
    wf_dir = ROOT / "workflows"
    expected = {
        "video_pika_h3_flex_t2v.json": ("pika_minimax_h3", "t2v", {"positive_prompt", "seed", "duration_s", "aspect_ratio"}),
        "video_pika_h3_flex_ref2va.json": ("pika_minimax_h3", "r2v", {"positive_prompt", "seed", "duration_s", "ref_image_1", "ref_image_2"}),
        "video_pika_h3_flex_fl2va.json": ("pika_minimax_h3", "fl2v", {"positive_prompt", "seed", "duration_s", "first_frame", "last_frame"}),
        "audio_ace_step1_5_xl_turbo.json": ("ace_step", "music", {"positive_prompt", "lyrics", "bpm", "duration_s", "keyscale", "seed"}),
    }
    for fname, (eng, slot, must_inputs) in expected.items():
        report = analyze_workflow_file(wf_dir / fname)
        assert report["api_ready"] is True
        assert report["engine_family"] == eng
        assert report["detected_slot"] == slot
        assert must_inputs.issubset(set(report["inputs"].keys()))
        assert report["outputs"]["primary"] is not None
        assert not Path(report["source_path"]).is_absolute()


def test_custom_ksampler_workflow_auto_match_and_injection():
    custom_wf = {
        "3": {
            "class_type": "KSampler",
            "inputs": {
                "seed": 42,
                "positive": ["6", 0],
                "negative": ["7", 0],
                "latent_image": ["50", 0],
            },
        },
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "old positive"}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "old negative"}},
        "50": {"class_type": "WanImageToVideo", "inputs": {"width": 832, "height": 480, "length": 81, "start_image": ["52", 0]}},
        "52": {"class_type": "LoadImage", "inputs": {"image": "init.png"}, "_meta": {"title": "First frame"}},
        "60": {"class_type": "VHS_VideoCombine", "inputs": {"images": ["50", 0]}},
    }
    profile = analyze_workflow(custom_wf, workflow_name="wan22_custom")
    assert profile["api_ready"] is True
    assert profile["engine_family"] == "wan"
    assert profile["inputs"]["positive_prompt"]["node_id"] == "6"
    assert profile["inputs"]["negative_prompt"]["node_id"] == "7"
    assert profile["inputs"]["seed"]["node_id"] == "3"
    assert profile["inputs"]["width"]["node_id"] == "50"
    assert profile["inputs"]["first_frame"]["node_id"] == "52"

    injected = comfyui_client._inject_workflow_params(
        custom_wf,
        prompt="New neon street prompt",
        negative_prompt="blurry, distorted",
        frames=97,
        width=1280,
        height=720,
        seed=99999,
        ref_image_name="hero_start.png",
        duration_s=6.0,
        workflow_profile=profile,
    )
    assert injected["6"]["inputs"]["text"] == "New neon street prompt"
    assert injected["7"]["inputs"]["text"] == "blurry, distorted"
    assert injected["3"]["inputs"]["seed"] == 99999
    assert injected["50"]["inputs"]["width"] == 1280
    assert injected["50"]["inputs"]["height"] == 720
    assert injected["50"]["inputs"]["length"] == 97
    assert injected["52"]["inputs"]["image"] == "hero_start.png"


def test_ui_graph_format_warning():
    ui_graph = {"nodes": [{"id": 1, "type": "KSampler"}], "links": []}
    report = analyze_workflow(ui_graph, workflow_name="ui_only")
    assert report["format"] == "ui_graph"
    assert report["api_ready"] is False
    assert any("Save (API Format)" in w for w in report["warnings"])


def test_provider_presets_include_openai_compatible_options():
    ids = {p["id"] for p in list_providers()}
    assert {"modelscope", "openai", "deepseek", "siliconflow", "openrouter", "ollama", "custom"}.issubset(ids)
    ollama = get_provider_preset("ollama")
    assert ollama["requires_api_key"] is False


def test_fastapi_endpoints_providers_and_workflows():
    app = create_app()
    client = TestClient(app)
    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    assert r_state.json()["director"]["available"] is True

    r_prov = client.get("/api/models/providers")
    assert r_prov.status_code == 200
    assert len(r_prov.json()["providers"]) >= 7

    r_wf = client.get("/api/workflows")
    assert r_wf.status_code == 200
    names = {w["name"] for w in r_wf.json()["workflows"]}
    assert "video_pika_h3_flex_t2v.json" in names
    assert "video_pika_h3_flex_fl2va.json" in names
    assert "video_pika_h3_flex_ref2va.json" in names
    assert "audio_ace_step1_5_xl_turbo.json" in names

    # Path traversal protection on /assets and /api/workflows/bind
    assert client.get("/assets/../../config.json").status_code == 404
    assert client.post("/api/workflows/bind", json={"slot": "t2v", "path": "../config.json"}).status_code == 400

    r_ins = client.post("/api/workflows/inspect", json={
        "name": "probe.json",
        "workflow": {
            "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "hello"}},
            "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
        },
    })
    assert r_ins.status_code == 200
    assert r_ins.json()["inputs"]["positive_prompt"]["node_id"] == "1"


def test_cli_inspect_workflow_json():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "dreamrunner_cli.py"), "inspect-workflow", str(ROOT / "workflows" / "video_pika_h3_flex_ref2va.json"), "--json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)
    assert data["detected_slot"] == "r2v"
    assert "ref_image_1" in data["inputs"]
    assert "ref_image_2" in data["inputs"]


def test_sampler_custom_advanced_guider_tracing_and_non_clobbering():
    flux_like = {
        "10": {"class_type": "SamplerCustomAdvanced", "inputs": {"guider": ["11", 0], "noise": ["12", 0]}},
        "11": {"class_type": "BasicGuider", "inputs": {"conditioning": ["13", 0]}},
        "12": {"class_type": "RandomNoise", "inputs": {"noise_seed": 1}},
        "13": {"class_type": "CLIPTextEncodeFlux", "inputs": {"text": "old"}},
        "14": {"class_type": "PrimitiveFloat", "inputs": {"value": 3.5}, "_meta": {"title": "Guidance"}},
        "15": {"class_type": "PrimitiveFloat", "inputs": {"value": 5.0}, "_meta": {"title": "Duration"}},
        "16": {"class_type": "SaveVideo", "inputs": {"video": ["10", 0]}},
    }
    prof = analyze_workflow(flux_like, "flux_custom")
    assert prof["inputs"]["positive_prompt"]["node_id"] == "13"
    assert prof["inputs"]["seed"]["node_id"] == "12"

    # Pin duration_s to node 15 only; node 14 (Guidance=3.5) must NOT be clobbered
    prof["inputs"]["duration_s"] = {"node_id": "15", "field": "value", "class_type": "PrimitiveFloat"}
    injected = comfyui_client._inject_workflow_params(
        flux_like, prompt="p", negative_prompt="n", frames=97, width=1280, height=720, seed=777,
        ref_image_name=None, duration_s=6.5, workflow_profile=prof,
    )
    assert injected["15"]["inputs"]["value"] == 6.5
    assert injected["14"]["inputs"]["value"] == 3.5


def test_scoring_engine_builds_acestep_workflow():
    from backend.scoring_engine import scoring_engine
    wf = scoring_engine.build_acestep_workflow({"tags": "Ambient Piano", "bpm": 88, "key": "A minor", "seed": 42}, duration_s=45.0)
    assert wf["94"]["inputs"]["tags"] == "Ambient Piano"
    assert wf["94"]["inputs"]["bpm"] == 88
    assert wf["94"]["inputs"]["duration"] == 45.0
    assert wf["98"]["inputs"]["seconds"] == 45.0
    assert wf["109"]["inputs"]["value"] == 42


def test_non_modelscope_provider_skips_modelscope_extra_body():
    from unittest.mock import MagicMock, patch
    from backend.config import config
    from backend.modelscope_client import ModelScopeClient

    client = ModelScopeClient()
    fake_chunk = MagicMock()
    fake_delta = MagicMock()
    fake_delta.content = "<think>reasoning step</think>Final JSON"
    fake_delta.reasoning_content = None
    fake_delta.reasoning = None
    fake_chunk.choices = [MagicMock(delta=fake_delta)]

    captured_kwargs = {}

    def fake_create(**kwargs):
        captured_kwargs.update(kwargs)
        return [fake_chunk]

    fake_openai = MagicMock()
    fake_openai.chat.completions.create.side_effect = fake_create

    with patch.object(config, "get", side_effect=lambda k, d=None: {
        "api_provider": "deepseek",
        "modelscope_base_url": "https://api.deepseek.com/v1",
        "modelscope_model": "deepseek-chat",
        "modelscope_tokens": ["sk-test-key-1234567890"],
        "thinking_mode": True,
    }.get(k, d)):
        with patch.object(client.pool, "acquire_client", return_value=(fake_openai, "sk-test-key-1234567890")):
            ans, reason = client.chat_with_polling([{"role": "user", "content": "hi"}])

    assert "extra_body" not in captured_kwargs
    assert "reasoning_effort" not in captured_kwargs
    assert ans == "Final JSON"
    assert reason == "reasoning step"


def test_comfyui_folder_discovery_and_api(tmp_path):
    import os
    from unittest.mock import patch
    from backend.comfyui_client import discover_comfyui_startup
    from backend.config import config

    # 1. Portable ComfyUI layout: root has run_nvidia_gpu.bat + ComfyUI/main.py
    portable = tmp_path / "ComfyUI_windows_portable"
    inner = portable / "ComfyUI"
    (inner / "comfy").mkdir(parents=True)
    (inner / "models").mkdir(parents=True)
    main_py = inner / "main.py"
    main_py.write_text("# ComfyUI main", encoding="utf-8")

    launcher_name = "run_nvidia_gpu.bat" if os.name == "nt" else "run_nvidia_gpu.sh"
    launcher = portable / launcher_name
    launcher.write_text("python main.py", encoding="utf-8")

    # Scanning outer portable folder finds launcher first
    res_outer = discover_comfyui_startup(portable)
    assert res_outer["found"] is True
    assert Path(res_outer["startup_script"]).resolve() == launcher.resolve()
    assert res_outer["models_dir"]

    # Scanning inner ComfyUI/ folder still finds parent portable launcher
    res_inner = discover_comfyui_startup(inner)
    assert res_inner["found"] is True
    assert Path(res_inner["startup_script"]).resolve() == launcher.resolve()

    # Empty folder returns found=False
    empty_dir = tmp_path / "empty_folder"
    empty_dir.mkdir()
    res_empty = discover_comfyui_startup(empty_dir)
    assert res_empty["found"] is False

    # FastAPI /api/comfyui/discover + first_run_completed check (with config.update mocked so repo config.json isn't modified)
    app = create_app()
    client = TestClient(app)
    with patch.object(config, "update") as mock_upd:
        r_disc = client.post("/api/comfyui/discover", json={"folder": str(portable), "save": True})
        assert r_disc.status_code == 200
        body = r_disc.json()
        assert body["found"] is True
        assert body["associated"] is True
        mock_upd.assert_called_once()
        assert mock_upd.call_args.kwargs["comfyui_auto_start"] is True
        assert Path(mock_upd.call_args.kwargs["comfyui_startup_script"]).resolve() == launcher.resolve()
