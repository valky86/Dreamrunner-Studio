"""两个入口到 energy 的唯一接缝。

设计约束（来自规范 §18 / §19 与 M0 盘点）：

1. **off 必须零开销**：解析出 off 就直接返回 None，不构造请求、不建目录、不碰入参。
2. **失败隔离**：energy 内部任何异常都只能变成一条结构化记录，不能打断宿主流水线。
3. **shadow 不写生产**：只写 `outdir/energy/shadow/<request_id>/` 下的产物。
4. **active 才改结构**，而且改之前必须先过准入；准入不过就回退成提案。
5. `onepass` 的段结构由 LLM 固定，重构等于重跑 pass2，因此 active 在结构不等价时
   只返回 `PLAN_CHANGE_PROPOSAL`，绝不原地改写。
"""
from __future__ import annotations

import traceback
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from . import adapters, artifacts, profiles
from .adapters import EnergyOutcome, EnergyRequest

Log = Callable[[str], None] | None
# 与 backend/config.py 的 CONFIG_FILE 对齐（仓库根的 config.json）
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config.json"


def mode_for(brief: Mapping[str, Any] | None, *, config_path: str | None = None) -> str:
    """请求级 `brief["energy_mode"]` 优先于 config.json 的 energy.mode；缺省 off。"""
    requested = None
    if isinstance(brief, Mapping):
        value = brief.get("energy_mode")
        requested = str(value) if value else None
    config = profiles.load_config(config_path or DEFAULT_CONFIG_PATH)
    return adapters.resolve_mode(config.mode, requested)


def _noop(_message: str) -> None:
    return None


def _cast_index(cast: Sequence[Any]) -> list[dict[str, Any]]:
    """把 CastSpec / dict 统一成 {name, role, master, description}。"""
    out: list[dict[str, Any]] = []
    for member in cast or ():
        if isinstance(member, Mapping):
            out.append({"name": str(member.get("name") or ""),
                        "role": str(member.get("role") or ""),
                        "master": str(member.get("master") or ""),
                        "description": str(member.get("description") or "")})
        else:
            out.append({"name": str(getattr(member, "name", "") or ""),
                        "role": str(getattr(member, "role", "") or ""),
                        "master": str(getattr(member, "master", "") or ""),
                        "description": str(getattr(member, "description", "") or "")})
    return [item for item in out if item["name"]]


def _write_artifacts(outcome: EnergyOutcome, root: Any, request: EnergyRequest) -> str | None:
    """把一次运行的证据落盘。返回目录（相对不可知，直接返回绝对路径字符串）。"""
    try:
        writer = artifacts.ArtifactWriter(root, request_id=request.request_id,
                                          mode=request.mode)
        prepared = outcome.prepared
        payload: dict[str, Any] = {"request.json": {
            "request_id": request.request_id, "entry": request.entry, "mode": request.mode,
            "brief": request.brief, "profile_id": request.profile_id,
            "shots": [{"index": s.index, "title": s.title, "duration_s": s.duration_s,
                        "template": s.template, "refs": list(s.refs),
                        "cast": list(s.cast), "sub_shots": len(s.sub_shots)}
                       for s in request.shots]}}
        if prepared is not None:
            payload["capabilities.json"] = ([c.to_dict() for c in outcome.plan.capability_profiles]
                                            if outcome.plan else None)
            payload["constraints.json"] = {
                "constraints": [c.to_dict() for c in prepared.constraints]}
            payload["story.json"] = {"beats": [b.to_dict() for b in prepared.story_beats],
                                     "units": [u.to_dict() for u in prepared.plan_units],
                                     "entities": [e.to_dict() for e in prepared.entities],
                                     "assets": [a.to_dict() for a in prepared.assets]}
            payload["targets.json"] = [t.to_dict() for t in prepared.targets]
            payload["candidates.json"] = prepared.candidate_report
            payload["costs.json"] = {"baseline_cost": prepared.baseline_cost,
                                     "selected_cost": outcome.report.get("selected_cost"),
                                     "annotations_missing": outcome.report.get("annotations_missing")}
        payload["solver_result.json"] = outcome.report.get("solver")
        payload["validation.json"] = {
            "render_admission": outcome.report.get("compiled", {}).get("render_admission"),
            "blockers": outcome.report.get("compiled", {}).get("blockers"),
            "assessments": ([a.to_dict() for a in outcome.plan.assessments]
                            if outcome.plan else [])}
        payload["compiled_manifest.json"] = outcome.report.get("compiled")
        payload["plan.json"] = outcome.plan.to_dict() if outcome.plan else None
        payload["recommendations.json"] = outcome.report.get("recommendations")
        payload["report.md"] = artifacts.summarize_report(outcome.report)
        payload["observations.json"] = {"status": outcome.status,
                                        "production_effect": outcome.report.get("production_effect",
                                                                                "blocked"),
                                        "note": "未接入真实生成服务；本文件不记录任何成片观察"}
        writer.write_all({k: v for k, v in payload.items() if v is not None})
        return str(writer.dir)
    except Exception as exc:  # noqa: BLE001  产物失败不影响主流程
        return f"artifact_error: {type(exc).__name__}: {exc}"


def _run(request: EnergyRequest, *, root: Any, log: Log) -> EnergyOutcome:
    say = log or _noop
    try:
        outcome = adapters.run(request, progress=say)
    except Exception as exc:  # noqa: BLE001  失败隔离
        return EnergyOutcome(request.mode, "blocked", {
            "mode": request.mode, "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=6),
            "production_effect": "blocked",
            "note": "energy 内部异常；原链路按未改动继续",
        }, blockers=[f"energy_error:{type(exc).__name__}"])
    directory = _write_artifacts(outcome, root, request)
    if directory:
        outcome.report["artifacts_dir"] = directory
    return outcome


# --------------------------------------------------------------------------- onepass
def run_onepass(brief: Mapping[str, Any], segments: Sequence[Mapping[str, Any]],
                specs: Sequence[Any], outdir: Any, *, mode: str | None = None,
                log: Log = None) -> EnergyOutcome | None:
    """`onepass.run_case()` 的接缝。off 直接返回 None（零开销）。"""
    resolved = mode or mode_for(brief)
    if resolved == "off":
        return None
    say = log or _noop
    try:
        shots = adapters.normalize_onepass_segments(segments)
    except Exception as exc:  # noqa: BLE001
        return EnergyOutcome(resolved, "blocked", {
            "mode": resolved, "error": f"normalize: {type(exc).__name__}: {exc}",
            "production_effect": "blocked"}, blockers=["normalize_failed"])
    request = EnergyRequest(
        request_id=str(brief.get("case") or brief.get("title") or "onepass"),
        entry="onepass", mode=resolved, brief=dict(brief), shots=shots,
        cast=_cast_index(specs), profile_id="neutral",
        allow_experimental=bool(brief.get("energy_allow_experimental")),
        fallback_policy=str(brief.get("energy_fallback") or "stop"))
    outcome = _run(request, root=outdir, log=say)
    say(f"[energy:{resolved}] {outcome.status} / "
        f"{outcome.report.get('business_status', '-')} / "
        f"blockers={outcome.blockers[:3]}")
    if resolved == "active" and outcome.status == "applied":
        return _onepass_active_guard(outcome, segments)
    return outcome


def _onepass_active_guard(outcome: EnergyOutcome, segments: Sequence[Mapping[str, Any]]) -> EnergyOutcome:
    """onepass 的段结构由 pass2 固定：结构不等价时只能提案，不能改写。

    "等价"只指**段数与每段时长**：onepass 的切点（`cuts`）本来就不在 energy 的
    可见镜模型里（它们没有独立文本），所以不能拿切点数去比——那样只要基线带
    切点就永远"不等价"，等于把 active 变成永远不生效。
    """
    plan = outcome.plan
    tps = plan.timebase.ticks_per_second if plan else 1000
    same_shape = bool(plan) and len(plan.generation_segments) == len(segments)
    if same_shape:
        for segment, baseline in zip(plan.generation_segments, segments):
            expected = int(round(float(baseline.get("duration_s") or 0) * tps))
            if abs(segment.duration_ticks - expected) > tps // 100:  # 容差 10ms
                same_shape = False
                break
    if same_shape:
        outcome.report["note"] = ("active：段数与每段时长与基线等价，energy 不改变 "
                                  "onepass 的分段；镜头由同一份计划解释")
        outcome.report["active_effect"] = "no_restructure"
        return outcome
    outcome.status = "blocked"
    outcome.report["note"] = ("active：energy 选出的分段与 pass2 的段结构不等价。"
                              "改写等于重跑 pass2（人物/画布/人脸政策都要重算），"
                              "因此返回 PlanChangeProposal，不原地改写。")
    outcome.report["production_effect"] = "blocked"
    outcome.report["plan_change_proposal"] = {
        "reason": "generation_segment_structure_differs",
        "affected": [f"segments:{len(segments)}->{len(outcome.plan.generation_segments)}"]
                    if outcome.plan else [],
        "options": ["重跑 pass2 并以 energy 计划作为结构约束",
                    "接受基线分段，仅在等价结构内应用 timing"],
        "impact": "段数变化会影响人脸政策、画布与参考图槽位分配"}
    outcome.blockers.append("PLAN_CHANGE_PROPOSAL")
    return outcome


# --------------------------------------------------------------------------- director plus
def run_director_plus(brief: Mapping[str, Any], plan: Mapping[str, Any], *,
                      intent: Any = None, outdir: Any, mode: str | None = None,
                      log: Log = None) -> EnergyOutcome | None:
    """`DirectorPlus.plan()` 的接缝。off 直接返回 None。"""
    if str(brief.get("plan_strategy") or "").strip().lower() == "smooth_energy":
        from ..smooth_pipeline import run_smooth_pipeline
        return run_smooth_pipeline(brief, plan=plan, intent=intent, outdir=outdir, log=log)
    resolved = mode or mode_for(brief)
    if resolved == "off":
        return None
    say = log or _noop
    try:
        shots = adapters.normalize_director_plus_shots(plan.get("shots") or [])
    except Exception as exc:  # noqa: BLE001
        return EnergyOutcome(resolved, "blocked", {
            "mode": resolved, "error": f"normalize: {type(exc).__name__}: {exc}",
            "production_effect": "blocked"}, blockers=["normalize_failed"])
    request = EnergyRequest(
        request_id=str(brief.get("title") or brief.get("case") or "director-plus"),
        entry="director_plus", mode=resolved, brief=dict(brief), shots=shots,
        cast=_cast_index(plan.get("cast") or []), intent=intent,
        profile_id="neutral",
        allow_experimental=bool(brief.get("energy_allow_experimental")),
        fallback_policy=str(brief.get("energy_fallback") or "stop"))
    outcome = _run(request, root=outdir, log=say)
    say(f"[energy:{resolved}] {outcome.status} / "
        f"{outcome.report.get('business_status', '-')} / "
        f"blockers={outcome.blockers[:3]}")
    return outcome
