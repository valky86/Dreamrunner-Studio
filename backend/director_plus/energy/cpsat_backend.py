"""CP-SAT 后端：联合选择 / 定时 / 连续生成段 / 模板与参考图 / 原生音轨归属。

本文件实现规范 §11 的完整约束族。OR-Tools 是可选依赖：
- 未安装时 `available()` 返回 False，调用方回退到 exact 后端并如实标注；
- 已安装时锁定版本（见 CP_SAT_LOCKED），全部状态取自该版本的 raw status，
  再由 solver.status_contract 映射成业务状态。
"""
from __future__ import annotations

import time
from typing import Any, Sequence

from .problem import Problem, Variant, advance_state
from .solver import (AudioAssignment, PlacedShot, SegmentPlan, Solution, SolveConfig,
                     SolveOutcome, status_contract)
from .types import SolverResult

BACKEND = "cpsat"
SCOPE = ("冻结候选池 / 固定块顺序 / 硬切 / 单镜不跨段；"
         "CP-SAT 联合选择+定时+打包+模板+绑定+原生音轨")
CP_SAT_LOCKED = "9.15.6755"
CP_SAT_TESTED = ("9.12.4544", "9.13.3600", "9.14.6206", "9.15.6755")
# 持久状态的自动机层：边界状态数超过这个量级就不建模，宁可拒绝也不猜。
STATE_LAYER_LIMIT = 256

_ortools: Any = None
_import_error: str | None = None


def _load() -> Any:
    global _ortools, _import_error
    if _ortools is not None:
        return _ortools
    try:  # pragma: no cover - 取决于环境是否安装
        from ortools.sat.python import cp_model  # noqa: F401
        import ortools.sat  # noqa: F401
        import ortools
        _ortools = {"cp_model": cp_model, "version": getattr(ortools, "__version__", "unknown")}
    except Exception as exc:  # noqa: BLE001
        _import_error = f"{type(exc).__name__}: {exc}"
        _ortools = None
    return _ortools


def available() -> bool:
    return _load() is not None


def unavailable_reason() -> str:
    loaded = _load()
    if loaded is not None:
        return f'ortools {loaded["version"]} 可用'
    return _import_error or "ortools 未安装"


def _is_pure_feasibility(problem: Problem) -> bool:
    if any(v.cost for u in problem.units for v in u.variants):
        return False
    if any(problem.transition_costs.values()):
        return False
    return not any(problem.segment_cost(t.id) for t in problem.templates.values())


def _state_layer(model: Any, problem: Problem, units: Sequence[Any],
                 x: dict[tuple[int, str], Any], cp_model: Any) -> tuple[str, str]:
    """把持久世界状态编码成分层自动机。

    返回 (kind, reason)，kind ∈ ok / infeasible / invalid：
    - 某个块边界没有可达状态 → infeasible（真实无解，不是建模问题）；
    - 边界状态总数超过 STATE_LAYER_LIMIT → invalid（拒绝建模，让 auto 回退 exact）。
    这样 CP-SAT 不会假装满足 requires，也不会因为状态爆炸而悄悄返回错解。
    """
    initial = tuple(sorted(problem.initial_state.items()))
    boundary: list[set[tuple[tuple[str, str], ...]]] = [set() for _ in range(len(units) + 1)]
    boundary[0].add(initial)
    for j, unit in enumerate(units):
        for state in boundary[j]:
            for variant in unit.variants:
                out = advance_state(variant, dict(state))
                if out is not None:
                    boundary[j + 1].add(tuple(sorted(out.items())))
    budget = sum(len(states) for states in boundary)
    if budget > STATE_LAYER_LIMIT:
        return "invalid", f"state_space_too_large:{budget}"
    if any(not states for states in boundary):
        return "infeasible", "no_reachable_persistent_state"

    at: list[dict[tuple[tuple[str, str], ...], Any]] = []
    for j, states in enumerate(boundary):
        ordered = sorted(states)
        if len(ordered) == 1:
            at.append({ordered[0]: 1})
            continue
        variables = {state: model.new_bool_var(f"at_{j}_{i}")
                     for i, state in enumerate(ordered)}
        model.add_exactly_one(list(variables.values()))
        at.append(variables)

    for j, unit in enumerate(units):
        for variant in unit.variants:
            chosen = x[(j, variant.id)]
            for state, indicator in at[j].items():
                out = advance_state(variant, dict(state))
                target = None if out is None else at[j + 1].get(tuple(sorted(out.items())))
                if target is None:
                    model.add(indicator + chosen <= 1)
                else:
                    model.add(target >= indicator + chosen - 1)
    return "ok", ""


def solve(problem: Problem, config: SolveConfig) -> SolveOutcome:
    loaded = _load()
    if loaded is None:  # 理论上前置 available() 已拦住
        raise RuntimeError(unavailable_reason())
    cp_model = loaded["cp_model"]
    version = loaded["version"]
    started = time.monotonic()
    bvars: dict[tuple[int, str, str, str], Any] = {}
    def bvar(g: int, template_id: str, slot_id: str, binding_id: str) -> Any:
        key = (g, template_id, slot_id, binding_id)
        if key not in bvars:
            bvars[key] = model.new_bool_var(f"B_{g}_{template_id}_{slot_id}_{binding_id}")
        return bvars[key]

    units = list(problem.units)
    templates = problem.templates_in_order()
    if not templates:
        return SolveOutcome(
            result=SolverResult(backend=BACKEND, raw_status="MODEL_INVALID",
                                business_status="MODEL_INVALID", objective_value=None,
                                best_objective_bound=None, absolute_gap=None, relative_gap=None,
                                scope=SCOPE, solver_version=version,
                                configuration=config.to_dict()),
            solution=None, diagnostics={"reason": "no_templates"})

    model = cp_model.CpModel()
    total = problem.duration_ticks

    # 音轨硬约束与 exact 后端共用同一份判定：先判掉，不进模型。
    audio_issues = problem.audio_issues()
    if audio_issues:
        return SolveOutcome(
            result=SolverResult(backend=BACKEND, raw_status="INFEASIBLE",
                                business_status="INFEASIBLE_IN_FROZEN_POOL",
                                objective_value=None, best_objective_bound=None,
                                absolute_gap=None, relative_gap=None, scope=SCOPE,
                                solver_version=version,
                                configuration={**config.to_dict(), "audio": audio_issues[:20]}),
            solution=None,
            diagnostics={"reason": "audio_precheck", "issues": audio_issues})

    # --- 候选选择 ---------------------------------------------------------
    x: dict[tuple[int, str], Any] = {}
    unit_duration: dict[int, Any] = {}
    for j, unit in enumerate(units):
        terms = []
        for variant in unit.variants:
            var = model.new_bool_var(f"x_{j}_{variant.id}")
            x[(j, variant.id)] = var
            terms.append(variant.duration_ticks * var)
        model.add_exactly_one([x[(j, v.id)] for v in unit.variants])
        unit_duration[j] = sum(terms) if terms else 0

    # 块起点（线性表达式，不引入额外自由度）
    starts: list[Any] = []
    cursor: Any = 0
    for j in range(len(units)):
        starts.append(cursor)
        cursor = cursor + unit_duration[j]
    model.add(cursor == total)

    # --- 持久世界状态：分层自动机 -----------------------------------------
    # 每个块边界的可能状态先前向传播求出；状态数过多就整例子拒绝（回退 exact），
    # 不靠"事后校验"来发现违反 requires 的组合。
    state_kind, state_reason = _state_layer(model, problem, units, x, cp_model)
    if state_kind == "invalid":
        return _invalid(problem, config, version, state_reason)
    if state_kind == "infeasible":
        return SolveOutcome(
            result=SolverResult(backend=BACKEND, raw_status="INFEASIBLE",
                                business_status="INFEASIBLE_IN_FROZEN_POOL",
                                objective_value=None, best_objective_bound=None,
                                absolute_gap=None, relative_gap=None, scope=SCOPE,
                                solver_version=version, configuration=config.to_dict()),
            solution=None, diagnostics={"reason": state_reason})

    # 相邻候选边
    e: dict[tuple[int, str, str], Any] = {}
    objective_terms: list[Any] = []
    for j, unit in enumerate(units):
        for variant in unit.variants:
            objective_terms.append(variant.cost * x[(j, variant.id)])
    for j in range(len(units) - 1):
        for left in units[j].variants:
            for right in units[j + 1].variants:
                if (left.id, right.id) in problem.forbidden_adjacent:
                    model.add(x[(j, left.id)] + x[(j + 1, right.id)] <= 1)
                    continue
                cost = problem.transition_costs.get((left.id, right.id), 0)
                edge = model.new_bool_var(f"e_{j}_{left.id}_{right.id}")
                model.add(edge <= x[(j, left.id)])
                model.add(edge <= x[(j + 1, right.id)])
                model.add(edge >= x[(j, left.id)] + x[(j + 1, right.id)] - 1)
                e[(j, left.id, right.id)] = edge
                if cost:
                    objective_terms.append(cost * edge)

    # --- 生成段 -----------------------------------------------------------
    max_shots = [max((len(v.shots) for v in unit.variants), default=0) for unit in units]
    n_max = sum(max_shots)
    g_cap = min(problem.max_segments or n_max, n_max)
    if g_cap <= 0:
        return SolveOutcome(
            result=SolverResult(backend=BACKEND, raw_status="MODEL_INVALID",
                                business_status="MODEL_INVALID", objective_value=None,
                                best_objective_bound=None, absolute_gap=None, relative_gap=None,
                                scope=SCOPE, solver_version=version, configuration=config.to_dict()),
            solution=None, diagnostics={"reason": "empty_timeline"})

    z, length, begin, end = {}, {}, {}, {}
    for g in range(g_cap):
        z[g] = model.new_bool_var(f"z_{g}")
        length[g] = model.new_int_var(0, total, f"L_{g}")
        begin[g] = model.new_int_var(0, total, f"A_{g}")
        end[g] = model.new_int_var(0, total, f"B_{g}")
        model.add(end[g] == begin[g] + length[g])
        if g == 0:
            model.add(begin[0] == 0)
        else:
            model.add(begin[g] == end[g - 1])
            model.add(z[g] <= z[g - 1])          # 活动段在尾部连续
    model.add(end[g_cap - 1] == total)
    model.add(length[0] >= 0)
    for g in range(g_cap):
        lo = min(t.minimum_ticks for t in templates)
        hi = max(t.maximum_ticks for t in templates)
        model.add(length[g] >= lo * z[g])
        model.add(length[g] <= hi * z[g])

    # 模板与段
    u: dict[tuple[int, str], Any] = {}
    for g in range(g_cap):
        for template in templates:
            u[(g, template.id)] = model.new_bool_var(f"u_{g}_{template.id}")
        model.add(sum(u[(g, t.id)] for t in templates) == z[g])

    # 潜在镜头 → 段
    potential: list[tuple[int, Variant, Any, int, Any, Any]] = []   # j, variant, shot, offset, start_expr, end_expr
    y: dict[tuple[int, int], Any] = {}
    q_index = 0
    for j, unit in enumerate(units):
        for variant in unit.variants:
            offset = 0
            for shot in variant.shots:
                start_expr = starts[j] + offset
                end_expr = start_expr + shot.duration_ticks
                for g in range(g_cap):
                    var = model.new_bool_var(f"y_{q_index}_{g}")
                    y[(q_index, g)] = var
                    model.add(begin[g] <= start_expr).only_enforce_if(var)
                    model.add(end_expr <= end[g]).only_enforce_if(var)
                    for template in templates:
                        if not shot.template_allowed(template.id):
                            model.add(var + u[(g, template.id)] <= 1)
                model.add(sum(y[(q_index, g)] for g in range(g_cap)) == x[(j, variant.id)])
                potential.append((j, variant, shot, offset, start_expr, end_expr))
                q_index += 1
                offset += shot.duration_ticks

    for g in range(g_cap):
        model.add(sum(y[(q, g)] for q in range(q_index)) >= z[g])
        model.add(sum(y[(q, g)] for q in range(q_index)) <= n_max * z[g])
        # 段内镜头数 > 1 时，模板必须支持内切（否则该模板只能容纳单镜）
        count = sum(y[(q, g)] for q in range(q_index))
        for template in templates:
            if template.internal_cuts.status != "supported":
                model.add(count <= 1).only_enforce_if(u[(g, template.id)])

    # 时长网格 / 模板能力 / 必需槽位
    for g in range(g_cap):
        for template in templates:
            var_u = u[(g, template.id)]
            span = template.maximum_ticks - template.minimum_ticks
            k = model.new_int_var(0, max(0, span // template.step_ticks) + 1, f"k_{g}_{template.id}")
            model.add(length[g] == template.minimum_ticks + template.step_ticks * k).only_enforce_if(var_u)
            if template.allowed_durations_ticks:
                allowed = sorted(set(template.allowed_durations_ticks))
                flags = [model.new_bool_var(f"a_{g}_{template.id}_{i}") for i in range(len(allowed))]
                model.add(sum(flags) <= 1)
                for flag, value in zip(flags, allowed):
                    model.add(length[g] == value).only_enforce_if([flag])
                model.add(sum(flags) >= var_u)
            if template.slots:
                for slot in template.slots:
                    compatible = [b for b in problem.bindings
                                  if problem.bindings[b].role == slot.role
                                  and problem.bindings[b].asset_type in slot.allowed_asset_types]
                    # 每个物理槽最多一项
                    model.add(sum(bvar(g, template.id, slot.id, b) for b in compatible) <= var_u)
                    if slot.required:
                        model.add(sum(bvar(g, template.id, slot.id, b) for b in compatible) == var_u)

    # 参考绑定：R_gb + B_ghsb
    R: dict[tuple[int, str], Any] = {}
    for g in range(g_cap):
        for binding_id, requirement in problem.bindings.items():
            var = model.new_bool_var(f"R_{g}_{binding_id}")
            R[(g, binding_id)] = var
            carriers = [q for q, (j, variant, shot, *_rest) in enumerate(potential)
                        if binding_id in shot.binding_ids]
            if carriers:
                for q in carriers:
                    model.add(var >= y[(q, g)])
                model.add(var <= sum(y[(q, g)] for q in carriers))
            else:
                model.add(var == 0)
    for g in range(g_cap):
        for binding_id in problem.bindings:
            terms = [bvar(g, template.id, slot.id, binding_id)
                     for template in templates for slot in template.slots
                     if problem.bindings[binding_id].role == slot.role
                     and problem.bindings[binding_id].asset_type in slot.allowed_asset_types]
            model.add(sum(terms) == R[(g, binding_id)])

    # 原生音轨：完整归属一个支持声音的段
    native = [a for a in problem.audio if a.strategy == "native"]
    h: dict[tuple[str, int], Any] = {}
    for span in native:
        containers = []
        for g in range(g_cap):
            var = model.new_bool_var(f"h_{span.id}_{g}")
            h[(span.id, g)] = var
            model.add(var <= z[g])
            model.add(begin[g] <= span.start_ticks).only_enforce_if(var)
            model.add(end[g] >= span.end_ticks).only_enforce_if(var)
            supported = [u[(g, t.id)] for t in templates if t.audio_generation.status == "supported"]
            if supported:
                model.add(var <= sum(supported))
            else:
                model.add(var == 0)
            containers.append(var)
        model.add(sum(containers) == 1)

    # 目标
    for g in range(g_cap):
        for template in templates:
            unit_cost = problem.segment_cost(template.id)
            if unit_cost:
                objective_terms.append(unit_cost * u[(g, template.id)])
    pure = _is_pure_feasibility(problem) or config.pure_feasibility
    if objective_terms and not pure:
        model.minimize(sum(objective_terms))

    # --- 求解 -------------------------------------------------------------
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = float(config.time_limit_s)
    solver.parameters.num_search_workers = int(config.workers)
    solver.parameters.random_seed = int(config.random_seed)
    if config.gap_limit is not None:
        solver.parameters.relative_gap_limit = float(config.gap_limit)
    raw_status = solver.status_name(solver.solve(model))
    wall = round(time.monotonic() - started, 4)

    if raw_status in ("INFEASIBLE",):
        return SolveOutcome(
            result=SolverResult(backend=BACKEND, raw_status=raw_status,
                                business_status="INFEASIBLE_IN_FROZEN_POOL",
                                objective_value=None, best_objective_bound=None,
                                absolute_gap=None, relative_gap=None, scope=SCOPE,
                                solver_version=version,
                                configuration={**config.to_dict(), "wall_time_s": wall,
                                               "g_cap": g_cap}),
            solution=None, diagnostics={"raw_status": raw_status, "wall_time_s": wall})

    if raw_status not in ("OPTIMAL", "FEASIBLE"):
        return SolveOutcome(
            result=SolverResult(backend=BACKEND, raw_status=raw_status,
                                business_status=status_contract(raw_status, False),
                                objective_value=None, best_objective_bound=None,
                                absolute_gap=None, relative_gap=None, scope=SCOPE,
                                solver_version=version,
                                configuration={**config.to_dict(), "wall_time_s": wall}),
            solution=None, diagnostics={"raw_status": raw_status})

    # --- 重建解 -----------------------------------------------------------
    chosen: list[Variant] = []
    for j, unit in enumerate(units):
        picked = [v for v in unit.variants if solver.value(x[(j, v.id)])]
        if len(picked) != 1:
            return _invalid(problem, config, version, "chosen_variant_count")
        chosen.append(picked[0])
    placed: list[PlacedShot] = []
    cursor = 0
    for variant in chosen:
        for shot in variant.shots:
            placed.append(PlacedShot(shot, variant.unit_id, variant.id, variant.candidate_id,
                                     cursor, cursor + shot.duration_ticks))
            cursor += shot.duration_ticks
    if cursor != total:
        return _invalid(problem, config, version, f"timeline_sum_{cursor}_vs_{total}")

    segments: list[SegmentPlan] = []
    for g in range(g_cap):
        if not solver.value(z[g]):
            continue
        start, finish = solver.value(begin[g]), solver.value(end[g])
        template_id = next((t.id for t in templates if solver.value(u[(g, t.id)])), None)
        if template_id is None:
            return _invalid(problem, config, version, "segment_without_template")
        ids = [shot.id for shot in placed if start <= shot.start_ticks and shot.end_ticks <= finish]
        if not ids:
            return _invalid(problem, config, version, "empty_segment")
        bindings = {}
        for binding_id in problem.bindings:
            for slot in next(t for t in templates if t.id == template_id).slots:
                if problem.bindings[binding_id].role != slot.role:
                    continue
                if solver.value(bvar(g, template_id, slot.id, binding_id)):
                    bindings[binding_id] = slot.id
        segments.append(SegmentPlan(f"G{len(segments) + 1}", start, finish, ids, template_id, bindings))

    audio: list[AudioAssignment] = []
    segment_id_by_index = {}
    active = [g for g in range(g_cap) if solver.value(z[g])]
    for position, g in enumerate(active, 1):
        segment_id_by_index[g] = f"G{position}"
    for span in problem.audio:
        container = None
        if span.strategy == "native":
            container = next((segment_id_by_index[g] for g in active
                              if solver.value(h.get((span.id, g), 0))), None)
            if container is None:
                return _invalid(problem, config, version, f"native_audio_unassigned:{span.id}")
        audio.append(AudioAssignment(span.id, span.start_ticks, span.end_ticks, container))

    objective = 0
    if objective_terms and not pure:
        value = solver.objective_value
        if abs(value - round(value)) > 1e-6:
            return _invalid(problem, config, version, "non_integer_objective")
        objective = int(round(value))
    bound = solver.best_objective_bound if objective_terms and not pure else 0.0
    solution = Solution(
        chosen_variants=[{"unit_id": v.unit_id, "candidate_id": v.candidate_id,
                          "variant_id": v.id, "source": v.source,
                          "feature_profile_version": v.feature_profile_version} for v in chosen],
        shots=placed, segments=segments, audio=audio, objective=objective,
        feasible_count=0, combinations=0, backend=BACKEND, scope=SCOPE,
        breakdown={"wall_time_s": wall, "raw_status": raw_status,
                   "best_bound": bound, "g_cap": g_cap},
        notes=[f"CP-SAT {version} / {raw_status} / {wall}s"])

    total_terms = len(objective_terms)
    gap_verified = False
    business = status_contract(
        raw_status, True, objective=objective,
        bound=int(round(bound)) if objective_terms and not pure and bound is not None else None,
        pure_feasibility=pure,
        gap_termination_verified=False)
    if business == "PROVEN_OPTIMAL_IN_FROZEN_POOL" and objective != int(round(bound)):
        business = "FEASIBLE_NOT_PROVEN_OPTIMAL"
    result = SolverResult(
        backend=BACKEND, raw_status=raw_status, business_status=business,
        objective_value=objective if objective_terms and not pure else 0,
        best_objective_bound=float(bound) if objective_terms and not pure else 0.0,
        absolute_gap=(float(objective - bound) if objective_terms and not pure else 0.0),
        relative_gap=(float((objective - bound) / max(1, abs(objective)))
                      if objective_terms and not pure else 0.0),
        scope=SCOPE + f"；g_cap={g_cap}；terms={total_terms}",
        solver_version=version,
        configuration={**config.to_dict(), "wall_time_s": wall, "g_cap": g_cap,
                       "objective_exact_integer": True,
                       "gap_termination_verified": gap_verified})
    return SolveOutcome(result=result, solution=solution,
                        diagnostics={"raw_status": raw_status, "wall_time_s": wall,
                                     "g_cap": g_cap})


def _invalid(problem: Problem, config: SolveConfig, version: str, reason: str) -> SolveOutcome:
    return SolveOutcome(
        result=SolverResult(backend=BACKEND, raw_status="MODEL_INVALID",
                            business_status="MODEL_INVALID", objective_value=None,
                            best_objective_bound=None, absolute_gap=None, relative_gap=None,
                            scope=SCOPE, solver_version=version,
                            configuration={**config.to_dict(), "reason": reason}),
        solution=None, diagnostics={"reason": reason})
