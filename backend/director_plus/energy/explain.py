"""解释与建议：每条建议都必须可执行、可追溯，不编造分数与效果。

建议来源只有三类事实：
1. 约束/能力检查的 verdict 与证据；
2. 已冻结成本表的分项数值；
3. 备选候选的真实差异（时长、镜数、模板、绑定）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .problem import Problem
from .solver import Solution
from .types import Assessment


@dataclass
class Recommendation:
    issue_id: str
    affected: str
    evidence: str
    action: str
    impact: str = ""
    cost_delta: str = ""
    requires_revision: bool = False
    source: str = "assessment"

    def to_dict(self) -> dict[str, Any]:
        return {"issue_id": self.issue_id, "affected": self.affected,
                "evidence": self.evidence, "action": self.action,
                "impact": self.impact, "cost_delta": self.cost_delta,
                "requires_revision": self.requires_revision, "source": self.source}


def explain(problem: Problem, solution: Solution,
            assessments: Sequence[Assessment],
            breakdown: Mapping[str, Any] | None = None) -> list[Recommendation]:
    out: list[Recommendation] = []
    for item in assessments:
        if item.verdict in ("pass", "not_applicable"):
            continue
        if item.verdict == "fail":
            action = item.action or "修复后重新求解"
        elif item.verdict == "unsupported":
            action = item.action or "更换候选或补能力，再重新求解"
        else:
            action = item.action or "补充证据或人工复核，不要当作已通过"
        out.append(Recommendation(
            issue_id=item.check_id, affected=item.check_id.split(":")[0],
            evidence=item.evidence, action=action,
            impact="不满足该项时不得进入正式 active 派发" if item.verdict in ("fail", "unsupported")
                   else "记录为未验证；披露后可继续非正式试生成",
            requires_revision=item.verdict in ("fail", "unsupported"),
            source="assessment"))

    # 成本分项：给出真实数值，不给“艺术分”
    if breakdown:
        for unit_id, info in (breakdown.get("variants") or {}).items():
            chosen = next((c for c in solution.chosen_variants if c["unit_id"] == unit_id), None)
            if chosen is None:
                continue
            cost = info.get("cost")
            alternatives = info.get("alternatives") or []
            better = [a for a in alternatives if isinstance(a.get("cost"), int) and isinstance(cost, int) and a["cost"] < cost]
            if better:
                best = min(better, key=lambda a: a["cost"])
                out.append(Recommendation(
                    issue_id=f"COST_{unit_id}", affected=unit_id,
                    evidence=f"当前变体 {chosen['variant_id']} 成本 {cost}；"
                             f"{best['variant_id']} 成本 {best['cost']}",
                    action=f"如无硬约束冲突，可改用 {best['variant_id']}",
                    impact=f"时长 {best.get('duration_ticks')} ticks，"
                           f"镜数 {best.get('shot_count')}",
                    cost_delta=str(best["cost"] - cost) if isinstance(cost, int) else "",
                    requires_revision=True, source="cost_table"))
    return out


def explain_report(problem: Problem, solution: Solution,
                   assessments: Sequence[Assessment],
                   breakdown: Mapping[str, Any] | None = None) -> dict[str, Any]:
    items = explain(problem, solution, assessments, breakdown)
    return {"recommendations": [r.to_dict() for r in items],
            "count": len(items),
            "note": "建议来自约束、能力与成本事实；不含预测的成片质量或“综合艺术分”"}
