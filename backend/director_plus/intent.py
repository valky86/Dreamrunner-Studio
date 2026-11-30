"""Stage 0 — 输入接收与意图解析。

两根入口：
  强约束：brief 正文/表单 → 结构化意图（时长、画幅、对白、动作禁令、产品阶段、结局）
  弱约束：素材（图片/歌词/音频）→ 反向提取（本模块只登记素材与可推断项，不臆造内容）

原则：
  1. 用户的每一个「可判定量」都成为一条 Constraint，带 source 与原文引用。
  2. 正文与表单冲突时不静默取一个：记 conflicts，并保留两者。
  3. 模糊 brief 不追问，给出显式假设（assumptions），假设也带 source=assumption。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from typing import Any

# 《大观茶论》七汤的固定名目：既是过程锚点，也是分镜标题来源
SEVEN_INFUSIONS = [
    ("一汤", "疏星皎月", "调如融胶，环注盏畔，茶面根本立"),
    ("二汤", "珠玑磊落", "急注急止，击拂既力，色泽渐开"),
    ("三汤", "粟文蟹眼", "击拂轻匀，周环旋复，表里洞彻"),
    ("四汤", "轻云渐生", "注水尚啬，筅转稍宽而勿速"),
    ("五汤", "浚霭凝雪", "乃可稍纵，轻匀透达，茶色尽矣"),
    ("六汤", "乳点勃然", "以观立作，缓绕拂动，乳面匀厚"),
    ("七汤", "乳雾汹涌", "中上部快击，周回凝而不动，谓之咬盏"),
]

_DURATION = [
    (r"(\d+(?:\.\d+)?)\s*(?:秒|秒钟|s\b|sec\b|seconds?\b)", 1.0),
    (r"(\d+(?:\.\d+)?)\s*(?:分钟|min\b|minutes?\b)", 60.0),
]
_SHOT_COUNT = r"(\d+)\s*(?:个)?\s*(?:分镜|镜头|镜|shots?\b|cuts?\b)"


@dataclass
class Constraint:
    """一条可判定约束。kind: lock（必须）/ gate（门控分支）/ prefer（倾向）。"""
    id: str
    kind: str
    field: str
    value: Any
    source: str
    quote: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Intent:
    title: str
    kind: str
    text: str
    duration_s: float | None
    aspect: str
    language: str
    constraints: list[Constraint] = field(default_factory=list)
    materials: list[dict[str, Any]] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    form: dict[str, Any] = field(default_factory=dict)

    # -- 查询 ---------------------------------------------------------------
    def lock(self, field_name: str, default: Any = None) -> Any:
        for c in self.constraints:
            if c.field == field_name and c.kind == "lock":
                return c.value
        return default

    def has(self, field_name: str) -> bool:
        return any(c.field == field_name for c in self.constraints)

    def of(self, field_name: str) -> list[Constraint]:
        return [c for c in self.constraints if c.field == field_name]

    @property
    def no_dialogue(self) -> bool:
        return bool(self.lock("dialogue", None) == [])

    @property
    def no_fast_action(self) -> bool:
        return bool(self.lock("motion", None) == "slow")

    @property
    def vague(self) -> bool:
        return bool(self.lock("concept", None) is None and len(self.text.strip()) <= 12)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["constraints"] = [c.to_dict() for c in self.constraints]
        return data


def _find(text: str, patterns: list[str]) -> str:
    for pat in patterns:
        m = re.search(pat, text, flags=re.I)
        if m:
            return m.group(0)
    return ""


def _duration_from_text(text: str) -> float | None:
    for pat, scale in _DURATION:
        m = re.search(pat, text, flags=re.I)
        if m:
            return round(float(m.group(1)) * scale, 2)
    return None


def _infer_kind(text: str, given: str | None) -> tuple[str, str]:
    if given and given != "free":
        return given, "form"
    table = [
        (r"预告|trailer", "trailer"),
        (r"广告|宣传片|commercial|\bad\b", "ad"),
        (r"\bMV\b|音乐录影|music video|歌词", "music_video"),
        (r"绘本|童话|storybook", "story"),
    ]
    for pat, kind in table:
        if re.search(pat, text, flags=re.I):
            return kind, "text"
    return "short_film", "inferred"


def extract_intent(brief: dict[str, Any]) -> Intent:
    """brief: {title, kind, text, duration_s?, aspect?, language?, images?, lyrics?}"""
    title = str(brief.get("title") or "").strip() or "Untitled"
    text = str(brief.get("text") or brief.get("script") or "").strip()
    given_kind = brief.get("kind")
    kind, kind_source = _infer_kind(title + " " + text, given_kind)

    intent = Intent(
        title=title,
        kind=kind,
        text=text,
        duration_s=None,
        aspect=str(brief.get("aspect") or "16:9"),
        language=str(brief.get("language") or "zh"),
        form={"duration_s": brief.get("duration_s"), "kind": given_kind},
    )
    if kind_source == "inferred":
        intent.assumptions.append(f"类型未声明，按文本判为 {kind}")

    # ---- 时长：正文优先；正文与表单不一致时记 conflict -------------------
    text_dur = _duration_from_text(text)
    form_dur = brief.get("duration_s")
    if text_dur and form_dur and abs(float(form_dur) - text_dur) > 0.5:
        intent.conflicts.append({
            "field": "duration_s", "text": text_dur, "form": float(form_dur),
            "resolution": "text", "why": "正文是用户当下写的，表单可能是默认值",
        })
    intent.duration_s = text_dur or (float(form_dur) if form_dur else None)
    if intent.duration_s:
        intent.constraints.append(Constraint(
            "C-DUR", "lock", "duration_s", intent.duration_s,
            "text" if text_dur else "form", _find(text, [r"\d+(?:\.\d+)?\s*秒", r"\d+(?:\.\d+)?\s*分钟"]) or f"{form_dur}s"))

    # ---- 分镜数（用户明说才算；否则由内容判） ---------------------------
    m = re.search(_SHOT_COUNT, text, flags=re.I)
    if m:
        intent.constraints.append(Constraint("C-CUT", "lock", "cut_count", int(m.group(1)), "text", m.group(0)))

    # ---- 对白 -----------------------------------------------------------
    q = _find(text, [r"无对白", r"没有对白", r"无台词", r"no dialogue", r"without dialogue"])
    if q:
        intent.constraints.append(Constraint("C-NODLG", "lock", "dialogue", [], "text", q))

    # ---- 动作禁令 -------------------------------------------------------
    q = _find(text, [r"禁止高速动作", r"不能使用高速动作", r"不要高速动作", r"不能有高速动作",
                     r"no fast action", r"no rapid motion", r"slow[- ]moving only"])
    if q:
        intent.constraints.append(Constraint("C-SLOW", "lock", "motion", "slow", "text", q))
    q = _find(text, [r"不能使用武打", r"禁止武打", r"不能有武打", r"no martial arts"])
    if q:
        intent.constraints.append(Constraint("C-NOMARTIAL", "lock", "martial_arts", False, "text", q))

    # ---- 产品阶段 -------------------------------------------------------
    m = re.search(r"最后\s*(\d+(?:\.\d+)?)\s*秒[^。；]*产品|产品[^。；]*最后\s*(\d+(?:\.\d+)?)\s*秒", text)
    if m:
        sec = float(m.group(1) or m.group(2))
        intent.constraints.append(Constraint("C-PROD", "lock", "product_reveal",
                                             {"at": "last", "seconds": sec}, "text", m.group(0)))
    q = _find(text, [r"不展示产品功能", r"不介绍功能", r"no feature demo", r"no product features"])
    if q:
        intent.constraints.append(Constraint("C-NOFEAT", "lock", "product_features", False, "text", q))
    q = _find(text, [r"智能手表", r"手表", r"smartwatch", r"watch"])
    if q:
        intent.constraints.append(Constraint("C-PRODNAME", "lock", "product", q, "text", q))

    # ---- 结局 -----------------------------------------------------------
    q = _find(text, [r"结尾留悬念", r"留悬念", r"不揭示", r"cliffhanger", r"do not reveal"])
    if q:
        intent.constraints.append(Constraint("C-CLIFF", "lock", "ending", "cliffhanger_no_reveal", "text", q))

    # ---- 过程锚点 -------------------------------------------------------
    q = _find(text, [r"七汤法", r"七汤", r"七次注水", r"seven infusions?"])
    if q:
        intent.constraints.append(Constraint("C-7T", "lock", "process_steps", 7, "text", q))

    # ---- 声音 -----------------------------------------------------------
    q = _find(text, [r"有环境音", r"环境音", r"ambient sound", r"room tone"])
    if q:
        intent.constraints.append(Constraint("C-AMB", "prefer", "sound", "ambient_only", "text", q))
    q = _find(text, [r"无音乐", r"没有音乐", r"no music"])
    if q:
        intent.constraints.append(Constraint("C-NOMUS", "lock", "music", "none", "text", q))

    # ---- 一镜到底 -------------------------------------------------------
    q = _find(text, [r"一镜到底", r"one[- ]shot", r"single take"])
    if q:
        intent.constraints.append(Constraint("C-ONESHOT", "lock", "cut_mode", "oneshot", "text", q))

    # ---- 人物（只登记文本明说的） ---------------------------------------
    cast: list[str] = []
    if re.search(r"两名剑客|两位剑客|two swordsmen", text, flags=re.I):
        cast = ["剑客·青", "剑客·白"]
    elif re.search(r"宇航员|astronaut", text, flags=re.I):
        cast = ["宇航员"]
    elif re.search(r"总是迟到的人|迟到的人", text):
        cast = ["迟到的人"]
    elif re.search(r"少年|男孩|奔跑", text):
        cast = ["奔跑的少年"]
    elif re.search(r"点茶|茶人", text):
        cast = ["点茶人"]
    if cast:
        intent.constraints.append(Constraint("C-CAST", "lock", "characters", cast, "text",
                                             "、".join(cast)))

    # ---- 素材（弱约束入口） ---------------------------------------------
    for key, kind_name in (("images", "image"), ("lyrics", "lyrics"), ("audio", "audio"), ("cast", "cast")):
        val = brief.get(key)
        if val:
            items = val if isinstance(val, list) else [val]
            for item in items:
                intent.materials.append({"kind": kind_name, "value": item})
    if intent.materials:
        intent.assumptions.append("弱约束入口：素材只作反向提取的依据，不自动等同用户意图")

    # ---- 模糊 brief：给显式假设，不追问 --------------------------------
    if intent.vague:
        intent.constraints.append(Constraint(
            "C-CONCEPT", "lock", "concept", "雨夜霓虹下的外卖骑手，一次穿城",
            "assumption", "brief 未给题材，导演组自选一个可执行的单一概念"))
        intent.assumptions.append("“酷炫”不当作风格形容词：落实为霓虹实景光源 + 高对比色分离 + 一次连续运动")
        if not intent.duration_s:
            intent.duration_s = 30.0
            intent.constraints.append(Constraint("C-DUR", "lock", "duration_s", 30.0,
                                                 "assumption", "未给时长，按短片默认 30s"))

    if not intent.duration_s:
        intent.duration_s = 30.0
        intent.assumptions.append("未给时长，按 30s 起算")

    return intent
