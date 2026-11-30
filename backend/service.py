# Dreamrunner Coordinator Service
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from . import assemble, media, production as model, titles
from .config import config
from .director import Director
from .store import ProductionStore

logger = logging.getLogger("service")


class DreamrunnerService:
    def __init__(self, store: ProductionStore):
        self.store = store
        self.director = Director(store, on_event=self._broadcast_event)
        self._listeners: list[Any] = []
        self.store.subscribe(self._broadcast_event)

    def subscribe(self, callback):
        self._listeners.append(callback)
        return lambda: self._listeners.remove(callback) if callback in self._listeners else None

    def _broadcast_event(self, event: dict[str, Any]):
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception as e:
                logger.warning(f"Error in event listener: {e}")

    # Media facts
    def take_facts(self, production, path: str | Path) -> dict[str, Any]:
        path = Path(path)
        info = media.probe(path)
        facts = {"path": production.rel(path), "kind": info["kind"], **{key: info.get(key) for key in ("duration_s", "width", "height", "fps", "has_audio", "codec")}}
        if info["kind"] in ("video", "image"):
            key = media.cache_key(path)
            facts["poster"] = production.rel(media.poster(path, production.folder / "cache" / f"{key}.jpg"))
            if info["kind"] == "video":
                facts["strip"] = production.rel(media.filmstrip(path, production.folder / "cache" / f"{key}-strip.jpg"))
        return facts

    def upload(self, production_id: str, filename: str, data_path: Path, role: str = "bin", target: str | None = None) -> dict[str, Any]:
        production = self.store.get(production_id)
        suffix = Path(filename).suffix.lower()
        if role == "subtitles":
            if suffix != ".srt":
                raise ValueError("Subtitles must be an SRT file.")
            stored = media.import_file(data_path, production.folder / "media" / "uploads", move=True, name=filename)
            subtitles = production.snapshot()["edit"]["subtitles"] + [{"path": production.rel(stored), "language": "eng"}]
            production.apply([{"op": "edit", "fields": {"subtitles": subtitles}}])
            return {"path": production.rel(stored), "role": role, "target": None, "kind": "subtitles"}

        stored = media.import_file(data_path, production.folder / "media" / "uploads", move=True, name=filename)
        facts = self.take_facts(production, stored)
        relative = facts["path"]

        if role == "song":
            # Brief UI allows dropping a video file to extract its audio track as soundtrack
            if facts.get("kind") == "video" and facts.get("has_audio"):
                try:
                    extracted = stored.with_suffix(".wav")
                    media._run([media.ffmpeg(), "-y", "-v", "error", "-i", str(stored), "-vn", "-c:a", "pcm_s16le", str(extracted)])
                    if extracted.is_file():
                        facts = self.take_facts(production, extracted)
                        relative = facts["path"]
                except Exception as exc:
                    logger.warning(f"Audio extraction from uploaded song video failed ({exc}); keeping original file.")
            production.apply([{"op": "brief", "fields": {"song": relative}}])
        elif role == "reference":
            references = production.snapshot()["brief"].get("references", []) + [relative]
            production.apply([{"op": "brief", "fields": {"references": references}}])
        elif role == "cast":
            doc = production.snapshot()
            member = next((item for item in doc.get("cast", []) if item["id"] == target), None)
            if member is None:
                result = production.apply([{"op": "add_cast", "fields": {"name": Path(filename).stem.replace("_", " ").title()[:40], "images": [relative], "master": relative}}])
                target = result[0]["cast"]
            elif facts["kind"] == "audio":
                production.apply([{"op": "update_cast", "cast": member["id"], "fields": {"voice": relative}}])
            else:
                production.apply([{"op": "update_cast", "cast": member["id"], "fields": {"images": member.get("images", []) + [relative], "master": member.get("master") or relative}}])
        elif role == "take":
            production.apply([{"op": "add_take", "shot": target, "take": {**facts, "note": "Uploaded Take"}}])
        elif role == "track":
            tracks = production.snapshot()["edit"]["audio_tracks"] + [{"path": relative, "start_s": 0.0, "gain_db": 0.0}]
            production.apply([{"op": "edit", "fields": {"audio_tracks": tracks}}])
        else:
            production.apply([{"op": "bin_add", "item": {**facts, "name": Path(filename).name, "by": "user"}}])

        self._broadcast_event({"type": "doc_updated", "production": production_id, "doc": production.snapshot()})
        return {"path": relative, "role": role, "target": target, **facts}

    def create(self, title: str, kind: str = "free", **brief_fields) -> Any:
        production = self.store.create(title, kind=kind, **brief_fields)
        self._broadcast_event({"type": "production_created", "production": production.id, "doc": production.snapshot()})
        return production

    def undo(self, production_id: str, redo: bool = False) -> dict[str, Any]:
        production = self.store.get(production_id)
        doc = production.undo() if not redo else production.redo()
        self._broadcast_event({"type": "doc_updated", "production": production_id, "doc": doc})
        return doc

    def analysis(self, production_id: str, refresh: bool = False) -> dict[str, Any]:
        production = self.store.get(production_id)
        song_path = production.snapshot()["brief"].get("song")
        if not song_path:
            return {}
        full_path = production.resolve(song_path)
        if not full_path or not full_path.is_file():
            return {}
        return media.analyze_song(full_path)

    def waveform(self, production_id: str, path: str) -> dict[str, Any]:
        production = self.store.get(production_id)
        full_path = production.resolve(path)
        if not full_path or not full_path.is_file():
            return {"duration_s": 0.0, "peak": [], "rms": []}
        return media.peaks(full_path)

    def subtitles(self, production_id: str, path: str) -> str:
        production = self.store.get(production_id)
        full_path = production.resolve(path)
        if not full_path or not full_path.is_file():
            return ""
        return media.subtitles_vtt(full_path)

    def shoot_rates(self, production_id: str) -> dict[str, Any]:
        return {"rates": {}}

    def frame_sizes(self, production_id: str) -> dict[str, Any]:
        production = self.store.get(production_id)
        doc = production.snapshot()
        sizes = {}
        for shot in doc.get("shots", []):
            shot_id = shot.get("id")
            chosen = model.chosen_take(shot)
            if chosen and chosen.get("width") and chosen.get("height"):
                sizes[shot_id] = {"size": f"{chosen['width']}x{chosen['height']}", "shot": True}
            else:
                try:
                    res_str = model.resolution(doc.get("brief", {}))
                    sizes[shot_id] = {"size": res_str, "shot": False}
                except Exception:
                    sizes[shot_id] = {"size": "1280x720", "shot": False}
        return {"sizes": sizes}

    def assemble(self, production_id: str) -> dict[str, Any]:
        self.director._task_assemble(production_id)
        return self.store.get(production_id).snapshot()

    def version(self, production_id: str, deliverable_id: str, against: str = "current") -> dict[str, Any]:
        production = self.store.get(production_id)
        doc = production.snapshot()
        item = next((d for d in doc.get("deliverables", []) if d.get("id") == deliverable_id or str(d.get("version")) == deliverable_id), None)
        changes = []
        try:
            doc_a = production.version(deliverable_id) if item else doc
            doc_b = doc if against == "current" else production.version(against)
            changes = model.version_changes(doc_a, doc_b)
        except Exception:
            changes = []
        return {"version": item, "against": against, "changes": changes, "doc": doc}

    def bring_back(self, production_id: str, deliverable_id: str, kind: str, item: str) -> dict[str, Any]:
        return {"restored": True}

    def restore_version(self, production_id: str, deliverable_id: str) -> dict[str, Any]:
        return {"restored": True}

    def duplicate_version(self, production_id: str, deliverable_id: str) -> dict[str, Any]:
        return {"duplicated": True}

    def template_roles(self, production_id: str) -> dict[str, Any]:
        from .config import WORKFLOW_SLOT_DEFAULTS, WORKFLOWS_DIR
        from .modelscope_client import fetch_modelscope_models
        ms_models = fetch_modelscope_models()
        current_llm = config.get("modelscope_model", "Qwen/Qwen3.8-Flash-Next")
        custom_wf = config.get("custom_workflows", {}) or {}
        extra_video_choices = [
            {"value": info.get("path", ""), "label": f"{info.get('name', k)} ({info.get('slot', 'custom').upper()})", "refs": info.get("slot") in ("r2v", "i2v", "fl2v")}
            for k, info in custom_wf.items()
            if isinstance(info, dict) and info.get("path") and info.get("slot") not in ("music", "t2i", "i2i")
        ]
        # Build choices dynamically from existing bundled/registered workflows while keeping clean defaults
        t2v_default = WORKFLOW_SLOT_DEFAULTS["t2v"]
        i2v_default = WORKFLOW_SLOT_DEFAULTS["i2v"]
        r2v_default = WORKFLOW_SLOT_DEFAULTS["r2v"]
        fl2v_default = WORKFLOW_SLOT_DEFAULTS["fl2v"]
        music_default = WORKFLOW_SLOT_DEFAULTS["music"]

        def _dedup_choices(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            seen: set[str] = set()
            out: list[dict[str, Any]] = []
            for item in items:
                val = item.get("value", "")
                if val and val not in seen:
                    seen.add(val)
                    out.append(item)
            return out

        return {
            "roles": [
                {
                    "id": "llm_director",
                    "label": "Director & Screenplay (LLM API)",
                    "hint": "OpenAI-compatible LLM for production planning, storyboard cuts, prompt enhancing, and chat",
                    "auto": "Qwen/Qwen3.8-Flash-Next",
                    "value": current_llm,
                    "choices": [
                        {"value": m, "label": m} for m in ms_models
                    ]
                },
                {
                    "id": "gen_video",
                    "label": "Video without cast",
                    "hint": "Establishing shots, locations, macro, B-roll",
                    "auto": t2v_default,
                    "value": config.get("comfyui_workflow_t2v", t2v_default),
                    "choices": _dedup_choices([
                        {"value": t2v_default, "label": "PIKA H3 Flex T2V (ComfyUI Core)"},
                        {"value": i2v_default, "label": "PIKA H3 Flex FL2VA / I2V (ComfyUI Core)"},
                        *([{"value": "workflows/T2V PIKA H3.json", "label": "PIKA H3 T2V (Legacy)"}] if (WORKFLOWS_DIR / "T2V PIKA H3.json").is_file() else []),
                        *extra_video_choices,
                    ])
                },
                {
                    "id": "gen_video_with_refs",
                    "label": "Scenes with the cast",
                    "hint": "Characters, actors, moving subjects from references",
                    "auto": r2v_default,
                    "value": config.get("comfyui_workflow_r2v", r2v_default),
                    "choices": _dedup_choices([
                        {"value": r2v_default, "label": "PIKA H3 Flex Ref2VA (ComfyUI Core)", "refs": True},
                        {"value": fl2v_default, "label": "PIKA H3 Flex FL2VA (First-Last / I2V)", "refs": True},
                        *([{"value": "workflows/R2V PIKA H3.json", "label": "PIKA H3 Ref2Video (Legacy)", "refs": True}] if (WORKFLOWS_DIR / "R2V PIKA H3.json").is_file() else []),
                        *extra_video_choices,
                    ])
                },
                {
                    "id": "gen_image",
                    "label": "Cast master pictures (T2I)",
                    "hint": "Character reference portraits and places from text",
                    "auto": "Qwen/Qwen-Image-2.1-Turbo",
                    "value": "Qwen/Qwen-Image-2.1-Turbo",
                    "choices": [
                        {"value": "Qwen/Qwen-Image-2.1-Turbo", "label": "Qwen Image 2.1 Turbo (ModelScope Serverless)"},
                        {"value": "Tongyi-MAI/Z-Image-Turbo", "label": "Z-Image Turbo (ModelScope Serverless)"},
                        {"value": "krea/Krea-2-Turbo", "label": "Krea 2 Turbo (ModelScope Serverless)"}
                    ]
                },
                {
                    "id": "edit_image",
                    "label": "Cast picture restyling & editing (I2I)",
                    "hint": "Restyling user photos, costume changes, angles",
                    "auto": "Qwen/Qwen-Image-2.1-Turbo",
                    "value": "Qwen/Qwen-Image-2.1-Turbo",
                    "choices": [
                        {"value": "Qwen/Qwen-Image-2.1-Turbo", "label": "Qwen Image 2.1 Turbo (ModelScope Serverless)", "refs": True}
                    ]
                },
                {
                    "id": "music",
                    "label": "Soundtrack & Continuous Score",
                    "hint": "Long-form continuous scoring matching narrative timeline",
                    "auto": music_default,
                    "value": config.get("scoring_comfyui_workflow", music_default),
                    "choices": _dedup_choices([
                        {"value": music_default, "label": "ACE-Step 1.5 XL Turbo (Local ComfyUI)"},
                        *([{"value": "workflows/ace-step-MUSIC.json", "label": "ACE-Step 1.5 Music (Legacy)"}] if (WORKFLOWS_DIR / "ace-step-MUSIC.json").is_file() else []),
                        {"value": "Harmonic Cinematic Synthesis", "label": "Harmonic Cinematic Synthesis (Local Fallback)"},
                    ])
                }
            ]
        }

    def default_template_roles(self) -> list[dict[str, Any]]:
        return self.template_roles("")

    def choose_template(self, production_id: str, role: str, template: str | None) -> dict[str, Any]:
        if template:
            if role == "llm_director":
                config.set("modelscope_model", template)
            elif role == "gen_video":
                config.set("comfyui_workflow_t2v", template)
            elif role == "gen_video_with_refs":
                config.set("comfyui_workflow_r2v", template)
            elif role == "music" and template.endswith(".json"):
                config.set("scoring_comfyui_workflow", template)
        return self.template_roles(production_id)

    def choose_default_template(self, role: str, template: str | None) -> dict[str, Any]:
        if template:
            if role == "llm_director":
                config.set("modelscope_model", template)
            elif role == "gen_video":
                config.set("comfyui_workflow_t2v", template)
            elif role == "gen_video_with_refs":
                config.set("comfyui_workflow_r2v", template)
            elif role == "music" and template.endswith(".json"):
                config.set("scoring_comfyui_workflow", template)
        return self.default_template_roles()

    def add_text(self, production_id: str, text: str, subtitle: str, style: str, start_s: float, duration_s: float, fade_s: float, design: str | None = None) -> dict[str, Any]:
        production = self.store.get(production_id)
        overlay = {
            "id": f"txt_{int(time.time()*1000)%1000000}",
            "text": text,
            "subtitle": subtitle,
            "style": style,
            "start_s": start_s,
            "duration_s": duration_s,
            "fade_s": fade_s,
            "design": design or ""
        }
        overlays = production.snapshot()["edit"].get("text_overlays", []) + [overlay]
        production.apply([{"op": "edit", "fields": {"text_overlays": overlays}}])
        return overlay

    def update_text(self, production_id: str, overlay_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        production = self.store.get(production_id)
        overlays = production.snapshot()["edit"].get("text_overlays", [])
        for ov in overlays:
            if ov.get("id") == overlay_id:
                ov.update(fields)
        production.apply([{"op": "edit", "fields": {"text_overlays": overlays}}])
        return {"updated": overlay_id}

    def add_card(self, production_id: str, shot_id: str, text: str, subtitle: str, style: str, design: str | None = None, picture: str | None = None) -> dict[str, Any]:
        return {"card": True}

    def detach_sound(self, production_id: str, shot_id: str) -> dict[str, Any]:
        return {"detached": True}

    def rerun(self, production_id: str, shot_id: str) -> dict[str, Any]:
        self.director.start(production_id, "shoot", shots=[shot_id])
        return {"shot": shot_id}

    def cancel_rerun(self, production_id: str, shot_id: str) -> dict[str, Any]:
        self.director.stop(production_id)
        return {"cancelled": shot_id}

    def settings(self) -> dict[str, Any]:
        return config.data

    def save_settings(self, **fields) -> dict[str, Any]:
        import re
        if "modelscope_tokens" in fields:
            raw = fields["modelscope_tokens"]
            if isinstance(raw, str):
                tokens = [t.strip() for t in re.split(r'[\r\n,]+', raw) if t.strip()]
                fields["modelscope_tokens"] = tokens
        elif "modelscope_token" in fields and fields["modelscope_token"]:
            raw = fields["modelscope_token"]
            tokens = [t.strip() for t in re.split(r'[\r\n,]+', raw) if t.strip()]
            fields["modelscope_tokens"] = tokens
            fields["modelscope_token"] = tokens[0] if tokens else ""

        config.update(**fields)
        return config.data


ShowrunnerService = DreamrunnerService
