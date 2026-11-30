# FastAPI Web Application for Standalone Dreamrunner
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any
import sys

# Suppress benign Windows Proactor WinError 10054 on client stream reset
if sys.platform == "win32":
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

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import production as model, titles
from .config import WORKFLOW_SLOT_CONFIG_KEYS, WORKFLOW_SLOT_DEFAULTS, config
from .modelscope_client import modelscope_client
from .service import DreamrunnerService, ShowrunnerService
from .store import ProductionStore

logger = logging.getLogger("dreamrunner_app")

WEB_DIR = Path(__file__).resolve().parents[1] / "web"
GUIDE_FILE = Path(__file__).resolve().parents[1] / "directing_skill.md"
ASSET_REGEX = re.compile(r"(?:js|css)/[\w.-]+\.(?:js|css)|icons/[\w.-]+\.svg|[\w.-]+\.(?:svg|png|webmanifest)")


class Created(BaseModel):
    title: str = Field(default="Untitled production", max_length=200)
    kind: str = "free"
    brief: dict[str, Any] = Field(default_factory=dict)


class Operations(BaseModel):
    ops: list[dict[str, Any]]
    base_revision: int | None = None


class DirectorRequest(BaseModel):
    task: str
    message: str = ""
    shots: list[str] = Field(default_factory=list)


class TemplatePick(BaseModel):
    role: str
    template: str | None = None


class Archived(BaseModel):
    archived: bool = True


class SettingsUpdate(BaseModel):
    modelscope_token: str | None = None
    modelscope_tokens: list[str] | str | None = None
    modelscope_model: str | None = None
    thinking_mode: bool | None = None
    comfyui_url: str | None = None
    model_config = {"extra": "allow"}


class Text(BaseModel):
    text: str = Field(default="", max_length=2000)
    subtitle: str = Field(default="", max_length=2000)
    style: str = "title"
    design: str = ""
    picture: str = ""
    start_s: float = 0.0
    duration_s: float = 3.0
    fade_s: float = 0.5


class TextChange(BaseModel):
    fields: dict[str, Any]


class BringBack(BaseModel):
    kind: str
    item: str


class Resume(BaseModel):
    message: str = Field(default="", max_length=20000)


class Steer(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


def create_app() -> FastAPI:
    app = FastAPI(title="Dreamrunner Standalone", docs_url="/docs")
    
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    store = ProductionStore(Path(config.get("productions_root", "./productions")))
    service = DreamrunnerService(store)

    def get_prod(pid: str):
        try:
            return store.get(pid)
        except KeyError as err:
            raise HTTPException(404, str(err))

    @app.exception_handler(model.OperationError)
    async def op_refused(request, error):
        return JSONResponse({"detail": str(error), "current": error.current}, status_code=409)

    @app.exception_handler(ValueError)
    async def val_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=400)

    @app.get("/", response_class=HTMLResponse)
    def index():
        page = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        page = re.sub(
            r'href="(assets/)([^"?]+)"',
            lambda m: f'href="{m[1]}{m[2]}?v={(WEB_DIR / m[2]).stat().st_mtime_ns}"' if (WEB_DIR / m[2]).is_file() else m[0],
            page
        )
        return HTMLResponse(page, headers={"Cache-Control": "no-cache"})

    @app.get("/assets/{name:path}")
    def asset(name: str):
        web_root = WEB_DIR.resolve()
        target = (web_root / name).resolve()
        if not target.is_relative_to(web_root) or not target.is_file():
            raise HTTPException(404, f"Asset {name} not found")
        return FileResponse(target, headers={"Cache-Control": "no-cache"})

    @app.get("/api/state")
    def state():
        provider = config.get("api_provider", "modelscope")
        return {
            "productions": store.catalog(),
            "director": {
                "available": True,
                "reason": "",
                "type": "openai_compatible_comfyui",
                "advice": f"LLM ({provider}): {config.get('modelscope_model')} | ComfyUI: {config.get('comfyui_url')}"
            },
            "kinds": model.KINDS,
            "aspects": model.ASPECTS,
            "transitions": model.TRANSITIONS,
            "text_styles": titles.STYLES
        }

    @app.get("/api/guide")
    def guide():
        body = GUIDE_FILE.read_text(encoding="utf-8") if GUIDE_FILE.is_file() else "# Dreamrunner Guide\nWelcome to Dreamrunner."
        return {"pages": [{"title": "Dreamrunner Directing Guide", "html": f"<pre style='white-space: pre-wrap;'>{body}</pre>"}]}

    @app.get("/api/modelscope/models")
    def get_modelscope_models(refresh: bool = False):
        from .modelscope_client import fetch_modelscope_models
        models = fetch_modelscope_models(force_refresh=refresh)
        return {
            "models": models,
            "current": config.get("modelscope_model", "Qwen/Qwen3.8-Flash-Next"),
            "thinking_mode": config.get("thinking_mode", True),
            "provider": config.get("api_provider", "modelscope"),
            "base_url": config.get("modelscope_base_url", "https://api-inference.modelscope.cn/v1"),
        }

    @app.get("/api/models/providers")
    def get_model_providers():
        from .model_providers import list_providers
        return {
            "providers": list_providers(config.get("custom_providers", [])),
            "active_provider": config.get("api_provider", "modelscope"),
            "base_url": config.get("modelscope_base_url", "https://api-inference.modelscope.cn/v1"),
            "model": config.get("modelscope_model", "Qwen/Qwen3.8-Flash-Next"),
            "vision_model": config.get("modelscope_vision_model", "Qwen/Qwen3.8-27B"),
            "thinking_mode": config.get("thinking_mode", True),
        }

    @app.post("/api/models/test")
    async def test_model_provider(request: Request):
        from .model_providers import test_provider_connection
        body = await request.json()
        provider_id = body.get("provider_id") or config.get("api_provider", "custom")
        base_url = body.get("base_url") or config.get("modelscope_base_url", "")
        api_key = body.get("api_key") or ""
        if not api_key:
            keys = config.get("modelscope_tokens", []) or []
            api_key = keys[0] if keys else ""
        model_name = body.get("model") or config.get("modelscope_model", "")
        return await run_in_threadpool(test_provider_connection, base_url, api_key, model_name, provider_id)

    @app.get("/api/workflows")
    def list_workflows():
        from .workflow_analyzer import WORKFLOWS_DIR, analyze_workflow_file, load_workflow_profile, save_workflow_profile
        items = []
        if WORKFLOWS_DIR.is_dir():
            for wf_path in sorted(WORKFLOWS_DIR.glob("*.json")):
                profile = load_workflow_profile(wf_path)
                if not profile:
                    try:
                        profile = analyze_workflow_file(wf_path)
                        save_workflow_profile(wf_path, profile)
                    except Exception:
                        profile = {"workflow_name": wf_path.stem, "format": "unknown", "inputs": {}, "outputs": {"all": []}}
                rel_path = f"workflows/{wf_path.name}"
                items.append({
                    "name": wf_path.name,
                    "stem": wf_path.stem,
                    "path": rel_path,
                    "profile": profile,
                })
        return {
            "workflows": items,
            "slots": {
                slot: config.get(cfg_key, WORKFLOW_SLOT_DEFAULTS[slot])
                for slot, cfg_key in WORKFLOW_SLOT_CONFIG_KEYS.items()
            },
            "custom_workflows": config.get("custom_workflows", {}),
            "comfyui_url": config.get("comfyui_url", "http://127.0.0.1:8188"),
        }

    @app.post("/api/workflows/inspect")
    async def inspect_workflow_endpoint(request: Request):
        from .workflow_analyzer import analyze_workflow
        body = await request.json()
        wf_data = body.get("workflow")
        if isinstance(wf_data, str):
            wf_data = json.loads(wf_data)
        if not isinstance(wf_data, dict):
            raise HTTPException(400, "Invalid workflow JSON object")
        name = str(body.get("name") or "imported_workflow")
        return analyze_workflow(wf_data, workflow_name=name)

    @app.post("/api/workflows/import")
    async def import_workflow_endpoint(request: Request):
        from .workflow_analyzer import WORKFLOWS_DIR, analyze_workflow, save_workflow_profile
        body = await request.json()
        raw_name = str(body.get("name") or "custom_workflow.json").strip()
        safe_name = re.sub(r"[^A-Za-z0-9_.\- ]+", "_", Path(raw_name).name).strip(" .")
        if not safe_name or safe_name.lower() in ("json", ".json"):
            safe_name = "custom_workflow.json"
        if not safe_name.lower().endswith(".json"):
            safe_name += ".json"
        wf_data = body.get("workflow")
        if isinstance(wf_data, str):
            wf_data = json.loads(wf_data)
        if not isinstance(wf_data, dict):
            raise HTTPException(400, "Invalid workflow JSON object")

        wf_root = WORKFLOWS_DIR.resolve()
        wf_root.mkdir(parents=True, exist_ok=True)
        dest = (wf_root / safe_name).resolve()
        if not dest.is_relative_to(wf_root):
            raise HTTPException(400, "Invalid workflow filename")
        dest.write_text(json.dumps(wf_data, indent=2, ensure_ascii=False), encoding="utf-8")

        profile = analyze_workflow(wf_data, workflow_name=dest.stem)
        if isinstance(body.get("inputs"), dict):
            profile["inputs"] = body["inputs"]
        profile_path = save_workflow_profile(dest, profile)

        rel_path = f"workflows/{safe_name}"
        slot = str(body.get("slot") or profile.get("detected_slot") or "custom").lower()
        if body.get("bind_slot") and slot in WORKFLOW_SLOT_CONFIG_KEYS:
            config.set(WORKFLOW_SLOT_CONFIG_KEYS[slot], rel_path)
        custom_map = dict(config.get("custom_workflows", {}) or {})
        custom_map[dest.stem] = {
            "name": safe_name,
            "path": rel_path,
            "slot": slot,
            "profile_path": str(profile_path.relative_to(WORKFLOWS_DIR.parent)).replace("\\", "/"),
        }
        config.set("custom_workflows", custom_map)
        return {"saved": rel_path, "slot": slot, "profile": profile}

    @app.post("/api/workflows/bind")
    async def bind_workflow_endpoint(request: Request):
        from .workflow_analyzer import WORKFLOWS_DIR
        body = await request.json()
        slot = str(body.get("slot") or "").lower()
        path = str(body.get("path") or "").strip().replace("\\", "/")
        if slot not in WORKFLOW_SLOT_CONFIG_KEYS or not path:
            raise HTTPException(400, "Valid slot (t2v/i2v/r2v/fl2v/music) and path required")
        wf_root = WORKFLOWS_DIR.resolve()
        repo_root = wf_root.parent
        candidate = (repo_root / path).resolve() if not Path(path).is_absolute() else Path(path).resolve()
        if ".." in Path(path).parts or not candidate.is_relative_to(wf_root) or not candidate.is_file():
            raise HTTPException(400, "Workflow path must point to an existing .json file inside workflows/")
        config.set(WORKFLOW_SLOT_CONFIG_KEYS[slot], candidate.relative_to(repo_root).as_posix())
        return {"slot": slot, "path": config.get(WORKFLOW_SLOT_CONFIG_KEYS[slot])}

    @app.get("/api/templates")
    def default_templates():
        return service.default_template_roles()

    @app.post("/api/templates")
    def choose_default_template(req: TemplatePick):
        return service.choose_default_template(req.role, req.template)

    @app.get("/api/settings")
    def get_settings():
        return service.settings()

    @app.post("/api/settings")
    def save_settings(req: SettingsUpdate):
        return service.save_settings(**req.model_dump(exclude_none=True))

    @app.post("/api/comfyui/discover")
    async def discover_comfyui(request: Request):
        from .comfyui_client import discover_comfyui_startup
        body = await request.json()
        folder = str(body.get("folder") or "").strip()
        save_assoc = bool(body.get("save", True))
        res = await run_in_threadpool(discover_comfyui_startup, folder)
        if res.get("found") and save_assoc:
            config.update(
                comfyui_dir=res["comfyui_dir"],
                comfyui_startup_script=res["startup_script"],
                comfyui_auto_start=True,
            )
            res["associated"] = True
        return res

    @app.post("/api/comfyui/pick-folder")
    async def pick_comfyui_dir(request: Request):
        from .comfyui_client import discover_comfyui_startup, pick_comfyui_folder
        initial = config.get("comfyui_dir", "") or ""
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("initial"):
                initial = str(body["initial"])
        except Exception:
            pass
        selected = await run_in_threadpool(pick_comfyui_folder, initial)
        if not selected:
            return {"cancelled": True, "found": False}
        res = await run_in_threadpool(discover_comfyui_startup, selected)
        res["cancelled"] = False
        if res.get("found"):
            config.update(
                comfyui_dir=res["comfyui_dir"],
                comfyui_startup_script=res["startup_script"],
                comfyui_auto_start=True,
            )
            res["associated"] = True
        else:
            config.set("comfyui_dir", str(selected))
        return res

    @app.post("/api/productions")
    def create_production(req: Created):
        created = service.create(req.title, req.kind if req.kind in model.KINDS else "free", **{k: v for k, v in req.brief.items() if k in model.BRIEF_FIELDS - {"title", "kind"}})
        return created.snapshot()

    @app.get("/api/productions/{production_id}")
    def read_production(production_id: str):
        return get_prod(production_id).snapshot()

    @app.post("/api/productions/{production_id}/ops")
    def apply_ops(production_id: str, req: Operations):
        prod = get_prod(production_id)
        results = prod.apply(req.ops, by="user", base_revision=req.base_revision)
        return {"results": results, "doc": prod.snapshot()}

    @app.post("/api/productions/{production_id}/undo")
    def undo_prod(production_id: str):
        return service.undo(production_id)

    @app.post("/api/productions/{production_id}/redo")
    def redo_prod(production_id: str):
        return service.undo(production_id, redo=True)

    @app.post("/api/productions/{production_id}/duplicate")
    def duplicate_prod(production_id: str):
        return store.duplicate(production_id).snapshot()

    @app.post("/api/productions/{production_id}/archive")
    def archive_prod(production_id: str, req: Archived):
        store.archive(production_id, req.archived)
        return {"archived": req.archived}

    @app.delete("/api/productions/{production_id}")
    def trash_prod(production_id: str):
        service.director.stop(production_id)
        store.trash(production_id)
        return {"trashed": production_id}

    @app.post("/api/productions/{production_id}/upload")
    async def upload_file(
        production_id: str,
        file: UploadFile = File(...),
        role: str = Form("bin"),
        target: str | None = Form(None)
    ):
        with tempfile.NamedTemporaryFile(delete=False, suffix=Path(file.filename or "").suffix) as h:
            shutil.copyfileobj(file.file, h)
            tmp = Path(h.name)
        try:
            return await run_in_threadpool(service.upload, production_id, file.filename or tmp.name, tmp, role, target)
        finally:
            tmp.unlink(missing_ok=True)

    @app.post("/api/productions/{production_id}/cast/{cast_id}/describe")
    async def describe_cast_member(production_id: str, cast_id: str):
        prod = get_prod(production_id)
        doc = prod.snapshot()
        member = next((item for item in doc.get("cast", []) if item["id"] == cast_id), None)
        if not member:
            raise HTTPException(404, f"Cast member {cast_id} not found.")

        # Identify target reference image: master or first image
        image_rel = member.get("master") or (member.get("images") or [None])[0]
        if not image_rel:
            raise HTTPException(400, "No reference image found for this cast member. Please upload a photo first.")

        image_path = prod.resolve(image_rel)
        if not image_path or not image_path.is_file():
            raise HTTPException(404, f"Reference image file not found on disk: {image_rel}")

        if not modelscope_client.is_configured():
            raise HTTPException(400, "Model API is not configured. Please configure your API key or local provider in Models & Workflows.")

        try:
            description = await run_in_threadpool(
                modelscope_client.describe_cast_image,
                image_path=image_path,
                role=member.get("role", "person"),
                name=member.get("name", "")
            )
            if not description:
                raise ValueError("Vision model returned an empty description.")

            prod.apply([{"op": "update_cast", "cast": cast_id, "fields": {"description": description}}], by="user")
            return {"description": description, "doc": prod.snapshot()}
        except HTTPException:
            raise
        except Exception as e:
            logger.exception(f"Failed to describe cast member {cast_id}: {e}")
            raise HTTPException(500, f"Vision LLM description failed: {e}")

    @app.post("/api/productions/{production_id}/shots/{shot_id}/harmonize_product_fl2v")
    async def harmonize_shot_product_fl2v(production_id: str, shot_id: str):
        prod = get_prod(production_id)
        if not modelscope_client.is_configured():
            raise HTTPException(400, "Model API is not configured. Please configure your API key or local provider in Models & Workflows.")
        try:
            res = await run_in_threadpool(service.director.harmonize_product_packshot_fl2v, production_id, shot_id=shot_id)
            return {"result": res, "doc": prod.snapshot()}
        except HTTPException:
            raise
        except Exception as e:
            logger.exception(f"Failed to harmonize product packshot for shot {shot_id}: {e}")
            raise HTTPException(500, f"Product packshot harmonization failed: {e}")

    @app.post("/api/productions/{production_id}/harmonize_product_fl2v")
    async def harmonize_product_fl2v(production_id: str):
        prod = get_prod(production_id)
        if not modelscope_client.is_configured():
            raise HTTPException(400, "Model API is not configured. Please configure your API key or local provider in Models & Workflows.")
        try:
            res = await run_in_threadpool(service.director.harmonize_product_packshot_fl2v, production_id)
            return {"result": res, "doc": prod.snapshot()}
        except HTTPException:
            raise
        except Exception as e:
            logger.exception(f"Failed to harmonize product packshot: {e}")
            raise HTTPException(500, f"Product packshot harmonization failed: {e}")


    @app.get("/api/productions/{production_id}/file")
    def read_file(production_id: str, path: str, download: bool = False):
        prod = get_prod(production_id)
        file_path = prod.resolve(path)
        if not file_path or not file_path.is_file():
            raise HTTPException(404, "File not found.")
        return FileResponse(file_path, filename=file_path.name if download else None)

    @app.get("/api/productions/{production_id}/watermark_file")
    def read_watermarked_file(
        production_id: str,
        path: str,
        brand: bool = True,
        brand_text: str = "Created By DreamRunner",
        custom_text: str = "",
        position: str = "bottom_right",
        download: bool = True
    ):
        from .watermark import PART_A_BRAND_TEXT, get_watermarked_deliverable
        prod = get_prod(production_id)
        try:
            target_path, dl_name = get_watermarked_deliverable(
                prod=prod,
                rel_path=path,
                brand_text=PART_A_BRAND_TEXT,
                custom_text=custom_text,
                position=position,
                include_brand=brand
            )
            return FileResponse(target_path, filename=dl_name if download else None)
        except FileNotFoundError:
            raise HTTPException(404, f"File {path} not found.")
        except Exception as e:
            logger.exception(f"Failed to apply watermark to {path}: {e}")
            raise HTTPException(500, f"Watermark generation failed: {e}")

    @app.get("/api/productions/{production_id}/analysis")
    async def get_analysis(production_id: str, refresh: bool = False):
        return {"analysis": await run_in_threadpool(service.analysis, production_id, refresh)}

    @app.get("/api/productions/{production_id}/waveform")
    async def get_waveform(production_id: str, path: str):
        return await run_in_threadpool(service.waveform, production_id, path)

    @app.get("/api/productions/{production_id}/subtitles")
    async def get_subtitles(production_id: str, path: str):
        return {"vtt": await run_in_threadpool(service.subtitles, production_id, path)}

    @app.get("/api/productions/{production_id}/director")
    def get_director_status(production_id: str):
        return service.director.status(production_id)

    @app.post("/api/productions/{production_id}/director")
    def start_director_task(production_id: str, req: DirectorRequest):
        try:
            return service.director.start(production_id, req.task, req.message, req.shots)
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e))

    @app.post("/api/productions/{production_id}/director/steer")
    def steer_director(production_id: str, req: Steer):
        service.director.steer(production_id, req.text)
        return service.director.status(production_id)

    @app.post("/api/productions/{production_id}/director/pause")
    def pause_director(production_id: str, now: bool = False):
        return service.director.pause(production_id, now=now)

    @app.post("/api/productions/{production_id}/director/resume")
    def resume_director(production_id: str, req: Resume):
        return service.director.resume(production_id, req.message)

    @app.post("/api/productions/{production_id}/director/stop")
    def stop_director(production_id: str):
        service.director.stop(production_id)
        return service.director.status(production_id)

    @app.get("/api/productions/{production_id}/conversation")
    def get_conversation(production_id: str, after: int = 0):
        return service.director.conversation(production_id, after)

    @app.get("/api/productions/{production_id}/logs")
    def get_production_logs(production_id: str):
        prod = service.store.get(production_id)
        doc = prod.snapshot()
        log_file = prod.folder / "director.log"
        file_content = ""
        if log_file.exists():
            try:
                file_content = log_file.read_text(encoding="utf-8")
            except Exception:
                pass
        return {
            "production_id": production_id,
            "entries": doc.get("log", []),
            "log_file": str(log_file),
            "file_content": file_content,
        }

    @app.post("/api/productions/{production_id}/assemble")
    async def assemble_production(production_id: str):
        return await run_in_threadpool(service.assemble, production_id)

    @app.get("/api/productions/{production_id}/versions/{version_id}")
    def get_version(production_id: str, version_id: str, against: str = "current"):
        return service.version(production_id, version_id, against)

    @app.post("/api/productions/{production_id}/versions/{version_id}/restore")
    def restore_ver(production_id: str, version_id: str):
        return service.restore_version(production_id, version_id)

    @app.post("/api/productions/{production_id}/text")
    async def add_text_overlay(production_id: str, req: Text):
        return await run_in_threadpool(service.add_text, production_id, req.text, req.subtitle, req.style, req.start_s, req.duration_s, req.fade_s, design=req.design)

    @app.post("/api/productions/{production_id}/text/{overlay_id}")
    async def change_text_overlay(production_id: str, overlay_id: str, req: TextChange):
        return await run_in_threadpool(service.update_text, production_id, overlay_id, req.fields)

    @app.get("/api/productions/{production_id}/templates")
    def get_templates(production_id: str):
        return service.template_roles(production_id)

    @app.post("/api/productions/{production_id}/templates")
    def choose_template(production_id: str, req: TemplatePick):
        return service.choose_template(production_id, req.role, req.template)

    @app.get("/api/productions/{production_id}/rates")
    def get_rates(production_id: str):
        return service.shoot_rates(production_id)

    @app.get("/api/productions/{production_id}/sizes")
    def get_sizes(production_id: str):
        return service.frame_sizes(production_id)

    @app.post("/api/productions/{production_id}/shots/{shot_id}/rerun")
    def rerun_shot(production_id: str, shot_id: str):
        return service.rerun(production_id, shot_id)

    @app.post("/api/productions/{production_id}/shots/{shot_id}/audit")
    async def audit_shot_prompt(production_id: str, shot_id: str):
        try:
            res = await run_in_threadpool(service.director.audit_shot, production_id, shot_id)
            doc = service.store.get(production_id).snapshot()
            return {"audit": res["prompt_audit"], "dirty": res["dirty"], "used_llm": res["used_llm"], "doc": doc}
        except ValueError as e:
            raise HTTPException(404, str(e))
        except Exception as e:
            logger.exception(f"Pre-shoot prompt audit failed for {shot_id}: {e}")
            raise HTTPException(500, f"Pre-shoot prompt audit failed: {e}")

    @app.post("/api/productions/{production_id}/shots/{shot_id}/cancel")
    def cancel_shot(production_id: str, shot_id: str):
        return service.cancel_rerun(production_id, shot_id)

    # Real-time WebSocket event broadcaster
    @app.websocket("/api/events")
    async def websocket_events(websocket: WebSocket, production: str | None = None):
        await websocket.accept()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=256)

        def on_event(event):
            if production is None or event.get("production") in (None, production):
                loop.call_soon_threadsafe(lambda: queue.full() or queue.put_nowait(event))

        unsubscribe = service.subscribe(on_event)

        async def send_worker():
            while True:
                ev = await queue.get()
                await websocket.send_text(json.dumps(ev, default=str))

        async def recv_worker():
            async for _ in websocket.iter_text():
                pass

        t_send = asyncio.create_task(send_worker())
        t_recv = asyncio.create_task(recv_worker())

        try:
            done, _ = await asyncio.wait([t_send, t_recv], return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                with suppress(WebSocketDisconnect, RuntimeError):
                    t.result()
        finally:
            unsubscribe()
            t_send.cancel()
            t_recv.cancel()

    return app
