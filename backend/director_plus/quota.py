"""Stage 0.5 — 配额裁决。

配额是「检索之前」给出的，不是「事后拿剪刀」：
  先算这条片子需要几个生成段（segment）、几个可见镜（shot）、每段多少秒，
  检索才知道要找几条「能独立成段」的片段。

术语（与项目字段对齐）：
  segment  一次生成，对应 production.shots[]，1.5–10s
  shot     一次可见画面，对应 shot.sub_shots[]；用户说的「18 分镜」是 shot 数
  切点     segment 内 shot 与 shot 之间的边界，数量 = shots - 1

硬边界来自 H3 能力与 skill：
  单段 1.5–10s；每组 ≤12 段；一段只承担一个主要动作。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict, field
from typing import Any

LO, HI = 4.0, 10.0
GROUP_CAP = 12
BEAT_TARGET = {"slow": 6.5, "normal": 6.0, "fast": 9.0}    # 一段装几个「主要动作」
SHOTS_PER_SEG = {"slow": (1, 2), "normal": (2, 3), "fast": (2, 4)}   # 一段切几个可见镜


@dataclass
class Quota:
    total_s: float
    segments: int
    per_segment_s: tuple[float, float]
    durations: list[float]
    cut_mode: str
    cuts_per_segment: tuple[int, int]
    cut_total: int
    shots_per_segment: list[int] = field(default_factory=list)
    cut_timings: list[list[float]] = field(default_factory=list)
    groups: int = 1
    pace: str = "normal"
    source: str = "content_judged"
    product_segment: int | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["per_segment_s"] = list(self.per_segment_s)
        data["cuts_per_segment"] = list(self.cuts_per_segment)
        return data


def _pace(intent) -> str:
    if intent.no_fast_action:
        return "slow"
    if intent.has("process_steps"):
        return "slow"
    text = intent.text
    if any(k in text for k in ("奔跑", "快剪", "追逐", "跑酷", "run", "chase")):
        return "fast"
    if intent.kind == "trailer":
        return "fast"
    return "normal"


def _weights(n: int, total: float, pace: str) -> list[float]:
    """节奏曲线：起—承—转—合，而不是均分。短于 6 段或 40s 不做曲线。"""
    if n < 6 or total < 40:
        return [1.0] * n
    if pace == "fast":
        base = [0.85, 0.9, 1.0, 1.1, 1.15, 1.2, 1.1, 1.0, 0.95, 0.9]
    else:
        base = [1.05, 0.95, 0.9, 0.95, 1.05, 1.15, 1.2, 1.1, 1.0, 0.95, 0.9, 0.85]
    return [base[i % len(base)] for i in range(n)]


def _split(total: float, weights: list[float]) -> list[float]:
    """按权重分配总时长，守住 [LO, HI]，最后把误差补到余量最大的一段。"""
    n = len(weights)
    if n == 0:
        return []
    s = sum(weights) or 1.0
    raw = [total * w / s for w in weights]
    out = [min(HI, max(LO, round(v, 2))) for v in raw]
    for _ in range(80):
        delta = round(total - sum(out), 2)
        if abs(delta) < 0.005:
            break
        room = [i for i, v in enumerate(out)
                if (delta > 0 and v < HI - 0.01) or (delta < 0 and v > LO + 0.01)]
        if not room:
            break
        i = max(room, key=lambda k: HI - out[k]) if delta > 0 else max(room, key=lambda k: out[k])
        step = min(abs(delta), 0.5) * (1 if delta > 0 else -1)
        out[i] = round(min(HI, max(LO, out[i] + step)), 2)
    return out


def _distribute_shots(durations: list[float], shot_total: int) -> tuple[list[int], list[list[float]]]:
    """把 shot_total 个可见镜摊到各段：返回每段镜数与段内切点（不含 0 与段尾）。"""
    n = len(durations)
    if n == 0:
        return [], []
    shot_total = max(n, shot_total)          # 每段至少一个镜
    base = [shot_total // n] * n
    for i in range(shot_total % n):
        base[i] += 1
    timings: list[list[float]] = []
    for dur, k in zip(durations, base):
        timings.append([round(dur * j / k, 2) for j in range(1, k)] if k > 1 else [])
    return base, timings


def decide_quota(intent, entries: list | None = None) -> Quota:
    total = float(intent.duration_s or 30.0)
    pace = _pace(intent)
    notes: list[str] = []

    product = intent.lock("product_reveal")
    product_s = 0.0
    if product and product.get("at") == "last":
        product_s = float(product.get("seconds") or 5.0)
        notes.append(f"末段产品镜头锁 {product_s:g}s（产品阶段是用户硬约束）")

    body = max(LO, total - product_s)
    min_segments = max(1, math.ceil(body / HI))
    content_segments = max(1, round(body / BEAT_TARGET[pace]))

    steps = intent.lock("process_steps")
    if steps:
        content_segments = int(steps)
        notes.append(f"过程锚点 {steps} 步 → {steps} 段，一段一步")

    body_segments = max(min_segments, content_segments)

    # ---- 可见镜数 --------------------------------------------------------
    user_shots = intent.lock("cut_count")
    oneshot = intent.lock("cut_mode") == "oneshot"
    if oneshot:
        cut_mode, shot_total = "oneshot", body_segments
        cuts_per = (1, 1)
        notes.append("用户要一镜到底：每段 1 个镜，无内部切点")
    elif user_shots:
        cut_mode, shot_total = "user", int(user_shots)
        need = math.ceil(shot_total / SHOTS_PER_SEG[pace][1])
        max_possible = max(1, math.floor(body / LO))
        need = min(need, max_possible)
        if need > body_segments:
            notes.append(f"{shot_total} 个镜按每段 ≤{SHOTS_PER_SEG[pace][1]} 镜需要 {need} 段，段数由 {body_segments} 上调")
            body_segments = need
        body_segments = min(body_segments, max_possible)
        cuts_per = (max(1, shot_total // body_segments), math.ceil(shot_total / body_segments))
    else:
        cut_mode = "content"
        lo, hi = SHOTS_PER_SEG[pace]
        density = 0.0
        if entries:
            density = sum(len(e.action or []) for e in entries) / max(1, len(entries))
        mid = (lo + hi) / 2
        if density >= 3.0:
            mid = hi
        shot_total = int(round(mid * body_segments))
        if pace == "slow":
            shot_total = min(shot_total, max(body_segments, int(round(body_segments * 1.4))))
        cuts_per = (lo, hi)
        notes.append(f"未指定镜数：按 {pace} 节奏与动作密度（{density:.1f} 动作/片段）判 {shot_total} 个可见镜")

    if product_s:
        durations = _split(body, _weights(body_segments, body, pace)) + [round(product_s, 2)]
        segments = body_segments + 1
    else:
        durations = _split(total, _weights(body_segments, total, pace))
        segments = body_segments

    shots_per_seg, timings = _distribute_shots(durations if not product_s else durations[:-1], shot_total)
    if product_s:
        shots_per_seg = shots_per_seg + [1]
        timings = timings + [[]]
        shot_total = sum(shots_per_seg)

    groups = max(1, math.ceil(segments / GROUP_CAP))
    if groups > 1:
        notes.append(f"{segments} 段超过单组 {GROUP_CAP} 段上限，分 {groups} 组生成")

    return Quota(
        total_s=round(total, 2),
        segments=segments,
        per_segment_s=(min(durations), max(durations)),
        durations=durations,
        cut_mode=cut_mode,
        cuts_per_segment=cuts_per,
        cut_total=shot_total,
        shots_per_segment=shots_per_seg,
        cut_timings=timings,
        groups=groups,
        pace=pace,
        source="user_number" if (user_shots or intent.has("duration_s")) else "content_judged",
        product_segment=(segments - 1) if product_s else None,
        notes=notes,
    )
