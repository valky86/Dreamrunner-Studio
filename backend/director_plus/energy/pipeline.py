"""核心编排 API（与规范 §17 的概念接口对应）。

analyze(request, baseline)     只分析，不改生产对象
prepare(request, ...)          冻结问题
solve(problem, config)         联合求解
validate(problem, solution)    独立验证
explain(problem, solution, …)  可执行建议
propose_patch(plan, …)         需要改结构时返回变更提案
compile_plan(plan, adapter)    保真编译 + 准入

这些函数不联网、不派发视频任务、不修改 ProductionStore。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from . import adapters
from .compiler_contract import CompiledManifest, PlanChangeProposal, compile_plan as compile_plan_impl
from .explain import explain as explain_impl, explain_report
from .problem import Problem
from .solver import SolveConfig, SolveOutcome, Solution, solve as solve_impl
from .types import Assessment, CanonicalPlan
from .validate import validate_solution


@dataclass
class AnalysisReport:
    business_status: str
    backend: str
    candidates: int
    variants: int
    notes: list[str]
    blockers: list[str]
    report: dict[str, Any]


def prepare(request: adapters.EnergyRequest, *, capability=None, cost_model=None) -> adapters.Prepared:
    return adapters.prepare(request, capability=capability, cost_model=cost_model)


def solve(problem: Problem, config: SolveConfig | None = None) -> SolveOutcome:
    return solve_impl(problem, config)


def validate(problem: Problem, solution: Solution) -> list[Assessment]:
    return validate_solution(problem, solution)


def explain(problem: Problem, solution: Solution, assessments: Sequence[Assessment],
            breakdown: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return explain_report(problem, solution, assessments, breakdown)


def analyze(request: adapters.EnergyRequest, *, capability=None,
            cost_model=None) -> AnalysisReport:
    outcome = adapters.run(request, capability=capability, cost_model=cost_model)
    report = outcome.report
    return AnalysisReport(
        business_status=str(report.get("business_status") or outcome.status),
        backend=str(report.get("backend") or "none"),
        candidates=int((report.get("candidate_report") or {}).get("candidates") or 0),
        variants=int((report.get("candidate_report") or {}).get("variants") or 0),
        notes=list(report.get("notes") or []),
        blockers=list(outcome.blockers),
        report=report)


def propose_patch(plan: CanonicalPlan, locked_fields: Sequence[str],
                  issue_ids: Sequence[str]) -> PlanChangeProposal:
    """结构冲突不能靠改写描述绕过：明确列出受影响字段与可选处理。"""
    return PlanChangeProposal(
        reason="；".join(issue_ids) or "需要改变结构才能满足约束",
        affected=list(locked_fields),
        options=["重选候选或时长变体", "调整规划块划分并重新求解", "由用户确认放宽某条软约束"],
        impact="结构变化会产生新的 revision，旧 payload 不得继续使用")


def compile_plan(plan: CanonicalPlan, adapter) -> CompiledManifest:
    return compile_plan_impl(plan, adapter)
