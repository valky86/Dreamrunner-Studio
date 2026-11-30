# Dreamrunner Director Engine powered by ModelScope LLM & ComfyUI
# MiniMax-H3 prompt architecture & continuity thanks to https://github.com/ggwwbb0310/nanfeng-prompt-nodes-v15
from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import assemble, media, production as model
from .comfyui_client import comfyui_client
from .config import config
from .director_plus import pre_shoot_audit
from .modelscope_client import modelscope_client
from .prompt_compiler import prompt_compiler
from .scoring_engine import scoring_engine
from .captions_mcp import captions_mcp

logger = logging.getLogger("director")


class Director:
    def __init__(self, store, on_event: Callable[[dict[str, Any]], None] | None = None):
        self.store = store
        self.on_event = on_event
        self._threads: dict[str, threading.Thread] = {}
        self._states: dict[str, dict[str, Any]] = {}
        self._conversations: dict[str, list[dict[str, Any]]] = {}
        self._stop_flags: dict[str, bool] = {}
        self._pause_flags: dict[str, bool] = {}
        self._lock = threading.RLock()

    def _state(self, pid: str) -> dict[str, Any]:
        with self._lock:
            if pid not in self._states:
                self._states[pid] = {
                    "running": False,
                    "task": None,
                    "message": "",
                    "shots": [],
                    "step": "Ready",
                    "progress": 0.0,
                    "error": None
                }
            return self._states[pid]

    def _conv(self, pid: str) -> list[dict[str, Any]]:
        with self._lock:
            if pid not in self._conversations:
                self._conversations[pid] = []
            return self._conversations[pid]

    def status(self, pid: str) -> dict[str, Any]:
        state = self._state(pid)
        conv = self._conv(pid)
        # Self-heal stale director state in production document if no background task is running
        if not state["running"]:
            try:
                prod = self.store.get(pid)
                p_doc = prod.snapshot()
                if p_doc.get("director", {}).get("state") in ("planning", "shooting", "running", "queued"):
                    prod.apply([{"op": "director", "fields": {"state": "idle", "task": None}}], by="director", record=False)
            except Exception:
                pass
        return {
            "available": True,
            "running": state["running"],
            "task": state["task"],
            "message": state["message"],
            "shots": state["shots"],
            "step": state["step"],
            "progress": state["progress"],
            "error": state["error"],
            "conversation": conv[-40:],
            "advice": f"ModelScope {config.get('modelscope_model')} (Keys: {len(config.get('modelscope_tokens', []))}) | ComfyUI: {config.get('comfyui_url')}"
        }

    def conversation(self, pid: str, after: int = 0) -> list[dict[str, Any]]:
        conv = self._conv(pid)
        return [msg for msg in conv if msg.get("id", 0) > after]

    def emit(self, pid: str, event_type: str, data: dict[str, Any]):
        if self.on_event:
            self.on_event({"type": event_type, "production": pid, **data})

    def log(self, pid: str, text: str, by: str = "director"):
        production = self.store.get(pid)
        production.apply([{"op": "log", "text": text, "entry": {"text": text, "by": by, "time": time.time()}}], by=by, record=False)
        conv = self._conv(pid)
        msg_id = len(conv) + 1
        conv.append({"id": msg_id, "by": by, "text": text, "time": time.time()})
        self.emit(pid, "director_message", {"id": msg_id, "by": by, "text": text})
        self.emit(pid, "director", {"event": "chat", "data": {"id": msg_id, "by": by, "text": text}})
        self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
        logger.info(f"[{pid}] [{by}] {text}")

        # Persist log entry directly to disk in production folder & central logs folder
        try:
            ts = time.strftime("%Y-%m-%d %H:%M:%S")
            log_line = f"[{ts}] [{by.upper():8s}] {text}\n"
            if hasattr(production, "folder") and production.folder:
                prod_log = production.folder / "director.log"
                with open(prod_log, "a", encoding="utf-8") as f:
                    f.write(log_line)

            central_logs = Path("logs")
            central_logs.mkdir(parents=True, exist_ok=True)
            with open(central_logs / f"production_{pid}.log", "a", encoding="utf-8") as f:
                f.write(log_line)
            with open(central_logs / "director.log", "a", encoding="utf-8") as f:
                f.write(f"[{ts}] [{pid}] [{by.upper():8s}] {text}\n")
        except Exception as disk_err:
            logger.warning(f"Failed writing director log to disk: {disk_err}")

    def stop(self, pid: str):
        with self._lock:
            self._stop_flags[pid] = True
            state = self._state(pid)
            state["running"] = False
            state["step"] = "Stopped"
        try:
            comfyui_client.interrupt()
        except Exception as e:
            logger.warning(f"Error sending interrupt to ComfyUI: {e}")
        production = self.store.get(pid)
        production.apply([{"op": "director", "fields": {"state": "idle", "task": None}}], by="director", record=False)
        self.emit(pid, "director_state", state)
        self.emit(pid, "director", {"event": "cancelled"})
        self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})

    def pause(self, pid: str, now: bool = False):
        with self._lock:
            self._pause_flags[pid] = True
            state = self._state(pid)
            state["step"] = "Paused"
        if now:
            try:
                comfyui_client.interrupt()
            except Exception as e:
                logger.warning(f"Error interrupting ComfyUI during pause-now: {e}")
        production = self.store.get(pid)
        production.apply([{"op": "director", "fields": {"state": "paused"}}], by="director", record=False)
        self.emit(pid, "director_state", state)
        self.emit(pid, "director", {"event": "paused"})
        self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
        return {"paused": True}

    def resume(self, pid: str, message: str = ""):
        with self._lock:
            self._pause_flags[pid] = False
            state = self._state(pid)
            state["step"] = "Resumed"
        production = self.store.get(pid)
        production.apply([{"op": "director", "fields": {"state": "planning" if state.get("task") == "plan" else "shooting"}}], by="director", record=False)
        if message:
            self.log(pid, message, by="user")
        self.emit(pid, "director_state", state)
        self.emit(pid, "director", {"event": "started", "task": state.get("task")})
        self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
        return {"resumed": True}

    def steer(self, pid: str, text: str):
        self.log(pid, text, by="user")
        state = self._state(pid)
        if not state["running"]:
            self.start(pid, "message", text)

    @staticmethod
    def consolidate_fragmented_plan_shots(
        shots: list[dict[str, Any]],
        target_duration: float = 30.0,
        is_ad: bool = False
    ) -> list[dict[str, Any]]:
        """Automatically consolidates over-fragmented micro-shots (<4.0s or excessive segment counts).
        
        Guarantees that resulting shots are strictly between 4.0s and 10.0s (optimal range: 5.0s - 7.5s)
        and that total shot count matches target duration pacing without micro-cuts.
        """
        if not shots or target_duration <= 0:
            return shots

        max_shots = max(1, math.floor(target_duration / 4.0))
        all_valid_dur = all(float(s.get("duration_s", 0.0)) >= 4.0 for s in shots)
        if len(shots) <= max_shots and all_valid_dur:
            return shots

        # Target natural shot count around 5.0s-7.5s per shot
        target_count = max(1, min(max_shots, round(target_duration / 6.0)))
        tail_shot = None
        story_shots = list(shots)
        if is_ad and len(story_shots) > 1:
            tail_shot = dict(story_shots.pop())
            target_count = max(1, target_count - 1)

        consolidated: list[dict[str, Any]] = []
        curr = None
        for s in story_shots:
            if curr is None:
                curr = dict(s)
                curr["duration_s"] = float(curr.get("duration_s", 0.0))
            else:
                can_merge = (
                    curr["duration_s"] < 5.0
                    or (len(story_shots) - len(consolidated) > target_count
                        and curr["duration_s"] + float(s.get("duration_s", 0.0)) <= 10.0)
                )
                if can_merge:
                    curr["title"] = f"{curr.get('title', '')} -> {s.get('title', '')}".strip()
                    curr["duration_s"] = round(curr["duration_s"] + float(s.get("duration_s", 0.0)), 2)
                    curr["prompt"] = f"{curr.get('prompt', '')} {s.get('prompt', '')}".strip()
                    if s.get("intent"):
                        curr["intent"] = f"{curr.get('intent', '')}; {s.get('intent', '')}".strip("; ")
                    if s.get("explanation"):
                        curr["explanation"] = f"{curr.get('explanation', '')}; {s.get('explanation', '')}".strip("; ")
                    if s.get("dialogue"):
                        curr["dialogue"] = (curr.get("dialogue") or []) + s.get("dialogue", [])
                    if s.get("sub_shots"):
                        curr["sub_shots"] = (curr.get("sub_shots") or []) + s.get("sub_shots", [])
                    if s.get("cast"):
                        curr["cast"] = list(dict.fromkeys((curr.get("cast") or []) + s.get("cast", [])))
                else:
                    consolidated.append(curr)
                    curr = dict(s)
                    curr["duration_s"] = float(curr.get("duration_s", 0.0))

        if curr:
            if consolidated and curr["duration_s"] < 4.0 and consolidated[-1]["duration_s"] + curr["duration_s"] <= 10.0:
                last = consolidated[-1]
                last["duration_s"] = round(last["duration_s"] + curr["duration_s"], 2)
                last["title"] = f"{last.get('title', '')} -> {curr.get('title', '')}".strip()
                last["prompt"] = f"{last.get('prompt', '')} {curr.get('prompt', '')}".strip()
                if curr.get("dialogue"):
                    last["dialogue"] = (last.get("dialogue") or []) + curr.get("dialogue", [])
                if curr.get("sub_shots"):
                    last["sub_shots"] = (last.get("sub_shots") or []) + curr.get("sub_shots", [])
            else:
                consolidated.append(curr)

        if tail_shot:
            consolidated.append(tail_shot)

        return consolidated

    @staticmethod
    def enforce_energy_director_plus_pacing(
        shots: list[dict[str, Any]],
        target_duration: float = 30.0,
        is_ad: bool = False,
        music_info: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Ensures shot durations are strictly between 4.0s and 10.0s and dynamically reflect their dramatic energy.
        
        If shots have a flat/identical duration (e.g. all 5.0s, variance < 0.25s), un-flattens them into the Energy Director Plus
        pacing curve (low-energy setup/release: 6.0s-8.5s; high-energy peak/sprint: 4.0s-5.0s; ad packshot: 5.0s).
        """
        if not shots or target_duration <= 0:
            return shots

        lo, hi = 4.0, 10.0
        n = len(shots)
        if n == 1:
            shots[0]["duration_s"] = min(hi, max(lo, round(target_duration, 2)))
            return shots

        durs = [float(s.get("duration_s", 0.0)) for s in shots]
        is_flat = (max(durs) - min(durs) < 0.25)

        # If music_info has section durations matching shot count, use them
        if is_flat and music_info and music_info.get("sections") and len(music_info["sections"]) == n:
            for s, sec in zip(shots, music_info["sections"]):
                sec_d = float(sec.get("duration_s") or 0.0)
                if lo <= sec_d <= hi:
                    s["duration_s"] = round(sec_d, 2)
            if is_ad:
                shots[-1]["duration_s"] = 5.0
            return shots

        if is_flat:
            fixed_tail = 5.0 if is_ad else None
            active_target = target_duration - (fixed_tail or 0.0)
            active_n = n - 1 if is_ad else n

            # Standard Energy Director Plus energy distribution:
            if active_n == 2:
                base_energies = [0.25, 0.75]
            elif active_n == 3:
                base_energies = [0.25, 0.85, 0.35]
            elif active_n == 4:
                base_energies = [0.22, 0.45, 0.88, 0.30]
            elif active_n == 5:
                base_energies = [0.22, 0.40, 0.65, 0.90, 0.30]
            elif active_n == 6:
                base_energies = [0.20, 0.38, 0.60, 0.75, 0.92, 0.28]
            else:
                base_energies = [0.22 + (0.90 - 0.22) * (i / max(1, active_n - 2)) for i in range(active_n - 1)] + [0.30]

            # Inversely map energy to duration: lower energy -> longer hold; higher energy -> shorter punchy take
            weights = [max(0.35, 1.0 - e * 0.55) for e in base_energies]
            w_sum = sum(weights) or 1.0
            new_durs = [round(active_target * w / w_sum, 1) for w in weights]
            new_durs = [min(hi, max(lo, d)) for d in new_durs]

            # Balance drift
            drift = round(active_target - sum(new_durs), 1)
            if abs(drift) >= 0.1:
                idx = 0 if drift > 0 else base_energies.index(max(base_energies))
                new_durs[idx] = round(min(hi, max(lo, new_durs[idx] + drift)), 1)
                drift = round(active_target - sum(new_durs), 1)
                if abs(drift) >= 0.1:
                    new_durs[-1] = round(min(hi, max(lo, new_durs[-1] + drift)), 1)

            for i in range(active_n):
                shots[i]["duration_s"] = new_durs[i]

            if is_ad:
                shots[-1]["duration_s"] = 5.0

        return shots

    def start(self, pid: str, task: str, message: str = "", shots: list[str] | None = None) -> dict[str, Any]:
        with self._lock:
            if self._threads.get(pid) and self._threads[pid].is_alive():
                raise RuntimeError("Director is already executing a task on this production.")
            self._stop_flags[pid] = False
            self._pause_flags[pid] = False
            state = self._state(pid)
            state["running"] = True
            state["task"] = task
            state["message"] = message
            state["shots"] = shots or []
            state["step"] = f"Starting {task}..."
            state["progress"] = 0.0
            state["error"] = None

        thread = threading.Thread(target=self._run_task, args=(pid, task, message, shots or []), daemon=True)
        self._threads[pid] = thread
        thread.start()
        self.emit(pid, "director_state", state)
        self.emit(pid, "director", {"event": "started", "task": task})
        return {"started": True, "task": task}

    def _run_task(self, pid: str, task: str, message: str, shots: list[str]):
        state = self._state(pid)
        production = self.store.get(pid)
        try:
            production.apply([{"op": "director", "fields": {"state": "planning" if task == "plan" else "shooting", "task": task}}], by="director", record=False)
            self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
            if message:
                self.log(pid, message, by="user")

            if task == "plan":
                self._task_plan(pid)
                doc = production.snapshot()
                if not doc.get("brief", {}).get("plan_first", True) and doc.get("shots") and not self._stop_flags.get(pid):
                    self.log(pid, "Directing option 'Review plan before shooting' is OFF: proceeding automatically to Shoot...", by="director")
                    state["task"] = "shoot"
                    production.apply([{"op": "director", "fields": {"state": "shooting", "task": "shoot"}}], by="director", record=False)
                    self._task_shoot(pid, [])
                    doc = production.snapshot()
                    included = [s for s in doc.get("shots", []) if s.get("included", True)]
                    all_have_takes = bool(included) and all(bool(s.get("takes")) for s in included)
                    if all_have_takes and not doc.get("brief", {}).get("review_before_edit", False) and not self._stop_flags.get(pid):
                        self.log(pid, "Directing option 'Review takes before edit' is OFF: automatically assembling final cut...", by="director")
                        try:
                            self._task_assemble(pid)
                        except Exception as asm_err:
                            logger.warning(f"Auto-assemble after plan->shoot failed softly: {asm_err}")
            elif task in ("shoot", "reshoot"):
                self._task_shoot(pid, shots, note=message)
                doc = production.snapshot()
                included = [s for s in doc.get("shots", []) if s.get("included", True)]
                all_have_takes = bool(included) and all(bool(s.get("takes")) for s in included)
                if not shots and all_have_takes and not doc.get("brief", {}).get("review_before_edit", False) and not self._stop_flags.get(pid):
                    self.log(pid, "All takes complete and 'Review takes before edit' is OFF: assembling final cut...", by="director")
                    try:
                        self._task_assemble(pid)
                    except Exception as asm_err:
                        logger.warning(f"Auto-assemble after shoot failed softly: {asm_err}")
            elif task == "score":
                self._task_score(pid)
            elif task == "captions":
                self._task_captions(pid)
            elif task == "message":
                self._task_message(pid, message)
            elif task == "assemble":
                self._task_assemble(pid)
            elif task == "review":
                self._task_review(pid)
            elif task == "continue":
                doc = production.snapshot()
                included = [s for s in doc.get("shots", []) if s.get("included", True)]
                todo = [s["id"] for s in included if not s.get("locked") and (not s.get("takes") or s.get("status") in ("rejected", "failed"))]
                if not doc.get("shots"):
                    self._task_plan(pid)
                    doc = production.snapshot()
                    if not doc.get("brief", {}).get("plan_first", True) and doc.get("shots") and not self._stop_flags.get(pid):
                        self.log(pid, "plan_first is OFF: continuing automatically into Shoot...", by="director")
                        self._task_shoot(pid, [])
                elif todo:
                    self._task_shoot(pid, todo)
                elif not doc.get("brief", {}).get("song") and not doc.get("brief", {}).get("soundtrack"):
                    self._task_score(pid)
                elif doc.get("brief", {}).get("review_before_edit", False) and model.awaiting_approval(doc):
                    pending = model.awaiting_approval(doc)
                    self.log(pid, f"Waiting for take approval ({len(pending)} shot(s) pending) because 'Review takes before edit' is ON.", by="director")
                else:
                    self._task_assemble(pid)
            else:
                self.log(pid, f"Unknown task: {task}", by="director")

            state["running"] = False
            state["step"] = "Finished"
            state["progress"] = 1.0
            production.apply([{"op": "director", "fields": {"state": "idle", "task": None}}], by="director", record=False)
            self.emit(pid, "director", {"event": "done", "task": task})
            self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
        except Exception as e:
            logger.exception(f"Error in director task {task}: {e}")
            state["running"] = False
            state["step"] = "Error"
            state["error"] = str(e)
            production.apply([{"op": "director", "fields": {"state": "idle", "task": None}}], by="director", record=False)
            self.emit(pid, "director", {"event": "error", "data": {"error": str(e)}})
            self.log(pid, f"Task {task} failed: {e}", by="director")
        finally:
            self.emit(pid, "director_state", state)

    def _analyze_brief_references(self, pid: str, production: Any, doc: dict[str, Any]) -> str:
        """Summarizes and visually analyzes uploaded Brief Section 4 References (images & videos)."""
        refs = [str(r).strip() for r in (doc.get("brief", {}).get("references") or []) if str(r).strip()]
        if not refs:
            return ""

        meta_lines: list[str] = []
        image_paths: list[Path] = []
        for idx, rel in enumerate(refs[:6]):
            resolved = production.resolve(rel)
            if not resolved or not resolved.is_file():
                meta_lines.append(f"- Reference {idx + 1}: {rel}")
                continue
            try:
                info = media.probe(resolved)
                kind = info.get("kind", "file")
                dims = f"{info.get('width')}x{info.get('height')}" if info.get("width") and info.get("height") else ""
                dur = f", {info.get('duration_s'):.1f}s" if info.get("duration_s") else ""
                meta_lines.append(f"- Reference {idx + 1} ({kind}{', ' + dims if dims else ''}{dur}): {resolved.name}")
                if kind == "image" and len(image_paths) < 4:
                    image_paths.append(resolved)
                elif kind == "video" and len(image_paths) < 4:
                    poster_p = production.folder / "cache" / f"ref_poster_{media.cache_key(resolved)}.jpg"
                    if not poster_p.is_file():
                        media.poster(resolved, poster_p)
                    if poster_p.is_file():
                        image_paths.append(poster_p)
            except Exception as err:
                logger.warning(f"Failed inspecting reference {rel}: {err}")
                meta_lines.append(f"- Reference {idx + 1}: {resolved.name}")

        summary = "\n".join(meta_lines)
        if image_paths and modelscope_client.is_configured():
            try:
                client, _ = modelscope_client.pool.acquire_client()
                vision_model = config.get("modelscope_vision_model", "Qwen/Qwen3.8-27B")
                user_msg = modelscope_client.format_media_message(
                    "Analyze these user-uploaded creative reference visuals in 4 concise bullet points covering: "
                    "(1) aesthetic look & color palette, (2) lighting quality & contrast, (3) environment/architecture & props, "
                    "(4) camera framing / mood.",
                    image_urls_or_paths=image_paths,
                )
                resp = client.chat.completions.create(
                    model=vision_model,
                    messages=[user_msg],
                    max_tokens=360,
                    temperature=0.2,
                    timeout=35.0,
                )
                vis_text = re.sub(r"<think>[\s\S]*?</think>", "", (resp.choices[0].message.content or "")).strip()
                if vis_text:
                    self.log(pid, f"Analyzed {len(image_paths)} uploaded Brief reference(s) with Vision LLM.", by="director")
                    return f"{summary}\nVision Analysis:\n{vis_text}"
            except Exception as exc:
                logger.warning(f"Vision analysis of brief references failed-open: {exc}")
        return summary

    def _gather_other_productions_context(self, current_pid: str, doc: dict[str, Any], query_text: str = "") -> str:
        """Returns compact cross-production summaries ONLY when brief.read_other_productions is True."""
        if not bool(doc.get("brief", {}).get("read_other_productions", True)):
            return ""
        try:
            catalog = self.store.catalog()
        except Exception as exc:
            logger.warning(f"Failed listing productions catalog: {exc}")
            return ""

        query_low = (query_text or "").lower()
        entries: list[str] = []
        for item in catalog:
            other_id = item.get("id")
            if not other_id or other_id == current_pid or item.get("archived"):
                continue
            try:
                other_doc = self.store.get(other_id).snapshot()
            except Exception:
                continue
            title = other_doc.get("title") or other_id
            cast_list = [
                f"{c.get('name')} ({c.get('role', 'character')}: {str(c.get('description') or '')[:80]})"
                for c in (other_doc.get("cast") or []) if c.get("name")
            ]
            brief_o = other_doc.get("brief") or {}
            line = (
                f"- Production '{title}' (id={other_id}, kind={brief_o.get('kind')}, "
                f"style='{brief_o.get('style') or ', '.join(brief_o.get('style_tags') or [])}'): "
                f"Cast=[{'; '.join(cast_list[:4]) or 'none'}]; Concept='{str(brief_o.get('text') or '')[:120]}'"
            )
            if title.lower() in query_low:
                entries.insert(0, line)
            else:
                entries.append(line)
            if len(entries) >= 5:
                break
        return "\n".join(entries)

    def _task_plan(self, pid: str):
        state = self._state(pid)
        production = self.store.get(pid)
        doc = production.snapshot()

        state["step"] = f"Consulting {config.get('modelscope_model')} in thinking mode..."
        self.emit(pid, "director_state", state)
        self.log(pid, f"Analyzing brief and structuring plan using {config.get('modelscope_model')}...", by="director")

        def on_thinking(chunk: str):
            self.emit(pid, "director_thinking", {"chunk": chunk})

        music_info = None
        song_path = doc.get("brief", {}).get("song")
        if song_path:
            full_song = production.resolve(song_path)
            if full_song and full_song.is_file():
                try:
                    music_info = media.analyze_song(full_song)
                    self.log(
                        pid,
                        f"Analyzed soundtrack '{full_song.name}': {music_info.get('duration_s', 0):.1f}s, "
                        f"{music_info.get('bpm', 0)} BPM, {len(music_info.get('sections', []))} rhythmic sections. "
                        "Aligning shot durations and cut pacing to musical rises and falls.",
                        by="director"
                    )
                except Exception as e:
                    logger.warning(f"Failed to analyze song {song_path}: {e}")

        # Detect and parse timestamped lyrics timeline in lyrics/script
        lyric_timeline = None
        script_text = doc.get("brief", {}).get("script", "")
        if script_text:
            total_dur = (music_info or {}).get("duration_s") or float(doc.get("brief", {}).get("duration_s") or 0.0) or None
            parsed_lyrics = media.parse_lyric_timeline(script_text, total_duration=total_dur)
            if parsed_lyrics:
                lyric_timeline = parsed_lyrics
                self.log(
                    pid,
                    f"Detected timestamped lyrics timeline with {len(parsed_lyrics)} lyric entries "
                    f"({parsed_lyrics[0]['start_s']:.1f}s to {parsed_lyrics[-1]['end_s']:.1f}s). "
                    "Aligning storyboard shots, durations, and visual storytelling directly to lyric timeline.",
                    by="director"
                )

        # Research real-world setup & user-uploaded Section 4 references for [Your idea]
        real_world_context = None
        brief_now = doc.get("brief", {})
        user_idea = (brief_now.get("text") or "").strip() or (brief_now.get("script") or "").strip()
        if user_idea and user_idea.strip():
            try:
                from .web_search import search_real_world_setup
                real_world_context = search_real_world_setup(user_idea)
                if real_world_context and real_world_context.get("grounded"):
                    ref_count = len(real_world_context.get("references", []))
                    kw_str = ", ".join(real_world_context.get("keywords", []))
                    self.log(
                        pid,
                        f"Retrieved {ref_count} real-world reference(s) for setup keywords [{kw_str}] via online search. "
                        "Grounding period, environmental setup, tools, techniques, and attire in authentic facts.",
                        by="director"
                    )
            except Exception as search_err:
                logger.warning(f"Failed online search for setup grounding: {search_err}")

        refs_brief = self._analyze_brief_references(pid, production, doc)
        other_prods_ctx = self._gather_other_productions_context(pid, doc, query_text=user_idea)
        if refs_brief or other_prods_ctx:
            real_world_context = dict(real_world_context or {"grounded": False, "references": [], "context_summary": ""})
            if refs_brief:
                real_world_context["references_visual_brief"] = refs_brief
            if other_prods_ctx:
                real_world_context["other_productions_context"] = other_prods_ctx

        # Research iconic cinematic benchmark reference for visual bible & consistency grounding
        cinematic_benchmark = None
        try:
            from .intent_classifier import detect_product_category
            from .web_search import search_cinematic_benchmark
            prod_cat = detect_product_category(user_idea or "", doc.get("cast", []))
            cinematic_benchmark = search_cinematic_benchmark(
                idea_text=user_idea or "",
                kind=doc.get("brief", {}).get("kind", "short_film"),
                product_category=prod_cat,
                modelscope_client=modelscope_client,
                style_tags=doc.get("brief", {}).get("style_tags") or [],
                style=doc.get("brief", {}).get("style") or "",
            )
            if cinematic_benchmark and cinematic_benchmark.get("grounded"):
                bm = cinematic_benchmark.get("benchmark", {})
                why_txt = bm.get("why_closest", "Closely embodies core narrative cadence.")
                self.log(
                    pid,
                    f"Selected cinematic benchmark reference: {bm.get('benchmark_film')} ({bm.get('category')}). "
                    f"Why closest: {why_txt} "
                    f"Grounding visual style, lighting, palette, character archetypes, wardrobe, and Ozu-style pillow shots.",
                    by="director"
                )
        except Exception as bm_err:
            logger.warning(f"Failed to match cinematic benchmark: {bm_err}")

        # Pass 1: Intent Interpretation & Creative Strategic Treatment
        strategic_treatment = None
        try:
            from .intent_classifier import IntentClassifier
            state["step"] = "Analyzing intent & formulating strategic treatment (Pass 1)..."
            self.emit(pid, "director_state", state)
            self.log(pid, "Executing Pass 1: Interpreting creative intent, narrative archetype, and role allocation matrix...", by="director")

            strategic_treatment = IntentClassifier.classify_and_treat(
                brief=doc["brief"],
                cast=doc.get("cast", []),
                modelscope_client=modelscope_client,
                music_info=music_info,
                real_world_context=real_world_context,
                cinematic_benchmark=cinematic_benchmark
            )

            arch_name = strategic_treatment.get("archetype_name") or strategic_treatment.get("intent_archetype")
            strat_name = strategic_treatment.get("narrative_strategy")
            concept_info = strategic_treatment.get("creative_concept", {})
            concept_title = concept_info.get("title", "")
            concept_theme = concept_info.get("core_theme", "")
            spine_len = len(strategic_treatment.get("narrative_spine", []))
            self.log(
                pid,
                f"Pass 1 Strategy Locked: Archetype [{arch_name}], Concept [{concept_title}]. "
                f"Core Theme: '{concept_theme}'. Established {spine_len}-beat narrative spine and role allocation matrix.",
                by="director"
            )
        except Exception as intent_err:
            logger.warning(f"Pass 1 Intent Classification encountered error ({intent_err}); proceeding with fallback.")

        # Energy Director Plus: Synthesize dramatic energy curve from narrative spine if no external song is present
        target_dur_s = float((music_info or {}).get("duration_s") or doc.get("brief", {}).get("duration_s") or 30.0)
        is_ad_type = "ad" in str(doc.get("brief", {}).get("kind", "")).lower() or "commercial" in str(doc.get("brief", {}).get("kind", "")).lower()
        if not music_info and strategic_treatment and strategic_treatment.get("narrative_spine"):
            try:
                from .director_plus.curve import from_spine
                spine = strategic_treatment.get("narrative_spine") or []
                curve = from_spine(spine, duration_s=target_dur_s, bpm=88, tone="heavy")
                music_info = curve.to_music_info()
                self.log(
                    pid,
                    f"Synthesized Energy Director Plus dramatic energy curve with {len(curve.sections)} sections "
                    f"governing duration pacing (4.0s-10.0s) and cut timings across narrative beats.",
                    by="director"
                )
            except Exception as curve_err:
                logger.warning(f"Failed to synthesize dramatic energy curve: {curve_err}")

        # Check plan_strategy before calling heavy cloud LLM Pass 2
        strategy_report = None
        plan_strat = str(
            doc.get("brief", {}).get("plan_strategy") or config.get("plan_strategy") or "legacy"
        ).strip().lower()

        if plan_strat == "smooth_energy":
            state["step"] = "Executing Smooth Pipeline Macro-Templates (Deterministic Stage)..."
            self.emit(pid, "director_state", state)
            self.log(
                pid,
                "Plan strategy=smooth_energy: Bypassing legacy Pass 2/2.5 cloud LLM. Deterministically generating storyboard via Macro-Templates...",
                by="director",
            )
            brief_payload = dict(doc.get("brief", {}))
            if strategic_treatment:
                brief_payload["strategic_treatment"] = strategic_treatment
            if cinematic_benchmark and cinematic_benchmark.get("grounded"):
                brief_payload.setdefault("benchmark_film", cinematic_benchmark.get("benchmark", {}).get("benchmark_film"))

            from .director_plus.smooth_pipeline import run_smooth_pipeline
            plan = run_smooth_pipeline(
                brief_payload,
                plan=None,
                log=lambda msg: self.log(pid, msg, by="director"),
            )
            self.log(
                pid,
                f"Plan strategy=smooth_energy: {len(plan.get('shots', []))} shots generated via Macro-Templates",
                by="director",
            )
        elif plan_strat == "story_grammar":
            state["step"] = "Executing Story-Grammar 3-Stage Pipeline (Narrative -> Rules -> H3)..."
            self.emit(pid, "director_state", state)
            self.log(
                pid,
                "Plan strategy=story_grammar: Running 3-stage pipeline (Story Beats -> Deterministic Rules -> MiniMax-H3 Realizer)...",
                by="director",
            )
            from .director_plus.story_grammar import run_story_grammar_plan
            plan = run_story_grammar_plan(
                brief=doc.get("brief", {}),
                cast=doc.get("cast", []),
                music_info=music_info,
                lyric_timeline=lyric_timeline,
                real_world_context=real_world_context,
                cinematic_benchmark=cinematic_benchmark,
                strategic_treatment=strategic_treatment,
                modelscope_client=modelscope_client,
                on_thinking=on_thinking,
                log=lambda msg: self.log(pid, msg, by="director"),
            )
            sg_rep = plan.get("story_grammar_report") or {}
            self.log(
                pid,
                f"Plan strategy=story_grammar: {sg_rep.get('shots', len(plan.get('shots', [])))} shots "
                f"across {sg_rep.get('scenes', 1)} scenes ({sg_rep.get('total_duration_s', 0)}s).",
                by="director",
            )
        else:
            state["step"] = f"Compiling storyboard prompts via {config.get('modelscope_model')} (Pass 2)..."
            self.emit(pid, "director_state", state)

            plan = modelscope_client.plan_production(
                doc["brief"],
                doc.get("cast", []),
                doc.get("shots", []),
                music_info=music_info,
                lyric_timeline=lyric_timeline,
                real_world_context=real_world_context,
                cinematic_benchmark=cinematic_benchmark,
                strategic_treatment=strategic_treatment,
                on_thinking=on_thinking
            )

            # Consolidation Guard: If plan has over-fragmented micro-shots (<4.0s or too many segments),
            # consolidate them before running strategy optimization and duration allocation.
            target_dur_s = float((music_info or {}).get("duration_s") or doc.get("brief", {}).get("duration_s") or 30.0)
            is_ad_type = "ad" in str(doc.get("brief", {}).get("kind", "")).lower() or "commercial" in str(doc.get("brief", {}).get("kind", "")).lower()
            if plan.get("shots"):
                plan["shots"] = self.consolidate_fragmented_plan_shots(plan["shots"], target_duration=target_dur_s, is_ad=is_ad_type)
                plan["shots"] = self.enforce_energy_director_plus_pacing(plan["shots"], target_duration=target_dur_s, is_ad=is_ad_type, music_info=music_info)

            # ── energy 策略层（可选；默认 legacy = 与接入前逐字节相同） ───────────────
            # 只接管"结构"（段数 / 时长分配 / 模板对齐 / 音频切片连续性），
            # 文本仍由上面的 LLM 写；`reshape` 不合并、不拆分、不改 prompt 散文。
            if plan_strat == "energy":
                from .director_plus.energy import strategy as plan_strategy
                strict = bool(config.get("energy_strict_grounding"))
                try:
                    plan, reshaped = plan_strategy.apply_to_plan(
                        plan,
                        kind=str(doc.get("brief", {}).get("kind") or "short_film"),
                        brief=doc.get("brief", {}),
                        music=music_info,
                        lyrics=lyric_timeline,
                        strict_grounding=strict,
                    )
                    strategy_report = reshaped
                    grounding_hard = [i for i in reshaped.reference_grounding if i.level == "hard"]
                    self.log(
                        pid,
                        f"Plan strategy=energy: {len(reshaped.changes)} 处结构调整，"
                        f"{len(reshaped.hard_failures)} 条硬冲突，"
                        f"{len(grounding_hard)} 条零参考锚定缺失"
                        + ("（strict：已阻断）" if strict else "（仅告警）"),
                        by="director",
                    )
                    if grounding_hard:
                        self.log(
                            pid,
                            "零参考锚定缺失：" + " | ".join(
                                f"{i.where}:{i.rule}" for i in grounding_hard[:6]),
                            by="director",
                        )
                except plan_strategy.GroundingError as grounding_err:
                    # 共同硬约束：不允许在缺锚点的情况下进入生产
                    self.log(pid, str(grounding_err), by="director")
                    raise
                except Exception as strategy_err:  # 策略层自身故障绝不拖垮原链
                    logger.warning(f"energy strategy failed ({strategy_err}); using legacy plan")
                    strategy_report = None
        # ─────────────────────────────────────────────────────────────────────────

        # Strategy-agnostic Pre-Shoot Audit Gate (Layer 2 Storyline + Directing + Layer 1 Hygiene)
        merged_cast = list(doc.get("cast", []))
        existing_cast_keys = {
            str(c.get("id") or "").strip().lower() for c in merged_cast if c.get("id")
        } | {
            str(c.get("name") or "").strip().lower() for c in merged_cast if c.get("name")
        }
        for c in plan.get("cast", []):
            ck = str(c.get("id") or c.get("name") or "").strip().lower()
            if ck and ck not in existing_cast_keys:
                merged_cast.append(c)

        plan_style_dict = plan.get("style") if isinstance(plan.get("style"), dict) else {}
        effective_style = prompt_compiler.resolve_brief_style(
            doc.get("brief") or {},
            fallback_style=str(plan_style_dict.get("look") or ""),
            cinematic_benchmark=cinematic_benchmark,
        )
        audit_brief = dict(doc.get("brief") or {})
        if not str(audit_brief.get("style") or "").strip():
            audit_brief["style"] = effective_style["canonical_style"]

        if plan.get("shots"):
            try:
                state["step"] = "Pre-shoot prompt audit (Storyline + Directing)..."
                self.emit(pid, "director_state", state)
                audit_stats = pre_shoot_audit.audit_plan_sequence(
                    plan,
                    brief=audit_brief,
                    cast=merged_cast,
                    strategic_treatment=strategic_treatment,
                    modelscope_client=modelscope_client,
                    on_status=lambda msg: self.log(pid, msg, by="director"),
                )
                self.log(
                    pid,
                    f"Pre-shoot plan audit ({plan_strat}): {audit_stats.get('checked', 0)} shots checked, "
                    f"{audit_stats.get('auto_fixed', 0)} auto-optimized, "
                    f"{audit_stats.get('split', 0)} split (3-Shot Chop), "
                    f"{audit_stats.get('warnings', 0)} with warnings.",
                    by="director",
                )
            except Exception as audit_err:
                logger.warning(f"Pre-shoot plan audit failed-open: {audit_err}")

        ops: list[dict[str, Any]] = []

        if strategic_treatment:
            ops.append({"op": "brief", "fields": {"strategic_treatment": strategic_treatment}})

        if cinematic_benchmark:
            ops.append({"op": "brief", "fields": {"benchmark": cinematic_benchmark}})

        if plan.get("title") and doc.get("title", "").startswith("Untitled"):
            ops.append({"op": "brief", "fields": {"title": plan["title"]}})

        cur_style = doc.get("style") if isinstance(doc.get("style"), dict) else {}
        style_updates = {}
        for sk in ("look", "palette", "lighting", "camera", "notes"):
            val = str(plan_style_dict.get(sk) or "").strip()
            if not val and sk == "look":
                val = effective_style["canonical_style"]
            if val and not str(cur_style.get(sk) or "").strip():
                style_updates[sk] = val
        if style_updates:
            ops.append({"op": "style", "fields": style_updates})

        # outline will be synchronized with formatted_shots below

        for member in plan.get("cast", []):
            m_name = (member.get("name") or "").strip().lower()
            m_id = (member.get("id") or "").strip().lower()
            existing = next((c for c in doc.get("cast", []) if (c.get("name") or "").strip().lower() == m_name or (c.get("id") or "").strip().lower() == m_id), None)
            if existing:
                # Do not overwrite cast members locked by the user (preserves user uploads/descriptions)
                if not existing.get("locked"):
                    fields = {k: v for k, v in member.items() if k not in ("id", "locked") and v}
                    if fields:
                        ops.append({"op": "update_cast", "cast": existing["id"], "fields": fields})
            else:
                fields = {k: v for k, v in member.items() if k != "id"}
                ops.append({"op": "add_cast", "fields": fields})

        if plan.get("shots"):
            dur_settings = prompt_compiler.resolve_duration_settings(doc.get("brief", {}), music_info=music_info)
            eff_min_s, eff_max_s = dur_settings["shot_min_s"], dur_settings["shot_max_s"]
            target_dur_s = dur_settings["target_duration_s"]
            is_ad_type = "ad" in str(doc.get("brief", {}).get("kind", "")).lower() or "commercial" in str(doc.get("brief", {}).get("kind", "")).lower()
            if plan_strat != "story_grammar":
                plan["shots"] = self.consolidate_fragmented_plan_shots(plan["shots"], target_duration=target_dur_s, is_ad=is_ad_type)
                plan["shots"] = self.enforce_energy_director_plus_pacing(plan["shots"], target_duration=target_dur_s, is_ad=is_ad_type, music_info=music_info)
            formatted_shots = []
            curr_time = 0.0
            is_mv = doc.get("brief", {}).get("kind") == "music_video" or bool(doc.get("brief", {}).get("song"))
            total_plan_shots = len(plan.get("shots", []))
            for s_idx, s in enumerate(plan["shots"]):
                raw_dur = max(eff_min_s, min(eff_max_s, float(s.get("duration_s", dur_settings["avg_shot_s"]))))
                base_title = s.get("title", "Shot")
                base_prompt = pre_shoot_audit.get_shot_prompt(s)
                base_camera = s.get("camera", "Wide")
                audio_slice = s.get("audio_slice")

                is_last_plan_shot = (s_idx == total_plan_shots - 1)
                is_ad_format = "ad" in str(doc.get("brief", {}).get("kind", "")).lower() or "commercial" in str(doc.get("brief", {}).get("kind", "")).lower()
                is_packshot = (
                    (is_ad_format and is_last_plan_shot)
                    or s.get("template") == "fl2v"
                    or s.get("is_fl2v")
                    or "packshot" in base_title.lower()
                    # intent/title 里提到产品语义不等于这段是 packshot——
                    # synopsis 驱动的叙事里每段都可能提到产品（工具入镜），
                    # 泛匹配会把六段全判成 FL2V（实测踩过）
                )

                # Enforce unified visual medium and style across every shot (eliminates realworld vs animatic drift)
                proj_style = effective_style["canonical_style"]
                proj_kind = "animation" if effective_style["is_animation"] else str(doc.get("brief", {}).get("kind") or "short_film")
                is_empty_shot = (s.get("grammar_meta") or {}).get("scene_type") == "cutaway_transition"
                base_prompt = prompt_compiler.enforce_unified_style(
                    base_prompt, brief_style=proj_style, kind=proj_kind, is_empty_shot=is_empty_shot
                )

                if audio_slice and isinstance(audio_slice, (list, tuple)) and len(audio_slice) == 2:
                    start_s = float(audio_slice[0])
                    end_s = float(audio_slice[1])
                    slice_dur = round(end_s - start_s, 2)
                    if slice_dur > 0:
                        raw_dur = slice_dur
                    curr_time = max(curr_time, start_s)

                if is_packshot:
                    # Hero Packshot clamped to 5.0s FL2V workflow
                    safe_dur = 5.0
                    p_slice = [round(curr_time, 2), round(curr_time + safe_dur, 2)] if is_mv else None
                    curr_time += safe_dur
                    packshot_entry = {
                        "title": base_title,
                        "section": s.get("section", "Scene 1"),
                        "intent": s.get("intent", ""),
                        "camera": base_camera,
                        "cast": s.get("cast", []),
                        "dialogue": s.get("dialogue", []),
                        "sound": s.get("sound", ""),
                        "notes": s.get("notes", ""),
                        "explanation": s.get("explanation", ""),
                        "reference_image": s.get("reference_image", []),
                        "duration_s": safe_dur,
                        "audio_slice": p_slice,
                        "sub_shots": s.get("sub_shots", []),
                        "is_fl2v": True,
                        "generation": {
                            "template": "fl2v",
                            "settings": {
                                "prompt": base_prompt
                            }
                        }
                    }
                    if s.get("directing_skills"):
                        packshot_entry["directing_skills"] = s["directing_skills"]
                    if s.get("grammar_meta"):
                        packshot_entry["grammar_meta"] = s["grammar_meta"]
                    if s.get("prompt_audit"):
                        packshot_entry["prompt_audit"] = s["prompt_audit"]
                    if s.get("last_audit_hash"):
                        packshot_entry["last_audit_hash"] = s["last_audit_hash"]
                    formatted_shots.append(packshot_entry)
                elif raw_dur > 10.0:
                    # Automatically separate long shots into sub-shots between 4.0s and 10.0s (never under 4.0s)
                    parts = math.ceil(raw_dur / 8.0)
                    part_dur = max(4.0, min(round(raw_dur / parts, 2), 10.0))
                    for p in range(parts):
                        part_num = p + 1
                        suffix = f" (Part {part_num}/{parts})"
                        cam = f"{base_camera} - Angle {part_num}" if part_num > 1 else base_camera
                        p_slice = [round(curr_time, 2), round(curr_time + part_dur, 2)] if (audio_slice or is_mv) else None
                        formatted_shots.append({
                            "title": f"{base_title}{suffix}",
                            "section": s.get("section", "Scene 1"),
                            "intent": s.get("intent", ""),
                            "camera": cam,
                            "cast": s.get("cast", []),
                            "dialogue": s.get("dialogue", []) if part_num == 1 else [],
                            "sound": s.get("sound", ""),
                            "notes": s.get("notes", ""),
                            "explanation": s.get("explanation", ""),
                            "reference_image": s.get("reference_image", []),
                            "duration_s": max(4.0, min(part_dur, 10.0)),
                            "audio_slice": p_slice,
                            "sub_shots": s.get("sub_shots", []),
                            "generation": {
                                "template": "gen_video",
                                "settings": {
                                    "prompt": base_prompt
                                }
                            }
                        })
                        curr_time += part_dur
                else:
                    safe_dur = round(max(4.0, min(raw_dur, 10.0)), 2)
                    if audio_slice and isinstance(audio_slice, (list, tuple)) and len(audio_slice) == 2:
                        p_slice = [round(float(audio_slice[0]), 2), round(float(audio_slice[0]) + safe_dur, 2)]
                        curr_time = p_slice[1]
                    else:
                        p_slice = [round(curr_time, 2), round(curr_time + safe_dur, 2)] if is_mv else None
                        curr_time += safe_dur

                    shot_entry = {
                        "title": base_title,
                        "section": s.get("section", "Scene 1"),
                        "intent": s.get("intent", ""),
                        "camera": base_camera,
                        "cast": s.get("cast", []),
                        "dialogue": s.get("dialogue", []),
                        "sound": s.get("sound", ""),
                        "notes": s.get("notes", ""),
                        "explanation": s.get("explanation", ""),
                        "reference_image": s.get("reference_image", []),
                        "duration_s": safe_dur,
                        "audio_slice": p_slice,
                        "sub_shots": s.get("sub_shots", []),
                        "generation": {
                            "template": (s.get("generation") or {}).get("template", "gen_video"),
                            "settings": {
                                "prompt": base_prompt
                            }
                        }
                    }
                    if s.get("directing_skills"):
                        shot_entry["directing_skills"] = s["directing_skills"]
                    if s.get("grammar_meta"):
                        shot_entry["grammar_meta"] = s["grammar_meta"]
                    if s.get("prompt_audit"):
                        shot_entry["prompt_audit"] = s["prompt_audit"]
                    if s.get("last_audit_hash"):
                        shot_entry["last_audit_hash"] = s["last_audit_hash"]
                    formatted_shots.append(shot_entry)
            pre_shoot_audit.finalize_plan_hashes(
                formatted_shots,
                brief=audit_brief,
                cast=merged_cast,
            )
            ops.append({"op": "replace_plan", "shots": formatted_shots})

            if formatted_shots:
                sync_outline = [
                    {
                        "name": s.get("section") or f"Sequence {idx + 1}",
                        "summary": s.get("intent") or s.get("title") or f"Take {idx + 1}",
                        "duration_s": s.get("duration_s", 5.0)
                    }
                    for idx, s in enumerate(formatted_shots)
                ]
                ops.append({"op": "outline", "outline": sync_outline})

            if not doc.get("brief", {}).get("song"):
                try:
                    dummy_doc = {"brief": doc.get("brief", {}), "shots": formatted_shots}
                    initial_cue = scoring_engine.plan_score_cue_sheet(dummy_doc, modelscope_client)
                    ops.append({"op": "brief", "fields": {"cue_sheet": initial_cue}})
                    self.log(pid, f"Drafted ACE-Step Musical Cue Sheet: {initial_cue.get('genre')} at {initial_cue.get('bpm')} BPM ({initial_cue.get('duration_s')}s).", by="director")
                except Exception as cue_err:
                    logger.warning(f"Non-fatal error drafting initial cue sheet: {cue_err}")

        production.apply(ops, by="director")

        # energy 策略报告：与 plan.json 同目录，便于逐次比对（legacy 下不产生文件）
        if strategy_report is not None:
            try:
                payload = strategy_report.to_dict()
                payload["strict_grounding"] = bool(config.get("energy_strict_grounding"))
                (production.folder / "strategy_report.json").write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as report_err:
                logger.warning(f"Could not write strategy_report.json: {report_err}")

        self.log(pid, f"Plan completed: created {len(plan.get('shots', []))} shots across {len(plan.get('outline', []))} sequences.", by="director")
        self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
        self.emit(pid, "doc_updated", {"doc": production.snapshot()})

        # Cast Continuity Guard: Characters without uploaded reference photos are anchored
        # directly in prompt text using the benchmark character archetype (preserving 100% clean Cast assets).
        self.log(
            pid,
            "Cast Continuity Guard: Unreferenced characters will be anchored directly in prompt text "
            "to the benchmark character archetype (no synthetic photos added to Cast).",
            by="director"
        )

    @staticmethod
    def _ensure_audio_in_prompt(prompt: str, has_ref_image: bool = True, title: str = "Shot", dialogue_lines: list[str] | None = None) -> str:
        """Format prompt for MiniMax-H3 timeline-guided Soundtrack Kept mode (Wan2GP standard).
        
        In soundtrack guide mode (MiniMaxH3AddGuide):
        - The audio is anchored directly onto the video timeline as a latent guide.
        - As documented in Wan2GP: do NOT mention <Audio 1> or write spoken words in <d> tags,
          because the text model will voice its own cadence and fight the acoustic waveform.
        - Instead, explicitly request visible synchronized mouth/singing action.
        """
        lip_sync_phrase = "<Subject 1> is visibly singing with natural mouth and lip movements synchronized."

        if "subject_definitions:" in prompt:
            # Clean out any leftover <Audio 1> references from subject_definitions
            prompt = re.sub(r'<Audio \d+>[^\n]*\n?', '', prompt)
            prompt = prompt.replace("[reference generation + audio reference]", "[reference generation]")
            prompt = prompt.replace("[audio reference generation]", "[reference generation]")

            # Clean out <Audio 1> from retention_analysis
            if "retention_analysis:" in prompt:
                prompt = re.sub(r'<Audio \d+>:[^\n]*\n?', '', prompt)

            # Ensure detailed_description has the visible synchronized singing instruction without <d> tags or <Audio 1>
            if "detailed_description:" in prompt:
                desc_split = prompt.split("detailed_description:", 1)
                header = desc_split[0] + "detailed_description:\n"
                body_parts = desc_split[1].split("overall_soundscape:", 1)
                desc_body = body_parts[0]
                rest = ("overall_soundscape:" + body_parts[1]) if len(body_parts) > 1 else ""

                # Remove existing <d> tags and <Audio 1> mentions in description
                desc_body = re.sub(r'<d>.*?</d>', '', desc_body)
                desc_body = re.sub(r'<Audio \d+>', 'the soundtrack', desc_body)
                desc_body = re.sub(r'<Subject 1>\s*\(S\d+\)\s*sings,?\s*', '', desc_body)
                desc_body = re.sub(r'\(S\d+\)\s*(?:sings|speaks)?,?\s*', '', desc_body)
                desc_body = re.sub(r'synchronized to the soundtrack;?', 'synchronized to the soundtrack.', desc_body)

                if "visibly singing with natural mouth and lip movements synchronized" not in desc_body:
                    if "[Shot 1]" in desc_body:
                        desc_body = re.sub(r'(\[Shot 1\][^\n]*)', r'\1 ' + lip_sync_phrase, desc_body, count=1)
                    else:
                        desc_body = lip_sync_phrase + "\n" + desc_body

                # Clean up multiple spaces and punctuation artifacts
                desc_body = re.sub(r'[ \t]+', ' ', desc_body)
                desc_body = re.sub(r'\s*;\s*', '; ', desc_body)
                prompt = header + desc_body.strip() + "\n\n" + rest

            # Ensure non_diegetic_music is clean N/A
            if "non_diegetic_music:" in prompt:
                prompt = re.sub(r'non_diegetic_music:.*', 'non_diegetic_music:\nN/A', prompt, flags=re.DOTALL)
            else:
                prompt += "\n\nnon_diegetic_music:\nN/A"

            return re.sub(r'\n{3,}', '\n\n', prompt).strip()

        if "integrated_multimodal_description:" in prompt:
            subj_def = "<Subject 1> is the visual content referenced from <Picture 1>.\n" if has_ref_image else ""
            summary_tag = "[reference generation]"
            ret_def = "<Subject 1>: Full retention — appearance, clothing, accessories, and hairstyle unchanged.\n" if has_ref_image else ""

            parts = re.split(r'\n\s*overall_soundscape:', prompt, maxsplit=1)
            desc = parts[0].replace("integrated_multimodal_description:", "").strip()
            desc = re.sub(r'<d>.*?</d>', '', desc)
            desc = desc.replace("<Audio 1>", "the soundtrack")

            if "natural mouth and lip movements synchronized" not in desc:
                desc = f"{desc} {lip_sync_phrase}"

            return (
                f"subject_definitions:\n{subj_def}\n"
                f"summary:\n{summary_tag} {title}\n\n"
                f"retention_analysis:\n{ret_def}\n"
                f"detailed_description:\n{desc}\n\n"
                f"overall_soundscape:\nContinuous room tone, ambient foley and vocal music synchronized with action.\n\n"
                f"non_diegetic_music:\nN/A"
            ).strip()

        # Fallback for plain / unstructured prompts without H3 schema
        subj_def = "<Subject 1> is the visual content referenced from <Picture 1>.\n" if has_ref_image else ""
        clean_prompt = prompt.strip() if prompt else "85mm fixed close-up frames <Subject 1> facing camera with natural expressions."
        clean_prompt = re.sub(r'<d>.*?</d>', '', clean_prompt)
        desc = f"[Shot 1] 00:00.000, Live-action, cinematic. {clean_prompt} {lip_sync_phrase}"

        raw_fallback = (
            f"subject_definitions:\n{subj_def}\n"
            f"summary:\n[reference generation] {title}\n\n"
            f"retention_analysis:\n<Subject 1>: Full retention — appearance, clothing, accessories, and hairstyle unchanged.\n\n"
            f"detailed_description:\n{desc}\n\n"
            f"overall_soundscape:\nContinuous room tone, ambient footsteps, clothing rustle, and real physical foley.\n\n"
            f"non_diegetic_music:\nN/A"
        )
        return prompt_compiler.sanitize_diegetic_soundscape(raw_fallback, shot_intent=title)

    def _task_shoot(self, pid: str, target_shot_ids: list[str], note: str | None = None):
        state = self._state(pid)
        production = self.store.get(pid)
        doc = production.snapshot()

        # energy / smooth_energy 策略下的执行对账（只读）：计划说 fl2v，执行层可能推成 gen_video。
        # 只在 strategy in ("energy", "smooth_energy") 时记录，legacy 路径不多跑一行。
        shoot_strat = str(
            doc.get("brief", {}).get("plan_strategy") or config.get("plan_strategy") or "legacy"
        ).strip().lower()
        if shoot_strat in ("energy", "smooth_energy"):
            try:
                from .director_plus.energy import strategy as plan_strategy
                conflicts = [i for i in plan_strategy.check_shoot_compat(
                    doc.get("shots") or [],
                    str(doc.get("brief", {}).get("kind") or "short_film"),
                    doc.get("cast") or [],
                ) if i.level == "hard"]
                if conflicts:
                    self.log(
                        pid,
                        "执行层将改写计划（hard）：" + " | ".join(
                            f"{i.where}:{i.rule}" for i in conflicts[:6]),
                        by="director",
                    )
            except Exception as compat_err:
                logger.warning(f"shoot compat check failed: {compat_err}")

        target_aspect = doc.get("brief", {}).get("aspect", "16:9")
        try:
            aw, ah = [float(x) for x in target_aspect.split(":")]
            target_ratio = aw / ah
        except Exception:
            target_ratio = 16.0 / 9.0

        def shot_needs_shooting(s: dict[str, Any]) -> bool:
            if not s.get("included", True) or s.get("locked"):
                return False
            if s.get("status") in ("redo", "rejected", "failed", "planned"):
                return True
            takes = s.get("takes", [])
            if not takes:
                return True
            take = model.chosen_take(s)
            if not take:
                return True
            tw, th = take.get("width"), take.get("height")
            if tw and th:
                actual_ratio = float(tw) / float(th)
                if abs(actual_ratio - target_ratio) > 0.15:
                    return True
            return False

        shots_to_render = []
        if target_shot_ids:
            shots_to_render = [s for s in doc["shots"] if s["id"] in target_shot_ids]
        else:
            shots_to_render = [s for s in doc["shots"] if shot_needs_shooting(s)]

        if not shots_to_render:
            self.log(pid, "No shots require shooting at this time.", by="director")
            return

        total = len(shots_to_render)
        self.log(pid, f"Commencing shooting for {total} shots via ComfyUI...", by="director")

        for idx, shot in enumerate(shots_to_render):
            if self._stop_flags.get(pid):
                self.log(pid, "Shooting stopped by user.", by="director")
                break
            while self._pause_flags.get(pid):
                time.sleep(0.5)

            cur_budget_doc = production.snapshot()
            budget_min = cur_budget_doc.get("brief", {}).get("budget_minutes")
            spent_gpu_s = float((cur_budget_doc.get("budget") or {}).get("gpu_seconds") or 0.0)
            if budget_min is not None and float(budget_min) > 0 and spent_gpu_s >= float(budget_min) * 60.0:
                self.log(
                    pid,
                    f"GPU budget reached ({spent_gpu_s:.1f}s / {float(budget_min):.0f} min limit): halting remaining shots cleanly.",
                    by="director",
                )
                break

            shot_id = shot["id"]
            title = shot.get("title", f"Shot {idx+1}")

            # If a note/instruction was provided (e.g. from Fix modal or insert shot)
            if note:
                clean_note = note.strip()
                applies = (
                    shot_id in clean_note
                    or len(shots_to_render) == 1
                    or "write it from this note and shoot it" in clean_note
                )
                if applies:
                    # 1. Parse duration if present (e.g. "6.0s", "6s", "0-3s ... 3-6s")
                    dur_ranges = list(re.finditer(r"(\d+(?:\.\d+)?)\s*[–-]\s*(\d+(?:\.\d+)?)\s*s", clean_note))
                    if dur_ranges:
                        max_end = max(float(m.group(2)) for m in dur_ranges)
                        if max_end > 0:
                            shot["duration_s"] = min(max_end, 10.0)
                    else:
                        m_dur = re.search(r"\b(\d+(?:\.\d+)?)\s*s\b", clean_note)
                        if m_dur:
                            shot["duration_s"] = min(float(m_dur.group(1)), 10.0)

                    # 2. Extract explicit video prompt (e.g. "Video prompt EN: *...*")
                    p_match = re.search(r"(?:video\s*prompt(?:\s*(?:en|zh))?|prompt)\s*:\s*\*?([\s\S]+?)(?:\*?(?:\n\n|\n[A-Z0-9*#]|$))", clean_note, re.I)
                    if p_match and p_match.group(1).strip():
                        extracted_prompt = p_match.group(1).strip().strip("*").strip()
                        shot.setdefault("generation", {}).setdefault("settings", {})["prompt"] = extracted_prompt
                        shot["intent"] = clean_note
                    elif not (shot.get("generation", {}).get("settings", {}) or {}).get("prompt"):
                        user_body = re.sub(r"^s\d+ is a new shot the user inserted[^:]*:\s*write it from this note and shoot it\.\s*", "", clean_note, flags=re.I).strip()
                        if user_body:
                            shot.setdefault("generation", {}).setdefault("settings", {})["prompt"] = user_body
                            shot["intent"] = user_body

                    # 3. Clean up title if currently "New shot"
                    if shot.get("title") in ("New shot", "", None):
                        first_line = clean_note.split("\n")[0]
                        clean_title = re.sub(r"^s\d+ is a new shot[^:]*:\s*write it from this note and shoot it\.\s*", "", first_line, flags=re.I)
                        clean_title = re.sub(r"^[*#\s\d–—\-·.]+", "", clean_title).rstrip("* :：").strip()
                        if clean_title and len(clean_title) <= 40:
                            shot["title"] = clean_title
                            title = clean_title

                    # Persist changes to shot
                    production.apply([{"op": "update_shot", "shot": shot_id, "fields": {
                        "title": shot.get("title", title),
                        "duration_s": shot.get("duration_s", 4.0),
                        "intent": shot.get("intent", ""),
                        "generation": shot.get("generation", {})
                    }}], by="director", record=False)

            # If shot has no cast assigned, inherit from adjacent shots or lead cast to maintain character continuity
            # (Never force-inherit cast onto explicit pure-T2V cutaway shots)
            explicit_tpl = str((shot.get("generation") or {}).get("template") or "").lower()
            if not shot.get("cast") and explicit_tpl != "t2v":
                all_shots = doc.get("shots", [])
                cur_pos = next((i for i, s in enumerate(all_shots) if s["id"] == shot_id), -1)
                inherited = []
                if cur_pos > 0 and all_shots[cur_pos - 1].get("cast"):
                    inherited = all_shots[cur_pos - 1]["cast"]
                elif cur_pos >= 0 and cur_pos + 1 < len(all_shots) and all_shots[cur_pos + 1].get("cast"):
                    inherited = all_shots[cur_pos + 1]["cast"]
                elif doc.get("cast"):
                    inherited = [doc["cast"][0].get("id") or doc["cast"][0].get("name")]
                if inherited:
                    shot["cast"] = inherited
                    production.apply([{"op": "update_shot", "shot": shot_id, "fields": {"cast": inherited}}], by="director", record=False)

            prompt = ((shot.get("generation", {}).get("settings", {}) or {}).get("prompt") or "").strip()
            if not prompt:
                prompt = (shot.get("intent") or "").strip()

            if not prompt or prompt.lower() in ("cinematic scene of new shot", "new shot", "untitled", "cinematic scene of shot"):
                if modelscope_client.is_configured():
                    try:
                        self.log(pid, f"Shot '{shot_id}' has no visual prompt. Formulating prompt with Director AI...", by="director")
                        all_shots = doc.get("shots", [])
                        cur_pos = next((i for i, s in enumerate(all_shots) if s["id"] == shot_id), -1)
                        enhanced = modelscope_client.enhance_shot_prompt(
                            shot=shot,
                            brief=doc.get("brief", {}),
                            cast=doc.get("cast", []),
                            prev_shot=all_shots[cur_pos - 1] if cur_pos > 0 else None
                        )
                        if enhanced:
                            prompt = enhanced
                            production.apply([{"op": "update_shot", "shot": shot_id, "fields": {
                                "generation": {"template": "gen_video", "settings": {"prompt": prompt}}
                            }}], by="director", record=False)
                    except Exception as enh_err:
                        logger.warning(f"Failed to auto-formulate prompt for {shot_id}: {enh_err}")

            if not prompt or prompt.lower() in ("cinematic scene of new shot", "new shot", "untitled", "cinematic scene of shot"):
                self.log(pid, f"ERROR: Shot '{title}' ({shot_id}) has no valid prompt or description. Skipped to prevent generating unconditioned random video.", by="director")
                production.apply([{"op": "update_shot", "shot": shot_id, "fields": {"status": "failed"}}], by="director", record=False)
                continue

            state["step"] = f"Rendering {title} ({idx+1}/{total})..."
            state["progress"] = (idx) / total
            self.emit(pid, "director_state", state)
            self.emit(pid, "director", {"event": "progress", "data": {"progress": state["progress"] * 100, "status": state["step"]}})
            self.emit(pid, "render", {"shot": shot_id, "progress": 0.0, "done": False})

            production.apply([{"op": "update_shot", "shot": shot_id, "fields": {"status": "rendering"}}], by="director", record=False)
            self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
            self.emit(pid, "doc_updated", {"doc": production.snapshot()})

            duration_s = min(float(shot.get("duration_s", 4.0)), 10.0)

            # Check for song reference audio (in MV mode) or dialogue audio
            is_mv = doc.get("brief", {}).get("kind") == "music_video" or bool(doc.get("brief", {}).get("song"))
            song_path = doc.get("brief", {}).get("song")

            ref_path = None
            char = None
            non_singing_roles = {"place", "location", "set", "object", "prop", "vehicle"}

            # Identify head singer from cast (prioritizing singer/lead roles)
            head_singer = next((
                c for c in doc.get("cast", [])
                if any(r in str(c.get("role", "")).lower() for r in ["lead singer", "head singer", "singer", "vocal", "lead"])
                and str(c.get("role", "")).lower() not in non_singing_roles and c.get("master")
            ), None)
            if not head_singer:
                head_singer = next((
                    c for c in doc.get("cast", [])
                    if str(c.get("role", "")).lower() not in non_singing_roles and c.get("master")
                ), None)

            shot_chars = []
            if shot.get("cast"):
                shot_chars = [
                    next((c for c in doc.get("cast", []) if c.get("id") == cid or c.get("name") == cid), None)
                    for cid in shot["cast"]
                ]
                char = next((c for c in shot_chars if c and c == head_singer), None) or \
                       next((c for c in shot_chars if c and c.get("master") and str(c.get("role", "")).lower() not in non_singing_roles and str(c.get("role", "")).lower() not in ("product", "item")), None)

            # Check if this shot features a product demo (FL2V First & Last Frame)
            end_ref_path = None
            ref_path_2 = None
            is_ad_format = "ad" in str(doc.get("brief", {}).get("kind", "")).lower() or "commercial" in str(doc.get("brief", {}).get("kind", "")).lower()
            all_shots = doc.get("shots", [])
            is_last_shot = bool(all_shots and all_shots[-1].get("id") == shot_id)

            is_fl2v = False
            if explicit_tpl != "t2v":
                is_fl2v = (
                    explicit_tpl == "fl2v"
                    or shot.get("is_fl2v")
                    or (is_ad_format and is_last_shot)
                    or "packshot" in title.lower()
                )

            has_grammar_meta = bool(shot.get("grammar_meta"))
            product_member = None
            if explicit_tpl != "t2v":
                candidate_cast = shot_chars if (shot.get("cast") or has_grammar_meta) else doc.get("cast", [])
                product_member = next((
                    c for c in candidate_cast
                    if c and str(c.get("role", "")).lower() in ("product", "item", "demo")
                ), None)

            if explicit_tpl != "t2v" and (product_member or is_fl2v):
                is_fl2v = True
                duration_s = 5.0
                if product_member:
                    first_img = product_member.get("first_frame") or product_member.get("master") or (product_member.get("images") or [None])[0]
                    imgs = product_member.get("images") or []
                    last_img = product_member.get("last_frame") or (imgs[1] if len(imgs) > 1 else first_img)
                    if first_img:
                        ref_path = production.resolve(first_img)
                    if last_img:
                        end_ref_path = production.resolve(last_img)
                if ref_path and not end_ref_path:
                    end_ref_path = ref_path

            # Multi-character / Place reference binding for dual-slot binding (<Picture 1> and <Picture 2>)
            # Supports per-sequence/per-shot costume override via model.look_for(member, shot) and user-added places/sets.
            valid_chars = []
            if explicit_tpl != "t2v" and not product_member and shot_chars:
                def _master_for(member: dict[str, Any]) -> str | None:
                    look_match = model.look_for(member, shot)
                    return (look_match or {}).get("master") or member.get("master")

                char_slots = [
                    c for c in shot_chars
                    if c and _master_for(c) and str(c.get("role", "")).lower() not in ("product", "item", "demo")
                ]
                # Order human characters ahead of place/prop refs so primary character claims Slot 1
                char_slots.sort(key=lambda c: 1 if str(c.get("role", "")).lower() in non_singing_roles else 0)
                valid_chars = char_slots
                if len(valid_chars) >= 2:
                    ref_path = production.resolve(_master_for(valid_chars[0]))
                    ref_path_2 = production.resolve(_master_for(valid_chars[1]))
                elif len(valid_chars) == 1:
                    ref_path = production.resolve(_master_for(valid_chars[0]))

            # In MV mode, if shot has audio slice or mentions singing/performance, fallback to head_singer
            if explicit_tpl != "t2v" and not char and is_mv and head_singer and not product_member and not ref_path:
                lower_prompt = prompt.lower()
                is_singing_shot = bool(shot.get("audio_slice")) or any(w in lower_prompt for w in ["sing", "singer", "vocal", "lip", "chorus", "verse", "song"])
                if is_singing_shot:
                    char = head_singer

            skip_face = False
            if char and char.get("master") and not product_member and not ref_path:
                lower_prompt = prompt.lower()
                # Do not attach character face image if shot is an insert/macro/environment shot with no face
                skip_face = any(w in lower_prompt for w in [
                    "no face", "without face", "hands only", "macro close-up", "empty street", "landscape only", "no person visible"
                ])
                if not skip_face:
                    ref_path = production.resolve(char["master"])

            if skip_face:
                ref_path = None
                ref_path_2 = None

            ref_audio_path = None
            if song_path and is_mv and not skip_face:
                full_song = production.resolve(song_path)
                if full_song and full_song.is_file():
                    start_s = None
                    audio_slice = shot.get("audio_slice")
                    if audio_slice and isinstance(audio_slice, (list, tuple)) and len(audio_slice) == 2:
                        try:
                            start_s = float(audio_slice[0])
                        except (ValueError, TypeError):
                            pass

                    if start_s is None:
                        song_start = float(doc.get("edit", {}).get("song_start_s") or 0.0)
                        cum_time = song_start
                        for prev_s in doc.get("shots", []):
                            if prev_s.get("id") == shot_id:
                                start_s = cum_time
                                break
                            cum_time += float(prev_s.get("duration_s", 4.0))

                    if start_s is not None:
                        # Cover the full discrete MiniMax H3 render duration (17k + 5 frames at 24 fps)
                        render_dur = media.calc_h3_duration(duration_s)
                        end_s = start_s + render_dur
                        try:
                            slices_dir = production.folder / "media" / "slices"
                            ref_audio_path = media.audio_slice(full_song, start_s, end_s, slices_dir)
                            self.log(
                                pid,
                                f"Extracted reference audio slice for '{title}' [{start_s:.2f}s - {end_s:.2f}s] ({render_dur:.2f}s H3 AV) from {full_song.name}",
                                by="director"
                            )
                        except Exception as slice_err:
                            logger.warning(f"Failed to slice reference audio for shot {shot_id}: {slice_err}")

            if not ref_audio_path and not skip_face:
                for line in shot.get("dialogue", []):
                    if line.get("audio"):
                        resolved_audio = production.resolve(line["audio"])
                        if resolved_audio and resolved_audio.is_file():
                            ref_audio_path = resolved_audio
                            break

            dialogue_lines = [d.get("line") for d in shot.get("dialogue", []) if d.get("line")]
            sung_text = ", ".join(dialogue_lines).strip() if dialogue_lines else ""
            lang = "Chinese" if any('\u4e00' <= ch <= '\u9fff' for ch in sung_text) else "English"
            d_tag = f"<d>[{lang}] {sung_text}</d>" if sung_text else ""

            # Ensure prompt is wrapped in official MiniMax-H3 NanFeng V15 fields if not already formatted
            if "integrated_multimodal_description:" not in prompt and "detailed_description:" not in prompt:
                all_shots = doc.get("shots", [])
                cur_pos = next((i for i, s in enumerate(all_shots) if s["id"] == shot_id), -1)
                prev_shot = all_shots[cur_pos - 1] if cur_pos > 0 else None

                enhanced_prompt = None
                if modelscope_client.is_configured() and not has_grammar_meta:
                    try:
                        self.log(pid, f"Prompt for '{title}' is in raw format. Enhancing to MiniMax-H3 continuity standard...", by="director")
                        enhanced_prompt = modelscope_client.enhance_shot_prompt(
                            shot=shot,
                            brief=doc.get("brief", {}),
                            cast=doc.get("cast", []),
                            prev_shot=prev_shot
                        )
                    except Exception as enh_err:
                        logger.warning(f"Could not auto-enhance prompt for {shot_id}: {enh_err}")

                if enhanced_prompt and not shot.get("locked") and not shot.get("skip_llm_audit"):
                    prompt = enhanced_prompt
                    cuts = []
                    matches = list(re.finditer(r"\[Shot\s+(\d+)\](?:\s+At\s+([\d:\.]+),)?\s*(.*?)(?=\[Shot\s+\d+\]|overall_soundscape:|$)", prompt, re.DOTALL))
                    for m in matches:
                        c_num = int(m.group(1))
                        timing = m.group(2) or "0.00s"
                        body = m.group(3).strip()
                        action = body.split(".")[0].strip() if "." in body else body[:80]
                        cuts.append({"cut": c_num, "timing": timing, "action": action})

                    camera_progression = shot.get("camera", "")
                    if cuts:
                        camera_progression = " -> ".join([f"Cut {c['cut']} ({c['timing']})" for c in cuts])

                    shot.setdefault("generation", {}).setdefault("settings", {})["prompt"] = prompt
                    shot["camera"] = camera_progression
                    shot["sub_shots"] = cuts
                    production.apply([{"op": "update_shot", "shot": shot_id, "fields": {
                        "camera": camera_progression,
                        "sub_shots": cuts,
                        "generation": {
                            "template": shot.get("generation", {}).get("template", "gen_video"),
                            "settings": {"prompt": prompt}
                        }
                    }}], by="director", record=False)
                else:
                    cam = shot.get("camera") or "85mm close-up, facing camera with gaze angled 20 degrees, mouth and lip movements clearly visible and unobstructed"
                    shoot_style_info = prompt_compiler.resolve_brief_style(
                        doc.get("brief") or {},
                        fallback_style=str((doc.get("style") or {}).get("look") or ""),
                    )
                    style = shoot_style_info["canonical_style"]
                    ref_count = 2 if ref_path_2 else (1 if ref_path else 0)
                    dialogue_data = shot.get("dialogue", [])
                    chars_for_shot = valid_chars if valid_chars else [c for c in shot_chars if c]
                    gm_raw = shot.get("grammar_meta") or {}
                    prompt = prompt_compiler.compile_h3_shot_prompt(
                        shot_title=title,
                        base_prompt=prompt,
                        camera=cam,
                        style=style,
                        has_ref_image=bool(ref_path),
                        ref_images_count=ref_count,
                        has_ref_audio=bool(ref_audio_path),
                        dialogue_items=dialogue_data,
                        characters=chars_for_shot,
                        camera_move=str(gm_raw.get("movement") or ""),
                        allow_locomotion=False if str(gm_raw.get("scene_type") or "") == "cutaway_transition" else None,
                        forced_dialogue_language=prompt_compiler.resolve_dialogue_language(doc.get("brief") or {}, shots=doc.get("shots") or []),
                    )
                    if not shot.get("locked") and not shot.get("skip_llm_audit"):
                        shot.setdefault("generation", {}).setdefault("settings", {})["prompt"] = prompt

            # Two-Layer Pre-Shoot Prompt Audit Gate (Hash-cached Layer 2 + Always-on Layer 1)
            shoot_style_resolved = prompt_compiler.resolve_brief_style(
                doc.get("brief") or {},
                fallback_style=str((doc.get("style") or {}).get("look") or ""),
            )
            shoot_brief = dict(doc.get("brief") or {})
            if not str(shoot_brief.get("style") or "").strip():
                shoot_brief["style"] = shoot_style_resolved["canonical_style"]
            shoot_kind = "animation" if shoot_style_resolved["is_animation"] else str(shoot_brief.get("kind") or "short_film")
            all_shots = doc.get("shots", [])
            cur_pos = next((i for i, s in enumerate(all_shots) if s["id"] == shot_id), -1)
            prev_shot = all_shots[cur_pos - 1] if cur_pos > 0 else None
            next_shot = all_shots[cur_pos + 1] if (cur_pos >= 0 and cur_pos + 1 < len(all_shots)) else None
            gate_res = pre_shoot_audit.audit_shot_pre_shoot(
                shot,
                index=(cur_pos + 1) if cur_pos >= 0 else (idx + 1),
                total=len(all_shots) or total,
                prev_shot=prev_shot,
                next_shot=next_shot,
                cast=doc.get("cast", []),
                brief=shoot_brief,
                strategic_treatment=(doc.get("brief") or {}).get("strategic_treatment"),
                modelscope_client=modelscope_client,
            )
            prompt = gate_res["compiled_prompt"] or prompt
            # Inject cast LoRA triggers right before render so stored audit hash remains clean
            for c in shot_chars:
                if c and isinstance(c.get("lora"), dict):
                    trig = str((c.get("lora") or {}).get("trigger") or "").strip()
                    if trig and trig.lower() not in prompt.lower():
                        prompt = f"{trig}, {prompt}".strip()
            duration_s = 5.0 if is_fl2v else float(shot.get("duration_s") or duration_s)
            audit_status = gate_res["prompt_audit"].get("status", "PASS")
            if gate_res["dirty"]:
                self.log(
                    pid,
                    f"Pre-shoot gate ({'LLM+L1' if gate_res['used_llm'] else 'L1'}): '{title}' -> {audit_status} ({gate_res['prompt_audit'].get('note', '')})",
                    by="director",
                )
            else:
                self.log(
                    pid,
                    f"Pre-shoot gate: '{title}' matched cached audit hash (0 LLM tokens); Layer 1 verified.",
                    by="director",
                )
            if audit_status == "NEEDS_SPLIT":
                self.log(
                    pid,
                    f"Pre-shoot gate suggestion for '{title}': dense action detected (3-Shot Chop recommended; timeline preserved).",
                    by="director",
                )
            if not shot.get("locked"):
                update_fields: dict[str, Any] = {
                    "last_audit_hash": gate_res["audit_hash"],
                    "prompt_audit": gate_res["prompt_audit"],
                }
                if gate_res["prompt_updated"] and not shot.get("skip_llm_audit"):
                    update_fields["generation"] = {
                        "template": (shot.get("generation") or {}).get("template", "gen_video"),
                        "settings": {"prompt": prompt},
                    }
                    update_fields["duration_s"] = duration_s
                production.apply([{"op": "update_shot", "shot": shot_id, "fields": update_fields}], by="director", record=False)

            # Resolve target aspect and resolution for this shot
            brief = doc.get("brief", {})
            shot_settings = shot.get("generation", {}).get("settings", {})
            shot_aspect = shot_settings.get("aspect") or target_aspect
            shot_res_label = shot_settings.get("resolution") or brief.get("resolution", "720p")

            target_w, target_h = None, None
            if shot_settings.get("width") and shot_settings.get("height"):
                target_w, target_h = int(shot_settings["width"]), int(shot_settings["height"])
            else:
                try:
                    asp_dict = model.RESOLUTIONS.get(shot_aspect, model.RESOLUTIONS.get("16:9", {}))
                    res_str = asp_dict.get(shot_res_label) or asp_dict.get("720p") or list(asp_dict.values())[0]
                    target_w, target_h = [int(v) for v in res_str.split("x")]
                except Exception:
                    target_w, target_h = (720, 1280) if shot_aspect == "9:16" else (1280, 720)

            try:
                def on_comfy_prog(pct: float, text: str):
                    if self._stop_flags.get(pid):
                        raise InterruptedError("Shooting stopped by user.")
                    state["progress"] = (idx + pct) / total
                    state["step"] = f"{title}: {text}"
                    self.emit(pid, "director_state", state)
                    self.emit(pid, "director", {"event": "progress", "data": {"progress": state["progress"] * 100, "status": state["step"]}})
                    self.emit(pid, "render", {"shot": shot_id, "progress": pct, "done": False})

                from .config import WORKFLOW_SLOT_DEFAULTS
                explicit_tpl = str((shot.get("generation") or {}).get("template") or "").lower()
                if is_fl2v or explicit_tpl == "fl2v":
                    resolved_template = config.get("comfyui_workflow_fl2v", WORKFLOW_SLOT_DEFAULTS["fl2v"])
                elif explicit_tpl == "t2v":
                    resolved_template = config.get("comfyui_workflow_t2v", WORKFLOW_SLOT_DEFAULTS["t2v"])
                    ref_path = None
                    ref_path_2 = None
                elif explicit_tpl == "r2v":
                    resolved_template = config.get("comfyui_workflow_r2v", WORKFLOW_SLOT_DEFAULTS["r2v"])
                elif explicit_tpl == "i2v":
                    resolved_template = config.get("comfyui_workflow_i2v", WORKFLOW_SLOT_DEFAULTS["i2v"])
                elif explicit_tpl.endswith(".json"):
                    resolved_template = (shot.get("generation") or {}).get("template")
                else:
                    resolved_template = None

                render_t0 = time.monotonic()
                rendered = comfyui_client.render_shot(
                    prompt=prompt,
                    duration_s=duration_s,
                    width=target_w,
                    height=target_h,
                    aspect_ratio=shot_aspect,
                    resolution=shot_res_label,
                    ref_image_path=ref_path,
                    end_image_path=end_ref_path,
                    ref_image_path_2=ref_path_2,
                    ref_audio_path=ref_audio_path,
                    template_name=resolved_template,
                    output_dir=production.folder / "media" / "takes",
                    on_progress=on_comfy_prog,
                    brief_style=shoot_style_resolved["canonical_style"],
                    kind=shoot_kind,
                )
                gpu_elapsed_s = round(max(0.0, time.monotonic() - render_t0), 2)

                saved_path = rendered["path"]
                probe_info = media.probe(saved_path)
                facts = {
                    "path": production.rel(saved_path),
                    "kind": "video",
                    "duration_s": probe_info.get("duration_s") or duration_s,
                    "width": probe_info.get("width"),
                    "height": probe_info.get("height"),
                    "fps": probe_info.get("fps"),
                    "codec": probe_info.get("codec"),
                    "has_audio": probe_info.get("has_audio", False),
                    "note": f"Rendered with ComfyUI PIKA H3" + (" (FL2V product demo)" if (is_fl2v or end_ref_path) else " (MiniMax H3 ref2va)") + (" with reference audio" if ref_audio_path else "")
                }
                key = media.cache_key(saved_path)
                strip_full_path = production.folder / "cache" / f"{key}-strip.jpg"
                facts["poster"] = production.rel(media.poster(saved_path, production.folder / "cache" / f"{key}.jpg"))
                facts["strip"] = production.rel(media.filmstrip(saved_path, strip_full_path))

                # Post-render VLM inspection is disabled by default (interactive users evaluate takes directly).
                # Only runs when config["enable_post_shoot_vlm_audit"] is explicitly enabled (e.g. unattended batch runs).
                if config.get("enable_post_shoot_vlm_audit", False):
                    try:
                        audit = modelscope_client.audit_take_continuity(strip_full_path, prompt, shot_title=title)
                        is_ok = audit.get("passed", True)
                        audit_note = audit.get("note", "Take audit completed")
                        facts["verdict"] = {"ok": is_ok, "note": audit_note}
                        if not is_ok:
                            issues = ", ".join(audit.get("issues", []))
                            self.log(pid, f"VLM continuity audit warning on '{title}': {issues or audit_note}", by="director")
                        else:
                            self.log(pid, f"VLM continuity audit passed for '{title}'.", by="director")
                    except Exception as audit_err:
                        logger.warning(f"VLM inspection guard failed-open: {audit_err}")
                        facts["verdict"] = {"ok": True, "note": f"Audit bypassed (fail-open): {audit_err}"}

                facts["gpu_s"] = gpu_elapsed_s
                production.apply([
                    {"op": "add_take", "shot": shot_id, "take": facts},
                    {"op": "update_shot", "shot": shot_id, "fields": {"status": "rendered"}},
                    {"op": "budget", "gpu_seconds": gpu_elapsed_s},
                ], by="director")
                self.log(pid, f"Shot '{title}' ({shot_id}) successfully rendered and added as take.", by="director")
                self.emit(pid, "render", {"shot": shot_id, "progress": 1.0, "done": True})
                self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
                self.emit(pid, "doc_updated", {"doc": production.snapshot()})

            except InterruptedError:
                production.apply([{"op": "update_shot", "shot": shot_id, "fields": {"status": "planned"}}], by="director", record=False)
                self.log(pid, f"Shooting shot '{title}' was cancelled by user.", by="director")
                self.emit(pid, "render", {"shot": shot_id, "progress": 0.0, "done": True})
                self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
                self.emit(pid, "doc_updated", {"doc": production.snapshot()})
                break
            except Exception as render_err:
                if self._stop_flags.get(pid):
                    production.apply([{"op": "update_shot", "shot": shot_id, "fields": {"status": "planned"}}], by="director", record=False)
                    self.log(pid, f"Shooting shot '{title}' stopped by user.", by="director")
                    self.emit(pid, "render", {"shot": shot_id, "progress": 0.0, "done": True})
                    self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
                    self.emit(pid, "doc_updated", {"doc": production.snapshot()})
                    break
                production.apply([{"op": "update_shot", "shot": shot_id, "fields": {"status": "failed"}}], by="director", record=False)
                self.log(pid, f"Failed rendering shot '{title}': {render_err}", by="director")
                self.emit(pid, "render", {"shot": shot_id, "progress": 1.0, "done": True})
                self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
                self.emit(pid, "doc_updated", {"doc": production.snapshot()})

                # If ComfyUI is offline or unreachable, halt immediately instead of failing remaining shots
                if not comfyui_client.is_alive():
                    self.log(pid, f"ComfyUI is offline or unreachable. Halting shooting run.", by="director")
                    break

        if self._stop_flags.get(pid):
            state["step"] = "Stopped"
            self.emit(pid, "director_state", state)
            self.emit(pid, "director", {"event": "cancelled"})
            return

        state["progress"] = 1.0
        self.log(pid, f"Shooting run completed.", by="director")

        # Auto-advance to scoring if all shots have takes and no score exists yet
        doc = production.snapshot()
        included = [s for s in doc.get("shots", []) if s.get("included", True)]
        remaining = [s["id"] for s in included if not s.get("locked") and not s.get("takes")]
        if not remaining and not doc.get("brief", {}).get("song") and not doc.get("brief", {}).get("soundtrack"):
            self.log(pid, "All video segments completed. Auto-advancing to Stage 5: Composing continuous ACE-Step score...", by="director")
            self._task_score(pid)

    def generate_cast_master_images(self, pid: str, target_cast_ids: list[str] | None = None) -> list[str]:
        """Generates master character reference portraits via ModelScope for unreferenced cast members.
        
        Elevates the project from text-only generation into Ref2VA image-guided mode.
        """
        state = self._state(pid)
        production = self.store.get(pid)
        doc = production.snapshot()

        if target_cast_ids:
            target_members = [m for m in doc.get("cast", []) if m.get("id") in target_cast_ids]
        else:
            target_members = [
                m for m in doc.get("cast", [])
                if not m.get("master") and str(m.get("role", "")).lower() not in ("place", "location", "set", "product", "item")
            ]

        if not target_members:
            return []

        state["step"] = "Generating cast master image via ModelScope..."
        self.emit(pid, "director_state", state)

        generated_ids: list[str] = []
        style_profile = prompt_compiler.resolve_brief_style(
            doc.get("brief") or {},
            fallback_style=str((doc.get("style") or {}).get("look") or ""),
        )
        canonical_style = style_profile["canonical_style"]
        is_anim = style_profile["is_animation"]
        for m in target_members:
            m_id = m.get("id")
            m_name = m.get("name", "Character")
            m_desc = m.get("description", "")
            m_role = str(m.get("role", "character") or "character")
            role_low = m_role.strip().lower()

            bm_data = doc.get("brief", {}).get("benchmark", {}).get("benchmark", {})
            bm_archetype = bm_data.get("character_archetype", "")
            bm_wardrobe = bm_data.get("locked_wardrobe", "")
            bm_lighting = bm_data.get("lighting", "")
            bm_lut = bm_data.get("palette_and_lut", "")

            lighting_part = f"Lighting: {bm_lighting}." if bm_lighting else "Consistent balanced lighting."
            grade_part = "" if (is_anim and "kodak" in bm_lut.lower()) else (f"Color palette: {bm_lut}." if bm_lut else "")

            if role_low in ("place", "location", "set"):
                prompt_parts = [
                    f"Wide establishing architectural environment plate of {m_name} ({m_role}), empty set without people or words.",
                    m_desc,
                    lighting_part,
                    grade_part,
                    f"Visual medium: {canonical_style}.",
                ]
            elif role_low in ("product", "item", "prop", "demo"):
                prompt_parts = [
                    f"Clean isolated product design study of {m_name} on a neutral surface.",
                    m_desc,
                    lighting_part,
                    grade_part,
                    f"Visual medium: {canonical_style}.",
                ]
            else:
                archetype_part = f"Aesthetic archetype: {bm_archetype}." if bm_archetype and bm_archetype.lower() not in m_desc.lower() else ""
                wardrobe_part = f"Wardrobe: {bm_wardrobe}." if bm_wardrobe and bm_wardrobe.lower() not in m_desc.lower() else ""
                subject_lead = (
                    f"Clean front-facing character reference portrait sheet of {m_name}, {m_role}."
                    if is_anim
                    else f"Front-facing cinematic studio headshot portrait of {m_name}, {m_role}."
                )
                bg_tail = (
                    f"Clean neutral backdrop, {canonical_style}."
                    if is_anim
                    else f"Neutral studio background, 4k, photorealistic, {canonical_style}."
                )
                prompt_parts = [
                    subject_lead,
                    archetype_part,
                    m_desc,
                    wardrobe_part,
                    lighting_part,
                    grade_part,
                    bg_tail,
                ]
            prompt = " ".join(p for p in prompt_parts if p).strip()

            existing_imgs = [production.resolve(img) for img in m.get("images", []) if production.resolve(img).is_file()]
            ref_paths = existing_imgs[:1] if existing_imgs else None
            models_to_try = ["Qwen/Qwen-Image-2.1-Turbo", "Qwen/Qwen-Image-2.1"]

            img = None
            for model_name in models_to_try:
                self.log(pid, f"Generating master image for {m_name} ({m_id}) using ModelScope {model_name}...", by="director")
                try:
                    img = modelscope_client.generate_image_with_polling(
                        prompt=prompt,
                        model=model_name,
                        ref_image_paths=ref_paths
                    )
                    if img:
                        break
                except Exception as img_err:
                    logger.warning(f"Failed generating master image with {model_name}: {img_err}")

            if not img:
                self.log(pid, f"Failed generating master image for {m_name} across models: {models_to_try}", by="director")
                continue

            try:
                uploads_dir = production.folder / "media" / "uploads"
                uploads_dir.mkdir(parents=True, exist_ok=True)
                out_filename = f"master_{m_id}_{int(time.time())}.png"
                save_path = uploads_dir / out_filename
                img.save(save_path)

                rel_path = production.rel(save_path)
                new_images = list(dict.fromkeys(m.get("images", []) + [rel_path]))
                production.apply([
                    {"op": "update_cast", "cast": m_id, "fields": {"master": rel_path, "images": new_images}}
                ], by="user")
                self.log(pid, f"Master image created for {m_name} and saved as master reference ({rel_path}).", by="director")
                self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
                self.emit(pid, "doc_updated", {"doc": production.snapshot()})
                generated_ids.append(m_id)
            except Exception as save_err:
                logger.exception(f"Failed saving master image for {m_name}: {save_err}")
                self.log(pid, f"Failed saving master image for {m_name}: {save_err}", by="director")


        return generated_ids

    def harmonize_product_packshot_fl2v(
        self,
        pid: str,
        shot_id: str | None = None,
        product_cast_id: str | None = None
    ) -> dict[str, Any]:
        """Harmonizes a commercial product showcase shot by replacing distorted product boundary frames.
        
        Extracts Frame 0 (t=0.0s) and Frame T (t=end) of the product showcase segment,
        uses ModelScope 'Qwen/Qwen-Image-Edit' to replace distorted products with the real user-provided product photo,
        and saves them into the product cast member's 'first_frame' and 'last_frame' for 1080P FL2VA video generation.
        """
        state = self._state(pid)
        production = self.store.get(pid)
        doc = production.snapshot()

        state["step"] = "Harmonizing commercial product packshot via Qwen-Image-Edit..."
        self.emit(pid, "director_state", state)

        # 1. Identify product cast member
        product_member = None
        if product_cast_id:
            product_member = next((c for c in doc.get("cast", []) if c.get("id") == product_cast_id), None)
        if not product_member:
            product_member = next((
                c for c in doc.get("cast", [])
                if str(c.get("role", "")).lower() in ("product", "item", "demo")
            ), None)
        if not product_member and doc.get("cast"):
            product_member = next((c for c in doc.get("cast", []) if "product" in (c.get("name") or "").lower()), None)

        if not product_member:
            raise ValueError("No cast member with role 'product' found. Please add a product to the Cast tab first.")

        # 2. Get real authentic product image
        real_img_rel = product_member.get("master") or (product_member.get("images") or [None])[0]
        if not real_img_rel:
            raise ValueError(f"Product cast member '{product_member.get('name')}' has no uploaded photo.")
        real_img_path = production.resolve(real_img_rel)
        if not real_img_path or not real_img_path.is_file():
            raise FileNotFoundError(f"Real product image not found on disk: {real_img_rel}")

        # 3. Identify target shot (default to the last shot if none specified)
        shots = doc.get("shots", [])
        if not shots:
            raise ValueError("No storyboard shots exist in this production.")

        target_shot = None
        if shot_id:
            target_shot = next((s for s in shots if s.get("id") == shot_id), None)
        if not target_shot:
            target_shot = next((
                s for s in shots
                if product_member.get("id") in s.get("cast", []) or product_member.get("name") in s.get("cast", [])
            ), None)
        if not target_shot:
            target_shot = shots[-1]

        shot_id = target_shot["id"]
        shot_title = target_shot.get("title", "Product Showcase")
        uploads_dir = production.folder / "media" / "uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        ts = int(time.time())

        raw_first_path = uploads_dir / f"raw_first_{shot_id}_{ts}.png"
        raw_last_path = uploads_dir / f"raw_last_{shot_id}_{ts}.png"

        # 4. Extract or locate boundary frames
        takes = [t for t in target_shot.get("takes", []) if t.get("path") and production.resolve(t["path"]).is_file()]
        if takes:
            latest_take = production.resolve(takes[-1]["path"])
            self.log(pid, f"Extracting boundary frames from take '{latest_take.name}' for shot '{shot_title}'...", by="director")
            media.extract_boundary_frames(latest_take, raw_first_path, raw_last_path)
        elif product_member.get("first_frame") and production.resolve(product_member["first_frame"]).is_file() and \
             product_member.get("last_frame") and production.resolve(product_member["last_frame"]).is_file():
            raw_first_path = production.resolve(product_member["first_frame"])
            raw_last_path = production.resolve(product_member["last_frame"])
            self.log(pid, f"Using existing first/last frame staging for product '{product_member.get('name')}'...", by="director")
        else:
            self.log(pid, f"No existing take found. Synthesizing commercial studio staging frames for product '{product_member.get('name')}'...", by="director")
            prod_style = doc.get("brief", {}).get("style", "cinematic commercial, 4k, photorealistic, luxury advertising")
            bg_prompt = f"Cinematic luxury commercial showcase studio background with an elegant minimalist marble pedestal, soft atmospheric rim lighting, soft reflections, {prod_style}. No people."
            bg_img = modelscope_client.generate_image_with_polling(prompt=bg_prompt, model="Qwen/Qwen-Image-2.1-Turbo")
            bg_img.save(raw_first_path)
            bg_img.save(raw_last_path)

        # 5. Perform AI product replacement on boundary frames using prioritized Qwen-Image-2.1-Turbo / Qwen-Image-2.1
        prod_name = product_member.get("name", "product")
        self.log(pid, f"Inpainting authentic {prod_name} into First Frame (0.0s) via Qwen-Image-2.1-Turbo (priority)...", by="director")
        edited_first = modelscope_client.replace_product_in_frame(
            scene_frame_path=raw_first_path,
            product_ref_path=real_img_path,
            product_name=prod_name
        )
        clean_first_path = uploads_dir / f"fl2v_first_{product_member['id']}_{ts}.png"
        edited_first.save(clean_first_path)

        self.log(pid, f"Inpainting authentic {prod_name} into Last Frame (5.0s hero packshot) via Qwen-Image-2.1-Turbo (priority)...", by="director")
        edited_last = modelscope_client.replace_product_in_frame(
            scene_frame_path=raw_last_path,
            product_ref_path=real_img_path,
            product_name=prod_name
        )

        clean_last_path = uploads_dir / f"fl2v_last_{product_member['id']}_{ts}.png"
        edited_last.save(clean_last_path)

        # 6. Apply updates to product cast member and shot
        rel_first = production.rel(clean_first_path)
        rel_last = production.rel(clean_last_path)
        new_cast_list = list(dict.fromkeys(target_shot.get("cast", []) + [product_member["id"]]))

        ops = [
            {
                "op": "update_cast",
                "cast": product_member["id"],
                "fields": {
                    "first_frame": rel_first,
                    "last_frame": rel_last,
                    "master": rel_last
                }
            },
            {
                "op": "update_shot",
                "shot": shot_id,
                "fields": {
                    "duration_s": 5.0,
                    "cast": new_cast_list
                }
            }
        ]
        production.apply(ops, by="director")

        self.log(
            pid,
            f"Commercial packshot harmonization completed for '{shot_title}'. "
            f"First frame ({rel_first}) and Last frame ({rel_last}) locked with real product assets. "
            "Ready for zero-distortion 1080P FL2V rendering.",
            by="director"
        )
        self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
        self.emit(pid, "doc_updated", {"doc": production.snapshot()})

        return {
            "status": "success",
            "shot_id": shot_id,
            "product_id": product_member["id"],
            "first_frame": rel_first,
            "last_frame": rel_last
        }


    def _task_message(self, pid: str, message: str):
        state = self._state(pid)
        production = self.store.get(pid)
        doc = production.snapshot()

        lower_msg = message.lower()
        if "master image" in lower_msg or "new reference picture" in lower_msg:
            # Handle cast master image generation / editing via ModelScope Serverless
            target_ids = []
            for member in doc.get("cast", []):
                m_id = member.get("id", "")
                m_name = (member.get("name") or "").lower()
                if m_id.lower() in lower_msg or (m_name and m_name in lower_msg):
                    target_ids.append(m_id)
            if not target_ids:
                target_ids = [m["id"] for m in doc.get("cast", []) if not m.get("master")]
            if not target_ids and doc.get("cast"):
                target_ids = [doc["cast"][0]["id"]]

            self.generate_cast_master_images(pid, target_cast_ids=target_ids)
            return

        if any(kw in lower_msg for kw in [
            "harmonize packshot", "fix product", "replace product", "fl2v product", "prepare product",
            "packshot fix", "product showcase fix", "harmonize product"
        ]):
            try:
                self.harmonize_product_packshot_fl2v(pid)
            except Exception as e:
                logger.exception(f"Failed to harmonize product packshot: {e}")
                self.log(pid, f"Failed to harmonize product packshot: {e}", by="director")
            return


        if any(kw in lower_msg for kw in [
            "compose score", "generate score", "generate music", "generate bgm", "score video", "ai composer", "create soundtrack"
        ]):
            self._task_score(pid)
            return

        if any(kw in lower_msg for kw in [
            "generate caption", "generate captions", "add caption", "add captions", "add subtitle", "add subtitles",
            "style caption", "style captions", "kinetic caption", "kinetic typography", "mcp caption"
        ]):
            preset = "cinematic_gold_serif"
            if "cyberpunk" in lower_msg:
                preset = "cyberpunk_mono"
            elif "minimal" in lower_msg:
                preset = "modern_minimal_sans"
            elif "poetic" in lower_msg or "italic" in lower_msg:
                preset = "poetic_italic_center"
            self._task_captions(pid, style_preset=preset)
            return

        if any(kw in lower_msg for kw in [
            "audit prompt", "audit prompts", "check consistency", "audit consistency",
            "continuity check", "audit continuity", "verify consistency"
        ]):
            state["step"] = "Conducting Chronological End-to-End Consistency Audit..."
            self.emit(pid, "director_state", state)
            shots = doc.get("shots", [])
            self.log(pid, f"Auditing {len(shots)} prompts from start to end for actions, progressive changes, descriptions, and causal effects...", by="director")
            try:
                corrections = modelscope_client.audit_prompts_consistency(
                    shots=shots,
                    brief=doc.get("brief", {}),
                    cast=doc.get("cast", []),
                )
                if corrections:
                    for c in corrections:
                        c_id = c.get("id")
                        c_prompt = c.get("prompt")
                        c_changes = c.get("changes", "Chronological continuity aligned")
                        if c_id and c_prompt:
                            production.apply([
                                {"op": "update_shot", "shot": c_id, "fields": {
                                    "generation": {
                                        "template": "gen_video",
                                        "settings": {"prompt": c_prompt}
                                    }
                                }}
                            ], by="director", record=False)
                            self.log(pid, f"Shot '{c_id}': {c_changes}", by="director")
                    self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
                    self.emit(pid, "doc_updated", {"doc": production.snapshot()})
                    self.log(pid, f"Audit complete. Aligned {len(corrections)} shot(s) for strict forward chronological continuity.", by="director")
                else:
                    self.log(pid, "Chronological audit complete: all prompts are fully consistent from start to end.", by="director")
            except Exception as audit_err:
                self.log(pid, f"Consistency audit error: {audit_err}", by="director")
            state["step"] = "Idle"
            self.emit(pid, "director_state", state)
            return

        if any(kw in lower_msg for kw in [
            "enhance prompt", "enhance prompts", "optimize prompt", "optimize prompts",
            "h3 prompt", "h3 prompts", "enhance all shots", "h3 standard", "apply skill"
        ]):
            state["step"] = "Enhancing storyboard shots using MiniMax-H3 Continuity Standard..."
            self.emit(pid, "director_state", state)
            shots = doc.get("shots", [])
            self.log(pid, f"Initiating MiniMax-H3 prompt enhancement across {len(shots)} storyboard shots...", by="director")
            prev_s = None
            for idx, s in enumerate(shots):
                state["progress"] = (idx + 1) / max(len(shots), 1)
                title = s.get("title", f"Shot {idx+1}")
                state["step"] = f"Enhancing {title} ({idx+1}/{len(shots)})..."
                self.emit(pid, "director_state", state)
                try:
                    enhanced_p = modelscope_client.enhance_shot_prompt(
                        shot=s,
                        brief=doc.get("brief", {}),
                        cast=doc.get("cast", []),
                        prev_shot=prev_s
                    )

                    # Automatically parse internal multi-shot cuts from MiniMax-H3 prompt
                    cuts = []
                    matches = list(re.finditer(r"\[Shot\s+(\d+)\](?:\s+At\s+([\d:\.]+),)?\s*(.*?)(?=\[Shot\s+\d+\]|overall_soundscape:|$)", enhanced_p, re.DOTALL))
                    for m in matches:
                        c_num = int(m.group(1))
                        timing = m.group(2) or "0.00s"
                        body = m.group(3).strip()
                        action = body.split(".")[0].strip() if "." in body else body[:80]
                        cuts.append({"cut": c_num, "timing": timing, "action": action})

                    camera_progression = s.get("camera", "")
                    if cuts:
                        camera_progression = " -> ".join([f"Cut {c['cut']} ({c['timing']})" for c in cuts])

                    production.apply([
                        {"op": "update_shot", "shot": s["id"], "fields": {
                            "camera": camera_progression,
                            "sub_shots": cuts,
                            "generation": {
                                "template": s.get("generation", {}).get("template", "gen_video"),
                                "settings": {"prompt": enhanced_p}
                            }
                        }}
                    ], by="director", record=False)
                    prev_s = s
                    cut_desc = f" ({len(cuts)} cuts)" if cuts else ""
                    self.log(pid, f"Segment '{title}' ({s['id']}) enhanced to MiniMax-H3 multi-shot standard{cut_desc}.", by="director")
                except Exception as enh_err:
                    self.log(pid, f"Error enhancing shot '{title}': {enh_err}", by="director")

            # Execute Chronological End-to-End Consistency Audit pass across all generated prompts
            state["step"] = "Conducting Chronological End-to-End Consistency Audit..."
            self.emit(pid, "director_state", state)
            self.log(pid, "Auditing prompts from start to end for actions, progressive changes, descriptions, and causal effects...", by="director")
            try:
                latest_doc = production.snapshot()
                corrections = modelscope_client.audit_prompts_consistency(
                    shots=latest_doc.get("shots", []),
                    brief=latest_doc.get("brief", {}),
                    cast=latest_doc.get("cast", []),
                )
                if corrections:
                    self.log(pid, f"Chronological audit aligned {len(corrections)} shot(s) for strict forward consistency.", by="director")
                    for c in corrections:
                        c_id = c.get("id")
                        c_prompt = c.get("prompt")
                        c_changes = c.get("changes", "Chronological continuity aligned")
                        if c_id and c_prompt:
                            production.apply([
                                {"op": "update_shot", "shot": c_id, "fields": {
                                    "generation": {
                                        "template": "gen_video",
                                        "settings": {"prompt": c_prompt}
                                    }
                                }}
                            ], by="director", record=False)
                            self.log(pid, f"Shot '{c_id}': {c_changes}", by="director")
                else:
                    self.log(pid, "Chronological audit verified: all prompts are fully consistent from start to end.", by="director")
            except Exception as audit_err:
                logger.warning(f"Post-enhancement consistency audit non-fatal error: {audit_err}")

            self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
            self.emit(pid, "doc_updated", {"doc": production.snapshot()})
            self.log(pid, f"Storyboard enhancement complete. All {len(shots)} shots updated and audited with official MiniMax-H3 multi-dimensional prompts.", by="director")
            state["step"] = "Idle"
            self.emit(pid, "director_state", state)
            return

        state["step"] = "Director thinking..."
        self.emit(pid, "director_state", state)

        history = [
            {"role": "user" if m.get("by") == "user" else "assistant", "content": m.get("text", "")}
            for m in self._conv(pid)
        ]

        ref_images = []
        for member in doc.get("cast", []):
            if member.get("master"):
                p = production.resolve(member["master"])
                if p and p.is_file():
                    ref_images.append(p)
        for ref_rel in (doc.get("brief", {}).get("references") or []):
            rp = production.resolve(ref_rel)
            if rp and rp.is_file() and media.probe(rp).get("kind") == "image":
                ref_images.append(rp)

        other_prods_ctx = self._gather_other_productions_context(pid, doc, query_text=message)

        def on_thinking(chunk: str):
            self.emit(pid, "director_thinking", {"chunk": chunk})

        reply, reasoning = modelscope_client.chat_with_director(
            doc,
            message,
            history,
            reference_images=ref_images[:4] if ref_images else None,
            on_thinking=on_thinking,
            other_productions_context=other_prods_ctx,
        )
        self.log(pid, reply, by="director")

    def _task_score(self, pid: str):
        state = self._state(pid)
        production = self.store.get(pid)
        doc = production.snapshot()

        state["step"] = "Composing continuous musical score with AI composer..."
        self.emit(pid, "director_state", state)
        self.log(pid, "Analyzing video timeline and composing continuous score Cue Sheet...", by="director")

        def on_thinking(chunk: str):
            self.emit(pid, "director_thinking", {"chunk": chunk})

        user_cue = doc.get("brief", {}).get("cue_sheet")
        if user_cue and isinstance(user_cue, dict) and user_cue.get("bpm"):
            cue_sheet = dict(user_cue)
            total_dur = sum(float(s.get("duration_s", 4.0)) for s in doc.get("shots", []))
            cue_sheet["duration_s"] = max(4.0, round(total_dur, 2))
            self.log(pid, f"Using configured ACE-Step Cue Sheet: {cue_sheet.get('genre')} at {cue_sheet.get('bpm')} BPM ({cue_sheet.get('duration_s')}s).", by="director")
        else:
            cue_sheet = scoring_engine.plan_score_cue_sheet(doc, modelscope_client, on_thinking=on_thinking)
            self.log(pid, f"Cue Sheet composed with ACE-Step parameters: {cue_sheet.get('genre')} at {cue_sheet.get('bpm')} BPM ({cue_sheet.get('duration_s')}s).", by="director")

        soundtrack_dir = production.folder / "media" / "soundtracks"
        soundtrack_dir.mkdir(parents=True, exist_ok=True)
        score_path = soundtrack_dir / f"score_{int(time.time())}.mp3"

        def on_score_prog(pct: float, msg: str):
            state["progress"] = pct
            state["step"] = msg
            self.emit(pid, "director_state", state)

        score_info = scoring_engine.generate_continuous_score(cue_sheet, score_path, on_progress=on_score_prog)
        rel_score_path = production.rel(score_path)

        soundtrack_doc = {
            "path": rel_score_path,
            "duration_s": score_info.get("duration_s"),
            "bpm": cue_sheet.get("bpm"),
            "key": cue_sheet.get("key"),
            "genre": cue_sheet.get("genre"),
            "tags": cue_sheet.get("tags"),
            "lyrics_cues": cue_sheet.get("lyrics_cues"),
            "prompt": cue_sheet.get("overall_prompt"),
            "time": time.time()
        }

        existing_tracks = doc.get("edit", {}).get("audio_tracks", [])
        filtered_tracks = [t for t in existing_tracks if not str(t.get("path", "")).startswith("media/soundtracks")]
        new_track = {
            "path": rel_score_path,
            "start_s": 0.0,
            "gain_db": -2.0,
            "fade_in_s": 1.0,
            "fade_out_s": 2.0
        }
        filtered_tracks.insert(0, new_track)

        production.apply([
            {"op": "brief", "fields": {"soundtrack": soundtrack_doc}},
            {"op": "edit", "fields": {"audio_mode": "mix", "audio_tracks": filtered_tracks}}
        ], by="director")

        self.log(pid, f"Continuous musical score rendered successfully ({score_info.get('duration_s')}s) and attached to timeline.", by="director")
        self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
        self.emit(pid, "doc_updated", {"doc": production.snapshot()})

    def _task_captions(self, pid: str, style_preset: str = "cinematic_gold_serif"):
        state = self._state(pid)
        production = self.store.get(pid)
        doc = production.snapshot()

        state["step"] = "Designing kinetic on-screen captions via MCP..."
        self.emit(pid, "director_state", state)
        self.log(pid, f"Designing stylized kinetic typography ({style_preset}) avoiding character obstruction...", by="director")

        subs_dir = production.folder / "media" / "subtitles"
        subs_dir.mkdir(parents=True, exist_ok=True)
        ass_path = subs_dir / f"captions_{int(time.time())}.ass"

        captions_mcp.export_ass_file(doc, ass_path, style_preset=style_preset)
        rel_ass_path = production.rel(ass_path)

        production.apply([
            {"op": "edit", "fields": {
                "captions": {
                    "path": rel_ass_path,
                    "style": style_preset,
                    "enabled": True
                },
                "subtitles": [{"path": rel_ass_path, "language": "und", "format": "ass"}]
            }}
        ], by="director")

        self.log(pid, f"Kinetic typography generated ({rel_ass_path}) and mounted to timeline.", by="director")
        self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
        self.emit(pid, "doc_updated", {"doc": production.snapshot()})

    def _task_assemble(self, pid: str):
        state = self._state(pid)
        production = self.store.get(pid)
        doc = production.snapshot()

        # Ensure continuous background score is generated if missing
        if not doc.get("brief", {}).get("song") and not doc.get("brief", {}).get("soundtrack"):
            self.log(pid, "No background soundtrack detected on timeline. Generating continuous score via ACE-Step...", by="director")
            self._task_score(pid)
            doc = production.snapshot()

        state["step"] = "Assembling final cut with ffmpeg..."
        self.emit(pid, "director_state", state)
        self.log(pid, "Assembling timeline shots, transitions, and audio tracks...", by="director")

        takes = []
        for s in doc["shots"]:
            chosen = model.chosen_take(s)
            if chosen and chosen.get("path"):
                full_p = production.resolve(chosen["path"])
                if full_p and full_p.is_file():
                    takes.append(full_p)

        if not takes:
            raise RuntimeError("No rendered takes available to assemble.")

        out_dir = production.folder / "deliverables"
        out_dir.mkdir(parents=True, exist_ok=True)
        version_num = len(doc.get("deliverables", [])) + 1
        out_path = out_dir / f"version_{version_num}.mp4"
        out_path_nobgm = out_dir / f"version_{version_num}_nobgm.mp4"

        method = "single encode"
        try:
            # Full assemble with audio, transitions, and subtitles
            render_res = assemble.render(doc, production.resolve, out_path)
            method = render_res.get("method", "single encode")
        except Exception as render_err:
            logger.warning(f"assemble.render encountered error ({render_err}), attempting direct take concat fallback...")
            concat_file = out_dir / "concat_list.txt"
            with open(concat_file, "w", encoding="utf-8") as f:
                for t in takes:
                    f.write(f"file '{t.resolve().as_posix()}'\n")

            media._run([
                media.ffmpeg(), "-y", "-v", "error",
                "-f", "concat", "-safe", "0", "-i", str(concat_file),
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(out_path)
            ])
            concat_file.unlink(missing_ok=True)
            method = "fallback concat"

        # Generate no-BGM (clean foley/dialogue only) video version
        try:
            assemble.render_nobgm(doc, production.resolve, out_path, out_path_nobgm)
        except Exception as nobgm_err:
            logger.warning(f"Failed to generate no-bgm version: {nobgm_err}")

        # Resolve standalone background music track
        soundtrack_path = None
        if doc.get("brief", {}).get("soundtrack"):
            st = doc["brief"]["soundtrack"]
            soundtrack_path = st if isinstance(st, str) else st.get("path")
        elif doc.get("brief", {}).get("song"):
            soundtrack_path = doc["brief"]["song"]
        elif doc.get("edit", {}).get("audio_tracks"):
            soundtrack_path = doc["edit"]["audio_tracks"][0].get("path")

        info = media.probe(out_path)
        cache_key = media.cache_key(out_path)
        poster_rel = None
        try:
            poster_path = media.poster(out_path, production.folder / "cache" / f"{cache_key}.jpg")
            poster_rel = production.rel(poster_path)
        except Exception as e:
            logger.warning(f"Failed to generate deliverable poster: {e}")

        version_item = {
            "id": f"v{version_num}",
            "version": version_num,
            "path": production.rel(out_path),
            "path_nobgm": production.rel(out_path_nobgm) if out_path_nobgm.is_file() else None,
            "path_bgm": soundtrack_path,
            "poster": poster_rel,
            "duration_s": info.get("duration_s"),
            "width": info.get("width"),
            "height": info.get("height"),
            "fps": info.get("fps"),
            "method": method,
            "by": "director",
            "time": time.time(),
            "edit_key": model.edit_key(doc),
        }
        try:
            snapshot_path = production.save_version(production.snapshot())
            version_item["snapshot"] = snapshot_path
            version_item["revision"] = doc.get("revision", 0)
        except Exception as e:
            logger.warning(f"Failed to save version snapshot: {e}")

        production.apply([{"op": "deliverable", "deliverable": version_item}], by="director")
        self.log(pid, f"Deliverable Version {version_num} assembled successfully ({info.get('duration_s')}s).", by="director")
        state["step"] = "Idle"
        self.emit(pid, "director_state", state)
        self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
        self.emit(pid, "doc_updated", {"doc": production.snapshot()})
        self.emit(pid, "assemble", {"state": "done", "duration_s": info.get("duration_s"), "version": version_num})

    def audit_shot(self, pid: str, shot_id: str) -> dict[str, Any]:
        """Run the Two-Layer Pre-Shoot Audit on a single shot on demand (before shooting)."""
        production = self.store.get(pid)
        doc = production.snapshot()
        all_shots = doc.get("shots", [])
        idx = next((i for i, s in enumerate(all_shots) if s.get("id") == shot_id), -1)
        if idx < 0:
            raise ValueError(f"Shot {shot_id!r} not found.")
        import copy as _copy
        shot = _copy.deepcopy(all_shots[idx])
        prev_shot = all_shots[idx - 1] if idx > 0 else None
        next_shot = all_shots[idx + 1] if idx + 1 < len(all_shots) else None

        gate_res = pre_shoot_audit.audit_shot_pre_shoot(
            shot,
            index=idx + 1,
            total=len(all_shots),
            prev_shot=prev_shot,
            next_shot=next_shot,
            cast=doc.get("cast", []),
            brief=doc.get("brief", {}),
            strategic_treatment=(doc.get("brief") or {}).get("strategic_treatment"),
            modelscope_client=modelscope_client,
        )
        if not shot.get("locked"):
            fields: dict[str, Any] = {
                "last_audit_hash": gate_res["audit_hash"],
                "prompt_audit": gate_res["prompt_audit"],
            }
            if gate_res["prompt_updated"] and not shot.get("skip_llm_audit"):
                fields["generation"] = {
                    "template": (shot.get("generation") or {}).get("template", "gen_video"),
                    "settings": {"prompt": gate_res["compiled_prompt"]},
                }
                fields["duration_s"] = float(shot.get("duration_s") or 5.0)
            production.apply([{"op": "update_shot", "shot": shot_id, "fields": fields}], by="director", record=False)
            self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
            self.emit(pid, "doc_updated", {"doc": production.snapshot()})
        return gate_res

    def _task_review(self, pid: str):
        state = self._state(pid)
        production = self.store.get(pid)
        doc = production.snapshot()
        deliverables = doc.get("deliverables", [])
        if not deliverables:
            self.log(pid, "Deep Review: No assembled version available yet. Assemble the cut first.", by="director")
            return

        target_version = deliverables[-1]
        v_id = target_version.get("id")
        video_rel = target_version.get("path")
        video_path = production.resolve(video_rel)

        state["step"] = f"Deep Review: Analyzing Version {v_id} against script and edit..."
        self.emit(pid, "director_state", state)
        self.log(pid, f"Starting Deep Review for Version {v_id} ({video_rel})...", by="director")

        findings = []

        # 1. Video Probe & Duration Check
        if video_path and video_path.is_file():
            probe_info = media.probe(video_path)
            v_dur = float(probe_info.get("duration_s") or target_version.get("duration_s") or 0.0)
            target_dur = float(doc.get("brief", {}).get("duration_s") or 0.0)
            if target_dur > 0 and abs(v_dur - target_dur) > 3.0:
                findings.append({
                    "level": "check",
                    "at_s": round(v_dur, 2),
                    "text": f"Version runtime ({v_dur:.1f}s) differs from brief planned duration ({target_dur:.1f}s).",
                    "shots": []
                })
        else:
            findings.append({
                "level": "fault",
                "at_s": 0.0,
                "text": "Exported video file could not be read on disk.",
                "shots": []
            })

        # 2. Shot-by-shot Check
        shots = doc.get("shots", [])
        cum_s = 0.0
        for s in shots:
            if not s.get("included", True):
                continue
            s_dur = float(s.get("duration_s", 4.0))
            takes = s.get("takes", [])
            s_id = s.get("id")

            if not takes:
                findings.append({
                    "level": "fault",
                    "at_s": round(cum_s, 2),
                    "text": f"Shot {s_id} ('{s.get('title', 'Shot')}') has no rendered takes in this cut.",
                    "shots": [s_id]
                })
            else:
                chosen = model.chosen_take(s)
                if chosen:
                    verdict = chosen.get("verdict")
                    if verdict and not verdict.get("ok"):
                        findings.append({
                            "level": "check",
                            "at_s": round(cum_s, 2),
                            "text": f"Shot {s_id} chosen take is flagged: {verdict.get('note', 'needs redo')}",
                            "shots": [s_id]
                        })
            cum_s += s_dur

        # 3. Audio & Score Check
        audio_tracks = doc.get("edit", {}).get("audio_tracks", [])
        score_tracks = [t for t in audio_tracks if t.get("role") in ("score", "music")]
        if not score_tracks and not doc.get("brief", {}).get("song"):
            findings.append({
                "level": "check",
                "at_s": 0.0,
                "text": "No continuous score or soundtrack track is active on the timeline.",
                "shots": []
            })
        elif score_tracks:
            score = score_tracks[0]
            if not score.get("duck_under_dialogue"):
                findings.append({
                    "level": "check",
                    "at_s": 0.0,
                    "text": "Continuous score does not have sidechain ducking enabled under dialogue.",
                    "shots": []
                })

        # 4. Dialogue and Captions Check
        subtitles = doc.get("edit", {}).get("subtitles", [])
        dialogue_shots = [s for s in shots if s.get("included", True) and any((d.get("line") or "").strip() for d in s.get("dialogue", []))]
        if dialogue_shots and not subtitles:
            findings.append({
                "level": "check",
                "at_s": None,
                "text": f"{len(dialogue_shots)} shot(s) contain dialogue but no subtitle track or kinetic captions are active.",
                "shots": [s["id"] for s in dialogue_shots]
            })

        review_data = {
            "time": time.time(),
            "findings": findings
        }

        production.apply([
            {"op": "review", "deliverable": v_id, "review": review_data}
        ], by="director")

        faults = sum(1 for f in findings if f["level"] == "fault")
        checks = sum(1 for f in findings if f["level"] == "check")
        self.log(pid, f"Deep Review completed for Version {v_id}: {faults} fault(s), {checks} check(s).", by="director")
        state["step"] = "Idle"
        self.emit(pid, "director_state", state)
        self.emit(pid, "doc", {"revision": production.snapshot()["revision"]})
        self.emit(pid, "doc_updated", {"doc": production.snapshot()})
