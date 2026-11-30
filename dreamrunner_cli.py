#!/usr/bin/env python3
"""Dreamrunner Studio CLI — Auto-Installer, Environment Doctor & ComfyUI Workflow Pre-Reader."""
from __future__ import annotations

import argparse
import importlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _check_packages() -> dict[str, bool]:
    pkgs = [
        "fastapi",
        "uvicorn",
        "pydantic",
        "openai",
        "requests",
        "websocket",
        "PIL",
        "resvg_py",
        "numpy",
        "yaml",
        "multipart",
        "jinja2",
        "aiofiles",
        "imageio_ffmpeg",
    ]
    results: dict[str, bool] = {}
    for pkg in pkgs:
        if pkg == "resvg_py":
            ok = False
            for mod in ("resvg_py", "cairosvg"):
                try:
                    importlib.import_module(mod)
                    ok = True
                    break
                except Exception:
                    pass
            results["resvg_py|cairosvg"] = ok
            continue
        try:
            importlib.import_module(pkg)
            results[pkg] = True
        except Exception:
            results[pkg] = False
    return results


def _check_ffmpeg() -> str | None:
    which = shutil.which("ffmpeg")
    if which:
        return which
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception:
        pass
    return None


def _check_comfyui(url: str) -> dict[str, Any]:
    try:
        import requests
        r = requests.get(f"{url.rstrip('/')}/system_stats", timeout=2.5)
        return {"reachable": r.status_code == 200, "status_code": r.status_code, "url": url}
    except Exception as exc:
        return {"reachable": False, "error": str(exc), "url": url}


def cmd_doctor(args: argparse.Namespace) -> int:
    from backend.config import CONFIG_FILE, config
    from backend.workflow_analyzer import WORKFLOWS_DIR, analyze_workflow_file, save_workflow_profile

    pkgs = _check_packages()
    ffmpeg_path = _check_ffmpeg()
    comfy = _check_comfyui(config.get("comfyui_url", "http://127.0.0.1:8188"))
    tokens = config.get("modelscope_tokens", []) or []

    workflows_report = []
    if WORKFLOWS_DIR.is_dir():
        for wf in sorted(WORKFLOWS_DIR.glob("*.json")):
            rep = analyze_workflow_file(wf)
            if args.sync_profiles:
                save_workflow_profile(wf, rep)
            workflows_report.append({
                "file": wf.name,
                "format": rep.get("format"),
                "engine": rep.get("engine_family"),
                "slot": rep.get("detected_slot"),
                "matched_inputs": list((rep.get("inputs") or {}).keys()),
                "outputs": [o["class_type"] for o in (rep.get("outputs") or {}).get("all", [])],
            })

    report = {
        "python": sys.version.split()[0],
        "python_ok": sys.version_info >= (3, 10),
        "venv_exists": (ROOT / ".venv").is_dir(),
        "config_exists": CONFIG_FILE.is_file(),
        "packages_missing": [k for k, ok in pkgs.items() if not ok],
        "packages_ok": all(pkgs.values()),
        "ffmpeg": ffmpeg_path,
        "ffmpeg_ok": bool(ffmpeg_path),
        "api_provider": config.get("api_provider", "modelscope"),
        "llm_base_url": config.get("modelscope_base_url"),
        "llm_model": config.get("modelscope_model"),
        "api_key_configured": bool(tokens),
        "comfyui": comfy,
        "workflows": workflows_report,
    }

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print("=" * 68)
        print("  DREAMRUNNER STUDIO — PRE-FLIGHT DOCTOR")
        print("=" * 68)
        print(f"  Python:         {report['python']} ({'OK' if report['python_ok'] else 'NEED >=3.10'})")
        print(f"  Virtualenv:     {'.venv found' if report['venv_exists'] else 'not created'}")
        print(f"  Packages:       {'All installed' if report['packages_ok'] else 'Missing: ' + ', '.join(report['packages_missing'])}")
        print(f"  FFmpeg:         {report['ffmpeg'] or 'NOT FOUND (install ffmpeg or imageio-ffmpeg)'}")
        print(f"  Config File:    {'config.json present' if report['config_exists'] else 'using defaults (run install)'}")
        print(f"  Model API:      {report['api_provider']} | {report['llm_model']} | Key={'SET' if report['api_key_configured'] else 'NOT SET'}")
        print(f"  ComfyUI:        {comfy['url']} ({'ONLINE' if comfy['reachable'] else 'OFFLINE'})")
        print(f"  Workflows ({len(workflows_report)}):")
        for w in workflows_report:
            print(f"    - {w['file']} [{w['engine']} / {w['slot']}] -> inputs={w['matched_inputs']} outputs={w['outputs']}")
        print("=" * 68)

    return 0 if (report["python_ok"] and report["packages_ok"]) else 1


def _venv_python() -> str:
    win_py = ROOT / ".venv" / "Scripts" / "python.exe"
    nix_py = ROOT / ".venv" / "bin" / "python"
    if win_py.is_file():
        return str(win_py)
    if nix_py.is_file():
        return str(nix_py)
    return sys.executable


def cmd_install(args: argparse.Namespace) -> int:
    from backend.model_providers import get_provider_preset

    # 1. Create virtualenv if requested
    if args.create_venv and not (ROOT / ".venv").is_dir():
        print("[*] Creating .venv...")
        subprocess.run([sys.executable, "-m", "venv", str(ROOT / ".venv")], check=True)

    # 2. Install requirements if requested
    if args.install_deps:
        py = _venv_python()
        print(f"[*] Installing dependencies using {py}...")
        subprocess.run([py, "-m", "pip", "install", "--upgrade", "pip"], check=True)
        subprocess.run([py, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")], check=True)

    # 3. Resolve configuration
    example_cfg = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    cfg_path = ROOT / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else dict(example_cfg)

    provider = args.provider
    api_key = args.api_key
    base_url = args.base_url
    model = args.model
    vision_model = args.vision_model
    comfyui_url = args.comfyui_url
    comfyui_script = args.comfyui_script
    ui_lang = args.lang
    port = args.port

    if not args.non_interactive:
        print("\n=== Dreamrunner Studio Interactive Setup ===")
        if not ui_lang:
            ui_lang = input(f"UI Language [en/zh] ({cfg.get('ui_language', 'en')}): ").strip() or cfg.get("ui_language", "en")
        if not provider:
            provider = input("Model API Provider [modelscope/openai/deepseek/siliconflow/openrouter/ollama/custom] (modelscope): ").strip() or "modelscope"
        preset = get_provider_preset(provider)
        if not base_url:
            base_url = input(f"API Base URL ({preset['base_url']}): ").strip() or preset["base_url"]
        if not model:
            model = input(f"Director LLM Model ({preset['default_model']}): ").strip() or preset["default_model"]
        if not vision_model:
            vision_model = input(f"Vision Audit Model ({preset['default_vision_model'] or model}): ").strip() or preset["default_vision_model"] or model
        if not api_key and preset.get("requires_api_key", True):
            api_key = input("API Key (leave blank to configure later in Web UI): ").strip()
        if not comfyui_url:
            comfyui_url = input(f"ComfyUI URL ({cfg.get('comfyui_url', 'http://127.0.0.1:8188')}): ").strip() or cfg.get("comfyui_url", "http://127.0.0.1:8188")

    provider = provider or cfg.get("api_provider", "modelscope")
    preset = get_provider_preset(provider)
    base_url = base_url or preset["base_url"]
    model = model or preset["default_model"] or cfg.get("modelscope_model")
    vision_model = vision_model or preset["default_vision_model"] or model
    ui_lang = ui_lang or cfg.get("ui_language", "en")
    comfyui_url = comfyui_url or cfg.get("comfyui_url", "http://127.0.0.1:8188")
    port = port or int(cfg.get("server_port", 8090))

    cfg["ui_language"] = ui_lang
    cfg["server_port"] = port
    cfg["api_provider"] = provider
    cfg["modelscope_base_url"] = base_url
    cfg["llm_base_url"] = base_url
    cfg["modelscope_model"] = model
    cfg["llm_model"] = model
    cfg["modelscope_vision_model"] = vision_model
    cfg["vision_model"] = vision_model
    cfg["thinking_mode"] = bool(preset.get("supports_thinking", False)) if args.thinking is None else args.thinking
    if api_key:
        keys = [k.strip() for k in api_key.split(",") if k.strip()]
        cfg["modelscope_tokens"] = keys
        cfg["llm_api_keys"] = keys
    cfg["comfyui_url"] = comfyui_url
    if comfyui_script is not None:
        cfg["comfyui_startup_script"] = comfyui_script
        cfg["comfyui_auto_start"] = bool(comfyui_script.strip())

    cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")

    # 4. Sync workflow mapping profiles
    from backend.workflow_analyzer import WORKFLOWS_DIR, analyze_workflow_file, save_workflow_profile
    synced = []
    if WORKFLOWS_DIR.is_dir():
        for wf in sorted(WORKFLOWS_DIR.glob("*.json")):
            prof = analyze_workflow_file(wf)
            save_workflow_profile(wf, prof)
            synced.append(wf.name)

    summary = {
        "installed": True,
        "config_path": str(cfg_path),
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "comfyui_url": comfyui_url,
        "ui_language": ui_lang,
        "synced_workflow_profiles": synced,
    }
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print("\n[+] Dreamrunner Studio configured successfully!")
        print(f"    Config saved:   {cfg_path}")
        print(f"    Model API:      {provider} -> {model} ({base_url})")
        print(f"    ComfyUI URL:    {comfyui_url}")
        print(f"    Workflows sync: {', '.join(synced)}")
        print(f"\n    Launch Studio:  python run.py --port {port}")
    return 0


def cmd_inspect_workflow(args: argparse.Namespace) -> int:
    from backend.config import WORKFLOW_SLOT_CONFIG_KEYS, config
    from backend.workflow_analyzer import WORKFLOWS_DIR, analyze_workflow_file, save_workflow_profile

    src = Path(args.workflow_path).expanduser().resolve()
    if not src.is_file():
        print(json.dumps({"error": f"Workflow file not found: {src}"}) if args.json else f"[!] Workflow file not found: {src}")
        return 1

    report = analyze_workflow_file(src)
    target_slot = (args.slot or report.get("detected_slot") or "custom").lower()

    if args.register:
        WORKFLOWS_DIR.mkdir(parents=True, exist_ok=True)
        dest = WORKFLOWS_DIR / src.name
        if src != dest:
            shutil.copy2(src, dest)
        prof_path = save_workflow_profile(dest, report)
        rel_path = f"workflows/{dest.name}"
        if target_slot in WORKFLOW_SLOT_CONFIG_KEYS and not args.no_bind:
            config.set(WORKFLOW_SLOT_CONFIG_KEYS[target_slot], rel_path)
        custom_map = dict(config.get("custom_workflows", {}) or {})
        custom_map[dest.stem] = {
            "name": dest.name,
            "path": rel_path,
            "slot": target_slot,
            "profile_path": str(prof_path.relative_to(ROOT)).replace("\\", "/"),
        }
        config.set("custom_workflows", custom_map)
        report["registered_path"] = rel_path
        report["registered_slot"] = target_slot
        report["profile_path"] = str(prof_path)

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print("=" * 68)
        print(f"  WORKFLOW PRE-READ & I/O MATCHER: {src.name}")
        print("=" * 68)
        print(f"  Format:         {report['format']} (API Ready: {report['api_ready']})")
        print(f"  Engine Family:  {report['engine_family']}")
        print(f"  Detected Slot:  {report['detected_slot']}")
        print("  Matched Inputs:")
        for k, b in (report.get("inputs") or {}).items():
            print(f"    - {k:16s} -> Node [{b['node_id']}] {b['class_type']}.{b['field']} ({b['confidence']}: {b['reason']})")
        print("  Matched Outputs:")
        for o in (report.get("outputs") or {}).get("all", []):
            print(f"    - {o['kind']:16s} -> Node [{o['node_id']}] {o['class_type']} ({o['title']})")
        if report.get("required_models"):
            print("  Required Models:")
            for m in report["required_models"]:
                print(f"    - [{m['node_id']}] {m['class_type']}.{m['input']} = {m['model_file']}")
        if report.get("warnings"):
            print("  Warnings:")
            for w in report["warnings"]:
                print(f"    [!] {w}")
        if args.register:
            print(f"  [+] Registered to {report['registered_path']} (slot={target_slot})")
        print("=" * 68)
    return 0


def cmd_test_api(args: argparse.Namespace) -> int:
    from backend.config import config
    from backend.model_providers import test_provider_connection

    provider = args.provider or config.get("api_provider", "modelscope")
    base_url = args.base_url or config.get("modelscope_base_url", "")
    keys = config.get("modelscope_tokens", []) or []
    api_key = args.api_key or (keys[0] if keys else "")
    model = args.model or config.get("modelscope_model", "")
    res = test_provider_connection(base_url, api_key, model, provider)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if res.get("ok"):
            print(f"[OK] Connected to {res['base_url']} ({res['model']}) -> reply: {res['reply']}")
        else:
            print(f"[FAIL] {res.get('error')}")
    return 0 if res.get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dreamrunner-cli",
        description="Dreamrunner Studio CLI — Auto-Install, Diagnostics & ComfyUI Workflow Pre-Reader",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Check Python, dependencies, FFmpeg, API config, ComfyUI, and workflows")
    p_doc.add_argument("--json", action="store_true", help="Output machine-readable JSON (for AI agents)")
    p_doc.add_argument("--sync-profiles", action="store_true", help="Regenerate .profile.json for all workflows")
    p_doc.set_defaults(func=cmd_doctor)

    p_inst = sub.add_parser("install", help="Configure Dreamrunner Studio interactively or via agent flags")
    p_inst.add_argument("--non-interactive", action="store_true", help="Run without interactive prompts")
    p_inst.add_argument("--create-venv", action="store_true", help="Create .venv virtual environment")
    p_inst.add_argument("--install-deps", action="store_true", help="Install requirements.txt packages")
    p_inst.add_argument("--provider", help="modelscope | openai | deepseek | siliconflow | openrouter | ollama | custom")
    p_inst.add_argument("--base-url", help="OpenAI-compatible base URL")
    p_inst.add_argument("--api-key", help="API key (comma-separated for key pool)")
    p_inst.add_argument("--model", help="Director LLM model ID")
    p_inst.add_argument("--vision-model", help="Vision audit model ID")
    p_inst.add_argument("--thinking", action=argparse.BooleanOptionalAction, default=None, help="Enable/disable thinking mode")
    p_inst.add_argument("--comfyui-url", help="ComfyUI server URL (default http://127.0.0.1:8188)")
    p_inst.add_argument("--comfyui-script", default=None, help="Optional ComfyUI startup script path")
    p_inst.add_argument("--lang", choices=["en", "zh"], help="Default Web UI language (en/zh)")
    p_inst.add_argument("--port", type=int, help="Web UI server port (default 8090)")
    p_inst.add_argument("--json", action="store_true", help="Output JSON summary")
    p_inst.set_defaults(func=cmd_install)

    p_wf = sub.add_parser("inspect-workflow", help="Pre-read a ComfyUI workflow JSON and auto-match inputs/outputs")
    p_wf.add_argument("workflow_path", help="Path to ComfyUI workflow .json")
    p_wf.add_argument("--slot", choices=["t2v", "i2v", "r2v", "fl2v", "music", "t2i", "i2i", "custom"], help="Target slot override")
    p_wf.add_argument("--register", action="store_true", help="Copy into workflows/, save .profile.json, and register in config.json")
    p_wf.add_argument("--no-bind", action="store_true", help="With --register, save profile without overriding default slot binding")
    p_wf.add_argument("--json", action="store_true", help="Output JSON report")
    p_wf.set_defaults(func=cmd_inspect_workflow)

    p_api = sub.add_parser("test-api", help="Test configured Model API connectivity")
    p_api.add_argument("--provider", help="Provider ID")
    p_api.add_argument("--base-url", help="Base URL override")
    p_api.add_argument("--api-key", help="API key override")
    p_api.add_argument("--model", help="Model ID override")
    p_api.add_argument("--json", action="store_true", help="Output JSON")
    p_api.set_defaults(func=cmd_test_api)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
