"""把 energy 的能力抽成一种**可替换的生成策略**。

定位（很重要）：
- 这个模块**不改原生产链**，也不假装自己会写 prompt。
- 它做的是：拿到原链 LLM 已经写好的 plan（文本不变），按 kind 的硬约束
  **重算结构与时间码**，并把"执行阶段会不会被改写"提前判出来。
- 之所以只做"结构"不做"文本"：原链的 prompt 遵循 skill 与 writing guide，
  那是已经被认可的部分；策略层改动文本等于把确定性换成不确定性。

三条不变量（测试锁定）：
1. **文本保真**：除时间码（`At 00:03.000`、`sub_shots[].timing`）外，prompt 逐字不变；
2. **时间自洽**：改了某段时长，就必须能把它内部的时间码全部重算；算不出来就**不改**，
   并报 `cannot_retime`，绝不留下"文本说 3 秒、实际 2.4 秒"的裂缝；
3. **执行可预测**：输出必须通过 `check_shoot_compat`——即 `Director._task_shoot`
   不会再按 kind / product / packshot 改写模板或时长。
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

#: 与 `backend/production.py:KINDS` 一致
KINDS = ("music_video", "short_film", "ad", "trailer", "story", "free")

#: 原链提示词里的硬规则（可判定）：每段 2–4 个镜内切点，单切 1.5–3.5s，
#: 段内切点长度差异 ≥ 1/3（modelscope_client.py:620-626）
CUTS_PER_SEGMENT = (2, 4)
CUT_SECONDS = (1.5, 3.5)
CUT_VARIANCE = 1.0 / 3.0


@dataclass(frozen=True)
class KindProfile:
    kind: str
    name: str
    default_duration_s: float
    segment_bounds: tuple[float, float]
    hard_rules: tuple[str, ...]
    soft_rules: tuple[str, ...]
    evidence: str

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "name": self.name,
                "default_duration_s": self.default_duration_s,
                "segment_bounds": list(self.segment_bounds),
                "hard_rules": list(self.hard_rules),
                "soft_rules": list(self.soft_rules),
                "evidence": self.evidence}


#: 六个 kind 的策略表。hard = 可机器判定且必须满足；soft = 只报告，不阻断。
KIND_PROFILES: dict[str, KindProfile] = {
    "music_video": KindProfile(
        kind="music_video", name="Music Video", default_duration_s=180.0,
        segment_bounds=(4.0, 10.0),
        hard_rules=("total_equals_song", "audio_slice_contiguous", "lyric_boundary_lock",
                    "cuts_per_segment", "cut_variance"),
        soft_rules=("cut_seconds", "verse_grouping", "performance_intercut", "poetic_imagery"),
        evidence="modelscope_client.py:139-153 craft；:688 歌词时间轴；:692 audio_slice"),
    "short_film": KindProfile(
        kind="short_film", name="Narrative Short Film", default_duration_s=60.0,
        segment_bounds=(4.0, 10.0),
        hard_rules=("total_duration", "cuts_per_segment", "cut_variance",
                    "cast_continuity"),
        soft_rules=("cut_seconds", "eyeline_match", "lighting_axis", "breathing_room"),
        evidence="modelscope_client.py:156-166 craft；:620-626 切点硬规则"),
    "ad": KindProfile(
        kind="ad", name="Commercial Spot", default_duration_s=30.0,
        segment_bounds=(4.0, 10.0),
        hard_rules=("total_duration", "final_segment_fl2v_5s", "product_only_in_final",
                    "cuts_per_segment", "cut_variance"),
        soft_rules=("cut_seconds", "eighty_twenty_concealment", "hero_reveal", "steam_macro"),
        evidence="modelscope_client.py:167-182 craft；:428-429 FL2V 5.0s mandate；"
                 "director.py:843 ad 尾镜强制 fl2v"),
    "trailer": KindProfile(
        kind="trailer", name="Cinematic Trailer", default_duration_s=60.0,
        segment_bounds=(4.0, 10.0),
        hard_rules=("total_duration", "accelerating_tempo", "cuts_per_segment",
                    "cut_variance"),
        soft_rules=("cut_seconds", "stinger_alignment", "cliffhanger", "hook_without_spoiling"),
        evidence="modelscope_client.py:183-190 craft（加速剪辑 + stinger 对齐）"),
    "story": KindProfile(
        kind="story", name="Illustrated Story", default_duration_s=45.0,
        segment_bounds=(4.0, 10.0),
        hard_rules=("total_duration", "voiceover_coverage", "cuts_per_segment",
                    "cut_variance"),
        soft_rules=("cut_seconds", "storybook_texture", "chapter_pacing", "slow_drift"),
        evidence="modelscope_client.py:191-198 craft（VO 同步 + 章节节奏）"),
    "free": KindProfile(
        kind="free", name="Freeform", default_duration_s=30.0,
        segment_bounds=(4.0, 10.0),
        hard_rules=("total_duration", "cuts_per_segment"),
        soft_rules=("cut_seconds", "open_form", "experimental_rhythm"),
        evidence="modelscope_client.py:199-206 craft（无额外结构约束）"),
}


# --------------------------------------------------------------------------- 时间
_TIMECODE = re.compile(r"\bAt\s+(\d{2}):(\d{2})\.(\d{3})", re.IGNORECASE)
_TIMING_PAIR = re.compile(r"(\d+(?:\.\d+)?)\s*s?\s*[-–—~]\s*(\d+(?:\.\d+)?)\s*s?")


def parse_timing(text: str) -> tuple[float, float] | None:
    """解析 `sub_shots[].timing`，如 `"0.00s - 3.00s"`。"""
    match = _TIMING_PAIR.search(text or "")
    if not match:
        return None
    a, b = float(match.group(1)), float(match.group(2))
    return (a, b) if b > a else None


def format_timing(a: float, b: float) -> str:
    return f"{a:.2f}s - {b:.2f}s"


def format_timecode(seconds: float) -> str:
    minutes, rest = divmod(max(0.0, seconds), 60.0)
    return f"{int(minutes):02d}:{rest:06.3f}"


# --------------------------------------------------------------------------- 可渲染秒值
#
# **对外只有秒。** 计划里的 `duration_s`、给 ComfyUI 的 `duration`、报告里的总长，
# 都是秒；下面的帧只是解释"为什么可用的秒值只有 12 个"。
#
# T2V 节点 163 与 FL2V 节点 166 是同一行数学表达式：
#     frames = max(5, round(duration_s * 24));  frames += (5 - frames % 17) % 17
# 所以渲染器接受的秒值只有 (17k+5)/24 这 12 个；写 6.0 出来是 6.583，
# 写 5.0 出来是 5.167，写 10.0 出来是 10.125（越界）。2026-11-18/19 实测确认。
#
# 因此"完整时长"只需两件事（都在秒域）：
#   ① 每段写可接受的秒值；
#   ② 这些秒值相加正好等于目标（等价于段数满足 Σ(17k+5) = round(T*24)）。

RENDER_FPS = 24
FRAME_QUANTUM = 17
FRAME_RESIDUE = 5
MIN_SEGMENT_FRAMES = 39    # 1.625s：底量化档位
MAX_SEGMENT_FRAMES = 226   # 9.417s：上限档位（10.0s 会变成 10.125s 越界，故截断在 226 帧）


def _renderable_frames(duration_s: float) -> int:
    """内部：复刻 workflow 的量化公式。对外请用 accepted_durations() / snap_duration()（秒）。"""
    base = max(5, round(float(duration_s) * RENDER_FPS))
    return base + (FRAME_RESIDUE - base % FRAME_QUANTUM) % FRAME_QUANTUM


def _frame_ladder(lo_frames: int = MIN_SEGMENT_FRAMES,
                  hi_frames: int = MAX_SEGMENT_FRAMES) -> list[float]:
    """全部可精确渲染的段长（秒），升序。"""
    out: list[float] = []
    k = 0
    while FRAME_QUANTUM * k + FRAME_RESIDUE <= hi_frames:
        frames = FRAME_QUANTUM * k + FRAME_RESIDUE
        if frames >= lo_frames:
            out.append(round(frames / RENDER_FPS, 6))
        k += 1
    return out


RENDER_LADDER: list[float] = _frame_ladder()


def accepted_durations() -> list[float]:
    """渲染器接受的**秒值**列表（对外唯一需要知道的事实）。"""
    return list(RENDER_LADDER)


def snap_duration(duration_s: float,
                  lo_frames: int = MIN_SEGMENT_FRAMES,
                  hi_frames: int = MAX_SEGMENT_FRAMES) -> float:
    """把请求时长吸到**这一帧数对应的档位时长**（不是最近的档位）。

    6.0 → 158 帧 → 6.583；5.0 → 124 帧 → 5.167；10.0 → 243 帧超上限 → 9.417。
    """
    frames = _renderable_frames(duration_s)
    frames = max(lo_frames, min(frames, hi_frames))
    return round(frames / RENDER_FPS, 6)


def _ladder_frames_for(lo_s: float, hi_s: float) -> tuple[int, int]:
    """段长域 [lo_s, hi_s] 内可用的帧档位范围（含端点）。"""
    frames = [FRAME_QUANTUM * k + FRAME_RESIDUE for k in range(0, 400)]
    inside = [f for f in frames if lo_s - 1e-6 <= f / RENDER_FPS <= hi_s + 1e-6]
    if not inside:
        return MIN_SEGMENT_FRAMES, MAX_SEGMENT_FRAMES
    return inside[0], inside[-1]


def _k_bounds(lo_frames: int, hi_frames: int) -> tuple[int, int]:
    k_min = max(0, -(-(lo_frames - FRAME_RESIDUE) // FRAME_QUANTUM))
    k_max = (hi_frames - FRAME_RESIDUE) // FRAME_QUANTUM
    return max(2, k_min), max(2, k_max)


def segment_counts_for(target_s: float, n_min: int = 1, n_max: int = 40,
                       lo_frames: int = MIN_SEGMENT_FRAMES,
                       hi_frames: int = MAX_SEGMENT_FRAMES) -> list[int]:
    """能精确凑到 round(T*24) 帧的段数。空列表 = 这个目标时长在档位下不可达。"""
    total = round(float(target_s) * RENDER_FPS)
    k_min, k_max = _k_bounds(lo_frames, hi_frames)
    out: list[int] = []
    for n in range(max(1, n_min), n_max + 1):
        remainder = total - FRAME_RESIDUE * n
        if remainder < 0:
            break
        if remainder % FRAME_QUANTUM:
            continue
        k_total = remainder // FRAME_QUANTUM
        if k_min * n <= k_total <= k_max * n:
            out.append(n)
    return out


def allocate_durations(durations: Sequence[float], target_s: float,
                           locked: Mapping[int, int] | None = None,
                           lo_frames: int = MIN_SEGMENT_FRAMES,
                           hi_frames: int = MAX_SEGMENT_FRAMES) -> dict[str, Any]:
    """在**不改段数**的前提下，把每段秒数调到可渲染值，并让 Σ秒 精确等于目标。

    ``locked`` 用来固定某些段（``{索引: 秒}``）。ad 的尾镜是唯一必需用例：
    `_task_shoot` 会把它强制成 `duration_s=5.0`，而 5.0 渲染出来是 124 帧——
    所以分配时必须先扣掉这 124 帧，否则算出来的方案在执行层会被打回。

    返回 `{ok, exact, durations, total_s, target_s, delta_s, note}`——全部以秒计。
    不可行时 `ok=False`，`durations` 是"不长于目标"的近似，`note` 说明差多少秒。
    """
    values = [float(d) for d in durations]
    n = len(values)
    target_frames = round(float(target_s) * RENDER_FPS)
    locked = {int(k): _renderable_frames(v)
              for k, v in (locked or {}).items() if 0 <= int(k) < n}
    if not n:
        return {"ok": False, "durations": [], "total_s": 0.0,
                "target_s": round(target_s, 6), "delta_s": round(target_s, 6),
                "note": "没有段"}

    locked_total = sum(locked.values())
    free_index = [i for i in range(n) if i not in locked]
    free_target = target_frames - locked_total
    free_n = len(free_index)

    def finish(frames: list[int], note: str = "") -> dict[str, Any]:
        total_frames = sum(frames)
        return {
            # 主字段是秒：`duration_s` 才是给 workflow 的东西
            "exact": total_frames == target_frames,
            "durations": [round(f / RENDER_FPS, 6) for f in frames],
            "total_s": round(total_frames / RENDER_FPS, 6),
            "target_s": round(target_s, 6),
            "delta_s": round((total_frames - target_frames) / RENDER_FPS, 6),
            "ok": total_frames == target_frames,
            "note": note,
        }

    if not free_n:
        frames = [locked[i] for i in range(n)]
        return finish(frames, "" if sum(frames) == target_frames else "全部段被锁定，凑不到目标")

    k_min, k_max = _k_bounds(lo_frames, hi_frames)
    remainder = free_target - FRAME_RESIDUE * free_n
    feasible = (remainder >= 0 and remainder % FRAME_QUANTUM == 0
                and k_min * free_n <= remainder // FRAME_QUANTUM <= k_max * free_n)

    if not feasible:
        # 不可精确：在"总帧数不超过目标"的前提下尽量接近。
        # 全部向上抬会让成片变长（5×6.0→5×6.583 多出 2.9s），那是反向的错。
        ks = {i: max(k_min, min(k_max, int((values[i] * RENDER_FPS - FRAME_RESIDUE)
                                           // FRAME_QUANTUM)))
              for i in free_index}
        total = locked_total + sum(FRAME_QUANTUM * k + FRAME_RESIDUE for k in ks.values())
        while True:
            pool = [i for i in free_index
                    if ks[i] < k_max and total + FRAME_QUANTUM <= target_frames]
            if not pool:
                break
            index = min(pool, key=lambda i: abs(
                FRAME_QUANTUM * (ks[i] + 1) + FRAME_RESIDUE - values[i] * RENDER_FPS))
            ks[index] += 1
            total += FRAME_QUANTUM
        frames = [(locked[i] if i in locked else FRAME_QUANTUM * ks[i] + FRAME_RESIDUE)
                  for i in range(n)]
        return finish(frames, (
            f"{n} 段无法正好凑出 {target_s:g}s"
            f"（可选段数：{segment_counts_for(target_s, lo_frames=lo_frames, hi_frames=hi_frames) or '无'}）；"
            f"已压到不长于目标，仍差 {(target_frames - total) / RENDER_FPS:.3f}s"))

    k_total = remainder // FRAME_QUANTUM
    ideal = [max(float(k_min), min(float(k_max),
                                   (values[i] * RENDER_FPS - FRAME_RESIDUE) / FRAME_QUANTUM))
             for i in free_index]
    scale = k_total / sum(ideal) if sum(ideal) else 1.0
    ks = {i: max(k_min, min(k_max, int(round(x * scale)))) for i, x in zip(free_index, ideal)}
    guard = 0
    while sum(ks.values()) != k_total and guard < 10000:
        guard += 1
        diff = k_total - sum(ks.values())
        pool = [i for i in free_index if (ks[i] < k_max if diff > 0 else ks[i] > k_min)]
        if not pool:
            break
        if diff > 0:
            index = min(pool, key=lambda i: abs(
                FRAME_QUANTUM * (ks[i] + 1) + FRAME_RESIDUE - values[i] * RENDER_FPS))
            ks[index] += 1
        else:
            index = min(pool, key=lambda i: abs(
                FRAME_QUANTUM * (ks[i] - 1) + FRAME_RESIDUE - values[i] * RENDER_FPS))
            ks[index] -= 1

    frames = [(locked[i] if i in locked else FRAME_QUANTUM * ks[i] + FRAME_RESIDUE)
              for i in range(n)]
    return finish(frames)


def shot_cuts(shot: Mapping[str, Any]) -> list[tuple[float, float]]:
    """一段内的镜内切点区间；没有 sub_shots 时返回整段一镜。"""
    subs = shot.get("sub_shots") or []
    out = []
    for item in subs:
        pair = parse_timing(str(item.get("timing") or ""))
        if pair:
            out.append(pair)
    return out


# --------------------------------------------------------------------------- 规则
@dataclass
class Issue:
    rule: str
    level: str          # hard / soft
    where: str
    detail: str
    fixable: bool = False
    #: 谁该修它。`structure` = energy 能改（时长/模板/音轨切片/顺序）；
    #: `text` = 只有 LLM 能改（切点、措辞、锚点），策略层不许动 prompt 散文。
    #: 分开之后 `hard_failures` 才表示"策略自身失败"，否则永远红。
    owner: str = "structure"

    def to_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "level": self.level, "where": self.where,
                "detail": self.detail, "fixable": self.fixable, "owner": self.owner}


@dataclass
class ReshapeResult:
    plan: dict[str, Any]
    profile: KindProfile
    changes: list[dict[str, Any]] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)          # 修补之后的最终体检
    initial_issues: list[Issue] = field(default_factory=list)   # 修补之前的问题
    shoot_compat: list[Issue] = field(default_factory=list)
    #: 共同硬约束：无 ref_image 时的零参考锚定（与 kind 无关，六种片型都要过）
    reference_grounding: list[Issue] = field(default_factory=list)
    #: 时长预算结果（`allocate_durations` 的返回）：Σ秒 是否精确等于目标
    duration_budget: dict[str, Any] = field(default_factory=dict)
    target_duration_s: float = 0.0

    @property
    def render_budget(self) -> dict[str, Any]:
        """旧名兼容（2026-11-19 前叫 render_budget）。新代码用 duration_budget。"""
        return self.duration_budget

    @property
    def hard_failures(self) -> list[Issue]:
        """策略自身的问题：energy 能改但没改成的。`text` 层不算。"""
        return ([i for i in self.issues if i.level == "hard" and i.owner == "structure"]
                + [i for i in self.reference_grounding if i.level == "hard"
                   and i.owner == "structure"])

    @property
    def text_failures(self) -> list[Issue]:
        """只能由 LLM 重写的问题（切点、锚点、否定式）。策略层不动 prompt 散文。"""
        return ([i for i in self.issues if i.level == "hard" and i.owner == "text"]
                + [i for i in self.reference_grounding if i.level == "hard"])

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.profile.kind, "target_duration_s": self.target_duration_s,
                "changes": self.changes,
                "fixed": [i.to_dict() for i in self.initial_issues
                          if i.rule not in {j.rule for j in self.issues}],
                "hard_failures": [i.to_dict() for i in self.hard_failures],
                "text_failures": [i.to_dict() for i in self.text_failures],
                "soft_notes": [i.to_dict() for i in self.issues if i.level == "soft"],
                "reference_grounding": {
                    "hard": [i.to_dict() for i in self.reference_grounding if i.level == "hard"],
                    "soft": [i.to_dict() for i in self.reference_grounding if i.level == "soft"],
                    "ok": not [i for i in self.reference_grounding if i.level == "hard"],
                },
                "shoot_compat": [i.to_dict() for i in self.shoot_compat],
                "duration_budget": dict(self.duration_budget),
                # ok 只看"策略能不能对交付负责"；text_ok 看"文本够不够格"。
                # shoot_compat 里只有 hard（确定会被改写）才算失败，soft 是提示。
                "ok": not self.hard_failures and not [
                    i for i in self.shoot_compat if i.level == "hard"],
                "text_ok": not self.text_failures}


def _product_names(cast: Sequence[Mapping[str, Any]]) -> set[str]:
    return {str(c.get("name") or "").strip().lower() for c in cast
            if str(c.get("role") or "").strip().lower() in ("product", "item", "demo", "vehicle")}


def _shot_cast(shot: Mapping[str, Any]) -> list[str]:
    return [str(x) for x in (shot.get("cast") or []) if str(x).strip()]


# --------------------------------------------------------------------------- 零参考锚定
#
# 项目共同硬约束（directing_skill.md §16「Dreamrunner's First Rule」/
# modelscope_client.py:606「ZERO-REFERENCE ANCHORING (hard rule)」）：
#   **没有 ref_image 时，角色、场景、穿着、声音都必须有明确指向，不能只用形容词。**
#
# 它在原链里只是 prompt 里的一句话，没有任何代码校验——模型不写也没人知道。
# 下面把它拆成五件能查的事。查不了的（中文文本、场景专名）明确标 soft，不当通过。

_ANCHOR_VERB = re.compile(
    r"(?:reminiscent of|looks like|resembles|resembling|archetype of|in the spirit of|in the manner of|"
    r"modelled on|modeled on|styled after|drawn from|has the [^.;]{0,40}?face of|"
    r"with the [^.;]{0,30}?face of|cast in the mould of|cast in the mold of)", re.IGNORECASE)
_PROPER_HEAD = re.compile(r"\b([A-Z][a-zA-Z'’-]{1,}(?:\s+[A-Z][a-zA-Z'’-]{1,}){0,3})")
_VOICE_REF = re.compile(
    r"(?:vocal timbre|voice|delivery cadence)[^.;<]{0,100}?"
    r"(?:reminiscent of|like|of)\s+([A-Z][a-zA-Z'’-]+(?:\s+[A-Z][a-zA-Z'’-]+){0,3})")
_VOICE_TRAIT = re.compile(
    r"\b(?:calm|low|warm|cold|soft|husky|gravelly|bright|dry|flat|gentle|raspy|deep|"
    r"nasal|breathy|clipped|measured|slow|fast|quick)\b[^.;]{0,40}?"
    r"\b(?:voice|timbre|delivery|cadence|pace)\b", re.IGNORECASE)
#: MV 的声线由真实音轨决定（`<Audio 1>` + audio_slice），不是靠文字描述演员嗓音。
#: 这条路径必须认，否则会把"有歌可依"误判成"声音没有指向"。
_AUDIO_REF = re.compile(r"<Audio\s*1>|vocal audio reference|audio reference for", re.IGNORECASE)
_NEGATION = re.compile(
    r"\b(?:no human face|no figure|no person|no people|without people|without a face|"
    r"no vehicle|no hands|nobody in frame|empty of people|no human figure)\b",
    re.IGNORECASE)
_MODEL_NUMBER = re.compile(r"\b[A-Za-z][A-Za-z-]{1,}\s+[A-Z0-9][A-Za-z0-9-]{1,}\b")

_GARMENTS = {
    "coat", "jacket", "shirt", "dress", "suit", "uniform", "helmet", "trousers", "pants",
    "jeans", "skirt", "sweater", "knit", "raincoat", "boots", "shoes", "gloves", "hoodie",
    "trench", "blazer", "vest", "scarf", "cap", "hat", "goggles", "visor", "sneakers",
    "tank", "shorts", "sweatshirt", "parka", "jumpsuit", "overalls", "apron",
    "overcoat", "cardigan", "turtleneck", "pullover", "fleece", "anorak", "poncho",
}
_COLORS = {
    "black", "white", "grey", "gray", "slate", "yellow", "red", "blue", "green", "brown",
    "beige", "navy", "crimson", "orange", "silver", "gold", "olive", "cream", "charcoal",
    "ivory", "maroon", "tan", "khaki", "burgundy", "teal", "rust",
}
_STOP_PROPER = {
    "shot", "subject", "picture", "the", "a", "an", "at", "in", "on", "and", "but", "or",
    "while", "as", "his", "her", "their", "this", "that", "then", "when", "he", "she",
    "they", "it", "from", "with", "for", "into", "over", "under", "after", "before",
    "camera", "frame", "segment", "sequence", "lens", "light", "scene",
}

#: 产品识别不能只靠 role —— LLM 会把 "product" 回写成 "Supporting"。
#: 用描述里的物理名词兜底，并要求没有人物名词，避免把人物误判成产品。
_PRODUCT_WORDS = {
    "smartphone", "phone", "device", "product", "bottle", "vehicle", "automobile", "car",
    "motorcycle", "watch", "camera", "laptop", "tablet", "headphone", "earbud", "perfume",
    "sneaker", "shoe", "bag", "packaging", "can", "jar", "tube", "console", "drone",
}
_PERSON_WORDS = {"woman", "man", "girl", "boy", "person", "character", "actor", "actress",
                 "performer", "singer", "dancer", "child", "kid", "portrait", "face"}


_GROUP_HINT = re.compile(
    r"(ensemble|dancers|dancer\b|crowd|choir|group|band members|群舞|群演|舞群|人群)", re.IGNORECASE)


def _is_group_member(member: Mapping[str, Any]) -> bool:
    """群舞/人群成员：锚一张脸会把六个人锚成同一张脸，是缺陷不是锚定。"""
    text = (f"{member.get('name') or ''} {member.get('role') or ''} "
            f"{member.get('description') or ''}").lower()
    return bool(_GROUP_HINT.search(text))


def _looks_like_product(member: Mapping[str, Any]) -> bool:
    text = f"{member.get('name') or ''} {member.get('description') or ''}".lower()
    if not any(word in text for word in _PRODUCT_WORDS):
        return False
    return not any(word in text for word in _PERSON_WORDS)


def _prompt_of(shot: Mapping[str, Any]) -> str:
    settings = ((shot.get("generation") or {}).get("settings") or {})
    return str(settings.get("prompt") or shot.get("prompt") or shot.get("intent") or "")


def _is_mostly_english(text: str) -> bool:
    letters = [c for c in (text or "") if c.isalpha()]
    if not letters:
        return False
    ascii_letters = sum(1 for c in letters if c.isascii())
    return ascii_letters / len(letters) >= 0.5


def _proper_nouns(text: str) -> set[str]:
    out: set[str] = set()
    for match in _PROPER_HEAD.finditer(text or ""):
        phrase = match.group(1).strip()
        if phrase.split()[0].lower() in _STOP_PROPER:
            continue
        out.add(phrase)
    return out


def _has_likeness_anchor(text: str, name: str = "") -> tuple[bool, str]:
    """人物 likeness 锚点：**同一句**里既要有人物名，又要有 `... of <专名>`。

    为什么必须绑名字：`reminiscent of The Lighthouse (2019)` 是**风格**引用，
    不绑人物就会被当成"这个角色已经有锚点"，于是真正漏写的镜头反而通过。
    """
    for sentence in re.split(r"(?<=[.;])\s+|\n", text or ""):
        if name:
            lowered = sentence.lower()
            if name.lower() not in lowered and "subject" not in lowered:
                continue
        for verb in _ANCHOR_VERB.finditer(sentence):
            tail = sentence[verb.end():verb.end() + 80]
            match = _PROPER_HEAD.search(tail)
            while match:
                phrase = match.group(1).strip()
                if phrase.split()[0].lower() not in _STOP_PROPER:
                    return True, phrase
                match = _PROPER_HEAD.search(tail, match.end())
    return False, ""


_MATERIALS = {
    "leather", "wool", "cotton", "silk", "denim", "technical", "linen", "suede",
    "nylon", "canvas", "tweed", "cashmere", "satin", "velvet", "mesh", "rubber",
}


def _wardrobe_tokens(text: str) -> set[str]:
    """提取「颜色 + 服装」token。

    只看紧邻两词，并跳过材质词：`black leather jacket` → `black jacket`，
    `her coat is cut like ... a beige wool coat` → `coat` / `beige coat`。
    窗口放大会被 `short black hair` 里的 black 污染，把两件不同的外套判成同一件。
    """
    words = re.findall(r"[a-z][a-z'’-]+", (text or "").lower())
    out: set[str] = set()
    for index, word in enumerate(words):
        base = word.rstrip("s")
        if base not in _GARMENTS and word not in _GARMENTS:
            continue
        color = ""
        for prev in reversed(words[max(0, index - 2):index]):
            if prev in _MATERIALS:
                continue
            parts = re.split(r"[-_]", prev)
            hit = next((p for p in parts if p in _COLORS), "")
            if hit:
                color = hit
                break
        out.add(f"{color} {base}".strip())
    return out


def _has_model_assertion(text: str) -> bool:
    """产品必须是型号断言；`looks like a ...` 是比喻，会让模型每次重新发明物件。"""
    if re.search(r"looks like a|resembles a|similar to a", text or "", re.IGNORECASE):
        return False
    return bool(_MODEL_NUMBER.search(text or "") or re.search(r"\b[A-Z]{2,}[- ]?\d{2,}\b", text or ""))


def check_reference_grounding(plan: Mapping[str, Any], kind: str,
                              cast: Sequence[Mapping[str, Any]] | None = None) -> list[Issue]:
    """零参考锚定：无 ref_image 时，人物/服装/声音/产品/场景是否都有明确指向。

    五条规则，全部可判定；判定不了的降为 soft 并写明原因（不假装 pass）：

    | 规则 | 判什么 | 级别 |
    |---|---|---|
    | `zero_ref_likeness` | 无图人物每镜都有 `reminiscent of <专名>` | hard |
    | `zero_ref_wardrobe` | 同一人物跨镜头的服装 token 逐字复用 | hard |
    | `zero_ref_voice` | 有台词的角色声明音色原型 | hard（有音色描写则 soft） |
    | `zero_ref_product` | 产品/车辆写成型号，不写成比喻 | hard |
    | `positive_description` | 不出现 `no human face` 之类否定式 | hard |

    中文为主的 prompt 只能查否定式，其余标 soft：正则判不了中文的专名与服装 token。
    """
    issues: list[Issue] = []
    shots = list(plan.get("shots") or [])
    cast = list(cast if cast is not None else (plan.get("cast") or []))
    by_name = {str(c.get("name") or "").strip().lower(): c for c in cast}
    # 非人类角色不查 likeness/wardrobe：它们各自有别的规则（产品查型号，场景查地标）
    non_human = {"product", "item", "demo", "vehicle", "place", "location", "set",
                 "object", "prop"}

    def is_referenced(member: Mapping[str, Any]) -> bool:
        return bool(member.get("master") or member.get("images") or member.get("has_reference"))

    # 人物在哪些镜头出现
    appearances: dict[str, list[tuple[int, str, str]]] = {}
    for index, shot in enumerate(shots, 1):
        text = _prompt_of(shot)
        for name in _shot_cast(shot):
            key = name.strip().lower()
            member = by_name.get(key) or {"name": name}
            if is_referenced(member):
                continue
            if str(member.get("role") or "").strip().lower() in non_human:
                continue
            if _looks_like_product(member):
                continue  # LLM 会把 product 回写成 Supporting，role 不可靠
            if _is_group_member(member):
                continue  # 群舞/人群不锚单张脸（6 人同脸是缺陷）；一致性由 R2 服装逐字复用保证
            appearances.setdefault(key, []).append((index, text, name))

    for key, rows in appearances.items():
        display = rows[0][2]
        english = [r for r in rows if _is_mostly_english(r[1])]
        if not english:
            issues.append(Issue(
                "zero_ref_likeness", "soft", display,
                f"{len(rows)} 个镜头无参考图，但 prompt 不是英文，正则判不了专名锚点；需人工确认"))
            issues.append(Issue(
                "zero_ref_wardrobe", "soft", display,
                "非英文 prompt：服装 token 逐字复用无法自动判定"))
            continue

        # R1 likeness
        if len(english) < len(rows):
            issues.append(Issue(
                "zero_ref_likeness", "soft", display,
                f"{len(rows) - len(english)} 个镜头的 prompt 非英文，未自动检查锚点"))
        missing = [i for (i, text, _n) in english if not _has_likeness_anchor(text, display)[0]]
        if missing:
            issues.append(Issue(
                "zero_ref_likeness", "hard", display,
                f"镜头 {missing} 没有 `reminiscent of/looks like <专名>` 锚点；"
                f"无参考图时只用形容词，模型每次会生成另一个人"))
        # R2 wardrobe
        if len(english) > 1:
            sets = [(i, _wardrobe_tokens(text)) for (i, text, _n) in english]
            non_empty = [(i, tokens) for (i, tokens) in sets if tokens]
            if len(non_empty) >= 2:
                # 优先比「颜色+服装」；裸服装词（coat/jacket）在 subject_definitions 里
                # 是同一句模板，比它会把两件不同的外套判成同一件。
                colored = [(i, {t for t in tokens if " " in t}) for i, tokens in non_empty]
                pools = [t for _i, t in colored if t]
                compare = colored if len(pools) >= 2 else non_empty
                candidates = [t for _i, t in compare if t]
                # 多数一致即可：同一件衣服在不同镜头会被写成 bomber / jacket / 省略颜色，
                # 要求"所有镜头交集非空"会把同一件夹克判成换装。
                counter: Counter[str] = Counter()
                for tokens in candidates:
                    counter.update(tokens)
                need = max(2, math.ceil(len(candidates) * 0.6))
                shared = {t for t, count in counter.items() if count >= need}
                if not shared:
                    issues.append(Issue(
                        "zero_ref_wardrobe", "hard", display,
                        f"镜头 {[i for i, _t in non_empty]} 里没有任何一个服装 token "
                        f"出现超过 {need} 次（{['/'.join(sorted(t)) or '空' for _i, t in non_empty]}）；"
                        f"同一人物会换衣服"))
            elif not non_empty:
                issues.append(Issue(
                    "zero_ref_wardrobe", "soft", display,
                    "所有出现镜头都没写具体服装（只有动作/情绪），无法判定服装一致性"))

    # R3 声音：有台词就必须有音色原型，且跨镜头必须统一参考点（防止配音各镜音色不一）
    voice_actors_seen: list[tuple[int, str]] = []
    voice_trait_shots: list[int] = []
    for index, shot in enumerate(shots, 1):
        lines = shot.get("dialogue") or []
        if not lines:
            continue
        text = _prompt_of(shot)
        if not _is_mostly_english(text):
            issues.append(Issue("zero_ref_voice", "soft", f"shot{index}",
                                "非英文 prompt：声音锚点无法自动判定"))
            continue
        v_match = _VOICE_REF.search(text)
        if v_match:
            voice_actors_seen.append((index, v_match.group(1).strip()))
            continue
        if _AUDIO_REF.search(text) and shot.get("audio_slice"):
            continue  # 有真实音轨：声线由音频决定，已有明确指向
        if _VOICE_TRAIT.search(text):
            voice_trait_shots.append(index)
            issues.append(Issue(
                "zero_ref_voice", "soft", f"shot{index}",
                "有音色形容词但没有外部参考原型（`vocal timbre ... reminiscent of <演员>`）；"
                "跨镜头可能听起来不是同一个人"))
            continue
        issues.append(Issue(
            "zero_ref_voice", "hard", f"shot{index}",
            "该镜头有台词，但 prompt 没有写明音色/语速/参考原型；"
            "生成结果是随机嗓音"))

    # R3.1 跨镜头声音参考点统一性检验（防止各镜头音色不一）
    if len(voice_actors_seen) > 1:
        distinct_actors = list(dict.fromkeys(a.lower() for _, a in voice_actors_seen))
        if len(distinct_actors) > 1:
            drift_details = [f"shot{idx}: {act}" for idx, act in voice_actors_seen]
            issues.append(Issue(
                "zero_ref_voice_cross_shot_drift", "hard", "all_shots",
                f"跨分镜声音参考点不一致：{drift_details}。全片必须统一使用同一个配音原型（Famous Voice Actor Reference），"
                f"否则各分镜配音音色会随机变化！"
            ))

    # R3.2 声音参考点脱落检验：如果已有统一配音原型，后续镜头有台词却只用了形容词
    if voice_actors_seen and voice_trait_shots:
        master_voice = voice_actors_seen[0][1]
        for dropped_idx in voice_trait_shots:
            issues.append(Issue(
                "zero_ref_voice_missing_anchor", "hard", f"shot{dropped_idx}",
                f"该镜头有台词但丢失了已绑定的配音原型（未指明 {master_voice}）；"
                f"全片所有有声分镜必须逐字复用同一个声音参考点。"
            ))

    # R3.5 视觉画风与介质一致性检验 (zero_ref_imagery_drift)
    for index, shot in enumerate(shots, 1):
        text = _prompt_of(shot)
        if not text:
            continue
        low = text.lower()
        if any(tok in low for tok in ["cartoon", "anime style", "stylized 3d", "3d cgi", "spirited away", "your name", "suzume", "cel-green", "cel shading"]):
            issues.append(Issue(
                "zero_ref_imagery_drift", "hard", f"shot{index}",
                f"镜头 {index} 包含冲突画风或动漫词元；实拍片严禁引用动漫作品，必须引用真人电影原型并保持统一的 35mm 胶片画风"
            ))

    # R3.6 环境音纯净度与 BGM 抑制 (zero_ref_soundscape_music_leak)
    for index, shot in enumerate(shots, 1):
        text = _prompt_of(shot)
        if "overall_soundscape:" in text:
            sound_part = text.split("overall_soundscape:", 1)[1]
            if "non_diegetic_music:" in sound_part:
                sound_part = sound_part.split("non_diegetic_music:", 1)[0]
            if re.search(r"\b(?:music|soundtrack|melody|bgm)\b", sound_part, re.IGNORECASE):
                issues.append(Issue(
                    "zero_ref_soundscape_music_leak", "hard", f"shot{index}",
                    f"镜头 {index} 的 overall_soundscape 出现了音乐词元；环境音只允许纯物理声效 (diegetic foley)，严禁出现 music"
                ))

    # R3.7 运动矢量与背景视差光流一致性检验 (zero_ref_motion_vector_drift)
    for index, shot in enumerate(shots, 1):
        text = _prompt_of(shot)
        if not text:
            continue
        # 检查背反光学视差描述（如奔跑向右时，静止背景向右掠过）
        if re.search(r"(?i)\b(?:pillars?|trees?|scenery|lanterns?)\s+(?:strobe|pass|scroll|move)\s+past\s+screen-right\b", text):
            issues.append(Issue(
                "zero_ref_motion_vector_drift", "hard", f"shot{index}",
                f"镜头 {index} 存在倒置的背景光学视差（向右奔跑时背景不能向右后退）；背景物体必须自右向左后退 (screen-left in natural optical parallax)"
            ))

    # R4 产品型号
    for index, shot in enumerate(shots, 1):
        text = _prompt_of(shot)
        for name in _shot_cast(shot):
            member = by_name.get(name.strip().lower()) or {}
            role = str(member.get("role") or "").strip().lower()
            if role not in PRODUCT_LIKE and role not in ("vehicle",) \
                    and not _looks_like_product(member):
                continue
            if is_referenced(member):
                continue
            if not _has_model_assertion(text):
                issues.append(Issue(
                    "zero_ref_product", "hard", f"shot{index}",
                    f"产品「{name}」没有写成型号断言（或用了 looks like a 比喻）；"
                    f"模型会在每个镜头重新发明这个物件"))

    # R5 正面描述（T2VA 严格正向）
    for index, shot in enumerate(shots, 1):
        hit = _NEGATION.search(_prompt_of(shot))
        if hit:
            issues.append(Issue(
                "positive_description", "hard", f"shot{index}",
                f"出现否定式「{hit.group(0)}」；MiniMax-H3 会把名词画出来，"
                f"缺失要用「描述空景」表达"))

    # R6 参考图使用声明：有参考图的成员在画面中出现的段，必须声明用了参考图，
    # 且 prompt 里写锚定语——否则渲染层不知道该不该传图，模型也不会保持外观一致。
    # （拍鹿/月光/霓虹这类"用手机拍"的镜头，手机入镜 = 要用手机的参考图。）
    for member in cast:
        if not is_referenced(member):
            continue
        name = str(member.get("name") or "").strip()
        if not name:
            continue
        low = name.lower()
        missing_field, missing_anchor = [], []
        for index, shot in enumerate(shots, 1):
            prompt_text = _prompt_of(shot)
            # "画面出现"的两个信号：cast 列表列出成员，或 prompt 专名提到成员
            #（LLM 偶尔会把成员从 cast 漏掉但 prompt 里写了——同样需要参考图）
            in_cast = low in [c.strip().lower() for c in _shot_cast(shot)]
            in_prompt = low in prompt_text.lower()
            if not in_cast and not in_prompt:
                continue
            declared = low in [str(x).strip().lower() for x in (shot.get("reference_image") or [])]
            anchored = "matches the provided reference image" in prompt_text.lower()
            if not declared:
                missing_field.append(index)
            if not anchored:
                missing_anchor.append(index)
        if missing_field:
            issues.append(Issue(
                "reference_usage_field", "hard", name,
                f"镜头 {missing_field} 画面出现「{name}」（有参考图）但 reference_image 未声明；"
                f"渲染层将不知道该传图，外观一致性会丢失"))
        if missing_anchor:
            issues.append(Issue(
                "reference_usage_anchor", "hard", name,
                f"镜头 {missing_anchor} 的 prompt 没有写「matches the provided reference image」"
                f"锚定语；模型不会把图里的外观带进画面"))

    # R7 给用户的分镜说明（仅供理解，非字幕/旁白）——缺失只提醒，不阻断
    for index, shot in enumerate(shots, 1):
        if not str(shot.get("explanation") or "").strip():
            issues.append(Issue(
                "explanation_missing", "soft", f"shot{index}",
                "缺「explanation」：一句给用户看的说明（这不是字幕/旁白）"))

    # 这几条都只能靠重写 prompt 修，不归策略层
    for item in issues:
        item.owner = "text"
    return issues


def check_kind_rules(plan: Mapping[str, Any], profile: KindProfile,
                     *, target_duration_s: float,
                     lyrics: Sequence[Mapping[str, Any]] | None = None) -> list[Issue]:
    """按 kind 的硬/软规则体检。只读，不改 plan。"""
    shots = list(plan.get("shots") or [])
    issues: list[Issue] = []
    total = sum(float(s.get("duration_s") or 0.0) for s in shots)
    lo, hi = profile.segment_bounds

    if abs(total - target_duration_s) > 0.05:
        issues.append(Issue("total_duration", "hard", "plan",
                            f"合计 {total:.2f}s ≠ 目标 {target_duration_s:.2f}s", fixable=True))

    for index, shot in enumerate(shots, 1):
        dur = float(shot.get("duration_s") or 0.0)
        if not lo <= dur <= hi:
            issues.append(Issue("segment_bounds", "hard", f"shot{index}",
                                f"{dur:.2f}s 不在 {lo}–{hi}s", fixable=True))
        cuts = shot_cuts(shot)
        # 段长本身放不下 2 个 ≥1.5s 的切点时，单切是唯一合法解（档位里有 2.333s 这种短段）
        lower_cuts = CUTS_PER_SEGMENT[0] if dur >= 2 * CUT_SECONDS[0] - 1e-6 else 1
        if len(cuts) and not lower_cuts <= len(cuts) <= CUTS_PER_SEGMENT[1]:
            issues.append(Issue("cuts_per_segment", "hard", f"shot{index}",
                                f"{len(cuts)} 个切点，要求 {lower_cuts}–{CUTS_PER_SEGMENT[1]}"
                                f"（段长 {dur:.2f}s）",
                                owner="text"))
        # 切点下限跟着段长走：段只有 2.33s 时，两切各 1.17s 就是物理上限
        floor_s = min(CUT_SECONDS[0], dur / max(1, len(cuts))) if cuts else CUT_SECONDS[0]
        for a, b in cuts:
            length = b - a
            if not floor_s - 1e-6 <= length <= CUT_SECONDS[1] + 1e-6:
                # soft：原 prompt 写的是 "roughly 1.5s-3.5s"，属于剪辑风格；
                # 真正会挡住出片的是时长/帧数，不是切点均匀度。
                issues.append(Issue("cut_seconds", "soft", f"shot{index}",
                                    f"切点 {a:.2f}-{b:.2f}s 长 {length:.2f}s，"
                                    f"建议 {floor_s:.2f}–3.5s",
                                    owner="text"))
        if len(cuts) >= 2:
            lengths = [b - a for a, b in cuts]
            mean = sum(lengths) / len(lengths)
            spread = (max(lengths) - min(lengths)) / mean if mean else 0.0
            if spread < CUT_VARIANCE:
                issues.append(Issue("cut_variance", "soft", f"shot{index}",
                                    f"段内切点长度差异 {spread:.2f} < 1/3（等拍剪辑）",
                                owner="text"))

    if profile.kind == "ad":
        if shots:
            last = shots[-1]
            if str((last.get("generation") or {}).get("template") or last.get("template") or "") != "fl2v":
                issues.append(Issue("final_segment_fl2v_5s", "hard", f"shot{len(shots)}",
                                    "尾镜模板不是 fl2v", fixable=True))
            # 执行层会强制 5.0s；5.0 渲染出来是 5.167s，两者是同一件事（同一秒值）。
            rendered_last = snap_duration(last.get("duration_s") or 0.0)
            if abs(rendered_last - snap_duration(5.0)) > 1e-9:
                issues.append(Issue("final_segment_fl2v_5s", "hard", f"shot{len(shots)}",
                                    f"尾镜 {last.get('duration_s')}s 渲染成 {rendered_last}s "
                                    f"≠ 5.167s（5.0s 的实际结果）", fixable=True))
        products = _product_names(plan.get("cast") or [])
        # 80/20 的"出现"指**产品作为展示主体**（特写/packshot 语义）。
        # 产品作为**拍摄工具入镜**（手持/屏幕亮起，已声明 reference_image 以锁外观）
        # 不是产品展示——那是参考图使用声明的一部分，不能误判成违规。
        _DISPLAY = re.compile(
            r"(packshot|product\s+(?:close-?up|closeup|hero|showcase|reveal)|"
            r"hero\s+(?:shot|reveal)\s+of\s+the\s+\w+|the\s+phone\s+lies|"
            r"screen\s+lights\s+up.*(?:line|logo|text))", re.IGNORECASE)
        for index, shot in enumerate(shots[:-1], 1):
            prompt_text = _prompt_of(shot)
            hit = [c for c in _shot_cast(shot) if c.strip().lower() in products]
            if not hit:
                continue
            declared = all(c.strip().lower() in
                           [str(x).strip().lower() for x in (shot.get("reference_image") or [])]
                           for c in hit)
            display = bool(_DISPLAY.search(prompt_text))
            if declared and not display:
                continue  # 工具入镜，且已声明参考图：合法
            issues.append(Issue(
                "product_only_in_final", "hard", f"shot{index}",
                ("产品展示语义出现在非尾镜（80/20 揭示规则）" if display else
                 f"产品 {hit} 出现在非尾镜且未声明 reference_image（80/20 揭示规则）")))

    if profile.kind == "music_video":
        cursor = 0.0
        for index, shot in enumerate(shots, 1):
            span = shot.get("audio_slice")
            if not span or len(span) != 2:
                issues.append(Issue("audio_slice_contiguous", "hard", f"shot{index}",
                                    "缺 audio_slice", fixable=True))
                cursor += float(shot.get("duration_s") or 0.0)
                continue
            start, end = float(span[0]), float(span[1])
            if abs(start - cursor) > 0.05:
                issues.append(Issue("audio_slice_contiguous", "hard", f"shot{index}",
                                    f"起点 {start:.2f}s ≠ 上一段终点 {cursor:.2f}s", fixable=True))
            if abs((end - start) - float(shot.get("duration_s") or 0.0)) > 0.05:
                issues.append(Issue("audio_slice_contiguous", "hard", f"shot{index}",
                                    "音轨切片长度 ≠ 段长", fixable=True))
            cursor = end
        if lyrics:
            boundaries = [0.0] + [float(item.get("end_s") or 0.0) for item in lyrics]
            for index, shot in enumerate(shots, 1):
                end = cursor_of(shots, index)
                if not any(abs(end - b) <= 0.15 for b in boundaries):
                    issues.append(Issue("lyric_boundary_lock", "hard", f"shot{index}",
                                        f"段尾 {end:.2f}s 未落在歌词行边界（±0.15s）"))

    if profile.kind == "trailer":
        durations = [float(s.get("duration_s") or 0.0) for s in shots]
        for index, (a, b) in enumerate(zip(durations, durations[1:]), 1):
            if b > a + 1e-6:
                issues.append(Issue("accelerating_tempo", "soft", f"shot{index}->{index + 1}",
                                    f"时长 {a:.2f}s → {b:.2f}s，未加速（可接受但不符合预告片节奏）"))

    if profile.kind == "story":
        covered = 0.0
        for index, shot in enumerate(shots, 1):
            lines = shot.get("dialogue") or []
            if not any(str(item.get("note") or "").lower() in ("voiceover", "vo", "narration")
                       for item in lines if isinstance(item, dict)):
                issues.append(Issue("voiceover_coverage", "soft", f"shot{index}",
                                    "该段没有旁白（绘本类通常每段都有）"))
            covered += float(shot.get("duration_s") or 0.0)
    return issues


def cursor_of(shots: Sequence[Mapping[str, Any]], index: int) -> float:
    """前 index 段（1-based）的累计时长。"""
    return sum(float(s.get("duration_s") or 0.0) for s in shots[:index])


PLACE_LIKE = {"place", "location", "set", "object", "prop", "vehicle"}
PRODUCT_LIKE = {"product", "item", "demo"}


def derive_execution(shot: Mapping[str, Any], cast: Sequence[Mapping[str, Any]],
                     kind: str, is_last: bool) -> dict[str, Any]:
    """预演 `Director._task_shoot` 会把这颗镜头执行成什么。

    这一步很关键：**计划层的 `generation.template` 基本是装饰**。
    `_task_plan` 无论 LLM 说什么都写 `gen_video`（director.py:513），
    真正的模板是执行阶段按 kind / 角色 / title 推导出来的（:843/:846/:850）。

    返回 confidence：
    - ``certain``：只看 kind/角色/title/时长就能确定（与是否有参考图无关）；
    - ``predicted``：还取决于该角色在 store 里有没有 `master`，计划层看不到。
    """
    title = str(shot.get("title") or "").lower()
    declared = str((shot.get("generation") or {}).get("template")
                   or shot.get("template") or "")
    duration = float(shot.get("duration_s") or 0.0)
    cast_names = _shot_cast(shot)
    by_name = {str(c.get("name") or "").strip().lower(): c for c in cast or []}
    roles = [str((by_name.get(n.strip().lower()) or {}).get("role") or "").strip().lower()
             for n in cast_names]
    has_product = any(r in PRODUCT_LIKE for r in roles)
    has_person = any(r and r not in PLACE_LIKE and r not in PRODUCT_LIKE for r in roles)
    reasons: list[str] = []

    if str(shot.get("is_fl2v")) == "True" or shot.get("is_fl2v") is True:
        reasons.append("is_fl2v 标记")
        return {"template": "fl2v", "duration_s": min(duration, 10.0),
                "reason": reasons, "confidence": "certain"}
    if kind == "ad" and is_last:
        reasons.append("ad 尾镜（director.py:843）")
        return {"template": "fl2v", "duration_s": min(duration, 10.0),
                "reason": reasons, "confidence": "certain"}
    if "packshot" in title:
        reasons.append("title 含 packshot（director.py:846）")
        return {"template": "fl2v", "duration_s": min(duration, 10.0),
                "reason": reasons, "confidence": "certain"}
    if has_product:
        reasons.append("存在 product/item/demo 角色（director.py:850）")
        return {"template": "fl2v", "duration_s": 5.0, "reason": reasons,
                "confidence": "certain"}
    if has_person:
        reasons.append("有人物角色：若其 master 存在则走 r2v")
        return {"template": "r2v" if declared in ("r2v", "fl2v") else "r2v",
                "duration_s": min(duration, 10.0), "reason": reasons,
                "confidence": "predicted"}
    reasons.append("无人物/产品角色 → 纯文生视频")
    return {"template": "gen_video", "duration_s": min(duration, 10.0),
            "reason": reasons, "confidence": "certain"}


def check_shoot_compat(shots: Sequence[Mapping[str, Any]], kind: str,
                       cast: Sequence[Mapping[str, Any]] | None = None) -> list[Issue]:
    """计划与执行的对账：`_task_shoot` 会不会把我的计划改成别的？

    - ``certain`` 级别的差异 → hard（一定会不一致，必须改计划或改执行）；
    - ``predicted`` 级别的差异 → soft（取决于参考图是否存在，提示即可）。
    """
    issues: list[Issue] = []
    total = len(shots)
    for index, shot in enumerate(shots, 1):
        derived = derive_execution(shot, cast or [], kind, index == total)
        declared = str((shot.get("generation") or {}).get("template")
                       or shot.get("template") or "")
        duration = float(shot.get("duration_s") or 0.0)
        if duration > 10.0 + 1e-6:
            issues.append(Issue("shoot_clamps_duration", "hard", f"shot{index}",
                                f"{duration:.2f}s 会被 min(...,10.0) 截断"))
        if abs(duration - derived["duration_s"]) > 1e-6 and derived["confidence"] == "certain":
            issues.append(Issue("shoot_rewrites_duration", "hard", f"shot{index}",
                                f"计划 {duration:.2f}s，执行会是 {derived['duration_s']:.2f}s"
                                f"（{derived['reason'][-1]}）"))
        if declared and declared != derived["template"]:
            level = "hard" if derived["confidence"] == "certain" else "soft"
            issues.append(Issue("shoot_derives_template", level, f"shot{index}",
                                f"计划 {declared}，执行会是 {derived['template']}"
                                f"（{derived['reason'][-1]}）"))
    return issues


# --------------------------------------------------------------------------- 重排
def _retime_shot(shot: dict[str, Any], new_duration: float) -> tuple[bool, str]:
    """把一段改到新时长：按比例缩放 sub_shots，并重写 prompt 里的时间码。

    返回 (成功, 原因)。任何一步对不上就**不改**——宁可报冲突，也不留下
    "文本说 3 秒、实际 2.4 秒"的裂缝。
    """
    old = float(shot.get("duration_s") or 0.0)
    if old <= 0 or abs(new_duration - old) < 1e-9:
        return True, "unchanged"
    ratio = new_duration / old
    subs = shot.get("sub_shots") or []
    if subs:
        for item in subs:
            pair = parse_timing(str(item.get("timing") or ""))
            if not pair:
                return False, "unparsable_timing"
            a, b = pair[0] * ratio, pair[1] * ratio
            item["timing"] = format_timing(a, b)
    prompt = str(shot.get("prompt") or "")
    timecodes = list(_TIMECODE.finditer(prompt))
    expected = max(0, len(subs) - 1)
    if timecodes and len(timecodes) != expected:
        return False, f"timecode_count_{len(timecodes)}_vs_cuts_{expected}"
    if timecodes:
        new_starts, cursor = [], 0.0
        for item in subs[:-1]:
            pair = parse_timing(str(item.get("timing") or ""))
            if not pair:
                return False, "unparsable_timing"
            cursor += pair[1] - pair[0]
            new_starts.append(cursor)
        pieces, last = [], 0
        for match, start in zip(timecodes, new_starts):
            pieces.append(prompt[last:match.start()])
            pieces.append(f"At {format_timecode(start)}")
            last = match.end()
        pieces.append(prompt[last:])
        shot["prompt"] = "".join(pieces)
    # 6 位而不是 3 位：档位是 124/24=5.166667，截到 3 位就与 RENDER_LADDER 对不上了
    shot["duration_s"] = round(new_duration, 6)
    return True, "retimed"


def reshape(plan: Mapping[str, Any], *, kind: str, brief: Mapping[str, Any],
            music: Mapping[str, Any] | None = None,
            lyrics: Sequence[Mapping[str, Any]] | None = None,
            allow_restructure: bool = False) -> ReshapeResult:
    """按 kind 的硬约束修补结构；**不合并、不拆分、不改文本**（除时间码）。

    ``allow_restructure`` 目前必须为 False：合并/拆分会让"段内绝对时间码"与
    prompt 的 `[Shot N] At mm:ss.mmm` 编号体系一起失效，需要先定"时间码契约"。
    """
    profile = KIND_PROFILES.get(kind) or KIND_PROFILES["free"]
    out = dict(plan)
    shots = [dict(s) for s in (plan.get("shots") or [])]
    for shot in shots:
        shot.setdefault("generation", {})
        shot["generation"] = dict(shot.get("generation") or {})
        if shot.get("template") and not shot["generation"].get("template"):
            shot["generation"]["template"] = shot["template"]
        if shot.get("is_fl2v"):
            shot["generation"]["template"] = shot["generation"].get("template") or "fl2v"

    target = float((music or {}).get("duration_s")
                   or brief.get("duration_s")
                   or sum(float(s.get("duration_s") or 0.0) for s in shots)
                   or profile.default_duration_s)
    result = ReshapeResult(plan=out, profile=profile, target_duration_s=target)
    if allow_restructure:
        result.issues.append(Issue("restructure_not_available", "hard", "plan",
                                   "合并/拆分需要先确定时间码契约；本次只做安全修补"))

    result.initial_issues = check_kind_rules({**out, "shots": shots}, profile,
                                             target_duration_s=target, lyrics=lyrics)

    # 1) ad：先把尾镜钉死成 5.0s + fl2v（这是原链的强制语义，其他分配都要绕开它）
    fixed_tail = 0.0
    if profile.kind == "ad" and shots:
        last = shots[-1]
        last["generation"]["template"] = "fl2v"
        last["is_fl2v"] = True
        old = float(last.get("duration_s") or 0.0)
        if abs(old - 5.0) > 1e-6:
            ok, why = _retime_shot(last, 5.0)
            result.changes.append({"where": f"shot{len(shots)}", "rule": "final_fl2v_5s",
                                   "from": round(old, 3), "to": 5.0,
                                   "applied": ok, "reason": why})
            if not ok:
                result.issues.append(Issue("final_segment_fl2v_5s", "hard",
                                           f"shot{len(shots)}", f"尾镜无法改成 5.0s：{why}"))
        fixed_tail = float(last.get("duration_s") or 0.0)

    rest = shots[:-1] if fixed_tail else shots
    rest_target = target - fixed_tail if fixed_tail else target
    lo, hi = profile.segment_bounds

    # 2) 越界夹取 + 总长按比例分配（都走同一条"能重定时才改"的路径）
    total = sum(float(s.get("duration_s") or 0.0) for s in rest)
    scale = (rest_target / total) if total else 1.0
    for index, shot in enumerate(rest, 1):
        old = float(shot.get("duration_s") or 0.0)
        new = old
        if not lo - 1e-6 <= old <= hi + 1e-6:
            new = min(max(old, lo), hi)
        if abs(total - rest_target) > 0.05:
            new = min(max(new * scale, lo), hi)
        if abs(new - old) < 1e-9:
            continue
        ok, why = _retime_shot(shot, new)
        rule = "segment_bounds" if not lo - 1e-6 <= old <= hi + 1e-6 else "total_duration"
        result.changes.append({"where": f"shot{index}", "rule": rule,
                               "from": round(old, 3), "to": round(new, 3),
                               "applied": ok, "reason": why})
        if not ok:
            result.issues.append(Issue(rule, "hard", f"shot{index}",
                                       f"无法安全重定时：{why}"))

    # 2.5) explanation（给用户看的分镜说明）是元数据、不是 prompt 散文——
    # LLM 偶尔会漏（music_video 实测 8 段全缺），缺了就由 intent 首句兜底。
    for index, shot in enumerate(shots, 1):
        if str(shot.get("explanation") or "").strip():
            continue
        intent = str(shot.get("intent") or "").strip()
        first = (intent.split(". ")[0] or str(shot.get("title") or ""))[:140]
        who = "、".join(_shot_cast(shot)) or "空镜"
        fallback = f"{first}（出场：{who}）"
        shot["explanation"] = fallback
        result.changes.append({"where": f"shot{index}", "rule": "explanation_fallback",
                               "from": "", "to": fallback[:60], "applied": True,
                               "reason": "LLM 漏输出，用 intent 首句兜底"})

    # 3) 帧档位对齐：成片帧数只能 17k+5，必须让 Σ帧 = round(T*24)
    #
    # 这一步是"完整时长"的关键。前面按秒分配只保证 Σduration_s = T，
    # 但渲染会逐段抬到 17k+5——5 段 6.0s 会变成 5×6.583=32.9s。
    # 只有在档位内分配且段数满足同余，成片才会正好是 T。
    lo_frames, hi_frames = _ladder_frames_for(*profile.segment_bounds)
    budget = allocate_durations(
        [float(s.get("duration_s") or 0.0) for s in shots], target,
        locked=({len(shots) - 1: snap_duration(5.0)}
                if profile.kind == "ad" and shots else None),
        lo_frames=lo_frames, hi_frames=hi_frames)
    result.duration_budget = budget
    for index, (shot, new_dur) in enumerate(zip(shots, budget["durations"]), 1):
        old = float(shot.get("duration_s") or 0.0)
        if abs(new_dur - old) < 1e-9:
            continue
        ok, why = _retime_shot(shot, new_dur)
        result.changes.append({"where": f"shot{index}", "rule": "render_ladder",
                               "from": round(old, 3), "to": round(new_dur, 3),
                               "applied": ok, "reason": why or "snap to 17k+5 frames"})
        if not ok:
            result.issues.append(Issue("render_ladder", "hard", f"shot{index}",
                                       f"无法吸到帧档位：{why}"))
    if not budget["ok"]:
        result.issues.append(Issue(
            "total_duration_exact", "hard", "plan",
            f"{budget['note']}；成片会 {budget['total_s']:.3f}s / 目标 {budget['target_s']:g}s",
            owner="structure"))

    # 4) mv：audio_slice 连续覆盖（只补缺失，不改已有）
    if profile.kind == "music_video":
        cursor = 0.0
        for index, shot in enumerate(shots, 1):
            dur = float(shot.get("duration_s") or 0.0)
            span = shot.get("audio_slice")
            if not span or len(span) != 2:
                shot["audio_slice"] = [round(cursor, 3), round(cursor + dur, 3)]
                result.changes.append({"where": f"shot{index}", "rule": "audio_slice",
                                       "from": None, "to": shot["audio_slice"],
                                       "applied": True, "reason": "filled"})
            cursor = round(cursor + dur, 3)

    out["shots"] = shots
    # 体检只看最终结果：修好的问题在 changes 里，修不好的留在这里
    result.issues = check_kind_rules(out, profile, target_duration_s=target, lyrics=lyrics)
    plan_cast = out.get("cast") or []
    for index, shot in enumerate(shots, 1):
        derived = derive_execution(shot, plan_cast, profile.kind, index == len(shots))
        if derived["confidence"] != "certain":
            continue
        declared = str(shot["generation"].get("template") or "")
        if declared != derived["template"]:
            shot["generation"]["template"] = derived["template"]
            result.changes.append({"where": f"shot{index}", "rule": "align_to_execution",
                                   "from": declared, "to": derived["template"],
                                   "applied": True, "reason": derived["reason"][-1]})
    # check_kind_rules 会整体覆盖 result.issues，帧预算的结论要在这之后再补
    if result.duration_budget and not result.duration_budget.get("ok", True):
        result.issues.append(Issue(
            "total_duration_exact", "hard", "plan",
            result.duration_budget.get("note", ""), owner="structure"))

    result.shoot_compat = check_shoot_compat(shots, profile.kind, plan_cast)
    # 共同硬约束：与 kind 无关，六种片型都要过（无 ref_image 时的零参考锚定）
    result.reference_grounding = check_reference_grounding(out, profile.kind, plan_cast)
    return result


def kind_report() -> dict[str, Any]:
    """给文档/CLI 用的六 kind 策略表。"""
    return {kind: profile.to_dict() for kind, profile in KIND_PROFILES.items()}


class GroundingError(RuntimeError):
    """strict 模式下，零参考锚定未通过——拒绝让这份计划进入生产。"""

    def __init__(self, issues: Sequence[Issue]):
        self.issues = list(issues)
        super().__init__(
            "零参考锚定未通过：" + "; ".join(f"{i.where}:{i.rule}" for i in self.issues[:6]))


def apply_to_plan(plan: Mapping[str, Any], *, kind: str, brief: Mapping[str, Any],
                  music: Mapping[str, Any] | None = None,
                  lyrics: Sequence[Mapping[str, Any]] | None = None,
                  strict_grounding: bool = False) -> tuple[dict[str, Any], ReshapeResult]:
    """`Director._task_plan` 的唯一接入点：一次调用，返回（新计划, 报告）。

    单独抽出来是为了能在不起 LLM、不起 store 的情况下测：
    接入层最容易出的错不是算错，而是"以为接上了其实没接"。
    """
    result = reshape(plan, kind=kind, brief=brief, music=music, lyrics=lyrics)
    if strict_grounding:
        hard = [i for i in result.reference_grounding if i.level == "hard"]
        if hard:
            raise GroundingError(hard)
    return result.plan, result
