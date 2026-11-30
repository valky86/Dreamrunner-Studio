"""统一求解后端接口与结果语义。

business_status 与 raw_status 分开保存；OPTIMAL 不自动等于严格最优，
必须先看 objective/bound/gap 与终止配置（规范 §12.6、§13.2）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .problem import Problem, ShotSpec
from .types import SolverResult


@dataclass
class SolveConfig:
    backend: str = "auto"            # auto | exact | cpsat
    time_limit_s: float = 20.0
    workers: int = 1
    random_seed: int = 0
    gap_limit: float | None = None
    max_variant_combinations: int = 200_000
    max_optimal_collect: int = 2_000
    pure_feasibility: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"backend": self.backend, "time_limit_s": self.time_limit_s,
                "workers": self.workers, "random_seed": self.random_seed,
                "gap_limit": self.gap_limit,
                "max_variant_combinations": self.max_variant_combinations,
                "max_optimal_collect": self.max_optimal_collect,
                "pure_feasibility": self.pure_feasibility, "note": self.note}


@dataclass
class PlacedShot:
    shot: ShotSpec
    unit_id: str
    variant_id: str
    candidate_id: str
    start_ticks: int
    end_ticks: int

    @property
    def duration_ticks(self) -> int:
        return self.end_ticks - self.start_ticks

    @property
    def id(self) -> str:
        return f"{self.unit_id}/{self.variant_id}/{self.shot.id}"


@dataclass
class SegmentPlan:
    id: str
    start_ticks: int
    end_ticks: int
    shot_ids: list[str]
    template_id: str
    bindings: dict[str, str] = field(default_factory=dict)

    @property
    def duration_ticks(self) -> int:
        return self.end_ticks - self.start_ticks


@dataclass
class AudioAssignment:
    audio_id: str
    start_ticks: int
    end_ticks: int
    segment_id: str | None


@dataclass
class Solution:
    chosen_variants: list[dict[str, Any]]
    shots: list[PlacedShot]
    segments: list[SegmentPlan]
    audio: list[AudioAssignment]
    objective: int
    feasible_count: int
    combinations: int
    backend: str
    scope: str
    breakdown: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def shot_by_id(self) -> dict[str, PlacedShot]:
        return {shot.id: shot for shot in self.shots}

    def to_witness(self) -> dict[str, Any]:
        """与交接包 oracle 的 witness 形状兼容，便于独立校验。"""
        return {
            "chosen_variants": [{"unit_id": v["unit_id"], "variant_id": v["variant_id"]}
                                for v in self.chosen_variants],
            "duration_ticks": self.shots[-1].end_ticks if self.shots else 0,
            "visible_shots": [{"id": s.id, "start_ticks": s.start_ticks,
                               "end_ticks": s.end_ticks} for s in self.shots],
            "generation_segments": [{"id": g.id, "start_ticks": g.start_ticks,
                                     "end_ticks": g.end_ticks,
                                     "shot_ids": list(g.shot_ids),
                                     "template_id": g.template_id,
                                     "bindings": dict(g.bindings)} for g in self.segments],
            "audio_spans": [{"id": a.audio_id, "start_ticks": a.start_ticks,
                             "end_ticks": a.end_ticks,
                             "generation_segment_id": a.segment_id} for a in self.audio],
            "objective_integer": self.objective,
        }


@dataclass
class SolveOutcome:
    result: SolverResult
    solution: Solution | None
    diagnostics: dict[str, Any] = field(default_factory=dict)


def status_contract(raw_status: str | None, has_validated_solution: bool, *,
                    objective: int | None = None, bound: float | None = None,
                    pure_feasibility: bool = False,
                    gap_termination_verified: bool = False) -> str:
    """状态映射（与交接包 reference_check.status_contract 的真值表一致）。

    注意：objective/bound 必须是整数才允许宣称严格最优；float 显示相等不算。
    """
    if raw_status == "MODEL_INVALID":
        return "MODEL_INVALID"
    if raw_status == "INFEASIBLE":
        return "INFEASIBLE_IN_FROZEN_POOL"
    if not has_validated_solution:
        return "SEARCH_INCOMPLETE"
    if pure_feasibility:
        return "FEASIBILITY_ONLY"
    if raw_status == "OPTIMAL" and type(objective) is int and type(bound) is int and objective == bound:
        return "PROVEN_OPTIMAL_IN_FROZEN_POOL"
    if raw_status == "OPTIMAL" and gap_termination_verified:
        return "GAP_LIMIT_SATISFIED"
    return "FEASIBLE_NOT_PROVEN_OPTIMAL"


def solve(problem: Problem, config: SolveConfig | None = None) -> SolveOutcome:
    """按配置选择后端。返回的结果必须带真实后端名与搜索范围。"""
    config = config or SolveConfig()
    issues = problem.validate_structure()
    if problem.empty_pool():
        return SolveOutcome(
            result=SolverResult(
                backend="none", raw_status="PREPARATION_FAILED",
                business_status="PREPARATION_FAILED", objective_value=None,
                best_objective_bound=None, absolute_gap=None, relative_gap=None,
                scope="冻结候选池", solver_version=None,
                configuration={**config.to_dict(), "issues": issues[:20]}),
            solution=None, diagnostics={"reason": "CANDIDATE_POOL_EMPTY", "issues": issues})
    if issues and any("没有候选变体" in i for i in issues):
        return SolveOutcome(
            result=SolverResult(
                backend="none", raw_status="PREPARATION_FAILED",
                business_status="PREPARATION_FAILED", objective_value=None,
                best_objective_bound=None, absolute_gap=None, relative_gap=None,
                scope="冻结候选池", configuration={**config.to_dict(), "issues": issues}),
            solution=None, diagnostics={"reason": "CANDIDATE_POOL_EMPTY", "issues": issues})

    backend = config.backend
    if backend in ("auto", "cpsat"):
        from . import cpsat_backend
        if cpsat_backend.available():
            return cpsat_backend.solve(problem, config)
        if backend == "cpsat":
            outcome = _exact(problem, config)
            outcome.diagnostics["cpsat_unavailable"] = cpsat_backend.unavailable_reason()
            outcome.result.configuration["cpsat_unavailable"] = cpsat_backend.unavailable_reason()
            outcome.result.configuration["backend_fallback"] = "exact"
            return outcome
    return _exact(problem, config)


def _exact(problem: Problem, config: SolveConfig) -> SolveOutcome:
    from . import exact_backend
    return exact_backend.solve(problem, config)


def solution_objective(problem: Problem, solution: Solution) -> int:
    """独立重算目标值：只使用候选成本、段成本与相邻代价，不复用求解器的累加器。"""
    total = 0
    by_unit = {u.id: u for u in problem.units}
    for choice in solution.chosen_variants:
        unit = by_unit[choice["unit_id"]]
        variant = unit.variant(choice["variant_id"])
        total += variant.cost
    for left, right in zip(solution.chosen_variants, solution.chosen_variants[1:]):
        lv = by_unit[left["unit_id"]].variant(left["variant_id"])
        rv = by_unit[right["unit_id"]].variant(right["variant_id"])
        total += problem.transition_costs.get((lv.id, rv.id), 0)
    for segment in solution.segments:
        total += problem.segment_cost(segment.template_id)
    return total
