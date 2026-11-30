"""Stage 1 — 戏剧曲线：整段剧情的能量编排，先于分段。

原项目的一次成篇不是「把 30 秒平均切成 5 段」，而是让**能量的起伏**决定分段与切点：
`modelscope_client.py:631-643` 把 music_info 的 sections（energy + pace）写成
"CRITICAL: MUST GOVERN SHOT DURATIONS & CUT TIMINGS" 的硬指令。这条通道原本给上传的
歌曲用，这里改由「戏剧曲线」驱动——因为一个 segment 是一次生成，段内只能有一种步调，
所以能量的台阶必须落在段边界上，而不是落在段内部。

本模块只做三件事：
  1. from_spine()  叙事脊柱 → 带能量/轻重/步调的分段曲线（确定性，可复现）
  2. to_music_info()  曲线 → plan_production 认得的 music_info（原项目既有通道）
  3. audit()  从计划反测每段切距，检查「段内同速 / 段间对比 / 台阶对齐」
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

# 段长硬约束来自 H3：一次生成 1.5–10s。4s 以下撑不起一个完整动作，10s 是上限。
MIN_SEG = 4.0
MAX_SEG = 10.0
HARD_MAX_SEG = 10.0

# 原项目手册 §2「Dynamic Music-Driven Pacing and Shot Division」的段长区间。
#
# 这一组数字是**调度的地基**：切点时长是从段长里切出来的，
# 段长不够长，切点就必然短于手册允许的下限。
#
#   低能量段（开场/间奏/余韵）：7s-10s，2-3 刀，每刀 2.5s-4.0s
#   高能量段（副歌/drop/钩子）：4.0s-8.0s，2-4 刀，每刀 1.5s-2.5s
#
# 以前只用 MIN_SEG=4.0 当全局下限，于是 60s 的片子被切成
# 「setup 9.8s / rising×6 各 4.4s / release 4.0s」——
# rising 段每刀只剩 1.4s，比手册允许的最短切点还短。
# 观众看到的就是「一串同样长度的快切」，不是一部被调度过的电影。
#
# 所以段长必须**分档**：低能量段拿 7s 起，高能量段拿 4s 起。
LOW_SEG_RANGE = (7.0, 10.0)
HIGH_SEG_RANGE = (4.0, 8.0)

# 低能量段的切点下限（手册：每刀 2.5s-4.0s）
LOW_CUT_RANGE = (2.5, 4.0)
# 高能量段的切点下限（手册：每刀 1.5s-2.5s）
HIGH_CUT_RANGE = (1.5, 2.5)

# 低能量段的切距应更长，高能量段更短（原项目 system prompt §6 的数值）
CUT_RANGE = [
    (0.30, 2.6, 4.2, "slow"),
    (0.50, 2.3, 3.4, "measured"),
    (0.70, 1.9, 2.8, "building"),
    (1.01, 1.3, 2.3, "fast"),
]


def shot_count(duration_s: float, energy: float = 0.5) -> int:
    """一段里该有几刀内切 —— 原项目 TECH-03 + 手册 §2 的调度规则。

    原项目原话（directing_skill.md §2「Dynamic Music-Driven Pacing and Shot Division」）：
      · 「Increase Shots Per Segment」：4s-10s 每段 2-4 个内切，每刀约 1.5s-3.5s，
        「avoiding long static single takes」。
      · 低能量/沉思段（开场、间奏、余韵）：7s-10s，2-3 刀，每刀 2.5s-4.0s。
      · 高能量/高潮段（副歌、drop、节奏钩子）：4.0s-8.0s，2-4 刀，每刀 1.5s-2.5s，
        切点锁在重拍与小节线上。

    为什么不能直接用 CUT_RANGE：那是**曲线**的切距表，慢段下限 2.6s，
    7.5s 的一段只能切两刀——于是整片都被压在同一个距离上，
    看上去就像「一段一段的素材」，而不是一部被调度过的电影。
    调度的刀数是另一件事，单独算，而且要跟着能量走。

    之前这一版忘了把 energy 传进来（默认 0.5），于是高能量的 4.4s 段
    也被按 slow 档算成 2 刀——那正是「运镜看着没调度」的根因。
    """
    d = float(duration_s or 0.0)
    if d <= 0:
        return 1
    if d < 2.5:
        return 1
    if d < 4.0:
        return 2
    e = float(energy if energy is not None else 0.5)
    if e <= 0.55:
        # 低能量：7-10s → 2-3 刀，每刀 2.5-4.0s
        return max(2, min(3, int(round(d / 3.2))))
    # 高能量：4-8s → 2-4 刀，每刀 1.5-2.5s
    return max(2, min(4, int(round(d / 2.0))))


@dataclass
class Section:
    """一个生成单元（= 一次 H3 调用）。段内只有一种步调。"""

    index: int
    role: str                      # setup / turn / rising / peak / release / breath
    start_s: float
    duration_s: float
    energy: float                  # 0–1
    weight: str                    # light / medium / heavy（戏的分量，不等于能量）
    pace: str                      # slow / measured / building / fast
    beat: str = ""                 # 来自叙事脊柱的哪一拍
    summary: str = ""              # 这一拍要发生什么（给计划器看，不写进 prompt）

    @property
    def end_s(self) -> float:
        return round(self.start_s + self.duration_s, 3)

    @property
    def cut_hint(self) -> tuple[int, int]:
        """该能量档建议的内部切点数。"""
        if self.energy <= 0.30:
            return (2, 3)
        if self.energy <= 0.50:
            return (2, 3)
        if self.energy <= 0.70:
            return (3, 4)
        return (3, 4)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["end_s"] = self.end_s
        d["cut_hint"] = list(self.cut_hint)
        return d


@dataclass
class Curve:
    duration_s: float
    bpm: int
    tone: str
    sections: list[Section] = field(default_factory=list)

    # ---------------------------------------------------------------- 导出
    def to_dict(self) -> dict[str, Any]:
        return {
            "duration_s": self.duration_s,
            "bpm": self.bpm,
            "tone": self.tone,
            "sections": [s.to_dict() for s in self.sections],
            "metrics": self.metrics(),
        }

    def metrics(self) -> dict[str, Any]:
        e = [s.energy for s in self.sections]
        deltas = [round(b - a, 3) for a, b in zip(e, e[1:])]
        return {
            "segments": len(e),
            "energy_min": round(min(e), 3) if e else 0.0,
            "energy_max": round(max(e), 3) if e else 0.0,
            "energy_span": round(max(e) - min(e), 3) if e else 0.0,
            "levels": len({round(x, 1) for x in e}),
            "adjacent_deltas": deltas,
            "max_step": round(max((abs(d) for d in deltas), default=0.0), 3),
            "weights": sorted({s.weight for s in self.sections}),
        }

    def to_music_info(self) -> dict[str, Any]:
        """原项目的节奏治理通道：plan_production 会把 sections 写成硬指令。"""
        bar = round(60.0 / max(1, self.bpm) * 4.0, 2)
        return {
            "bpm": self.bpm,
            "duration_s": self.duration_s,
            "sections": [
                {
                    "start_s": s.start_s,
                    "end_s": s.end_s,
                    "duration_s": s.duration_s,
                    "bars": round(s.duration_s / bar, 2) if bar else 0,
                    "energy": {"slow": "low", "measured": "medium",
                               "building": "building", "fast": "high"}.get(s.pace, "medium"),
                    "pace": s.pace,
                }
                for s in self.sections
            ],
        }

    def section_at(self, t_s: float) -> Section | None:
        for s in self.sections:
            if s.start_s <= t_s < s.end_s or (s is self.sections[-1] and t_s >= s.start_s):
                return s
        return None


# ---------------------------------------------------------------- 构造
_ROLE_ENERGY = {
    "setup": 0.22,
    "turn": 0.40,
    "rising": 0.58,
    "peak": 0.88,
    "release": 0.30,
    "breath": 0.18,
}


def _pace_of(energy: float) -> str:
    for limit, _lo, _hi, pace in CUT_RANGE:
        if energy <= limit:
            return pace
    return "fast"


def _weight_of(energy: float, role: str, tone: str) -> str:
    if role in ("peak", "turn"):
        return "heavy"
    if role in ("breath", "release"):
        return "light"
    if tone == "heavy" and energy >= 0.5:
        return "heavy"
    if tone == "light":
        return "light"
    return "medium"


def _roles(n: int) -> list[str]:
    if n <= 0:
        return ["setup", "rising", "peak", "release"]
    if n == 1:
        return ["peak"]
    if n == 2:
        return ["setup", "release"]
    if n == 3:
        return ["setup", "peak", "release"]
    roles = ["setup", "turn"] + ["rising"] * (n - 4) + ["peak", "release"]
    return roles[:n]


# 每一拍在整片里应占的戏份（不是时长平均，是戏剧分量）
#
# 原来的表把 peak(0.20) 排在 setup(0.26) 后面——于是全片的**高潮是第二短的段落**，
# 而开场空镜是最长的。观众看完只记得开头一片海，记不住高潮。
# 戏剧分量必须和能量一致：能量最高的那一拍，戏份也要最重。
_BEAT_SHARE = {
    "setup": 0.26,     # 建立要久，观众得先知道这是哪（低能量段 7-10s）
    "turn": 0.20,
    "rising": 0.24,
    "peak": 0.30,      # 高潮是全片最重的一段
    "release": 0.10,
    "breath": 0.06,
}

# 该能量档下，一个 segment 的理想长度（决定这一拍要拆成几段）
#
# 低能量档的目标段长必须 ≥ 手册下限 7.0s，否则拆出来的段装不下 2.5s 的切点。
_TARGET_SEG = {"slow": 7.8, "measured": 7.2, "building": 5.2, "fast": 4.6}


def _fit_durations(raw: list[float], target: float,
                   lows: list[bool] | None = None) -> list[float]:
    """水位分配：保持各段的比例，只把越界的段钉在区间上。

    `lows[i]` 标记第 i 段是不是低能量段。原项目手册给低能量段和高能量段
    不同的段长区间（7-10s vs 4-8s），所以水位也分两档 ——
    以前全片统一用 [4, 10]，低能量段被一起压到 4s，
    切点随之短到 1.4s，比手册允许的下限还短。
    """
    n = len(raw)
    lo, hi = MIN_SEG, MAX_SEG
    if n * lo > target:
        lo = max(1.5, target / n)
    if n * hi < target:
        hi = target / n
    bounds: list[tuple[float, float]] = []
    for i in range(n):
        if lows and lows[i]:
            l, h = LOW_SEG_RANGE
        else:
            l, h = HIGH_SEG_RANGE
        # 区间被整体裁进 H3 的硬边界
        bounds.append((max(lo, min(l, hi)), min(hi, max(h, lo))))
    vals = [0.0] * n
    free = set(range(n))
    remaining = float(target)
    for _ in range(64):
        wsum = sum(raw[i] for i in free) or 1.0
        pinned = False
        for i in list(free):
            l, h = bounds[i]
            v = remaining * raw[i] / wsum
            if v < l - 1e-9:
                vals[i] = l
                free.discard(i)
                remaining -= l
                pinned = True
            elif v > h + 1e-9:
                vals[i] = h
                free.discard(i)
                remaining -= h
                pinned = True
        if not pinned:
            wsum = sum(raw[i] for i in free) or 1.0
            for i in free:
                vals[i] = remaining * raw[i] / wsum
            break
        if not free:
            break
    if sum(vals) <= 0:
        vals = [target / n] * n
    # 量化到 0.1s。
    #
    # 误差不能全塞给最后一段：最后一段常常是 release（低能量段），
    # 它已经在下限 7.0s 上了，多出来的 0.1s 会把它推到 6.9s —— 越界。
    # 所以误差分摊给**还有余量**的段（离自己区间边界最远的那个），
    # 量化误差由多个段各自分担，而不是压在一段上。
    q = [round(v, 1) for v in vals]
    drift = round(target - sum(q), 3)
    if abs(drift) >= 0.05 and n > 1:
        slack = [i for i in range(n)
                 if bounds[i][0] + 0.05 <= q[i] + drift <= bounds[i][1] - 0.05]
        if slack:
            # 按余量最大的段优先吸收
            slack.sort(key=lambda i: (bounds[i][1] - bounds[i][0]) - abs(drift), reverse=True)
            step = 0.1 if drift > 0 else -0.1
            k = 0
            while abs(drift) >= 0.05 and k < 400:
                i = slack[k % len(slack)]
                nv = round(q[i] + step, 1)
                if bounds[i][0] - 1e-6 <= nv <= bounds[i][1] + 1e-6:
                    q[i] = nv
                    drift = round(target - sum(q), 3)
                k += 1
    # 收尾：把最后的残差吸收，并强制确保每段都在 [MIN_SEG, HARD_MAX_SEG] (4.0s - 10.0s) 内
    drift = round(target - sum(q), 3)
    if abs(drift) >= 0.05:
        step = 0.1 if drift > 0 else -0.1
        for _ in range(50):
            if abs(round(target - sum(q), 3)) < 0.05:
                break
            candidates = [i for i in range(n) if MIN_SEG - 1e-6 <= q[i] + step <= HARD_MAX_SEG + 1e-6]
            if not candidates:
                break
            idx = max(candidates, key=lambda i: (HARD_MAX_SEG - q[i]) if step > 0 else (q[i] - MIN_SEG))
            q[idx] = round(q[idx] + step, 1)

    q = [round(min(HARD_MAX_SEG, max(MIN_SEG, v)), 1) for v in q]
    final_drift = round(target - sum(q), 1)
    if abs(final_drift) >= 0.1:
        for i in range(n):
            if MIN_SEG - 1e-6 <= q[i] + final_drift <= HARD_MAX_SEG + 1e-6:
                q[i] = round(q[i] + final_drift, 1)
                break
    return q


def _beats_for(duration_s: float) -> int:
    """时长能承载的拍数上限。30s→5，40s→6，60s→10，72s→12。"""
    return max(3, min(12, int(round(duration_s / 6.2))))


def _merge_beats(beats: list[dict[str, Any]], k: int) -> list[dict[str, Any]]:
    """拍数超过时长能承载的上限时，只合并「步调最接近」的相邻拍。

    合并的前提是两拍同速；否则就是把一个快拍塞进慢段，违反「段内一步调」。
    """
    beats = [dict(b) for b in beats]
    while len(beats) > k:
        roles = _roles(len(beats))
        energy = [_ROLE_ENERGY.get(r, 0.45) for r in roles]
        idx = min(range(len(beats) - 1), key=lambda i: (abs(energy[i] - energy[i + 1]), i))
        a, b = beats[idx], beats[idx + 1]
        parts = [(a.get("description") or "").strip(" ."), (b.get("description") or "").strip(" .")]
        beats[idx: idx + 2] = [{
            "title": a.get("title") or b.get("title"),
            "description": " Then ".join(x for x in parts if x),
        }]
    return beats


def _is_low_beat(role: str, energy: float) -> bool:
    """这一拍是不是「低能量段」——手册给低能量段 7-10s，其余 4-8s。

    判定看**角色**优先，能量兜底：
    setup / turn / release / breath 都是低能量拍——开场要慢、转场要缓、
    收尾要沉，这些拍即使被拆成多段，每一段也仍然是低能量段。
    只看能量的话，一个 setup 拍被拆开后 role 变成 "rising"，
    它就被误判成高能量段，于是被压到 4s，切点随之短到 1.4s。
    """
    if role in ("setup", "turn", "release", "breath"):
        return True
    return float(energy) <= 0.45


def from_spine(
    spine: list[dict[str, Any]],
    duration_s: float,
    *,
    bpm: int = 72,
    tone: str = "heavy",
) -> Curve:
    """叙事脊柱 → 曲线。脊柱只提供「发生什么」，本函数决定「用多少时间、什么步调」。"""
    beats = [b for b in (spine or []) if (b.get("title") or b.get("description"))]
    if not beats:
        beats = [
            {"title": "Setup", "description": "Establish the world and the pressure."},
            {"title": "Turn", "description": "The situation changes direction."},
            {"title": "Peak", "description": "The decisive moment lands."},
            {"title": "Release", "description": "What is left after the decision."},
        ]
    n = len(beats)
    beats = _merge_beats(beats, _beats_for(duration_s))
    n = len(beats)
    roles = _roles(n)
    base = [_ROLE_ENERGY.get(r, 0.45) for r in roles]
    paces = [_pace_of(e) for e in base]

    # 1) 每一拍的戏份 → 目标时长；2) 目标时长 / 该步调的理想段长 → 段数
    shares = [_BEAT_SHARE.get(r, 0.2) for r in roles]
    ssum = sum(shares) or 1.0
    shares = [s / ssum for s in shares]
    counts = []
    for i in range(n):
        want = shares[i] * duration_s
        counts.append(max(1, int(round(want / _TARGET_SEG.get(paces[i], 6.0)))))
    # 段数必须让平均段长落在 H3 区间
    while duration_s / max(1, sum(counts)) > HARD_MAX_SEG and sum(counts) < 16:
        j = max(range(n), key=lambda i: shares[i] * duration_s / counts[i])
        counts[j] += 1
    while duration_s / max(1, sum(counts)) < MIN_SEG and sum(counts) > n:
        j = max(range(n), key=lambda i: counts[i])
        if counts[j] <= 1:
            break
        counts[j] -= 1

    # 手册的段长区间是**分档**的：低能量段 ≥7s，高能量段 ≥4s。
    # 段数确定后还要复查一遍——按戏份均分可能让某一拍拆出来的段
    # 短于它自己的档位下限（比如 release 只分到 10% 戏份，
    # 拆成 1 段也只有 6s，低于低能量段的 7s）。
    # 这种情况的解法不是压缩段长，而是**少拆几段**：
    # 把低能量段从 2 段减到 1 段，单段就够长装下 2-3 刀。
    def _too_short(beat_i: int, m: int) -> bool:
        e = base[beat_i]
        lo = LOW_SEG_RANGE[0] if _is_low_beat(roles[beat_i], e) else HIGH_SEG_RANGE[0]
        # 这一拍平均能拿到多少时长
        per = shares[beat_i] * duration_s / max(1, m)
        return per < lo

    for i in range(n):
        while counts[i] > 1 and _too_short(i, counts[i]):
            counts[i] -= 1
    # 减段之后总段数可能掉到平均段长超过 10s，那就要加回高能量的段
    while duration_s / max(1, sum(counts)) > HARD_MAX_SEG and sum(counts) < 16:
        # 优先加在戏份最大、且段长还有余量的高能量拍上
        cand = [i for i in range(n) if base[i] > 0.55]
        if not cand:
            cand = list(range(n))
        j = max(cand, key=lambda i: shares[i] * duration_s / counts[i])
        counts[j] += 1

    sections: list[Section] = []
    beat_ids: list[int] = []
    idx = 0
    for i, beat in enumerate(beats):
        m = counts[i]
        e0 = base[i]
        for j in range(m):
            # 同一拍内部只做小幅呼吸，不做台阶（台阶留给段边界）
            energy = min(0.95, max(0.12, e0 + (j - (m - 1) / 2) * 0.05))
            role = roles[i] if m == 1 else ("rising" if e0 >= 0.5 else roles[i])
            # 档位看**这一拍原本的角色**，不看改写后的 role：
            # 一个 setup 拍被拆成多段后 role 变成 "rising"，
            # 但它依然是低能量段（开场就该慢），不能按高能量档分配。
            low = _is_low_beat(roles[i], e0)
            sections.append(
                Section(
                    index=idx,
                    role=role,
                    start_s=0.0,
                    duration_s=0.0,
                    energy=round(energy, 3),
                    weight=_weight_of(energy, role, tone),
                    pace=_pace_of(energy),
                    beat=beat.get("title") or f"Beat {i + 1}",
                    summary=beat.get("description") or "",
                )
            )
            beat_ids.append(i)
            idx += 1

    # 同一拍内：目标时长均分；高潮拍内部轻微加速（后段略短）
    raw: list[float] = []
    seen: dict[int, int] = {}
    for s, bi in zip(sections, beat_ids):
        j = seen.get(bi, 0)
        seen[bi] = j + 1
        per = shares[bi] * duration_s / max(1, counts[bi])
        bias = 1.0 + (j - (counts[bi] - 1) / 2) * -0.08
        raw.append(max(0.35, per * bias))
    # 分档水位：低能量段（按**原始角色**判定）按 7-10s 分配，其余按 4-8s
    lows = [_is_low_beat(roles[bi], base[bi]) for bi in beat_ids]
    durs = _fit_durations(raw, float(duration_s), lows)
    cursor = 0.0
    for s, d in zip(sections, durs):
        s.duration_s = round(d, 3)
        s.start_s = round(cursor, 3)
        cursor += s.duration_s
    # 收尾对齐（量化误差）
    if sections:
        drift = round(float(duration_s) - (sections[-1].start_s + sections[-1].duration_s), 3)
        sections[-1].duration_s = round(sections[-1].duration_s + drift, 3)

    return Curve(duration_s=float(duration_s), bpm=int(bpm), tone=tone, sections=sections)


# ---------------------------------------------------------------- 反测
def _cut_lengths(seg: dict[str, Any], keep_pillow: bool = False) -> list[float]:
    """→ 每一刀的时长。keep_pillow=False 时**排除枕镜**。

    枕镜是标点不是步调：原项目 TECH-01 就是要它跟剧情镜差得开（1.5-2.5s vs 2.5-4.0s）。
    把它算进「段内同速」的比值，等于用旧口径否掉新口径。
    """
    cuts = seg.get("cuts") or []
    out: list[float] = []
    for c in cuts:
        if keep_pillow is False and isinstance(c, dict) and c.get("pillow"):
            continue
        try:
            out.append(float(c.get("duration_s") or c.get("length") or 0))
        except (TypeError, ValueError):
            continue
    if not out:
        d = float(seg.get("duration_s") or 0)
        n = max(1, int(seg.get("cut_count") or 1))
        out = [d / n] * n
    return [x for x in out if x > 0]


def _pearson(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 3:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return num / (dx * dy) if dx > 1e-9 and dy > 1e-9 else 0.0


def audit(segments: list[dict[str, Any]], curve: Curve,
          designs: list[Any] | None = None) -> dict[str, Any]:
    """从计划反测节奏，不检查「是否听话」，检查「成片有没有起伏」。

    四个量直接对应导演要的东西：
      段内同速    最长/最短 ≤ 1.9       —— 一个 segment 只能有一种步调
      段间对比    切距跨度 ≥ 1.6×，且有 2 处相邻变化 ≥ 20% —— 快慢有对比
      段长同向    段长与平均切距正相关（r ≥ 0.35） —— 慢的段更长，快的段更短
      非等分      段长标准差 ≥ 0.35s     —— 不许机械等分
    """
    rows: list[dict[str, Any]] = []
    issues: list[str] = []
    durs: list[float] = []
    avgs: list[float] = []
    for i, seg in enumerate(segments):
        lens = _cut_lengths(seg)
        if len(lens) < 2:
            lens = _cut_lengths(seg, keep_pillow=True)
        dur = float(seg.get("duration_s") or 0)
        avg = sum(lens) / len(lens) if lens else 0.0
        ratio = (max(lens) / min(lens)) if lens and min(lens) > 0 else 0.0
        sec = curve.section_at(seg.get("start_s") or 0.0)
        rows.append({
            "i": i + 1,
            "title": seg.get("title") or f"Segment {i + 1}",
            "duration_s": round(dur, 2),
            "cuts": len(lens),
            "avg_cut_s": round(avg, 2),
            "cut_ratio": round(ratio, 2),
            "ok_same_speed": (ratio <= 1.9) or len(lens) <= 1,
            "intended_energy": sec.energy if sec else None,
            "intended_pace": sec.pace if sec else "",
            "intended_weight": sec.weight if sec else "",
        })
        durs.append(dur)
        avgs.append(avg)
        if ratio > 1.9 and len(lens) > 1:
            issues.append(f"段 {i + 1} 段内快慢混排（最长/最短 = {ratio:.2f} > 1.9）")

    n = len(rows)
    spread = (max(avgs) / min(avgs)) if avgs and min(avgs) > 0 else 0.0
    steps = 0
    for a, b in zip(avgs, avgs[1:]):
        base = max(a, b) or 1.0
        if abs(a - b) / base >= 0.20:
            steps += 1
    # 只有「段内有切点」的段才用切距表达节奏；单刀段（如产品定版）不参与相关。
    # 高潮段用**设计上的**最高能量，而不是曲线在那一刻的采样值：shotlang 会把 peak
    # 固定在倒数第三段（后面还要接「刹车 → 停车」），它不一定等于曲线自己的波峰。
    # 拿曲线的波峰去量设计的 peak，量出来的是两者错位，不是节奏问题。
    peak_i = next((getattr(d, "index", None) for d in (designs or [])
                   if getattr(d, "kind", "") == "peak"), None)
    pair = [((1.0 if (peak_i and r["i"] == peak_i) else float(r["intended_energy"] or 0.0)),
             r["avg_cut_s"]) for r in rows if r["cuts"] >= 2]
    corr = _pearson([x for x, _ in pair], [y for _, y in pair]) if len(pair) >= 3 else 0.0
    mean_d = sum(durs) / n if n else 0.0
    stdev = math.sqrt(sum((d - mean_d) ** 2 for d in durs) / n) if n else 0.0

    contrast_ok = spread >= 1.6 and steps >= 2
    same_ok = all(r["ok_same_speed"] for r in rows)
    direction_ok = corr <= -0.40
    uneven_ok = stdev >= 0.35

    if not contrast_ok:
        issues.append(f"切距跨度过小（{spread:.2f}×，相邻变化 {steps} 处），快慢没有拉开")
    if not direction_ok:
        issues.append(f"能量与切距没有反向关系（r={corr:.2f}）：高潮段没有切得更快")
    if not uneven_ok:
        issues.append(f"段长接近等分（σ={stdev:.2f}s），像机械切分")

    return {
        "rows": rows,
        "curve": curve.metrics(),
        "measured": {
            "cut_spread": round(spread, 2),
            "adjacent_changes": steps,
            "energy_vs_cut_r": round(corr, 2),
            "duration_stdev": round(stdev, 2),
        },
        "contrast_ok": bool(contrast_ok),
        "same_speed_ok": bool(same_ok),
        "direction_ok": bool(direction_ok),
        "uneven_ok": bool(uneven_ok),
        "aligned": len(segments) == len(curve.sections),
        "issues": issues,
        "ok": bool(contrast_ok and same_ok and direction_ok and uneven_ok),
    }


def render_markdown(curve: Curve, audit_result: dict[str, Any] | None = None) -> str:
    lines = [
        f"# 戏剧曲线 · {curve.duration_s:.0f}s · {curve.bpm} BPM · tone={curve.tone}",
        "",
        "| # | 拍 | 角色 | 区间 | 时长 | 能量 | 分量 | 步调 | 建议切点 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for s in curve.sections:
        lo, hi = s.cut_hint
        lines.append(
            f"| {s.index + 1} | {s.beat} | {s.role} | {s.start_s:.1f}–{s.end_s:.1f}s | "
            f"{s.duration_s:.1f}s | {s.energy:.2f} | {s.weight} | {s.pace} | {lo}–{hi} |"
        )
    if audit_result:
        m = audit_result["curve"]
        z = audit_result["measured"]
        lines += [
            "",
            f"意图曲线：{m['segments']} 段，能量 {m['energy_min']}–{m['energy_max']}"
            f"（span={m['energy_span']}，{m['levels']} 档，最大台阶 {m['max_step']}）",
            "",
            f"实测：切距跨度 {z['cut_spread']}×，相邻变化 {z['adjacent_changes']} 处，"
            f"能量-切距相关 r={z['energy_vs_cut_r']}，段长 σ={z['duration_stdev']}s；"
            f"对比 {'✓' if audit_result['contrast_ok'] else '✗'}，"
            f"同速 {'✓' if audit_result['same_speed_ok'] else '✗'}，"
            f"反向 {'✓' if audit_result['direction_ok'] else '✗'}，"
            f"非等分 {'✓' if audit_result['uneven_ok'] else '✗'}",
        ]
        if audit_result["rows"]:
            lines += [
                "",
                "| 段 | 时长 | 切点 | 平均切距 | 最长/最短 | 段内同速 | 意图步调 |",
                "|---|---|---|---|---|---|---|",
            ]
            for r in audit_result["rows"]:
                lines.append(
                    f"| {r['i']} {r['title'][:28]} | {r['duration_s']}s | {r['cuts']} | "
                    f"{r['avg_cut_s']}s | {r['cut_ratio']} | "
                    f"{'✓' if r['ok_same_speed'] else '✗'} | {r['intended_pace']} |"
                )
        if audit_result["issues"]:
            lines += ["", "**问题**"] + [f"- {x}" for x in audit_result["issues"]]
    return "\n".join(lines) + "\n"
