"""精确后端：在冻结候选池上做穷举 + 动态规划。

适用范围（必须在报告里如实说明）：
- 固定规划块顺序、固定时长变体、硬切、一个可见镜头不跨生成段；
- 候选池、时间网格、能力、模板与音轨全部冻结；
- 目标为整数，段成本可加。

它不做启发式近似：要么穷尽当前有限空间并给出最优证明，要么报告搜索未完成。
因此 business_status=PROVEN_OPTIMAL_IN_FROZEN_POOL 只表示“在本次冻结空间内严格最优”。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Sequence

from .capabilities import BindingObligation, slot_assignment
from .problem import Problem, ShotSpec, Variant, advance_state
from .solver import (AudioAssignment, PlacedShot, SegmentPlan, Solution, SolveConfig,
                     SolveOutcome, status_contract)
from .types import SolverResult

BACKEND = "exact_dp"


SCOPE = ("冻结候选池 / 固定块顺序 / 硬切 / 单镜不跨段；穷举变体组合 + 连续分段 DP")


def _is_pure_feasibility(problem: Problem) -> bool:
    """没有任何艺术成本项时为纯可行性模型，不得宣称最佳表达。"""
    if any(v.cost for u in problem.units for v in u.variants):
        return False
    if any(problem.transition_costs.values()):
        return False
    return not any(problem.segment_cost(t.id) for t in problem.templates.values())


@dataclass
class _Partition:
    cost: int
    lengths: tuple[int, ...]
    templates: tuple[str, ...]
    segments: list[tuple[int, int, str, dict[str, str]]]
    count: int


def _bindings_for(problem: Problem, shots: Sequence[PlacedShot]) -> list[BindingObligation]:
    ids: list[str] = []
    for shot in shots:
        for binding_id in shot.shot.binding_ids:
            if binding_id not in ids:
                ids.append(binding_id)
    out: list[BindingObligation] = []
    for binding_id in ids:
        requirement = problem.bindings.get(binding_id)
        if requirement is None:
            return []  # 由调用方按“未知绑定”拒绝
        out.append(BindingObligation(binding_id, requirement.asset_id,
                                     requirement.entity_id, requirement.role,
                                     requirement.required, requirement.asset_type))
    return out


def _segment_templates(problem: Problem, shots: Sequence[PlacedShot], lo: int, hi: int) -> list[tuple[Any, dict[str, str]]]:
    """返回该连续镜头切片可用的 (模板, 槽位分配)。"""
    group = shots[lo:hi]
    length = group[-1].end_ticks - group[0].start_ticks
    obligations = _bindings_for(problem, group)
    if any(shot.shot.binding_ids and not obligations for shot in group):
        return []
    out: list[tuple[Any, dict[str, str]]] = []
    for template in problem.templates_in_order():
        if not template.duration_allowed(length):
            continue
        if len(group) > 1 and template.internal_cuts.status != "supported":
            continue
        if not all(shot.shot.template_allowed(template.id) for shot in group):
            continue
        assets = {obligation.asset_id for obligation in obligations}
        if template.reference_capacity and len(assets) > template.reference_capacity:
            continue
        assignment = slot_assignment(obligations, template)
        if assignment is None:
            continue
        # 原生声音必须完整落在支持的段内：只要与段相交就必须被段完整包含
        start, end = group[0].start_ticks, group[-1].end_ticks
        failed = False
        for audio in problem.audio:
            if audio.strategy != "native":
                continue
            intersects = max(start, audio.start_ticks) < min(end, audio.end_ticks)
            if not intersects:
                continue
            if not (start <= audio.start_ticks and audio.end_ticks <= end):
                failed = True
                break
            if template.audio_generation.status != "supported":
                failed = True
                break
        if failed:
            continue
        out.append((template, assignment))
    return out


def _partition(problem: Problem, shots: Sequence[PlacedShot], g_cap: int) -> _Partition | None:
    """连续分段 DP：同时给出最小成本、稳定 tie-break 与可行配置计数。"""
    n = len(shots)
    cache: dict[tuple[int, int], list[tuple[Any, dict[str, str]]]] = {}
    best: dict[tuple[int, int], tuple[int, tuple[int, ...], tuple[str, ...], list[tuple[int, int, str, dict[str, str]]]]] = {
        (0, 0): (0, (), (), [])
    }
    counts: dict[tuple[int, int], int] = {(0, 0): 1}
    for position in range(n):
        for used in range(g_cap):
            state = best.get((position, used))
            if state is None:
                continue
            cost, lengths, templates, segments = state
            ways = counts[(position, used)]
            for stop in range(position + 1, n + 1):
                if used + 1 > g_cap:
                    break
                options = cache.get((position, stop))
                if options is None:
                    options = _segment_templates(problem, shots, position, stop)
                    cache[(position, stop)] = options
                if not options:
                    continue
                length = shots[stop - 1].end_ticks - shots[position].start_ticks
                for template, assignment in options:
                    new_cost = cost + problem.segment_cost(template.id)
                    new_lengths = lengths + (length,)
                    new_templates = templates + (template.id,)
                    key = (stop, used + 1)
                    existing = best.get(key)
                    new_segments = segments + [(shots[position].start_ticks, shots[stop - 1].end_ticks,
                                                template.id, assignment)]
                    if existing is None or (new_cost, new_lengths, new_templates) < (existing[0], existing[1], existing[2]):
                        best[key] = (new_cost, new_lengths, new_templates, new_segments)
                    counts[key] = counts.get(key, 0) + ways
    best_end = None
    total_ways = 0
    for used in range(1, g_cap + 1):
        state = best.get((n, used))
        if state is None:
            continue
        total_ways += counts.get((n, used), 0)
        if best_end is None or (state[0], state[1], state[2]) < (best_end[0], best_end[1], best_end[2]):
            best_end = state
    if best_end is None:
        return None
    return _Partition(best_end[0], best_end[1], best_end[2], best_end[3], total_ways)


def _audio_feasible(problem: Problem) -> tuple[bool, str]:
    issues = problem.audio_issues()
    return (not issues, "; ".join(issues))


def solve(problem: Problem, config: SolveConfig) -> SolveOutcome:
    started = time.monotonic()
    audio_ok, audio_reason = _audio_feasible(problem)
    if not audio_ok:
        status = status_contract("INFEASIBLE", False)
        return SolveOutcome(
            result=SolverResult(
                backend=BACKEND, raw_status="INFEASIBLE", business_status=status,
                objective_value=None, best_objective_bound=None, absolute_gap=None,
                relative_gap=None, scope=SCOPE, solver_version="energy-exact/1",
                configuration={**config.to_dict(), "audio": audio_reason}),
            solution=None, diagnostics={"reason": audio_reason, "stage": "audio_precheck"})

    units = list(problem.units)
    max_shots = [max((len(v.shots) for v in unit.variants), default=0) for unit in units]
    n_max = sum(max_shots)
    g_cap = min(problem.max_segments or n_max, n_max)
    if g_cap <= 0:
        return SolveOutcome(
            result=SolverResult(
                backend=BACKEND, raw_status="INFEASIBLE", business_status="INFEASIBLE_IN_FROZEN_POOL",
                objective_value=None, best_objective_bound=None, absolute_gap=None,
                relative_gap=None, scope=SCOPE, solver_version="energy-exact/1",
                configuration=config.to_dict()),
            solution=None, diagnostics={"reason": "empty_timeline"})

    best_solution: Solution | None = None
    best_key: tuple[Any, ...] | None = None
    feasible_total = 0
    combinations = 0
    visited = 0
    truncated = False
    deadline = started + max(0.1, config.time_limit_s)
    suffix_min: list[int] = [0] * (len(units) + 1)
    for index in range(len(units) - 1, -1, -1):
        suffix_min[index] = suffix_min[index + 1] + min(
            (v.cost for v in units[index].variants), default=0)

    def walk(index: int, state: dict[str, str], chosen: list[Variant], cost: int) -> None:
        nonlocal best_solution, best_key, feasible_total, combinations, visited, truncated
        visited += 1
        if truncated:
            return
        if time.monotonic() > deadline:
            truncated = True
            return
        if visited >= config.max_variant_combinations:
            truncated = True
            return
        if best_key is not None and cost + suffix_min[index] > best_key[0]:
            return
        if index == len(units):
            combinations += 1
            _evaluate(problem, chosen, cost, g_cap)
            return
        unit = units[index]
        for variant in unit.variants:
            if best_key is not None and cost + variant.cost + suffix_min[index + 1] > best_key[0]:
                continue
            next_state = advance_state(variant, state)
            if next_state is None:
                continue
            edge = 0
            if chosen:
                previous = chosen[-1]
                if (previous.id, variant.id) in problem.forbidden_adjacent:
                    continue
                edge = problem.transition_costs.get((previous.id, variant.id), 0)
            walk(index + 1, next_state, chosen + [variant], cost + variant.cost + edge)

    def _evaluate(problem: Problem, chosen: list[Variant], base_cost: int, g_cap: int) -> None:
        nonlocal best_solution, best_key, feasible_total
        placed: list[PlacedShot] = []
        cursor = 0
        for variant in chosen:
            for shot in variant.shots:
                placed.append(PlacedShot(shot, variant.unit_id, variant.id,
                                         variant.candidate_id, cursor, cursor + shot.duration_ticks))
                cursor += shot.duration_ticks
        if cursor != problem.duration_ticks:
            return
        partition = _partition(problem, placed, g_cap)
        if partition is None:
            return
        feasible_total += partition.count
        objective = base_cost + partition.cost
        variant_ids = tuple(v.id for v in chosen)
        key = (objective, variant_ids, partition.lengths, partition.templates)
        if best_key is not None and key >= best_key:
            return
        segments: list[SegmentPlan] = []
        for index, (start, end, template_id, assignment) in enumerate(partition.segments, 1):
            ids = [shot.id for shot in placed if start <= shot.start_ticks and shot.end_ticks <= end]
            segments.append(SegmentPlan(f"G{index}", start, end, ids, template_id, dict(assignment)))
        audio: list[AudioAssignment] = []
        for span in problem.audio:
            container = None
            if span.strategy == "native":
                container = next((g.id for g in segments
                                  if g.start_ticks <= span.start_ticks and span.end_ticks <= g.end_ticks), None)
            audio.append(AudioAssignment(span.id, span.start_ticks, span.end_ticks, container))
        best_key = key
        best_solution = Solution(
            chosen_variants=[{"unit_id": v.unit_id, "candidate_id": v.candidate_id,
                              "variant_id": v.id, "source": v.source,
                              "feature_profile_version": v.feature_profile_version}
                             for v in chosen],
            shots=placed, segments=segments, audio=audio, objective=objective,
            feasible_count=partition.count, combinations=0, backend=BACKEND, scope=SCOPE,
            breakdown={"partition_lengths": list(partition.lengths),
                       "segment_templates": list(partition.templates),
                       "base_cost": base_cost, "segment_cost": partition.cost},
            notes=[])

    walk(0, dict(problem.initial_state), [], 0)

    elapsed = round(time.monotonic() - started, 4)
    diagnostics = {"combinations": combinations, "visited": visited, "truncated": truncated,
                   "feasible_configurations": feasible_total,
                   "elapsed_s": elapsed, "g_cap": g_cap}

    if best_solution is None:
        raw = "UNKNOWN" if truncated else "INFEASIBLE"
        business = "SEARCH_INCOMPLETE" if truncated else "INFEASIBLE_IN_FROZEN_POOL"
        return SolveOutcome(
            result=SolverResult(
                backend=BACKEND, raw_status=raw, business_status=business,
                objective_value=None, best_objective_bound=None, absolute_gap=None,
                relative_gap=None, scope=SCOPE, solver_version="energy-exact/1",
                configuration={**config.to_dict(), **diagnostics}),
            solution=None, diagnostics=diagnostics)

    best_solution.combinations = combinations
    best_solution.notes.append(
        f"穷举 {combinations} 个变体组合，{feasible_total} 个可行（分段×模板）配置；"
        f"耗时 {elapsed}s")
    business = status_contract(
        "OPTIMAL",
        has_validated_solution=True,
        objective=best_solution.objective, bound=best_solution.objective,
        pure_feasibility=config.pure_feasibility or _is_pure_feasibility(problem),
        gap_termination_verified=False)
    result = SolverResult(
        backend=BACKEND, raw_status="SEARCH_INCOMPLETE" if truncated else "OPTIMAL",
        business_status=business, objective_value=best_solution.objective,
        best_objective_bound=float(best_solution.objective),
        absolute_gap=0.0, relative_gap=0.0,
        scope=SCOPE + ("；搜索被预算/超时截断，最优性未证明" if truncated else "；空间已穷尽"),
        solver_version="energy-exact/1",
        configuration={**config.to_dict(), **diagnostics,
                       "objective_exact_integer": True,
                       "search_exhausted": not truncated})
    return SolveOutcome(result=result, solution=best_solution, diagnostics=diagnostics)
