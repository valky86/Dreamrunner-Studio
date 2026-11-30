"""v2 裁决层：契约加载、用户约束提取、resolve()、provenance 与指令渲染。

对应 docs/CONSTITUTION_V2.md：
  §1 三轴（G 门控 / A 权威 / S 流水线）
  §3 裁决层实体（DirectingContract / resolve / provenance / mode_policy）
  §6 冲突裁决
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from ..modelscope_client import MODE_PROFILES

ROOT = Path(__file__).resolve().parents[2]
CONSTITUTION_PATH = ROOT / "docs" / "contract" / "constitution.yaml"

# 禁止出现在 v2 prompt 里的裸权威词（LINT-01），渲染时用于自检
BANNED_AUTHORITY = ("MANDATORY", "MUST", "NEVER", "ALWAYS", "CRITICAL")

NO_DIALOGUE = re.compile(r"无对白|没有对白|no\s+dialogue|without\s+dialogue", re.I)
HAS_VO = re.compile(r"旁白|画外音|voice[\s-]?over|narrat", re.I)
PAGES = re.compile(r"(\d+)\s*页")
SHOTS = re.compile(r"(\d+)\s*个?\s*(?:镜头|分镜|shots?)", re.I)
REVEAL_LAST = re.compile(r"(?:最后|结尾|final)\s*(\d+(?:\.\d+)?)\s*(?:秒|s\b|seconds?)", re.I)
NEGATIVE_HINT = re.compile(r"禁止|不要|不能|避免|no\s+fast|avoid|without", re.I)

# benchmark 字段 → (消费类型, 禁止使用的模式)
FIELD_CONSUME: dict[str, tuple[str, tuple[str, ...]]] = {
    "benchmark_film": ("prompt", ()),
    "director_dp": ("prompt", ()),
    "screenwriter": ("intent_only", ()),
    "famous_actor_reference": ("asset", ("story",)),
    "voice_actor_reference": ("prompt", ("story",)),
    "scene_staging_reference": ("asset", ()),
    "lighting": ("parameter", ()),
    "palette_and_lut": ("parameter", ()),
    "character_archetype": ("asset", ()),
    "locked_wardrobe": ("asset", ()),
    "directorial_grammar": ("prompt", ("story",)),
    "why_closest": ("intent_only", ()),
    "narrative_treatment_borrowing": ("prompt", ()),
    "suggested_voiceover_tone": ("prompt", ("story",)),
    "pillow_shot_motifs": ("prompt", ()),
}

AD_BEATS = (
    "World Setup", "Catalyst", "Flow", "Pillow Shot", "Human Payoff",
    "World Setup & Inciting Overload", "Catalyst & Motivated Interaction",
    "The Kinetic Flow", "Thematic Atmospheric Cutaway (Pillow Shot)",
    "Emotional Climax & Human Payoff",
)


@lru_cache(maxsize=1)
def load_constitution() -> dict[str, Any]:
    data = yaml.safe_load(CONSTITUTION_PATH.read_text(encoding="utf-8"))
    data["_rules"] = {r["id"]: r for r in data.get("rules", [])}
    return data


def rule(rule_id: str) -> dict[str, Any]:
    return load_constitution()["_rules"][rule_id]


def mode_policy(mode: str) -> dict[str, Any]:
    modes = load_constitution()["modes"]
    if mode not in modes:
        raise KeyError(f"unknown mode: {mode}")
    return modes[mode]


# ---------------------------------------------------------------- S1 约束提取


@dataclass
class UserConstraintSet:
    duration_s: float | None = None
    unit_count: int | None = None
    unit_kind: str | None = None          # pages | shots
    dialogue: str = "unspecified"         # vo | none | natural | unspecified
    negative: list[str] = field(default_factory=list)
    product_reveal_s: float | None = None
    language: str | None = None
    aspect: str | None = None
    resolution: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def extract_user_constraints(brief: dict[str, Any]) -> UserConstraintSet:
    """规则化提取，不调用 LLM。宁可少提取，也不猜。"""
    text = str(brief.get("text") or "")
    ucs = UserConstraintSet(
        duration_s=float(brief["duration_s"]) if brief.get("duration_s") else None,
        language=brief.get("language"),
        aspect=brief.get("aspect"),
        resolution=brief.get("resolution"),
    )

    pages = PAGES.search(text)
    shots = SHOTS.search(text)
    if pages:
        ucs.unit_count, ucs.unit_kind = int(pages.group(1)), "pages"
    elif shots:
        ucs.unit_count, ucs.unit_kind = int(shots.group(1)), "shots"

    if NO_DIALOGUE.search(text):
        ucs.dialogue = "none"
    elif HAS_VO.search(text):
        ucs.dialogue = "vo"
    elif text:
        ucs.dialogue = "natural"

    reveal = REVEAL_LAST.search(text)
    if reveal:
        ucs.product_reveal_s = float(reveal.group(1))

    for clause in re.split(r"[。；;！!\n]", text):
        clause = clause.strip()
        if clause and NEGATIVE_HINT.search(clause):
            ucs.negative.append(clause)

    return ucs


# ---------------------------------------------------------------- resolve


@dataclass
class Conflict:
    field: str
    challenger: str
    winner: str
    resolution: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Binding:
    field: str
    value: str
    consume_as: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Resolved:
    mode: str
    treatment_source: str
    user: UserConstraintSet
    duration_s: float
    segment_range: tuple[int, int]
    unit_count: int | None
    unit_kind: str | None
    dialogue: str
    negative: list[str]
    templates: list[str]
    forbidden_semantics: list[str]
    bindings: list[Binding]
    techniques: list[dict[str, str]]
    locks: list[str]
    craft: str
    conflicts: list[Conflict] = field(default_factory=list)
    fields: dict[str, dict[str, Any]] = field(default_factory=dict)
    fences: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["segment_range"] = list(self.segment_range)
        return d


def _segment_range(duration: float, unit_count: int | None) -> tuple[int, int]:
    if unit_count:
        return unit_count, unit_count
    lo = max(4, int(-(-duration // 10)))          # ceil(d/10)
    hi = max(lo + 2, int(-(-duration // 5)))      # ceil(d/5)
    return lo, hi


def minimal_fallback(mode: str, brief: dict[str, Any], ucs: UserConstraintSet) -> dict[str, Any]:
    """A5：按 kind 生成的最小契约。禁止广告五拍与 hero packshot 语义。"""
    text = str(brief.get("text") or "")
    spines = {
        "story": ["世界的呼吸", "遇见", "试探", "信任", "告别"],
        "short_film": ["起", "承", "转", "合"],
        "trailer": ["悬念", "升级", "断点"],
        "music_video": ["主歌", "副歌", "回落"],
        "ad": ["日常摩擦", "转折", "体验", "揭示"],
        "free": ["概念一", "概念二", "概念三"],
    }
    beats = spines.get(mode, spines["free"])
    return {
        "intent_archetype": "narrative_fiction" if mode != "ad" else "commercial_promo",
        "creative_concept": {
            "title": (text[:18] or "Untitled").strip("，。 "),
            "core_theme": "以最小骨架维持叙事因果，等待导演层补全。",
            "logline": text[:80],
        },
        "narrative_spine": [{"title": b, "summary": "", "duration_hint_s": None} for b in beats],
        "treatment_source": "fallback",
        "fallback_reason": "pass1_unavailable",
    }


def resolve(mode: str, brief: dict[str, Any], treatment: dict[str, Any] | None,
            benchmark: dict[str, Any] | None = None,
            constitution: dict[str, Any] | None = None) -> Resolved:
    """G → A0 → A1 → A2 → A3 → A4 → A5 的确定性裁决。"""
    con = constitution or load_constitution()
    policy = con["modes"][mode]
    rules = con["_rules"]
    ucs = extract_user_constraints(brief)
    conflicts: list[Conflict] = []
    fields: dict[str, dict[str, Any]] = {}

    treatment = treatment or {}
    has_spine = bool(treatment.get("narrative_spine"))
    declared = treatment.get("treatment_source")
    source = declared if declared in ("llm", "fallback", "mixed") else (
        "llm" if has_spine else "fallback")
    if not has_spine:
        treatment = minimal_fallback(mode, brief, ucs)

    # A0 硬锁（gate 已在 allowed_modes 上生效）
    locks = [r["id"] for r in rules.values()
             if r["layer"] == "A0" and (mode in r["allowed_modes"] or "*" in r["allowed_modes"])]

    # A1 用户约束
    duration = ucs.duration_s or float(policy.get("default_duration") or 30.0)
    fields["duration_s"] = {
        "value": duration,
        "source": "user" if ucs.duration_s else "form",
        "rule_id": "USER-01" if ucs.duration_s else "FORM-02",
        "enforcement": "schema",
    }
    seg_lo, seg_hi = _segment_range(duration, ucs.unit_count)
    if ucs.unit_count:
        fields["segment_count"] = {"value": ucs.unit_count, "source": "user",
                                   "rule_id": "USER-02", "enforcement": "post_validator"}
        if ucs.unit_count * 10.0 < duration * 0.5:
            conflicts.append(Conflict("segment_count", "A1:unit_count", "A1:duration",
                                      "unresolved", "页数与时长无法同时满足，需询问用户"))

    dialogue = "none" if ucs.dialogue == "none" else (
        "vo" if ucs.dialogue == "vo" else "natural")
    fields["dialogue"] = {"value": dialogue, "source": "user" if ucs.dialogue != "unspecified" else "form",
                          "rule_id": "USER-03", "enforcement": "post_validator"}

    # A2 参考绑定
    bindings: list[Binding] = []
    bm = (benchmark or {}).get("benchmark", {}) if isinstance(benchmark, dict) else {}
    for key, (consume_as, forbidden_modes) in FIELD_CONSUME.items():
        val = bm.get(key)
        if not val:
            continue
        if isinstance(val, list):
            val = "；".join(str(v) for v in val)
        if mode in forbidden_modes:
            consume_as = "intent_only"
            conflicts.append(Conflict(key, "A2:reference", "G:mode_policy",
                                      "downgrade:intent_only", f"{key} 不适用于 {mode}"))
        bindings.append(Binding(key, str(val)[:400], consume_as))

    # A3 手法（YAML 的 allowed_modes 已排除不适用模式）
    techniques = []
    for r in rules.values():
        if r["layer"] != "A3":
            continue
        if mode not in r["allowed_modes"] and "*" not in r["allowed_modes"]:
            conflicts.append(Conflict(r["id"], "A3:technique", "G:mode_policy",
                                      "suppressed", f"{r['id']} 不适用于 {mode}"))
            continue
        techniques.append({"rule_id": r["id"], "text": r["text"], "enforcement": r["enforcement"]})

    # A4 形式默认
    craft = (MODE_PROFILES.get(mode) or {}).get("craft", "")
    fields["craft"] = {"value": "MODE_PROFILES.craft", "source": "form",
                       "rule_id": "FORM-01", "enforcement": "prompt_instruction"}

    # A5 兜底标记
    if source == "fallback":
        fields["treatment_source"] = {"value": "fallback", "source": "fallback",
                                      "rule_id": "FALLBACK-01", "enforcement": "hard_code"}
    else:
        fields["treatment_source"] = {"value": "llm", "source": "llm", "rule_id": None,
                                      "enforcement": "provenance"}

    return Resolved(
        mode=mode,
        treatment_source=source,
        user=ucs,
        duration_s=duration,
        segment_range=(seg_lo, seg_hi),
        unit_count=ucs.unit_count,
        unit_kind=ucs.unit_kind,
        dialogue=dialogue,
        negative=list(ucs.negative),
        templates=list(policy.get("allowed_templates") or ["gen_video"]),
        forbidden_semantics=list(policy.get("forbidden_semantics") or []),
        bindings=bindings,
        techniques=techniques,
        locks=locks,
        craft=craft,
        conflicts=conflicts,
        fields=fields,
    )


# ---------------------------------------------------------------- 渲染与自检


def render_directives(resolved: Resolved) -> str:
    """把裁决结果渲染成 prompt 块。只写 rule_id，不写裸权威词。"""
    lines = [
        f"[DIRECTOR CONTRACT v2 | mode={resolved.mode} | treatment_source={resolved.treatment_source}]",
        f"[A0:{'LOCK-01'}] 每段 duration_s <= 10.0；超出则拆段。",
        f"[A0:LOCK-02] 所有段 duration_s 之和 = {resolved.duration_s:.1f}s（误差 <= 10%）。",
    ]
    if resolved.unit_count:
        lines.append(f"[A1:USER-02] 段数 = {resolved.unit_count}（单位：{resolved.unit_kind}）。")
    else:
        lines.append(f"[A4:FORM-02] 段数范围 {resolved.segment_range[0]}-{resolved.segment_range[1]}。")

    if resolved.dialogue == "none":
        lines.append("[A1:USER-03] 对白关闭：不写 <d>，不写画外音。")
    elif resolved.dialogue == "vo":
        lines.append("[A1:USER-03] 旁白：每个叙事单元一句画外音，使用 <d> 语法。")
    else:
        lines.append("[A1:USER-03] 对白：只写有动机的现场对白，不强制画外音。")

    for neg in resolved.negative:
        lines.append(f"[A1:USER-04] 负面约束：{neg}")

    for b in resolved.bindings:
        if b.consume_as == "intent_only":
            lines.append(f"[A2:REF-01] {b.field}（仅作语境）：{b.value[:160]}")
        else:
            lines.append(f"[A2:REF-01] {b.field}（{b.consume_as}）：{b.value[:160]}")

    for t in resolved.techniques:
        lines.append(f"[A3:{t['rule_id']}] {t['text']}")

    if resolved.mode != "ad":
        lines.append("[G:mode_policy] 不使用产品 packshot / hero reveal / 80-20 包装语义。")
    else:
        lines.append("[A0:LOCK-03] 末镜为 FL2V packshot，duration_s = 5.0。")

    craft = resolved.craft.strip()
    if craft:
        # A4 的 craft 来自既有 MODE_PROFILES，仍带 CRITICAL 等裸权威词；
        # 渲染时剥掉，权威只由 [A0/A1/...] 行表达（LINT-01）。
        craft = re.sub(r"\b(?:MANDATORY|MUST|NEVER|ALWAYS|CRITICAL)\b", "", craft)
        craft = re.sub(r"\(\s*\)", "", craft)
        craft = re.sub(r"[ \t]{2,}", " ", craft).strip()
        lines.append(f"[A4:FORM-01]\n{craft}")
    return "\n".join(lines)


def lint_text(text: str) -> list[str]:
    """LINT-01：v2 自己生成的 prompt 不允许出现裸权威词。"""
    hits = [w for w in BANNED_AUTHORITY if w in text]
    return hits


def validate_shots(shots: list[dict[str, Any]], resolved: Resolved) -> dict[str, dict[str, Any]]:
    """A0 后校验。返回 {rule_id: {status, detail}}。"""
    durs = [float(s.get("duration_s") or 0.0) for s in shots]
    total = sum(durs)
    target = resolved.duration_s
    err = abs(total - target) / target if target else 0.0
    fl2v = [i for i, s in enumerate(shots)
            if (s.get("generation") or {}).get("template") == "fl2v"]

    out = {
        "LOCK-01": {"status": "pass" if (not durs or max(durs) <= 10.0 + 0.01) else "fail",
                    "detail": f"max={max(durs):.2f}s" if durs else "no shots"},
        "LOCK-02": {"status": "pass" if err <= 0.10 else "fail",
                    "detail": f"{total:.2f}/{target:.2f}s err={err*100:.1f}%"},
        "LOCK-05": {"status": "pass", "detail": f"{len(shots)} shots"},
    }
    if resolved.mode == "ad":
        ok = (len(fl2v) == 1 and fl2v[0] == len(shots) - 1
              and abs(float(shots[-1].get("duration_s") or 0) - 5.0) < 0.01) if shots else False
        out["LOCK-03"] = {"status": "pass" if ok else "fail", "detail": f"fl2v={fl2v}"}
    else:
        out["LOCK-03"] = {"status": "pass" if not fl2v else "fail",
                          "detail": f"fl2v={fl2v}（{resolved.mode} 禁用）"}
    if resolved.unit_count:
        out["USER-02"] = {"status": "pass" if len(shots) == resolved.unit_count else "fail",
                          "detail": f"{len(shots)}/{resolved.unit_count}"}
    return out


def build_provenance(resolved: Resolved, vetted: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "contract_version": 2,
        "treatment_source": resolved.treatment_source,
        "fields": resolved.fields,
        "conflicts": [c.to_dict() for c in resolved.conflicts],
        "fences": resolved.fences,
        "vetted": vetted,
        "director_mode": "LLM 导演" if resolved.treatment_source == "llm" else "兜底模板",
    }


def provenance_complete(prov: dict[str, Any]) -> list[str]:
    missing = []
    if prov.get("treatment_source") not in ("llm", "fallback", "mixed"):
        missing.append("treatment_source")
    for key in ("duration_s", "dialogue"):
        if key not in (prov.get("fields") or {}):
            missing.append(f"fields.{key}")
    return missing


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)
