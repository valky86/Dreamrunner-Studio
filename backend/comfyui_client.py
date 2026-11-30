# ComfyUI API Bridge for PIKA H3 Video Generation
from __future__ import annotations

import copy
import json
import logging
import os
import random
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Callable

import requests
import websocket

from .config import config, resolve_workflow_for_slot

logger = logging.getLogger("comfyui_client")


class ComfyUIClient:
    def __init__(self):
        self.client_id = str(uuid.uuid4())
        self.current_prompt_id: str | None = None
        self.current_ws: Any = None
        self._interrupted: bool = False

    @property
    def base_url(self) -> str:
        return config.get("comfyui_url", "http://127.0.0.1:8188").rstrip("/")

    def is_alive(self) -> bool:
        """Check if ComfyUI REST API is responding."""
        try:
            r = requests.get(f"{self.base_url}/system_stats", timeout=2)
            return r.status_code == 200
        except Exception:
            return False

    def is_running(self) -> bool:
        """Multi-layer check if ComfyUI is active via HTTP, TCP port, or running OS process."""
        # 1. Quick HTTP API probe
        if self.is_alive():
            return True

        # 2. Raw TCP socket connection check (handles busy rendering or model loading)
        try:
            import socket
            parsed = urllib.parse.urlparse(self.base_url)
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or 8188
            with socket.create_connection((host, port), timeout=0.8):
                return True
        except Exception:
            pass

        # 3. Check for active ComfyUI main.py processes in OS process table
        # Notice: Process Name must be python* to avoid matching the PowerShell inspection command itself
        if os.name == "nt":
            try:
                import subprocess
                cmd = (
                    'powershell -NoProfile -Command "Get-CimInstance Win32_Process | '
                    'Where-Object { $_.Name -like \'python*\' -and $_.CommandLine -like \'*main.py*\' } | '
                    'Select-Object -ExpandProperty ProcessId"'
                )
                out = subprocess.check_output(cmd, shell=True, text=True, timeout=3)
                if any(line.strip().isdigit() for line in out.splitlines()):
                    return True
            except Exception:
                pass

        return False

    def ensure_started(self, timeout: int = 90, on_progress: Callable[[float, str], None] | None = None) -> bool:
        """Ensure ComfyUI is running and responding to HTTP requests."""
        if self.is_alive():
            return True

        if not config.get("comfyui_auto_start", False):
            return False

        script_path = config.get("comfyui_startup_script")
        if not script_path:
            return False

        script = Path(script_path)
        if not script.is_file():
            logger.warning(f"ComfyUI startup script not found: {script_path}")
            return False

        # If ComfyUI process is not yet running, launch it in a separate console window
        if not self.is_running():
            logger.info(f"Auto-starting ComfyUI via: {script}")
            if on_progress:
                on_progress(0.02, "Auto-launching ComfyUI...")

            try:
                import subprocess
                working_dir = script.parent
                if script.suffix.lower() == ".py":
                    py_exe = _find_comfyui_python(working_dir) or "python"
                    if os.name == "nt":
                        subprocess.Popen(
                            f'start "ComfyUI Server" /d "{working_dir}" "{py_exe}" "{script.name}"',
                            cwd=str(working_dir),
                            shell=True,
                        )
                    else:
                        subprocess.Popen([py_exe, str(script)], cwd=str(working_dir))
                elif os.name == "nt":
                    # Launch ComfyUI as an independent detached process so stopping Dreamrunner never kills ComfyUI
                    subprocess.Popen(
                        f'start "ComfyUI Server" /d "{working_dir}" "{script.name}"',
                        cwd=str(working_dir),
                        shell=True
                    )
                else:
                    subprocess.Popen([str(script)], cwd=str(working_dir))
            except Exception as e:
                logger.error(f"Failed to auto-start ComfyUI: {e}")
                return False
        else:
            logger.info("ComfyUI process is starting up. Waiting for HTTP API to become ready...")

        # Wait for ComfyUI HTTP server to become responsive
        start_t = time.time()
        while time.time() - start_t < timeout:
            if self.is_alive():
                logger.info(f"ComfyUI is now alive at {self.base_url}!")
                if on_progress:
                    on_progress(0.05, "ComfyUI initialized successfully.")
                return True
            elapsed = int(time.time() - start_t)
            if on_progress:
                on_progress(0.02 + 0.05 * (elapsed / timeout), f"Waiting for ComfyUI to initialize ({elapsed}s)...")
            time.sleep(2)

        logger.warning(f"ComfyUI auto-start timed out after {timeout}s.")
        return False

    def interrupt(self) -> bool:
        """Interrupt currently executing ComfyUI workflow and clear queue."""
        self._interrupted = True
        success = True
        try:
            r1 = requests.post(f"{self.base_url}/interrupt", timeout=5)
            if r1.status_code != 200:
                success = False
        except Exception as e:
            logger.warning(f"Failed to post /interrupt to ComfyUI: {e}")
            success = False

        try:
            r2 = requests.post(f"{self.base_url}/queue", json={"clear": True}, timeout=5)
            if r2.status_code != 200:
                success = False
        except Exception as e:
            logger.warning(f"Failed to clear ComfyUI queue: {e}")
            success = False

        if self.current_ws:
            try:
                self.current_ws.close()
            except Exception:
                pass

        logger.info(f"ComfyUI interrupt executed (status={success})")
        return success

    def upload_image(self, file_path: str | Path, subfolder: str = "") -> dict[str, Any]:
        """Upload an input/reference image to ComfyUI."""
        file_path = Path(file_path)
        if not file_path.is_file():
            raise FileNotFoundError(f"Image not found: {file_path}")

        url = f"{self.base_url}/upload/image"
        with open(file_path, "rb") as f:
            files = {"image": (file_path.name, f, "image/png")}
            data = {"subfolder": subfolder, "overwrite": "true"}
            response = requests.post(url, files=files, data=data, timeout=30)
            response.raise_for_status()
            return response.json()

    def upload_audio(self, file_path: str | Path, subfolder: str = "") -> dict[str, Any]:
        """Upload an input/reference audio to ComfyUI."""
        file_path = Path(file_path)
        if not file_path.is_file():
            raise FileNotFoundError(f"Audio not found: {file_path}")

        url = f"{self.base_url}/upload/image"
        with open(file_path, "rb") as f:
            suffix = file_path.suffix.lower()
            mime = "audio/wav" if suffix == ".wav" else ("audio/mpeg" if suffix in (".mp3", ".mpga") else "application/octet-stream")
            files = {"image": (file_path.name, f, mime)}
            data = {"subfolder": subfolder, "overwrite": "true"}
            response = requests.post(url, files=files, data=data, timeout=30)
            response.raise_for_status()
            return response.json()

    DEFAULT_NEGATIVE_PROMPT = (
        "morphing, deformed limbs, extra hands, missing fingers, floating limbs, "
        "body mutation, duplicate heads, disjointed scene cuts, camera jump, flickering, "
        "distorted eyes, plastic skin, 3D CGI look, blurry, watermark, subtitles, text"
    )

    def _build_workflow(
        self,
        prompt: str,
        negative_prompt: str | None = None,
        duration_s: float = 4.0,
        fps: int = 16,
        width: int | None = None,
        height: int | None = None,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
        seed: int = -1,
        ref_image_name: str | None = None,
        end_image_name: str | None = None,
        ref_image_name_2: str | None = None,
        ref_audio_name: str | None = None,
        template_name: str | None = None
    ) -> dict[str, Any]:
        """Build or adapt a ComfyUI workflow for PIKA H3 (MiniMax H3), supporting R2V, T2V, and FL2V product demo."""
        if not negative_prompt:
            negative_prompt = self.DEFAULT_NEGATIVE_PROMPT

        # Resolve width and height if not provided
        if width is None or height is None:
            res_dict = {
                "16:9": {"480p": (832, 480), "720p": (1280, 720), "1080p": (1920, 1088)},
                "9:16": {"480p": (480, 832), "720p": (720, 1280), "1080p": (1088, 1920)},
                "1:1": {"480p": (720, 720), "720p": (960, 960), "1080p": (1440, 1440)},
                "4:3": {"480p": (832, 624), "720p": (1104, 832), "1080p": (1440, 1088)},
                "2.39:1": {"480p": (1152, 480), "720p": (1280, 544), "1080p": (1920, 832)},
            }
            asp_key = aspect_ratio or "16:9"
            pair = res_dict.get(asp_key, res_dict["16:9"]).get(resolution or "720p", (1280, 720))
            width = width or pair[0]
            height = height or pair[1]

        # Check for FL2V product demo requirements
        is_fl2v = bool(end_image_name) or (bool(template_name) and "fl2v" in str(template_name).lower())
        if is_fl2v:
            if not end_image_name and ref_image_name:
                end_image_name = ref_image_name
            elif not ref_image_name and end_image_name:
                ref_image_name = end_image_name

        # Ensure official MiniMax-H3 reference picture alignment declaration is present if referencing an image (in non-FL2V mode)
        if ref_image_name and not is_fl2v and not prompt.startswith("For the target video") and "subject_definitions:" not in prompt:
            prompt = f"For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n{prompt}"

        frames = max(17, int(duration_s * fps))
        if seed < 0:
            seed = random.randint(1, 2**32 - 1)

        # Resolve workflow template via centralized slot resolver (supports PIKA H3 Flex, legacy PIKA H3, & custom profiles)
        if is_fl2v:
            template_file = resolve_workflow_for_slot("fl2v", override=template_name)
        elif template_name:
            # Determine if explicit template_name corresponds to a slot alias or file path
            tpl_low = str(template_name).lower()
            slot_hint = "r2v" if ("r2v" in tpl_low or "ref2v" in tpl_low) else ("i2v" if "i2v" in tpl_low else ("t2v" in tpl_low and "t2v" or ""))
            template_file = resolve_workflow_for_slot(slot_hint, override=template_name)
        elif ref_image_name or ref_audio_name:
            template_file = resolve_workflow_for_slot("r2v")
        else:
            template_file = resolve_workflow_for_slot("t2v")

        if template_file and template_file.is_file():
            try:
                from .workflow_analyzer import load_workflow_profile
                with open(template_file, "r", encoding="utf-8") as f:
                    workflow = json.load(f)
                profile = load_workflow_profile(template_file)
                return self._inject_workflow_params(
                    workflow, prompt, negative_prompt, frames, width, height, seed,
                    ref_image_name, ref_audio_name, duration_s,
                    aspect_ratio=aspect_ratio, resolution=resolution,
                    end_image_name=end_image_name, ref_image_name_2=ref_image_name_2,
                    is_fl2v=is_fl2v,
                    workflow_profile=profile,
                )
            except Exception as e:
                logger.warning(f"Could not use workflow template {template_file}: {e}, falling back to dynamic workflow.")

        # Fallback dynamic workflow for PIKA H3 in ComfyUI
        workflow: dict[str, Any] = {
            "1": {
                "class_type": "MiniMaxH3ModelLoader",
                "inputs": {
                    "model_name": "minimax_h3_t2v.safetensors" if not ref_image_name else "minimax_h3_r2v.safetensors"
                }
            },
            "2": {
                "class_type": "CLIPTextEncode",
                "inputs": {
                    "text": prompt,
                    "clip": ["1", 1]
                }
            },
            "3": {
                "class_type": "CLIPTextEncode",
                "inputs": {
                    "text": negative_prompt,
                    "clip": ["1", 1]
                }
            },
            "4": {
                "class_type": "MiniMaxH3Sampler",
                "inputs": {
                    "model": ["1", 0],
                    "positive": ["2", 0],
                    "negative": ["3", 0],
                    "seed": seed,
                    "steps": 25,
                    "cfg": 6.0,
                    "width": width,
                    "height": height,
                    "frames": frames,
                    "fps": fps
                }
            },
            "5": {
                "class_type": "MiniMaxH3Decode",
                "inputs": {
                    "samples": ["4", 0],
                    "vae": ["1", 2]
                }
            },
            "6": {
                "class_type": "VHS_VideoCombine",
                "inputs": {
                    "images": ["5", 0],
                    "frame_rate": fps,
                    "loop_count": 0,
                    "filename_prefix": "Dreamrunner_Take",
                    "format": "video/h264-mp4"
                }
            }
        }

        if ref_image_name:
            workflow["7"] = {
                "class_type": "LoadImage",
                "inputs": {"image": ref_image_name}
            }
            workflow["4"]["inputs"]["start_image"] = ["7", 0]

        if ref_audio_name:
            workflow["8"] = {
                "class_type": "LoadAudio",
                "inputs": {"audio": ref_audio_name}
            }
            workflow["6"]["inputs"]["audio"] = ["8", 0]

        return workflow

    @staticmethod
    def _map_aspect_ratio(aspect: str | None) -> str:
        valid_map = {
            "16:9": "16:9 (Widescreen)",
            "9:16": "9:16 (Portrait Widescreen)",
            "1:1": "1:1 (Square)",
            "4:3": "4:3 (Standard)",
            "3:4": "3:4 (Portrait Standard)",
            "2.39:1": "21:9 (Ultrawide)",
            "21:9": "21:9 (Ultrawide)",
            "3:2": "3:2 (Photo)",
            "2:3": "2:3 (Portrait Photo)",
        }
        if not aspect:
            return "16:9 (Widescreen)"
        s = str(aspect).strip()
        if s in valid_map.values():
            return s
        return valid_map.get(s, "16:9 (Widescreen)")

    def _inject_workflow_params(
        self,
        workflow: dict[str, Any],
        prompt: str,
        negative_prompt: str,
        frames: int,
        width: int,
        height: int,
        seed: int,
        ref_image_name: str | None,
        ref_audio_name: str | None = None,
        duration_s: float = 4.0,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
        end_image_name: str | None = None,
        ref_image_name_2: str | None = None,
        is_fl2v: bool = False,
        workflow_profile: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Inject runtime prompt parameters into template nodes (honoring any workflow mapping profile)."""
        wf = copy.deepcopy(workflow)
        clamped_dur = max(4.0, min(float(duration_s), 10.0))

        # 0. Apply explicit mapped bindings from workflow profile first (if present)
        mapped_inputs = (workflow_profile or {}).get("inputs") or {}
        mapped_nodes: set[tuple[str, str]] = set()
        mapped_slots: set[str] = set()
        value_for_slot = {
            "positive_prompt": prompt,
            "negative_prompt": negative_prompt,
            "seed": seed,
            "duration_s": clamped_dur,
            "frames": frames,
            "width": width,
            "height": height,
            "aspect_ratio": self._map_aspect_ratio(aspect_ratio) if aspect_ratio else None,
            "first_frame": ref_image_name,
            "last_frame": end_image_name or (ref_image_name if is_fl2v else None),
            "ref_image_1": ref_image_name,
            "ref_image_2": ref_image_name_2,
            "ref_audio": ref_audio_name,
        }
        for slot_key, binding in mapped_inputs.items():
            if not isinstance(binding, dict):
                continue
            nid = str(binding.get("node_id", ""))
            field = str(binding.get("field", ""))
            val = value_for_slot.get(slot_key)
            if nid in wf and field and val is not None:
                wf[nid].setdefault("inputs", {})[field] = val
                mapped_nodes.add((nid, field))
                mapped_slots.add(slot_key)

        for node_id, node in wf.items():
            inputs = node.get("inputs", {})
            class_type = node.get("class_type", "")

            # Text prompt nodes
            if class_type == "PrimitiveStringMultiline" and "value" in inputs:
                if (node_id, "value") not in mapped_nodes and "positive_prompt" not in mapped_slots:
                    inputs["value"] = prompt
            elif "prompt" in inputs and isinstance(inputs["prompt"], str):
                if (node_id, "prompt") not in mapped_nodes and "positive_prompt" not in mapped_slots:
                    inputs["prompt"] = prompt
            elif "text" in inputs and class_type in ("CLIPTextEncode", "MiniMaxH3Prompt", "ShowText|pysssss"):
                if (node_id, "text") not in mapped_nodes:
                    # Distinguish positive from negative if possible
                    if "negative" in str(inputs.get("text", "")).lower() or node_id in ("3", "neg", "negative"):
                        if "negative_prompt" not in mapped_slots:
                            inputs["text"] = negative_prompt
                    elif "positive_prompt" not in mapped_slots:
                        inputs["text"] = prompt

            # Sampler & Duration parameters
            if class_type == "PrimitiveFloat" and "value" in inputs:
                if (node_id, "value") not in mapped_nodes and "duration_s" not in mapped_slots:
                    # Strictly clamp duration between 4.0s and 10.0s to avoid fragmentation and CUDA memory paging
                    inputs["value"] = clamped_dur

            # ResolutionSelector injection for Aspect Ratio and Megapixels / Resolution
            if class_type == "ResolutionSelector":
                if aspect_ratio and (node_id, "aspect_ratio") not in mapped_nodes:
                    inputs["aspect_ratio"] = self._map_aspect_ratio(aspect_ratio)
                if "megapixels" in inputs and (node_id, "megapixels") not in mapped_nodes:
                    target_mp = config.get("comfyui_megapixels")
                    if target_mp is not None:
                        inputs["megapixels"] = float(target_mp)
                    elif width and height:
                        inputs["megapixels"] = round((width * height) / (1024 * 1024), 3)
                if "multiple" in inputs:
                    # multiple=16 allows exact 720x1280 and 1280x720 without rounding 720 down to 704
                    if resolution == "720p" or width == 720 or height == 720:
                        inputs["multiple"] = 16

            # Avoid math expressions rounding 720 down to 704
            if class_type == "ComfyMathExpression" and inputs.get("expression") == "round(a/32)*32":
                if width == 720 or height == 720:
                    inputs["expression"] = "round(a/16)*16"

            if class_type == "RandomNoise" and "noise_seed" in inputs:
                if (node_id, "noise_seed") not in mapped_nodes and "seed" not in mapped_slots:
                    inputs["noise_seed"] = seed
            if "seed" in inputs and isinstance(inputs["seed"], int):
                if (node_id, "seed") not in mapped_nodes and "seed" not in mapped_slots:
                    inputs["seed"] = seed
            if "frames" in inputs and isinstance(inputs["frames"], int):
                if (node_id, "frames") not in mapped_nodes and "frames" not in mapped_slots:
                    inputs["frames"] = frames
            if "length" in inputs and isinstance(inputs["length"], int):
                if (node_id, "length") not in mapped_nodes and "frames" not in mapped_slots:
                    inputs["length"] = frames
            if "width" in inputs and isinstance(inputs["width"], int):
                if (node_id, "width") not in mapped_nodes and "width" not in mapped_slots:
                    inputs["width"] = width
            if "height" in inputs and isinstance(inputs["height"], int):
                if (node_id, "height") not in mapped_nodes and "height" not in mapped_slots:
                    inputs["height"] = height

            # Reference / Initial Image and Dual Boundary (FL2V) / Multi-Subject Injection
            if class_type in ("LoadImage", "LoadImageMask") and (node_id, "image") not in mapped_nodes:
                title = str(node.get("_meta", {}).get("title", "")).lower()
                effective_end = end_image_name or (ref_image_name if is_fl2v else None)
                if effective_end and ("last" in title or "end" in title or node_id in ("147", "last_frame")):
                    inputs["image"] = effective_end
                elif ref_image_name_2 and ("picture 2" in title or "subject 2" in title or "second" in title):
                    inputs["image"] = ref_image_name_2
                elif ref_image_name and ("first" in title or "picture 1" in title or "start" in title or node_id in ("148", "first_frame")):
                    inputs["image"] = ref_image_name
                elif ref_image_name and not ("last" in title or "end" in title or node_id in ("147", "last_frame")):
                    inputs["image"] = ref_image_name

        # If I2V workflow is used without an explicit end frame, detach stale last_frame (Node 147)
        if not is_fl2v and not end_image_name:
            orphaned_last: list[str] = []
            for node in wf.values():
                if node.get("class_type") == "MiniMaxH3ImageToVideo":
                    last_link = node.get("inputs", {}).pop("last_frame", None)
                    if isinstance(last_link, list) and last_link and str(last_link[0]) in wf:
                        orphaned_last.append(str(last_link[0]))
            for nid in orphaned_last:
                wf.pop(nid, None)

        # Dynamic Multi-Subject / Dual Reference Image Wiring for MiniMaxH3ReferenceToVideo
        r2v_node_id = next((nid for nid, n in wf.items() if n.get("class_type") == "MiniMaxH3ReferenceToVideo"), None)
        if r2v_node_id:
            r2v_inputs = wf[r2v_node_id].setdefault("inputs", {})
            if ref_image_name:
                # Ensure slot 0 is properly wired to a LoadImage node
                ref0_link = r2v_inputs.get("ref_images.ref_image_0")
                if ref0_link and isinstance(ref0_link, list) and ref0_link[0] in wf:
                    wf[ref0_link[0]]["inputs"]["image"] = ref_image_name
                else:
                    load0_nid = next((nid for nid, n in wf.items() if n.get("class_type") == "LoadImage" and n.get("inputs", {}).get("image") == ref_image_name), None)
                    if not load0_nid:
                        max_id = max([int(k) for k in wf.keys() if k.isdigit()] or [150])
                        load0_nid = str(max_id + 1)
                        wf[load0_nid] = {
                            "class_type": "LoadImage",
                            "inputs": {"image": ref_image_name},
                            "_meta": {"title": "LoadImage (Picture 1 — Subject 1)"}
                        }
                    r2v_inputs["ref_images.ref_image_0"] = [load0_nid, 0]

            if ref_image_name_2:
                # Dynamically wire slot 1 for Subject 2 (<Picture 2>)
                ref1_link = r2v_inputs.get("ref_images.ref_image_1")
                if ref1_link and isinstance(ref1_link, list) and ref1_link[0] in wf:
                    wf[ref1_link[0]]["inputs"]["image"] = ref_image_name_2
                else:
                    max_id = max([int(k) for k in wf.keys() if k.isdigit()] or [200])
                    ref1_nid = str(max_id + 1)
                    wf[ref1_nid] = {
                        "class_type": "LoadImage",
                        "inputs": {"image": ref_image_name_2},
                        "_meta": {"title": "LoadImage (Picture 2 — Subject 2)"}
                    }
                    r2v_inputs["ref_images.ref_image_1"] = [ref1_nid, 0]
            else:
                # Clean up slot 1 if only single reference image
                ref1_link = r2v_inputs.pop("ref_images.ref_image_1", None)
                if ref1_link and isinstance(ref1_link, list) and ref1_link[0] in wf:
                    del wf[ref1_link[0]]

        # If no reference image is provided and no FL2V, detach ref_image slots and remove orphaned LoadImage nodes
        if not ref_image_name and not end_image_name:
            for node in wf.values():
                if node.get("class_type") == "MiniMaxH3ReferenceToVideo":
                    node.get("inputs", {}).pop("ref_images.ref_image_0", None)
                    node.get("inputs", {}).pop("ref_images.ref_image_1", None)
            orphaned = [
                nid for nid, n in wf.items()
                if n.get("class_type") in ("LoadImage", "LoadImageMask")
            ]
            for nid in orphaned:
                del wf[nid]

        # Handle reference / guide audio for lip sync and video soundtrack muxing
        guide_node_id = next((nid for nid, n in wf.items() if n.get("class_type") == "MiniMaxH3AddGuide"), None)
        r2v_node_id = next((nid for nid, n in wf.items() if n.get("class_type") == "MiniMaxH3ReferenceToVideo"), None)
        audio_decode_node_id = next((nid for nid, n in wf.items() if n.get("class_type") == "VAEDecodeAudio"), None)

        if not ref_audio_name:
            # If no audio is provided, bypass MiniMaxH3AddGuide and clean up audio nodes
            if guide_node_id and r2v_node_id:
                # Rewire any consumers of AddGuide back to direct R2V conditioning
                for nid, node in wf.items():
                    if nid != guide_node_id:
                        for k, v in list(node.get("inputs", {}).items()):
                            if v == [guide_node_id, 0]:
                                node["inputs"][k] = [r2v_node_id, 0]
                del wf[guide_node_id]

            if r2v_node_id:
                wf[r2v_node_id].get("inputs", {}).pop("ref_audios.ref_audio_0", None)

            orphaned_audio = [
                nid for nid, n in wf.items()
                if n.get("class_type") == "LoadAudio"
            ]
            for nid in orphaned_audio:
                del wf[nid]

            # Revert video combiner audio input to decoded audio if available
            for node in wf.values():
                if node.get("class_type") in ("CreateVideo", "VHS_VideoCombine"):
                    if audio_decode_node_id:
                        node["inputs"]["audio"] = [audio_decode_node_id, 0]
                    else:
                        node.get("inputs", {}).pop("audio", None)
        else:
            # Sliced driving soundtrack provided: anchor via MiniMaxH3AddGuide for timeline-accurate lip sync
            audio_node_id = next((nid for nid, n in wf.items() if n.get("class_type") == "LoadAudio"), None)
            if audio_node_id:
                wf[audio_node_id]["inputs"]["audio"] = ref_audio_name
            else:
                max_id = max([int(k) for k in wf.keys() if k.isdigit()] or [100])
                audio_node_id = str(max_id + 1)
                wf[audio_node_id] = {
                    "class_type": "LoadAudio",
                    "inputs": {"audio": ref_audio_name}
                }

            if r2v_node_id:
                # In MiniMax H3, driving soundtrack must be anchored via MiniMaxH3AddGuide (keyframes/audio_latent),
                # NOT as ref_audios (which only acts as a static timbre prefix before the timeline).
                wf[r2v_node_id].get("inputs", {}).pop("ref_audios.ref_audio_0", None)
                audio_vae_input = wf[r2v_node_id].get("inputs", {}).get("audio_vae", ["120", 0])

                if not guide_node_id:
                    max_id = max([int(k) for k in wf.keys() if k.isdigit()] or [100])
                    guide_node_id = str(max_id + 1)
                    wf[guide_node_id] = {
                        "class_type": "MiniMaxH3AddGuide",
                        "_meta": {"title": "Add Audio Guide for Lip Sync"},
                        "inputs": {
                            "positive": [r2v_node_id, 0],
                            "latent": [r2v_node_id, 1],
                            "audio_vae": audio_vae_input,
                            "audio": [audio_node_id, 0],
                            "frame_idx": 0
                        }
                    }
                    # Rewire conditioning consumers (e.g. BasicGuider) from R2V output to AddGuide output
                    for nid, node in wf.items():
                        if nid != guide_node_id:
                            for k, v in list(node.get("inputs", {}).items()):
                                if v == [r2v_node_id, 0]:
                                    node["inputs"][k] = [guide_node_id, 0]
                else:
                    wf[guide_node_id]["inputs"]["audio"] = [audio_node_id, 0]
                    wf[guide_node_id]["inputs"]["positive"] = [r2v_node_id, 0]
                    wf[guide_node_id]["inputs"]["latent"] = [r2v_node_id, 1]
                    wf[guide_node_id]["inputs"]["frame_idx"] = 0
                    if audio_vae_input:
                        wf[guide_node_id]["inputs"]["audio_vae"] = audio_vae_input

            for node in wf.values():
                if node.get("class_type") in ("CreateVideo", "VHS_VideoCombine"):
                    node["inputs"]["audio"] = [audio_node_id, 0]

        return wf

    def render_shot(
        self,
        prompt: str,
        negative_prompt: str = "",
        duration_s: float = 4.0,
        width: int | None = None,
        height: int | None = None,
        aspect_ratio: str | None = None,
        resolution: str | None = None,
        fps: int = 16,
        seed: int = -1,
        ref_image_path: str | Path | None = None,
        end_image_path: str | Path | None = None,
        ref_image_path_2: str | Path | None = None,
        ref_audio_path: str | Path | None = None,
        template_name: str | None = None,
        output_dir: str | Path | None = None,
        on_progress: Callable[[float, str], None] | None = None,
        brief_style: str = "",
        kind: str = "short_film",
    ) -> dict[str, Any]:
        """Render a shot using ComfyUI."""
        # Pipeline-Level Invariants:
        # 1. Duration strictly clamped between 4.0s and 10.0s (never under 4.0s, never over 10.0s)
        duration_s = max(4.0, min(float(duration_s), 10.0))

        # 2. Invariant Visual Medium and Style Lock (prevents realworld vs animatic style drift
        # while honoring explicit animation/anime styles and pre-locked prompts)
        try:
            from .prompt_compiler import prompt_compiler
            prompt = prompt_compiler.enforce_unified_style(
                prompt,
                brief_style=brief_style,
                kind=kind,
            )
        except Exception:
            pass
        if not self.is_alive():
            if not self.ensure_started(on_progress=on_progress):
                raise RuntimeError(
                    f"ComfyUI is not reachable at {self.base_url}. "
                    "Please make sure ComfyUI is running on your machine."
                )

        output_dir = Path(output_dir or "./media/takes")
        output_dir.mkdir(parents=True, exist_ok=True)

        # In FL2V mode, if only one boundary frame is provided, duplicate it for the other boundary
        is_fl2v = bool(end_image_path) or (bool(template_name) and "fl2v" in str(template_name).lower())
        if is_fl2v:
            if not end_image_path and ref_image_path:
                end_image_path = ref_image_path
            elif not ref_image_path and end_image_path:
                ref_image_path = end_image_path

        ref_image_name = None
        if ref_image_path and Path(ref_image_path).is_file():
            if on_progress:
                on_progress(0.04, "Uploading reference image to ComfyUI...")
            ref_image_name = self.upload_image(ref_image_path).get("name")

        end_image_name = None
        if end_image_path and Path(end_image_path).is_file():
            if on_progress:
                on_progress(0.05, "Uploading end frame (Picture 2) to ComfyUI...")
            end_image_name = self.upload_image(end_image_path).get("name")

        ref_image_name_2 = None
        if ref_image_path_2 and Path(ref_image_path_2).is_file():
            if on_progress:
                on_progress(0.06, "Uploading second reference image (<Picture 2>) to ComfyUI...")
            ref_image_name_2 = self.upload_image(ref_image_path_2).get("name")

        ref_audio_name = None
        if ref_audio_path and Path(ref_audio_path).is_file():
            if on_progress:
                on_progress(0.07, "Uploading reference audio to ComfyUI...")
            ref_audio_name = self.upload_audio(ref_audio_path).get("name")

        workflow = self._build_workflow(
            prompt=prompt,
            negative_prompt=negative_prompt,
            duration_s=duration_s,
            fps=fps,
            width=width,
            height=height,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            seed=seed,
            ref_image_name=ref_image_name,
            end_image_name=end_image_name,
            ref_image_name_2=ref_image_name_2,
            ref_audio_name=ref_audio_name,
            template_name=template_name,
        )

        prompt_id, target_file_info, file_content = self._execute_workflow(
            workflow=workflow,
            output_keys=("videos", "video", "gifs", "images"),
            max_job_timeout=3600,
            label="ComfyUI",
            on_progress=on_progress,
        )
        fn = target_file_info.get("filename", "take.mp4")
        save_path = output_dir / f"take_{uuid.uuid4().hex[:8]}_{fn}"
        save_path.write_bytes(file_content)

        if on_progress:
            on_progress(1.0, "Take saved successfully")

        return {
            "path": save_path,
            "filename": save_path.name,
            "prompt_id": prompt_id,
        }

    def _execute_workflow(
        self,
        workflow: dict[str, Any],
        output_keys: tuple[str, ...],
        max_job_timeout: int = 3600,
        label: str = "ComfyUI",
        on_progress: Callable[[float, str], None] | None = None,
    ) -> tuple[str, dict[str, Any], bytes]:
        """Submit a workflow prompt to ComfyUI, wait via WebSocket/HTTP polling, and download output bytes."""
        if not self.is_alive():
            if not self.ensure_started(on_progress=on_progress):
                raise RuntimeError(
                    f"ComfyUI is not reachable at {self.base_url}. "
                    "Please make sure ComfyUI is running on your machine."
                )

        self._interrupted = False
        self.current_prompt_id = None
        client_id = str(uuid.uuid4())
        payload = {"prompt": workflow, "client_id": client_id}

        if on_progress:
            on_progress(0.1, f"Submitting task to {label}...")

        submit_resp = requests.post(f"{self.base_url}/prompt", json=payload, timeout=10)
        submit_resp.raise_for_status()
        prompt_data = submit_resp.json()
        prompt_id = prompt_data.get("prompt_id")
        if not prompt_id:
            raise RuntimeError(f"ComfyUI rejected prompt: {prompt_data}")
        self.current_prompt_id = prompt_id

        if self._interrupted:
            raise InterruptedError(f"{label} render interrupted before execution.")

        ws_url = f"{self.base_url.replace('http://', 'ws://').replace('https://', 'wss://')}/ws?clientId={client_id}"

        def _is_job_active() -> bool:
            try:
                q_resp = requests.get(f"{self.base_url}/queue", timeout=5)
                if q_resp.status_code == 200:
                    q_data = q_resp.json()
                    in_running = any(item[1] == prompt_id for item in q_data.get("queue_running", []))
                    in_pending = any(item[1] == prompt_id for item in q_data.get("queue_pending", []))
                    return in_running or in_pending
            except Exception:
                pass
            return False

        def _get_history_data() -> dict[str, Any] | None:
            try:
                h_resp = requests.get(f"{self.base_url}/history/{prompt_id}", timeout=5)
                if h_resp.status_code == 200:
                    d = h_resp.json().get(prompt_id)
                    if d:
                        return d
            except Exception:
                pass
            return None

        history_data = None
        start_time = time.time()

        try:
            self.current_ws = websocket.create_connection(ws_url, timeout=15)
        except Exception as e:
            logger.warning(f"Could not open initial WebSocket to ComfyUI ({e}), falling back to HTTP queue polling.")

        try:
            while time.time() - start_time < max_job_timeout:
                if self._interrupted:
                    raise InterruptedError(f"{label} execution interrupted by user.")

                history_data = _get_history_data()
                if history_data:
                    break

                if self.current_ws:
                    try:
                        out = self.current_ws.recv()
                        if isinstance(out, str):
                            message = json.loads(out)
                            msg_type = message.get("type")
                            data = message.get("data", {})

                            if msg_type == "status":
                                queue_remaining = data.get("status", {}).get("exec_info", {}).get("queue_remaining", 0)
                                if on_progress:
                                    on_progress(0.15, f"Queued in {label} ({queue_remaining} jobs ahead)")
                            elif msg_type == "progress":
                                val = data.get("value", 0)
                                max_val = data.get("max", 1)
                                progress_pct = 0.2 + 0.7 * (val / max(max_val, 1))
                                if on_progress:
                                    on_progress(progress_pct, f"Diffusion step: {val}/{max_val}")
                            elif msg_type == "executing":
                                if data.get("node") is None and data.get("prompt_id") == prompt_id:
                                    time.sleep(1)
                                    history_data = _get_history_data()
                                    break
                            elif msg_type == "execution_interrupted":
                                self._interrupted = True
                                raise InterruptedError(f"{label} execution was interrupted.")
                            elif msg_type == "execution_error":
                                err_msg = data.get("exception_message", "Unknown ComfyUI error")
                                raise RuntimeError(f"{label} Execution Error: {err_msg}")

                    except websocket.WebSocketTimeoutException:
                        if _is_job_active():
                            if on_progress:
                                on_progress(0.2, f"Rendering in {label} GPU queue...")
                            continue
                        time.sleep(2)
                        history_data = _get_history_data()
                        if history_data:
                            break
                        if _is_job_active():
                            continue
                        time.sleep(3)
                        history_data = _get_history_data()
                        if history_data:
                            break
                        raise RuntimeError(f"{label} prompt finished without output.")

                    except Exception as ws_err:
                        logger.warning(f"WebSocket read error: {ws_err}. Reconnecting...")
                        try:
                            self.current_ws.close()
                        except Exception:
                            pass
                        self.current_ws = None
                        time.sleep(2)
                        if _is_job_active():
                            try:
                                self.current_ws = websocket.create_connection(ws_url, timeout=15)
                            except Exception:
                                pass
                            continue
                        history_data = _get_history_data()
                        if history_data:
                            break
                        raise
                else:
                    if _is_job_active():
                        if on_progress:
                            on_progress(0.2, f"Rendering in {label} GPU queue...")
                        time.sleep(5)
                        try:
                            self.current_ws = websocket.create_connection(ws_url, timeout=15)
                        except Exception:
                            pass
                        continue
                    time.sleep(2)
                    history_data = _get_history_data()
                    if history_data:
                        break
                    time.sleep(3)
                    history_data = _get_history_data()
                    if history_data:
                        break
                    raise RuntimeError(f"{label} job ended unexpectedly without output.")
        finally:
            if self.current_ws:
                try:
                    self.current_ws.close()
                except Exception:
                    pass
                self.current_ws = None

        if self._interrupted:
            raise InterruptedError(f"{label} execution interrupted by user.")

        if not history_data:
            history_data = _get_history_data() or {}

        if history_data.get("status", {}).get("status_str") == "interrupted":
            raise InterruptedError(f"{label} execution was interrupted.")

        outputs = history_data.get("outputs", {})
        target_file_info = None
        for node_out in outputs.values():
            for key in output_keys:
                if key in node_out and node_out[key]:
                    val = node_out[key]
                    target_file_info = val[0] if isinstance(val, list) else val
                    break
            if target_file_info:
                break

        if not target_file_info:
            if self._interrupted:
                raise InterruptedError(f"{label} execution interrupted by user.")
            raise RuntimeError(f"{label} completed but produced no output media in history: {history_data}")

        fn = target_file_info.get("filename", "")
        subfolder = target_file_info.get("subfolder", "")
        file_type = target_file_info.get("type", "output")
        view_url = (
            f"{self.base_url}/view?filename={urllib.parse.quote(fn)}"
            f"&subfolder={urllib.parse.quote(subfolder)}&type={file_type}"
        )
        file_resp = requests.get(view_url, timeout=60)
        file_resp.raise_for_status()
        return prompt_id, target_file_info, file_resp.content

    def render_audio(
        self,
        workflow: dict[str, Any],
        output_path: str | Path,
        on_progress: Callable[[float, str], None] | None = None
    ) -> dict[str, Any]:
        """Execute an audio generation workflow in ComfyUI (e.g. ACE-Step 1.5)."""
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        prompt_id, target_file_info, file_content = self._execute_workflow(
            workflow=workflow,
            output_keys=("audio", "sounds", "videos", "video", "images"),
            max_job_timeout=1800,
            label="ACE-Step",
            on_progress=on_progress,
        )

        fn = target_file_info.get("filename", "")
        src_suffix = Path(fn).suffix.lower()
        dst_suffix = output_path.suffix.lower()

        if src_suffix and dst_suffix and src_suffix != dst_suffix:
            temp_file = output_path.with_suffix(src_suffix)
            temp_file.write_bytes(file_content)
            try:
                from .media import ffmpeg
                import subprocess
                codec = ["-c:a", "pcm_s16le"] if dst_suffix == ".wav" else ["-c:a", "libmp3lame", "-q:a", "0"]
                subprocess.run(
                    [ffmpeg(), "-y", "-v", "error", "-i", str(temp_file), *codec, str(output_path)],
                    check=True,
                    timeout=30
                )
            except Exception as conv_err:
                logger.warning(f"Audio conversion failed ({conv_err}), falling back to direct write.")
                output_path.write_bytes(file_content)
            finally:
                if temp_file.is_file() and temp_file != output_path:
                    try:
                        temp_file.unlink()
                    except Exception:
                        pass
        else:
            output_path.write_bytes(file_content)

        if on_progress:
            on_progress(1.0, "ACE-Step score saved successfully")

        return {
            "path": str(output_path),
            "filename": output_path.name,
            "prompt_id": prompt_id
        }


def _find_comfyui_python(base_dir: Path) -> str | None:
    """Locate a virtual/embedded Python executable near a ComfyUI directory."""
    roots = [base_dir, base_dir.parent]
    rel_bins = (
        ("python_embeded/python.exe", "python_embedded/python.exe", ".venv/Scripts/python.exe", "venv/Scripts/python.exe")
        if os.name == "nt"
        else (".venv/bin/python", "venv/bin/python", "python_embeded/bin/python")
    )
    for root in roots:
        for rel in rel_bins:
            cand = root / rel
            if cand.is_file():
                return str(cand)
    return None


def _score_startup_candidate(path: Path) -> tuple[int, str]:
    """Score discovered ComfyUI launcher files (lower tuple = higher priority)."""
    name = path.name.lower()
    if os.name == "nt":
        win_priority = {
            "run_nvidia_gpu.bat": 0,
            "run_nvidia_gpu_fast_fp16_accumulation.bat": 1,
            "run_amd_gpu.bat": 2,
            "run_intel_gpu.bat": 3,
            "run_cpu.bat": 4,
            "start_comfyui.bat": 5,
            "run.bat": 6,
            "start.bat": 7,
            "launch.bat": 8,
        }
        if name in win_priority:
            return (win_priority[name], str(path))
        if path.suffix.lower() in (".bat", ".cmd"):
            return (15 if "comfy" in name or "gpu" in name or "run" in name else 25, str(path))
        if name == "main.py":
            return (40, str(path))
        return (50, str(path))

    nix_priority = {
        "run_nvidia_gpu.sh": 0,
        "run_gpu.sh": 1,
        "start_comfyui.sh": 2,
        "run.sh": 3,
        "start.sh": 4,
        "launch.sh": 5,
    }
    if name in nix_priority:
        return (nix_priority[name], str(path))
    if path.suffix.lower() == ".sh":
        return (15, str(path))
    if name == "main.py":
        return (40, str(path))
    return (50, str(path))


def discover_comfyui_startup(folder_path: str | Path) -> dict[str, Any]:
    """Search a user-selected folder (and adjacent portable layout) for the ComfyUI startup file."""
    raw = str(folder_path or "").strip().strip('"').strip("'")
    if not raw:
        return {"found": False, "error": "Please enter or select a ComfyUI folder path.", "candidates": []}

    root = Path(raw).expanduser()
    if not root.exists():
        return {"found": False, "error": f"Folder not found: {root}", "candidates": []}
    if root.is_file():
        root = root.parent
    root = root.resolve()

    search_dirs: list[Path] = [root]
    # Portable distributions often place run_*.bat in parent when user picks the inner ComfyUI/ directory
    if root.name.lower() == "comfyui" and root.parent != root:
        search_dirs.append(root.parent)
    # Also inspect up to 2 levels down (skipping heavy/cache directories)
    skip_dirs = {".git", ".venv", "venv", "python_embeded", "python_embedded", "models", "output", "input", "temp", "__pycache__", "node_modules", "custom_nodes"}
    for child in sorted(root.iterdir()):
        if child.is_dir() and child.name.lower() not in skip_dirs:
            search_dirs.append(child)
            try:
                for grand in sorted(child.iterdir()):
                    if grand.is_dir() and grand.name.lower() not in skip_dirs:
                        search_dirs.append(grand)
            except PermissionError:
                pass

    seen: set[Path] = set()
    candidates: list[Path] = []
    script_exts = (".bat", ".cmd") if os.name == "nt" else (".sh",)
    launcher_prefixes = ("run", "start", "launch", "comfy")

    for d in search_dirs:
        try:
            entries = sorted(d.iterdir())
        except PermissionError:
            continue
        for item in entries:
            if not item.is_file():
                continue
            low = item.name.lower()
            is_launcher = (
                item.suffix.lower() in script_exts
                and (
                    low.startswith(launcher_prefixes)
                    or "comfy" in low
                    or "gpu" in low
                )
            )
            is_main = low == "main.py" and (
                (d / "comfy").is_dir()
                or (d / "nodes.py").is_file()
                or (d / "execution.py").is_file()
            )
            if is_launcher or is_main:
                # Filter out unrelated helper scripts if .bat/.sh doesn't mention main.py or comfyui (unless standard name)
                if item.suffix.lower() in script_exts and not low.startswith(("run_nvidia", "run_amd", "run_intel", "run_cpu", "start_comfy", "run.sh", "start.sh", "launch.sh")):
                    try:
                        txt = item.read_text(encoding="utf-8", errors="ignore").lower()
                        if "main.py" not in txt and "comfyui" not in txt:
                            continue
                    except Exception:
                        pass
                resolved = item.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    candidates.append(resolved)

    candidates.sort(key=_score_startup_candidate)
    models_dir = next((str(p) for p in (root / "models", root / "ComfyUI" / "models") if p.is_dir()), "")
    py_exe = _find_comfyui_python(root) or ""

    if not candidates:
        return {
            "found": False,
            "comfyui_dir": str(root),
            "startup_script": "",
            "candidates": [],
            "python_exe": py_exe,
            "models_dir": models_dir,
            "error": "No ComfyUI startup script (e.g. run_nvidia_gpu.bat, run.sh, or main.py) found in this folder.",
        }

    best = candidates[0]
    return {
        "found": True,
        "comfyui_dir": str(root),
        "startup_script": str(best),
        "candidates": [str(c) for c in candidates],
        "python_exe": py_exe,
        "models_dir": models_dir,
    }


def pick_comfyui_folder(initial_dir: str = "") -> str | None:
    """Open a native OS directory picker dialog on the local machine."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        selected = filedialog.askdirectory(
            title="Select ComfyUI Folder",
            initialdir=initial_dir if initial_dir and Path(initial_dir).is_dir() else None,
        )
        root.destroy()
        return selected or None
    except Exception as exc:
        if os.name == "nt":
            try:
                import subprocess
                ps = (
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                    "$d.Description = 'Select your ComfyUI folder'; "
                    "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }"
                )
                out = subprocess.check_output(["powershell", "-NoProfile", "-STA", "-Command", ps], text=True, timeout=120)
                return out.strip() or None
            except Exception as ps_exc:
                logger.warning(f"Native folder picker failed: {exc} / {ps_exc}")
        else:
            logger.warning(f"Native folder picker unavailable: {exc}")
        return None


comfyui_client = ComfyUIClient()
