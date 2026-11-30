# Dreamrunner Standalone Studio Runner
# Built upon Showrunner & Wan2GP by deepbeepmeep
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

# Ensure UTF-8 output on Windows console and suppress benign Proactor WinError 10054
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        from asyncio.proactor_events import _ProactorBasePipeTransport
        _orig_call_conn_lost = _ProactorBasePipeTransport._call_connection_lost

        def _safe_call_connection_lost(self, exc):
            try:
                _orig_call_conn_lost(self, exc)
            except (ConnectionResetError, ConnectionAbortedError, OSError):
                pass

        _ProactorBasePipeTransport._call_connection_lost = _safe_call_connection_lost
    except Exception:
        pass

import uvicorn

# Ensure backend can be imported from root directory
sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend.app import create_app
from backend.comfyui_client import comfyui_client
from backend.config import config


def open_browser(url: str):
    time.sleep(1.5)
    webbrowser.open(url)


def main():
    logs_dir = Path("logs")
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / "dreamrunner.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(str(log_file), encoding="utf-8"),
        ],
    )

    parser = argparse.ArgumentParser(description="Dreamrunner Autonomous AI Studio")
    parser.add_argument("--host", default=config.get("server_host", "127.0.0.1"), help="Server host")
    parser.add_argument("--port", type=int, default=config.get("server_port", 8090), help="Server port")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open browser")
    args = parser.parse_args()

    app = create_app()

    url = f"http://{args.host}:{args.port}/"
    print("\n" + "=" * 80)
    print("  [+] DREAMRUNNER STUDIO - Autonomous AI Director & Continuous Narrative")
    print("      Foundation built upon Showrunner & Wan2GP by deepbeepmeep")
    print("      MiniMax-H3 Prompt Architecture thanks to nanfeng-prompt-nodes-v15 (ggwwbb0310)")
    print("=" * 80)
    print(f"  * Web UI:          {url}")
    print(f"  * Director LLM:    {config.get('modelscope_model')} (Serverless 0MB VRAM)")
    print(f"  * Video Engine:    {config.get('comfyui_url')} (PIKA H3)")
    print(f"  * Scoring Engine:  {config.get('scoring_backend', 'ace_step')} (Continuous Long-Form BGM)")
    print(f"  * Captions MCP:    Enabled (ASS Vector Typography)")
    print(f"  * Productions:     {config.get('productions_root')}")
    print("=" * 80 + "\n")

    tokens = config.get("modelscope_tokens") or ([config.get("modelscope_token")] if config.get("modelscope_token") else [])
    if not tokens:
        print("  [!] NOTICE: ModelScope API Token not yet configured!")
        print("     Please set your token in 'config.json' or export MODELSCOPE_API_KEY.\n")

    if config.get("comfyui_auto_start", False):
        if comfyui_client.is_running():
            print("  [+] ComfyUI server is already running and active. Skipping auto-start.\n")
        else:
            print(f"  [*] ComfyUI not detected. Auto-starting in background: {config.get('comfyui_startup_script')}\n")
            threading.Thread(target=comfyui_client.ensure_started, daemon=True).start()

    if not args.no_browser:
        threading.Thread(target=open_browser, args=(url,), daemon=True).start()

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
