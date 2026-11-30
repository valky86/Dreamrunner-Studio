"""Stage 6–7 — 导演手法反推 与 skill 规范。

手法不是从固定表里查的，是从「台账里的片段长什么样」反推的：
  片段动作多 + 时长短 → 快切；镜头单一 + 动作少 → 锁机长镜；
  用户禁高速 → 打斗出画、静帧剪、声音承担暴力；
  用户要悬念 → reveal budget：给证据不给实体。

每条手法必须带 source：
  user:C-SLOW（用户约束） / skill:§5（H3 官方 skill） / entry:3（某条片段） / work:某作品
溯源率 100% 才算「手法真参与了」，否则只是形容词。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict, field
from typing import Any

SKILL = {
    "duration": "storyboard-skill §5：每段只承担一个主要动作；先按目标时长做预算；加切点只在它揭示必要新信息时，不为换景别而切。",
    "compression": "storyboard-skill §6：保留顺序为 参考对齐 > 身份 > 初始空间与物件状态 > 主动作与结束状态 > 可读性机位 > 对白与同步声 > 最低环境声。先删重复外貌、剧情复述、装饰性形容词。",
    "continuity": "storyboard-skill §3：段 N+1 从段 N 的可见末态开始；切点只换视点，不换世界状态；动作走「起始态→一条可见过渡→结束态」。",
    "preflight": "storyboard-skill §9：12 条 preflight，含时间严格递增、对白逐字、non_diegetic_music 默认 N/A。",
    "ledger": "storyboard-skill §2：Identity / Frame position / Body state / Relationship / Props / Scene anchors / Camera / Action phase / Audio 九类状态——与片段 schema 同构。",
}

BANNED_MOTION = [
    r"\bsprint(?:ing|s)?\b", r"\bdash(?:es|ing)?\b", r"\bwhip[- ]?pan\b", r"\bfast[- ]?(?:cut|motion|move)",
    r"\bhigh[- ]speed\b", r"\bslash(?:es|ing)?\b", r"\bsword swing\b", r"\blung(?:e|es|ing)\b",
    r"\brapid\b", r"\bquick(?:ly)?\b", r"\bfast\b", r"高速", r"快速", r"快切", r"挥剑", r"武打",
]
REVEAL_WORDS = [r"\bcreature\b", r"\balien\b", r"\btentacle", r"\bthe entity\b", r"\breveals? (?:it|the)\b",
                r"\bmonster\b", r"\bfull body\b", r"怪物", r"外星人", r"实体"]


@dataclass
class Technique:
    id: str
    name: str
    directive: str
    applies_to: list[int]
    source: str
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Craft:
    techniques: list[Technique] = field(default_factory=list)
    rhythm: list[float] = field(default_factory=list)
    sound_layers: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def for_segment(self, i: int) -> list[Technique]:
        return [t for t in self.techniques if i in t.applies_to]

    def by_id(self, tid: str) -> Technique | None:
        return next((t for t in self.techniques if t.id == tid), None)

    @property
    def traceability(self) -> float:
        if not self.techniques:
            return 0.0
        ok = sum(1 for t in self.techniques if re.match(r"^(user|skill|entry|work|assumption):", t.source))
        return round(ok / len(self.techniques), 3)

    def to_dict(self) -> dict[str, Any]:
        return {"techniques": [t.to_dict() for t in self.techniques],
                "rhythm": self.rhythm, "sound_layers": self.sound_layers,
                "traceability": self.traceability, "notes": self.notes}


def _all(n: int) -> list[int]:
    return list(range(n))


def infer_techniques(intent, quota, ledger) -> Craft:
    n = quota.segments
    text = intent.text
    craft = Craft()
    add = craft.techniques.append

    # ---- 1. 禁高速动作：慢片语法 ---------------------------------------
    if intent.no_fast_action:
        add(Technique("T01", "锁定机位",
                      "Camera locked on sticks; only a 1–2° drift allowed. No push-in, no handheld, no orbit.",
                      _all(n), "user:C-SLOW", {"move": "locked"}))
        add(Technique("T02", "动作出画",
                      "The strike itself is never in frame. Show rain on steel, a hand tightening, a foot shifting; "
                      "the fall is heard first, then seen as a still body already on the ground.",
                      _all(n), "user:C-SLOW", {"violence": "off_frame"}))
        add(Technique("T03", "静帧剪",
                      "Cut only when movement has stopped. Never cut mid-motion, never on impact.",
                      _all(n), "skill:§5", {"cut_on": "stillness"}))
        add(Technique("T04", "时长承担张力",
                      f"Hold each shot for its full {min(quota.durations):.1f}–{max(quota.durations):.1f}s; tension comes from duration, not from cutting.",
                      _all(n), "skill:§5", {}))

    # ---- 2. 悬念：reveal budget -----------------------------------------
    if intent.lock("ending") == "cliffhanger_no_reveal":
        add(Technique("T05", "揭示预算 0/3/1",
                      "Reveal budget: show three pieces of evidence (vibration through the hull, a shadow crossing the window, "
                      "a reflection bending), show zero percent of the entity. The last shot holds on the astronaut's reaction "
                      "and cuts to black before any answer.",
                      _all(n), "user:C-CLIFF", {"reveal_pct": 0}))
        add(Technique("T06", "信息不对称",
                      "The audience sees the evidence before the character does; the character's realization is the last beat.",
                      [max(0, n - 2), n - 1], "skill:§5", {}))

    # ---- 3. 产品锁 vs 叙事参考 -----------------------------------------
    product = intent.lock("product_reveal")
    if product:
        story = list(range(0, max(0, n - 1)))
        add(Technique("T07", "产品缺席",
                      "The product does not appear in the story at all: no wrist close-up, no logo, no UI, no feature demo. "
                      "The story is carried by the character's behavior around time.",
                      story, "user:C-PROD", {"product_in_story": False}))
        add(Technique("T08", "产品只做终章",
                      f"Final {float(product.get('seconds') or 5):g}s: one hero shot. The product is placed, not demonstrated — "
                      "on a table edge, hands nearby but not operating it. Label readable, no spec text, no screen UI.",
                      [n - 1], "user:C-PROD", {"product_shot": True}))
        add(Technique("T09", "时间母题",
                      "Clocks are the recurring motif: wall clock, phone lock screen, station clock. Each shows a different time; "
                      "none is commented on. The product's face is the last clock we see.",
                      _all(n), "work:参照广告时间母题", {}))

    # ---- 4. 七汤法：过程锚点 -------------------------------------------
    steps = intent.lock("process_steps")
    if steps:
        add(Technique("T10", "一步一段",
                      "One infusion per segment, in canonical order; never merge two infusions into one segment.",
                      _all(n), "user:C-7T", {"steps": int(steps)}))
        add(Technique("T11", "手与器",
                      "Macro inserts on hands, whisk tines, and the tea surface; the bowl rim stays in frame as the anchor. "
                      "No face in the macro shots.",
                      _all(n), "skill:§3", {"macro": True}))
        add(Technique("T12", "黑白器色",
                      "Black Jian bowl, white foam, warm wooden table: the only three colors allowed. No gold, no red.",
                      _all(n), "work:宋代点茶器色", {}))

    # ---- 5. 奔跑：手持见证 ---------------------------------------------
    if "奔跑" in text or "跑" in text:
        add(Technique("T13", "手持跟随",
                      "Handheld follow at chest height, 35mm, slight lag behind the runner; the horizon tilts 2–3° and recovers.",
                      _all(n), "work:关于莉莉周的一切", {"lens": "35mm", "move": "handheld_follow"}))
        add(Technique("T14", "呼吸剪",
                      "Cut on the exhale: each cut lands on a footfall or a breath, not on a musical beat.",
                      _all(n), "skill:§5", {}))

    # ---- 6. 科幻空间 ---------------------------------------------------
    if "空间站" in text or "宇航员" in text:
        add(Technique("T15", "无重力语法",
                      "Movement is slow and massy: push off a handrail, drift, arrest with one hand. No floating hair, no fan wind.",
                      _all(n), "skill:§3", {}))
        add(Technique("T16", "硬光单源",
                      "One hard practical source per shot (suit lamp or cold ceiling panel); shadows are hard-edged and fall on metal.",
                      _all(n), "skill:§6", {}))

    # ---- 7. 模糊 brief：把「酷」落成可执行 ------------------------------
    if intent.lock("concept"):
        add(Technique("T17", "实景霓虹",
                      "All color comes from practical neon and wet asphalt reflections; no grade-only color. "
                      "Magenta on screen-left, cyan on screen-right, skin kept neutral.",
                      _all(n), "assumption:C-CONCEPT", {}))
        add(Technique("T18", "一次连续运动",
                      "One continuous move per segment: the camera follows a single body through one space, no cut inside the move.",
                      _all(n), "assumption:C-CONCEPT", {}))

    # ---- 8. 节奏曲线（≥6 段且 ≥40s）------------------------------------
    if n >= 6 and quota.total_s >= 40:
        if quota.pace == "fast":
            rhythm = [0.9, 0.95, 1.0, 1.1, 1.15, 1.2, 1.1, 1.0, 0.95, 0.9]
        else:
            rhythm = [1.05, 0.95, 0.9, 0.95, 1.05, 1.15, 1.2, 1.1, 1.0, 0.95, 0.9]
        craft.rhythm = [rhythm[i % len(rhythm)] for i in range(n)]
        add(Technique("T19", "节奏曲线",
                      "Pacing is a curve, not an average: two short opening beats, a long middle hold, a shorter release. "
                      "Segment durations already follow it.",
                      _all(n), "skill:§5", {"curve": craft.rhythm}))

    # ---- 8b. 无题材：给三条可执行的视觉命题 -----------------------------
    if intent.lock("concept"):
        add(Technique("T22", "反射构图",
                      "Every shot contains one reflective surface (wet asphalt, glass, chrome); the subject is seen "
                      "through it before being seen directly.",
                      _all(n), "assumption:C-CONCEPT", {}))
        add(Technique("T23", "声音先行",
                      "Each cut begins 2 frames before its image: the sound of the next space arrives first.",
                      _all(n), "assumption:C-CONCEPT", {}))

    # ---- 9. 无对白：声音三层 -------------------------------------------
    if intent.no_dialogue:
        craft.sound_layers = [
            "bed：空间底噪（雨/机房/蝉/室内 room tone），全程不断",
            "event：与动作同步的实体声（金属、布、木、水），每段 1–2 个",
            "absence：一次静默或一次被抽空的频段，用来代替台词的情绪落点",
        ]
        add(Technique("T20", "声音承担叙事",
                      "No dialogue. Three layers: continuous room tone, one synchronized physical event per beat, "
                      "and one deliberate absence (a beat where the bed drops out).",
                      _all(n), "skill:§9", {"layers": 3}))

    # ---- 10. 一镜到底 ---------------------------------------------------
    if quota.cut_mode == "oneshot":
        add(Technique("T21", "不切",
                      "No cuts: one continuous take per segment; the camera move is the only edit.",
                      _all(n), "user:C-ONESHOT", {}))

    craft.notes.append(f"手法 {len(craft.techniques)} 条，溯源率 {craft.traceability:.0%}")
    return craft


# ---------------------------------------------------------------- 事前复核门
def _cut_length(shots: list[dict[str, Any]]) -> float:
    """成片长度：和 production.timeline 同一算法——非 cut 的转场让两段重叠，重叠多少成片就短多少。

    P01 过去只加镜头时长，所以「5×6s + 4 个 0.4s 黑场」能通过 30s 的门，成片却只有 28.4s。
    """
    position = 0.0
    for index, shot in enumerate(shots):
        duration = float(shot.get("duration_s") or 0)
        transition = shot.get("transition") or {}
        if index and transition.get("type", "cut") != "cut":
            overlap = min(float(transition.get("duration_s") or 0.5), duration / 2, position / 2)
            if overlap > 0.04:
                position -= overlap
        position += duration
    return round(position, 2)


def preflight(shots: list[dict[str, Any]], intent, quota) -> list[dict[str, Any]]:
    """门只查已经结构化的东西；查不了的项目标 skip，不许假装通过。"""
    checks: list[dict[str, Any]] = []

    def add(cid: str, ok: bool | None, detail: str, source: str = ""):
        checks.append({"id": cid, "status": "pass" if ok else ("skip" if ok is None else "fail"),
                       "detail": detail, "source": source})

    total = round(sum(float(s.get("duration_s") or 0) for s in shots), 2)
    cut = _cut_length(shots)
    target = float(intent.duration_s or 0)
    detail = f"镜头合计 {total}s" + (f" − 转场重叠 = 成片 {cut}s" if abs(cut - total) > 0.01 else "") + f" vs 目标 {target}s"
    add("P01 时长总和", abs(cut - target) <= max(0.05, target * 0.01), detail, "user:C-DUR")

    bad = [s["title"] for s in shots if not (1.5 <= float(s.get("duration_s") or 0) <= 10.0)]
    add("P02 单段区间", not bad, "全部在 1.5–10s" if not bad else f"越界：{bad}", "skill:§5")

    cuts = sum(len(s.get("sub_shots") or []) for s in shots)
    add("P03 可见镜", cuts == quota.cut_total, f"{cuts} vs 配额 {quota.cut_total}（{quota.cut_mode}）", "user:C-CUT")

    if intent.no_dialogue:
        lines = [d for s in shots for d in (s.get("dialogue") or [])]
        add("P04 无对白", not lines, "0 行" if not lines else f"{len(lines)} 行", "user:C-NODLG")

    if intent.no_fast_action:
        hits = []
        for s in shots:
            prompt = str((s.get("generation") or {}).get("settings", {}).get("prompt") or "")
            for pat in BANNED_MOTION:
                if re.search(pat, prompt, flags=re.I):
                    hits.append(f"{s['title']}:{pat}")
        add("P05 禁高速动作", not hits, "clean" if not hits else "; ".join(hits[:4]), "user:C-SLOW")

    product = intent.lock("product_reveal")
    if product:
        last = shots[-1] if shots else {}
        last_prompt = str((last.get("generation") or {}).get("settings", {}).get("prompt") or "").lower()
        early = []
        for s in shots[:-1]:
            p = str((s.get("generation") or {}).get("settings", {}).get("prompt") or "").lower()
            if any(k in p for k in ("smartwatch", "the watch", "watch face", "product")):
                early.append(s["title"])
        ok = (not early) and any(k in last_prompt for k in ("watch", "product"))
        add("P06 产品只在中段之后", ok, f"提前出现：{early}" if early else "剧情段无产品，末段有产品", "user:C-PROD")
        add("P07 功能不演示", "feature" not in last_prompt and "ui" not in last_prompt,
            "末段无功能/UI 描述", "user:C-NOFEAT")

    if intent.lock("ending") == "cliffhanger_no_reveal":
        tail = "\n".join(str((s.get("generation") or {}).get("settings", {}).get("prompt") or "")
                         for s in shots[-2:])
        hits = [p for p in REVEAL_WORDS if re.search(p, tail, flags=re.I)]
        add("P08 结尾不揭示", not hits, "clean" if not hits else f"出现 {hits}", "user:C-CLIFF")

    if intent.lock("process_steps"):
        titles = " ".join(str(s.get("title") or "") for s in shots)
        got = sum(1 for name in ("一汤", "二汤", "三汤", "四汤", "五汤", "六汤", "七汤") if name in titles)
        add("P09 七汤齐全", got == 7, f"{got}/7 步在标题里", "user:C-7T")

    section_ok, section_detail = True, []
    for s in shots:
        prompt = str((s.get("generation") or {}).get("settings", {}).get("prompt") or "")
        # 基础模式用 integrated_multimodal_description，参考模式用 detailed_description
        body_ok = ("integrated_multimodal_description" in prompt) or ("detailed_description" in prompt)
        if not body_ok:
            section_ok = False
            section_detail.append(f"{s['title']} 缺主体段")
        for sec in ("overall_soundscape", "non_diegetic_music"):
            if sec not in prompt:
                section_ok = False
                section_detail.append(f"{s['title']} 缺 {sec}")
    add("P10 H3 段结构", section_ok, "三段齐全" if section_ok else "; ".join(section_detail[:3]), "skill:§8")
    add("P11 非叙事音乐 N/A", all("non_diegetic_music:\nN/A" in
                                  str((s.get("generation") or {}).get("settings", {}).get("prompt") or "")
                                  for s in shots),
        "每段 N/A（配乐在后期 scoring 层）", "skill:§9")

    mono = True
    for s in shots:
        subs = s.get("sub_shots") or []
        prev_end = 0.0
        for c in subs:
            start, end = float(c.get("start_s") or 0), float(c.get("end_s") or 0)
            if end <= start or start < prev_end - 0.001:
                mono = False
            prev_end = end
        if subs and abs(prev_end - float(s.get("duration_s") or 0)) > 0.05:
            mono = False
    add("P12 时间递增", mono, "递增" if mono else "存在非递增切点", "skill:§9")

    return checks
