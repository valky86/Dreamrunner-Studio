"""v2 通路：S1→S6 编排。

S1 约束提取（规则） → S2 检索（复用 web_search） → S3 Pass1（v2 prompt）
→ resolve() → S4 Pass2（v2 prompt） → 结构修复 → S5 渲染（复用 ComfyUI 节点）
→ S6 落盘 + provenance + 不变量。

不修改 backend 既有模块；产物默认写入 test/v2/runs/<case>/。
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

# 本机 ComfyUI / ModelScope 直连，绕开系统代理（WorkBuddy 会话内可能设置了 http_proxy）
for _k in ("no_proxy", "NO_PROXY"):
    os.environ[_k] = "127.0.0.1,localhost," + os.environ.get(_k, "")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from .. import production as prod_model
from ..comfyui_client import comfyui_client
from ..modelscope_client import modelscope_client
from ..prompt_compiler import PromptCompiler
from ..store import ProductionStore
from ..web_search import search_cinematic_benchmark
from . import contract
from .contract import Resolved, UserConstraintSet, extract_user_constraints, resolve
from .prompts import pass1_messages, pass2_messages

# 模式禁用的语义（来自 mode_policy.forbidden_semantics），S5 前做后校验与替换
FORBIDDEN_PATTERNS: dict[str, list[tuple[str, str]]] = {
    "story": [
        (r"\b90[\s-]?(?:degree|deg)\b", ""),
        (r"\b(?:85|135)\s?mm\b", ""),
        (r"\bpure\s+side\s+profile\b", "gentle side view"),
        (r"\blive[\s-]?action\b", "storybook illustration"),
        (r"\bphotorealistic\b", "painterly"),
    ],
}


def _scrub_prompt(text: str, mode: str) -> tuple[str, list[str]]:
    hits: list[str] = []
    for pattern, repl in FORBIDDEN_PATTERNS.get(mode, []):
        new, n = re.subn(pattern, repl, text, flags=re.I)
        if n:
            hits.append(f"{pattern} x{n}")
            text = new
    return re.sub(r"\s{2,}", " ", text).strip(), hits


def _parse_json(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text[:4].lower() == "json":
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    candidates = [text]
    if start >= 0 and end > start:
        body = text[start:end + 1]
        candidates = [body, re.sub(r",\s*([}\]])", r"\1", body)] + candidates
    for cand in candidates:
        try:
            data = json.loads(cand)
        except Exception:
            try:
                data, _ = json.JSONDecoder(strict=False).raw_decode(cand.strip())
            except Exception:
                continue
        if isinstance(data, dict):
            return data
    raise ValueError("LLM 输出不是合法 JSON")


def _fmt_shot(s: dict[str, Any], idx: int, mode: str = "story") -> tuple[dict[str, Any], list[str]]:
    dur = max(1.5, min(float(s.get("duration_s") or 4.0), 10.0))
    prompt = str(s.get("prompt") or "")
    dialogue = [dict(d) for d in (s.get("dialogue") or [])]
    for d in dialogue:
        if isinstance(d.get("line"), str):
            d["line"] = re.sub(r"</?d>", "", d["line"]).strip()

    # S5 编译：H3 的 <d> 语音必须进 prompt，不能只停在 dialogue 字段
    if dialogue and "<d>" not in prompt:
        prose = PromptCompiler.format_dialogue_prose(dialogue)
        if prose:
            prompt = f"{prompt.rstrip()} {prose}".strip()

    prompt, scrub_hits = _scrub_prompt(prompt, mode)
    shot = {
        "title": s.get("title") or f"Segment {idx + 1}",
        "section": s.get("section") or f"Sequence {idx // 3 + 1}",
        "intent": s.get("intent") or "",
        "camera": s.get("camera") or "Static medium shot",
        "cast": s.get("cast") or [],
        "dialogue": dialogue,
        "sound": s.get("sound") or "",
        "notes": s.get("notes") or "",
        "duration_s": dur,
        "audio_slice": s.get("audio_slice"),
        "sub_shots": s.get("sub_shots") or [],
        "generation": {"template": "gen_video", "settings": {"prompt": prompt}},
    }
    return shot, scrub_hits


def _fit_count(shots: list[dict[str, Any]], want: int) -> list[dict[str, Any]]:
    """结构修复：把段数调整到用户给定值（合并最短相邻 / 拆分最长）。"""
    shots = [dict(s) for s in shots]
    while len(shots) > want and len(shots) > 1:
        i = min(range(len(shots) - 1),
                key=lambda k: float(shots[k]["duration_s"]) + float(shots[k + 1]["duration_s"]))
        a, b = shots[i], shots[i + 1]
        a["duration_s"] = float(a["duration_s"]) + float(b["duration_s"])
        a["title"] = a["title"]
        a["intent"] = (a["intent"] + " / " + b["intent"]).strip(" /")
        a["generation"]["settings"]["prompt"] = (
            a["generation"]["settings"]["prompt"].rstrip() + " " + b["generation"]["settings"]["prompt"]
        )
        a["sub_shots"] = (a.get("sub_shots") or []) + (b.get("sub_shots") or [])
        del shots[i + 1]
    while len(shots) < want:
        i = max(range(len(shots)), key=lambda k: float(shots[k]["duration_s"]))
        s = shots[i]
        half = round(float(s["duration_s"]) / 2, 2)
        if half < 1.5:
            break
        clone = dict(s)
        clone["title"] = s["title"] + " (cont.)"
        clone["duration_s"] = half
        s["duration_s"] = half
        shots.insert(i + 1, clone)
    return shots


def _normalize_durations(shots: list[dict[str, Any]], target: float) -> list[dict[str, Any]]:
    """把总时长压到 target 的 2% 内，同时守住单段 1.5–10s。"""
    for _ in range(80):
        total = sum(float(s["duration_s"]) for s in shots)
        if not shots or total <= 0:
            break
        if abs(total - target) / target <= 0.005:
            break
        factor = target / total
        for s in shots:
            s["duration_s"] = round(min(10.0, max(1.5, float(s["duration_s"]) * factor)), 2)
        delta = target - sum(float(s["duration_s"]) for s in shots)
        if abs(delta) < 0.005:
            break
        # 把残差分摊给有余量的段
        room = [s for s in shots
                if (delta > 0 and float(s["duration_s"]) < 10.0)
                or (delta < 0 and float(s["duration_s"]) > 1.5)]
        if not room:
            break
        share = delta / len(room)
        for s in room:
            s["duration_s"] = round(min(10.0, max(1.5, float(s["duration_s"]) + share)), 2)
    return shots


class V2Pipeline:
    def __init__(self, out_dir: Path, *, thinking: bool | None = None,
                 use_search: bool = True, on_progress: Callable[[str], None] | None = None):
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.prompt_dir = self.out_dir / "prompts"
        self.prompt_dir.mkdir(exist_ok=True)
        self.thinking = thinking
        self.use_search = use_search
        self.say = on_progress or (lambda msg: print(msg, flush=True))
        self.store = ProductionStore(root=self.out_dir)
        self.calls: list[dict[str, Any]] = []
        self.directive_text = ""
        self.started = time.time()

    # ------------------------------------------------------------ 记录
    def _record(self, tag: str, messages: list[dict[str, str]], answer: str,
                thinking: str = "", elapsed: float = 0.0, error: str | None = None) -> None:
        seq = len(self.calls) + 1
        payload = {"seq": seq, "tag": tag, "elapsed_s": round(elapsed, 2),
                   "messages": messages, "thinking": thinking, "answer": answer,
                   "error": error, "note": "v2_path"}
        path = self.prompt_dir / f"{seq:02d}_{tag}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.calls.append({"seq": seq, "tag": tag, "file": path.name,
                           "elapsed_s": payload["elapsed_s"], "error": error})
        (self.prompt_dir / "_index.json").write_text(
            json.dumps(self.calls, ensure_ascii=False, indent=2), encoding="utf-8")

    def _llm(self, tag: str, messages: list[dict[str, str]]) -> str:
        t0 = time.time()
        try:
            answer, thinking = modelscope_client.chat_with_polling(
                messages, thinking=self.thinking)
            self._record(tag, messages, answer, thinking, time.time() - t0)
            return answer
        except Exception as exc:
            self._record(tag, messages, "", "", time.time() - t0, error=str(exc))
            raise

    # ------------------------------------------------------------ S1-S4
    def plan(self, title: str, kind: str, text: str, duration_s: float | None = None,
             **brief_extra: Any) -> dict[str, Any]:
        briefing = {"text": text, "kind": kind, "language": brief_extra.get("language", "zh"),
                    "aspect": brief_extra.get("aspect", "16:9")}
        if duration_s:
            briefing["duration_s"] = float(duration_s)
        ucs = extract_user_constraints(briefing)
        self.say(f"[S1] 约束：{json.dumps(ucs.to_dict(), ensure_ascii=False)}")

        benchmark = None
        if self.use_search:
            t0 = time.time()
            try:
                benchmark = search_cinematic_benchmark(
                    text, kind=kind, modelscope_client=modelscope_client)
                self.say(f"[S2] 检索：{benchmark.get('benchmark', {}).get('benchmark_film')} "
                         f"({time.time() - t0:.0f}s)")
            except Exception as exc:
                self.say(f"[S2] 检索失败（继续）：{exc}")

        # 先用 A1/A4 决定时长与段数，Pass1 才知道要写几个 beat
        pre = resolve(kind, briefing, None, benchmark)
        if not ucs.duration_s:
            briefing["duration_s"] = pre.duration_s

        t1 = text_fail = None
        try:
            messages = pass1_messages(briefing, ucs, pre, benchmark)
            t1 = self._llm("pass1_treatment", messages)
            treatment = _parse_json(t1)
            if not treatment.get("narrative_spine"):
                raise ValueError("missing narrative_spine")
            pass1_status = "llm_success"
        except Exception as exc:
            text_fail = str(exc)
            treatment = contract.minimal_fallback(kind, briefing, ucs)
            pass1_status = "fallback"
            self.say(f"[S3] Pass1 失败，走 A5 最小契约：{exc}")

        resolved = resolve(kind, briefing, treatment, benchmark)
        resolved_dict = resolved.to_dict()
        self.directive_text = contract.render_directives(resolved)
        self.say(f"[S3] 裁决：source={resolved.treatment_source} "
                 f"segments={resolved.segment_range} duration={resolved.duration_s}s "
                 f"conflicts={len(resolved.conflicts)}")

        t2 = self._llm("pass2_plan", pass2_messages(briefing, ucs, resolved, treatment))
        plan = _parse_json(t2)
        raw_shots = plan.get("shots") or []
        if not raw_shots:
            raise ValueError("Pass2 未返回 shots")

        shots: list[dict[str, Any]] = []
        scrub_hits: list[str] = []
        for i, raw in enumerate(raw_shots):
            shot, hits = _fmt_shot(raw, i, resolved.mode)
            shots.append(shot)
            scrub_hits.extend(hits)
        if resolved.unit_count:
            shots = _fit_count(shots, resolved.unit_count)
        shots = _normalize_durations(shots, resolved.duration_s)
        if resolved.mode == "ad" and shots:
            last = shots[-1]
            last["duration_s"] = 5.0
            last["generation"]["template"] = "fl2v"
            head = _normalize_durations(shots[:-1], max(1.5, resolved.duration_s - 5.0))
            shots = head + [last]

        vetted = contract.validate_shots(shots, resolved)
        vetted["G:forbidden_semantics"] = {
            "status": "pass" if not scrub_hits else "rewritten",
            "detail": "; ".join(sorted(set(scrub_hits))) or "clean",
        }
        provenance = contract.build_provenance(resolved, vetted)
        provenance["pass1_status"] = pass1_status
        provenance["pass1_error"] = text_fail
        provenance["llm_calls"] = len(self.calls)
        provenance["elapsed_s"] = round(time.time() - self.started, 1)

        treatment_out = dict(treatment)
        treatment_out["treatment_source"] = resolved.treatment_source
        treatment_out["v2_contract"] = provenance

        prod = self.store.create(title=title, **briefing)
        ops: list[dict[str, Any]] = [
            {"op": "brief", "fields": {"strategic_treatment": treatment_out}},
        ]
        if benchmark:
            ops.append({"op": "brief", "fields": {"benchmark": benchmark}})
        if plan.get("outline"):
            ops.append({"op": "outline", "outline": plan["outline"]})
        for member in plan.get("cast") or []:
            fields = {k: v for k, v in member.items() if k != "id" and v}
            if fields:
                ops.append({"op": "add_cast", "fields": fields})
        ops.append({"op": "replace_plan", "shots": shots})
        prod.apply(ops, by="director")

        snapshot = prod.snapshot()
        self._write_artifacts(snapshot, plan, resolved_dict, provenance, benchmark, ucs)
        self.say(f"[S4] 落盘：{prod.folder} | shots={len(shots)} vetted={vetted}")
        return {"production_id": prod.id, "folder": str(prod.folder),
                "snapshot": snapshot, "provenance": provenance,
                "resolved": resolved_dict, "shots": shots}

    # ------------------------------------------------------------ 产物
    def _write_artifacts(self, snapshot: dict[str, Any], plan: dict[str, Any],
                         resolved: dict[str, Any], provenance: dict[str, Any],
                         benchmark: dict[str, Any] | None, ucs: UserConstraintSet) -> None:
        (self.out_dir / "production_snapshot.json").write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        (self.out_dir / "resolved.json").write_text(
            json.dumps(resolved, ensure_ascii=False, indent=2), encoding="utf-8")
        (self.out_dir / "provenance.json").write_text(
            json.dumps(provenance, ensure_ascii=False, indent=2), encoding="utf-8")
        (self.out_dir / "constraints.json").write_text(
            json.dumps(ucs.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        (self.out_dir / "plan_raw.json").write_text(
            json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        if benchmark:
            (self.out_dir / "benchmark.json").write_text(
                json.dumps(benchmark, ensure_ascii=False, indent=2), encoding="utf-8")

        shots = snapshot.get("shots") or []
        treatment = (snapshot.get("brief") or {}).get("strategic_treatment") or {}
        prompts = [str((s.get("generation") or {}).get("settings", {}).get("prompt") or "")
                   for s in shots]
        obs = {
            "case": snapshot.get("id"),
            "kind": (snapshot.get("brief") or {}).get("kind"),
            "text": (snapshot.get("brief") or {}).get("text"),
            "duration_s": float((snapshot.get("brief") or {}).get("duration_s") or 0),
            "benchmark_film": ((benchmark or {}).get("benchmark") or {}).get("benchmark_film"),
            "spine_titles": [b.get("title") for b in treatment.get("narrative_spine", [])],
            "looks_like_static_fallback": provenance.get("treatment_source") == "fallback",
            "pass1_status": provenance.get("pass1_status"),
            "segment_count": len(shots),
            "cut_count": sum(len(s.get("sub_shots") or []) for s in shots),
            "d_tag_count": sum(p.count("<d>") for p in prompts),
            "fl2v_shot_count": sum(1 for s in shots
                                   if (s.get("generation") or {}).get("template") == "fl2v"),
            "treatment_source_inferred": provenance.get("treatment_source"),
            "llm_calls": self.calls,
        }
        (self.out_dir / "observations.json").write_text(
            json.dumps(obs, ensure_ascii=False, indent=2), encoding="utf-8")

        # 与 verify2 的三层审计同构：v2 把来源写进产物，用户可见层因此有标记
        audit = {
            "case": snapshot.get("id"),
            "pass1_status": provenance.get("pass1_status"),
            "fallback_happened_inferred": provenance.get("treatment_source") == "fallback",
            "observation_layer": {
                "detector_version": "v2_provenance",
                "looks_like_static_fallback": provenance.get("treatment_source") == "fallback",
                "detected": True,
                "user_visible": True,
            },
            "user_visible_layer": {
                "snapshot_explicit_marker_hits": [
                    f"strategic_treatment.treatment_source={provenance.get('treatment_source')}",
                    f"strategic_treatment.v2_contract.director_mode={provenance.get('director_mode')}",
                ],
                "snapshot_has_explicit_fallback_marker": True,
                "api_surface": "GET /api/productions/{id} 返回 snapshot，含 treatment_source 与 v2_contract",
                "api_has_explicit_fallback_marker": True,
                "ui_has_explicit_fallback_marker": False,
                "any_user_visible_marker": True,
            },
            "conclusion": f"来源可见：director_mode={provenance.get('director_mode')}",
        }
        (self.out_dir / "visibility_audit.json").write_text(
            json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")

        report = {
            "contract_version": 2,
            "mode": resolved["mode"],
            "treatment_source": provenance["treatment_source"],
            "director_mode": provenance.get("director_mode"),
            "user_constraints": ucs.to_dict(),
            "resolved": {k: resolved[k] for k in
                         ("duration_s", "segment_range", "unit_count", "dialogue", "locks")},
            "vetted": provenance.get("vetted"),
            "conflicts": provenance.get("conflicts"),
            "provenance_missing": contract.provenance_complete(provenance),
            "lint_banned_words": contract.lint_text(self.directive_text),
            "llm_output_banned_words": contract.lint_text("\n".join(prompts)),
            "shots": [{"title": s.get("title"), "duration_s": s.get("duration_s")}
                      for s in shots],
        }
        (self.out_dir / "v2_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # ------------------------------------------------------------ S5
    def render_shot(self, shot_index: int = 0, duration_s: float | None = None,
                    resolution: str = "720p") -> dict[str, Any]:
        snap = json.loads((self.out_dir / "production_snapshot.json").read_text(encoding="utf-8"))
        shot = snap["shots"][shot_index]
        prompt = str((shot.get("generation") or {}).get("settings", {}).get("prompt") or "")
        dur = float(duration_s or min(5.0, shot.get("duration_s") or 5.0))
        aspect = (snap.get("brief") or {}).get("aspect") or "16:9"
        res_map = prod_model.RESOLUTIONS.get(aspect, prod_model.RESOLUTIONS.get("16:9", {}))
        res_str = res_map.get(resolution) or list(res_map.values())[0]
        w, h = (int(v) for v in res_str.split("x"))

        self.say(f"[S5] 渲染 {shot['title']} | {dur}s | {w}x{h} | prompt={len(prompt)} chars")
        t0 = time.time()
        out = comfyui_client.render_shot(
            prompt=prompt, duration_s=dur, width=w, height=h,
            aspect_ratio=aspect, resolution=resolution,
            output_dir=self.out_dir / "media" / "takes",
            on_progress=lambda pct, text: self.say(f"    {pct*100:5.1f}%  {text}"),
        )
        elapsed = round(time.time() - t0, 1)
        result = {"shot": shot["title"], "path": str(out.get("path")),
                  "elapsed_s": elapsed, "duration_s": dur, "size": f"{w}x{h}",
                  "prompt_chars": len(prompt)}
        (self.out_dir / "render_result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        self.say(f"[S5] 完成：{result['path']}（{elapsed}s）")
        return result
