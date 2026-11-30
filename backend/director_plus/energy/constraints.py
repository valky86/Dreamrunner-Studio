"""约束归一化、歧义分离与硬条件核查。

`intent.Constraint` 是 director_plus 现有的“可判定量”。这里把它翻译成 energy 的
predicate，同时保留原文引用；翻译不了或存在两种合理解释的，登记为 ambiguity，
不假装用户已经选了某一种。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .types import Assessment, Constraint

#: 用户话术 → energy predicate。value 由适配层按原文填写。
FIELD_TO_PREDICATE: dict[str, str] = {
    "duration_s": "film_duration_ticks",
    "cut_count": "visible_shot_count",
    "dialogue": "no_dialogue",
    "motion": "low_subject_motion",
    "product_reveal": "brand_reveal_after_ticks",
    "product_features": "no_feature_demo",
    "ending": "ending_policy",
    "process_steps": "required_process_events",
    "sound": "sound_layer_policy",
    "cut_mode": "cut_mode",
    "characters": "identity_roster",
    "concept": "concept_lock",
}

#: 必须分开的业务歧义（规范 §8.2）。
AMBIGUOUS_TERMS: tuple[tuple[str, str], ...] = (
    ("分镜", "visible_shot_count vs cut_count：中文「分镜」通常指可见镜数，"
             "而 quota.cut_total 按切点数落库；两者相差 1 且语义不同"),
    ("镜头", "visible_shot_count vs generation_segment_count：一次生成可包含多个可见镜"),
    ("段", "generation_segment_count vs planning_unit：剧情块不等于生成段"),
    ("无对白", "no_dialogue vs no_speech：前者不禁止旁白"),
    ("动作慢", "low_subject_motion vs locked_camera：限制主体动作不自动要求固定机位"),
    ("一镜到底", "continuous_take vs single_generation：连续可见镜仍可能超过单次生成能力"),
    ("产品出现", "product_entity_visibility vs brand_reveal vs packshot：三者可分别约束"),
)

DEFAULT_DURATION_TOLERANCE_S = 0.1
DEFAULT_DURATION_TOLERANCE_RATIO = 0.01


@dataclass
class Ambiguity:
    term: str
    explanation: str
    quote: str = ""
    candidates: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"term": self.term, "explanation": self.explanation,
                "quote": self.quote, "candidates": list(self.candidates)}


@dataclass
class ConstraintSet:
    items: list[Constraint] = field(default_factory=list)
    ambiguities: list[Ambiguity] = field(default_factory=list)

    def hard(self, predicate: str | None = None) -> list[Constraint]:
        return [c for c in self.items if c.kind == "hard" and (predicate is None or c.predicate == predicate)]

    def soft(self) -> list[Constraint]:
        return [c for c in self.items if c.kind == "soft"]

    def get(self, predicate: str) -> Constraint | None:
        found = self.hard(predicate)
        return found[0] if found else None

    def to_list(self) -> list[dict[str, Any]]:
        return [c.to_dict() for c in self.items]

    def to_dict(self) -> dict[str, Any]:
        return {"constraints": self.to_list(),
                "ambiguities": [a.to_dict() for a in self.ambiguities]}


def _kind(source: str, legacy_kind: str) -> str:
    if legacy_kind == "prefer":
        return "soft"
    if source in ("assumption", "director_inference"):
        return "assumption"
    return "hard" if legacy_kind == "lock" else "hard"


def from_intent(intent: Any) -> ConstraintSet:
    """把现有 Intent 翻译为 energy 约束。原文引用保留在 quote。"""
    out: list[Constraint] = []
    ambiguities: list[Ambiguity] = []
    for index, item in enumerate(getattr(intent, "constraints", []) or [], 1):
        field_name = str(item.field)
        predicate = FIELD_TO_PREDICATE.get(field_name, field_name)
        value = item.value
        source = str(item.source or "")
        if field_name == "cut_count":
            ambiguities.append(Ambiguity(
                "分镜/切点", AMBIGUOUS_TERMS[0][1], quote=str(item.quote or ""),
                candidates=["visible_shot_count", "cut_count"]))
            predicate = "visible_shot_count"
        if field_name == "motion" and value == "slow":
            ambiguities.append(Ambiguity(
                "动作慢", AMBIGUOUS_TERMS[4][1], quote=str(item.quote or ""),
                candidates=["low_subject_motion", "locked_camera"]))
        if field_name == "dialogue" and value == []:
            ambiguities.append(Ambiguity(
                "无对白", AMBIGUOUS_TERMS[3][1], quote=str(item.quote or ""),
                candidates=["no_dialogue", "no_speech"]))
        out.append(Constraint(
            id=f"C{index:02d}",
            kind=_kind(source, str(item.kind)),
            scope="film" if field_name in ("duration_s", "cut_count", "cut_mode") else "story",
            predicate=predicate,
            value=value,
            source=source or "user_text",
            quote=str(item.quote or "") or None,
            rationale=f"intent.{field_name} → {predicate}",
            relaxable=source not in ("user_text", "user_form"),
            priority=10 if _kind(source, str(item.kind)) == "hard" else 60,
            evidence_status="user_stated" if source in ("user_text", "user_form") else "inferred",
        ))
    # brief 时长即使没有 constraints 条目也是用户要求
    duration = getattr(intent, "duration_s", None)
    if duration and not any(c.predicate == "film_duration_ticks" for c in out):
        out.append(Constraint(
            id="C00", kind="hard", scope="film", predicate="film_duration_ticks",
            value=float(duration), source="user_text", quote=f"{duration:g}s",
            rationale="brief.duration_s", relaxable=False, priority=10))
    for term, explanation in AMBIGUOUS_TERMS:
        text = str(getattr(intent, "text", "") or "")
        if term in text and not any(a.term == term for a in ambiguities):
            ambiguities.append(Ambiguity(term, explanation,
                                         quote=_sentence_with(text, term),
                                         candidates=[]))
    return ConstraintSet(out, ambiguities)


def _sentence_with(text: str, term: str) -> str:
    for sentence in text.replace("。", ".").split("."):
        if term in sentence:
            return sentence.strip()[:120]
    return text[:80]


def normalize(items: Iterable[Constraint]) -> list[Constraint]:
    """排序并检查重复 predicate+scope。重复时保留 priority 更高者并记录。"""
    seen: dict[tuple[str, str], Constraint] = {}
    for item in items:
        key = (item.predicate, item.scope)
        if key in seen:
            current = seen[key]
            if item.priority < current.priority:
                seen[key] = item
        else:
            seen[key] = item
    return sorted(seen.values(), key=lambda c: (c.priority, c.id))


# --------------------------------------------------------------------------- checks
def _tolerance(requested_ticks: int, tps: int) -> int:
    return max(int(round(DEFAULT_DURATION_TOLERANCE_S * tps)),
               int(round(requested_ticks * DEFAULT_DURATION_TOLERANCE_RATIO)))


def check_hard_constraints(constraints: Sequence[Constraint], *, duration_ticks: int,
                           requested_duration_ticks: int, ticks_per_second: int,
                           visible_shot_count: int, generation_segment_count: int,
                           shots: Sequence[Any], audio_spans: Sequence[Any],
                           covered_event_ids: Iterable[str],
                           brand_reveal_ticks: int | None,
                           required_event_ids: Iterable[str] = ()) -> list[Assessment]:
    """按硬条件逐项核查。返回的 Assessment 带证据；不适用给 not_applicable。"""
    out: list[Assessment] = []
    covered = set(covered_event_ids)
    required = set(required_event_ids)
    tps = ticks_per_second

    def add(cid: str, verdict: str, evidence: str, action: str | None = None) -> None:
        out.append(Assessment(cid, "plan", verdict, evidence, action))

    for item in constraints:
        predicate = item.predicate
        if item.kind == "assumption":
            add(f"{item.id}:assumption", "not_applicable",
                f"系统假设不计为硬条件：{item.value}", "记录在案")
            continue
        if item.kind != "hard":
            continue
        if predicate == "film_duration_ticks":
            requested = int(requested_duration_ticks or round(float(item.value or 0) * tps))
            tolerance = _tolerance(requested, tps)
            delta = abs(duration_ticks - requested)
            add(f"{item.id}:duration", "pass" if delta <= tolerance else "fail",
                f"计划 {duration_ticks} ticks vs 请求 {requested}（容差 {tolerance}）",
                None if delta <= tolerance else "调整时长或申请容差")
        elif predicate == "visible_shot_count":
            expected = int(item.value or 0)
            add(f"{item.id}:shot_count", "pass" if visible_shot_count == expected else "fail",
                f"可见镜 {visible_shot_count} vs 用户 {expected}"
                "（按「分镜=可见镜」解释，切点数另计）",
                None if visible_shot_count == expected else "改镜数或确认用户指的是切点数")
        elif predicate == "no_dialogue":
            lines = [a for a in audio_spans if getattr(a, "kind", "") == "dialogue"]
            add(f"{item.id}:no_dialogue", "pass" if not lines else "fail",
                f"对白条目 {len(lines)}（旁白不受此约束）",
                None if not lines else "删除对白或确认允许旁白")
        elif predicate == "no_speech":
            lines = [a for a in audio_spans if getattr(a, "kind", "") in ("dialogue", "voiceover")]
            add(f"{item.id}:no_speech", "pass" if not lines else "fail", f"语言条目 {len(lines)}",
                None if not lines else "删除对白与旁白")
        elif predicate == "low_subject_motion":
            unknown = [s.id for s in shots if _num(s, "subject_motion") is None]
            over = [s.id for s in shots if (_num(s, "subject_motion") or 0.0) > 0.55]
            verdict = "fail" if over else ("unverified" if unknown else "pass")
            add(f"{item.id}:low_motion", verdict,
                f"超限 {len(over)} 镜，未标注 {len(unknown)} 镜（摄影机不受此约束）",
                "补标注" if unknown else (None if not over else "改动作设计"))
        elif predicate == "brand_reveal_after_ticks":
            if brand_reveal_ticks is None:
                add(f"{item.id}:brand", "unverified", "计划中没有任何品牌/型号揭示事件",
                    "补充事件或确认无品牌要求")
            else:
                threshold = int(round(float(item.value or 0) * tps))
                add(f"{item.id}:brand", "pass" if brand_reveal_ticks >= threshold else "fail",
                    f"揭示于 {brand_reveal_ticks} ticks，门槛 {threshold}",
                    None if brand_reveal_ticks >= threshold else "后移揭示或改计划")
        elif predicate == "required_process_events":
            missing = sorted(required - covered) if required else []
            add(f"{item.id}:process", "pass" if not missing else "fail",
                f"必需事件 {len(required)}，未覆盖 {missing[:6]}",
                None if not missing else "补拍或补事件")
        elif predicate == "ending_policy":
            add(f"{item.id}:ending", "unverified",
                f"结尾策略 {item.value!r} 属于叙事语义，需要独立语义核查", "人工/模型复核")
        elif predicate in ("no_feature_demo", "concept_lock", "sound_layer_policy",
                           "identity_roster", "cut_mode"):
            add(f"{item.id}:{predicate}", "not_applicable",
                f"{predicate} 由内容与音轨策略检查，不在本函数重复判定", "见编译语义检查")
        else:
            add(f"{item.id}:{predicate}", "unverified",
                f"未实现该 predicate 的判定：{item.value!r}", "补实现或人工确认")
    return out


def _num(shot: Any, dim: str) -> float | None:
    profile = getattr(shot, "feature_profile", {}) or {}
    feature = profile.get(dim)
    if feature is None or getattr(feature, "state", None) != "known":
        return None
    return float(feature.value)
