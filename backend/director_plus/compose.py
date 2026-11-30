"""Stage 3–8 — 消费与组装：台账 × 手法 × 配额 → shots / prompts。

三条硬规则：
  1. 一个字段只被消费一次：light/scene 进 prompt，duration/camera/sub_shots 进结构化字段。
  2. asset_ref 只绑 ID 不复制文本：产品图只写 <Picture 1>，不描述图里没有的东西。
  3. prompt_text 只装「看得见/听得见」的东西；每条 prompt 可追到 entry / technique / skill。

世界锚定：
  主作品的第一条片段定 scene / time_of_day / light / 人物与服装；
  辅作品只借一个动作或一个机位，不换世界——否则成片会在几个不相干的场景间跳。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from .craft import Craft
from .intent import SEVEN_INFUSIONS, Intent
from .quota import Quota
from .research import Entry, Ledger

STYLE = {
    "short_film": "Live-action, cinematic, muted earth palette, fine 35mm grain, natural color",
    "ad": "Live-action, clean commercial look, soft natural skin, neutral color, no grade gimmick",
    "trailer": "Live-action, cinematic, cold steel-cyan palette, hard contrast, fine grain",
    "music_video": "Live-action, 16mm grain, saturated practical color",
    "story": "Hand-painted 2D animation, visible paper texture, soft edges",
    "free": "Live-action, neon-noir, wet asphalt reflections, high contrast",
}

LENS_BY_MOVE = {
    "locked": "50mm",
    "locked_wide": "32mm",
    "handheld_follow": "35mm",
    "macro": "100mm macro",
    "slow_push": "75mm",
    "static_wide": "28mm",
}

SEQ_NAMES = ["起", "承", "转", "合"]


def _tc(seconds: float) -> str:
    """H3 时间码：00:00.000"""
    m, sec = divmod(max(0.0, float(seconds)), 60)
    return f"{int(m):02d}:{sec:06.3f}"


def _seq_name(i: int, n: int) -> str:
    if n <= 1:
        return "起"
    part = min(3, int(i * 4 / n))
    return SEQ_NAMES[part]


def _time_phases(base: str, n: int, total: float) -> list[str]:
    """长片让时间走一小步；短片保持同一时刻。"""
    if total < 40 or n < 4:
        return [base] * n
    low = base.lower()
    if "night" in low:
        steps = ["night", "late night", "before dawn"]
    elif "afternoon" in low:
        steps = ["late afternoon", "golden hour", "dusk"]
    elif "morning" in low:
        steps = ["morning", "late morning", "noon"]
    elif "overcast" in low or "rain" in low:
        steps = [base, base, base + " (rain easing)"]
    else:
        steps = [base] * 3
    out = []
    for i in range(n):
        k = min(len(steps) - 1, int(i * len(steps) / n))
        out.append(steps[k])
    return out


CLOSE_PICKS = [("100mm macro", "top-down on hands and bowl", "macro"),
               ("85mm", "eye level, tight on hands", "slow_push"),
               ("135mm", "side profile, very tight", "locked")]
WIDE_PICKS = [("28mm", "eye level, wide, horizon low in frame", "static_wide"),
              ("24mm", "low angle, wide, he is small in frame", "locked_wide"),
              ("35mm", "eye level, wide", "locked")]


def _lens_for_scene(scene: str, lens: str, angle: str, move: str,
                    i: int = 0) -> tuple[str, str, str]:
    """片段自己说的景别要压过节奏轮换：写「wide landscape」就别给 100mm 特写。

    这是「镜头服从素材」——同一场戏里，台账说远景的地方必须真的站远；
    同景别的段落按 i%3 轮换，避免七段全是同一个 100mm macro。
    """
    s = (scene or "").lower()
    if any(k in s for k in ("extreme close-up", "close-up", "close up", "insert", "macro", "detail of")):
        return CLOSE_PICKS[i % len(CLOSE_PICKS)]
    if any(k in s for k in ("wide landscape", "vast", "wide shot", "establishing", "long shot", "aerial")):
        return WIDE_PICKS[i % len(WIDE_PICKS)]
    return lens, angle, move


SIZE_BY_LENS = {"24mm": "wide shot", "28mm": "wide shot", "32mm": "medium-wide shot",
                "35mm": "medium-wide shot", "50mm": "medium shot", "75mm": "medium close-up",
                "85mm": "close shot", "100mm": "close-up"}


def _frame(lens: str | None, angle: str) -> str:
    """景别 + 角度写成名词短语。

    Guide §4.1 的例句是 `a medium-wide shot frames…`——景别是句子成分，不是标签。
    旧版把 `50mm, low angle, locked off on sticks` 堆在句首，属于 §4.3 明确反对的写法。
    """
    key = (lens or "50mm").strip().lower()
    size = SIZE_BY_LENS.get(key)
    if not size:
        m = re.match(r"(\d+)", key)
        size = SIZE_BY_LENS.get(f"{m.group(1)}mm", "medium shot") if m else "medium shot"
    a = (angle or "").lower()
    if "macro" in key or "top-down" in a:
        return "A top-down macro detail"
    prefix = ""
    if "low angle" in a:
        prefix = "low-angle "
    elif "above" in a or "high angle" in a:
        prefix = "high-angle "
    side = ""
    if "3/4" in a or "three-quarter" in a:
        side = " in three-quarter view"
    elif "side profile" in a:
        side = " in side profile"
    art = "An" if prefix[:1] and prefix[:1].lower() in "aeiou" else "A"
    return f"{art} {prefix}{size}{side}"


MOTION = {
    "locked": "The camera holds a static shot.",
    "locked_wide": "The camera holds a static shot.",
    "static_wide": "The camera holds a static shot.",
    "handheld_follow": "The camera tracks with small amplitude at normal speed.",
    "macro": "The camera holds a static shot.",
    "slow_push": "The camera pushes in with small amplitude at slow speed.",
}


def _motion(move: str) -> str:
    """运动类型 + 幅度 + 速度，写成句子里的一动作（Guide §4.3）。"""
    return MOTION.get(move, "The camera holds a static shot.")


def _camera(move: str, lens: str | None, angle: str) -> str:
    """给 production.json 看的机位标签，不进 prompt。"""
    return f"{_frame(lens, angle)}. {_motion(move)}"


def _world(ledger: Ledger) -> Entry:
    mains = ledger.main_entries()
    return mains[0]


_NEG_START = re.compile(r"^(no|not|without|never|nothing|nobody)\b", re.I)
_BASE_VERBS = (
    "stand|sit|walk|run|hold|raise|lower|turn|look|stare|keep|remain|place|set|draw|"
    "sheathe|lift|pour|whisk|stir|kneel|lean|step|move|open|close|enter|exit|wait|breathe|"
    "wrap|rub|adjust|continue|notice|glance|watch|reach|pull|push|press|slide|wipe|touch|"
    "carry|drop|catch|throw|climb|kneel|bend|straighten|nod|shake|point|sweep|brush|fold|"
    "unfold|cut|grind|sift|measure|add|remove|pick|grip|release|tighten|loosen|tilt|sway|"
    "count|record|study|observe|check|examine|inspect|arrange|clean|hang|settle|pause|stop|"
    "start|begin|leave|arrive|pass|descend|rise|fall|sink|float|drift|spin|rotate|lock|unlock|"
    "light|fill|empty|cover|uncover|reveal|hide|show|sit|lay|rest|sleep|wake|smile|frown|inhale|exhale"
)
_IMPERATIVE = re.compile(rf"^({_BASE_VERBS})\b", re.I)
_HAS_SUBJECT = re.compile(r"^(the|a|an|his|her|their|its|he|she|they|it|two|both|one|someone)\b", re.I)
_SIZE_HEAD = re.compile(
    r"^(extreme close-up|close-up|close up|wide shot|medium shot|long shot|insert|macro "
    r"detail|detail of|overhead shot|tracking shot)\s+(of\s+)?", re.I)


def _scrub_negative_clauses(text: str) -> str:
    """台账里混进来的否定小句（`, not a bright lobby`）要删掉。

    H3 没有 negative 字段，这类小句在 prompt 里只会给被否定的东西加权。
    """
    t = re.sub(r",\s*not\s+[^,.;]+", "", text or "")
    t = re.sub(r"\s*,\s*(rather than|instead of)\s+[^,.;]+", "", t)
    return re.sub(r"\s{2,}", " ", t).strip()


# 只在某一两段里出现、会把人物换掉的穿戴道具。成片实测：第 5 段冒出一句
# "Raindrops hit the wide brim of Swordsman Qing's hat"，模型给两个人都戴上了斗笠，
# 前 4 段建立的形象在最后 6 秒崩掉——单段抽查永远看不见这种错误。
COSTUME_ITEMS = ("hat", "brim", "hood", "cloak", "cape", "scarf", "gloves", "gauntlets",
                 "helmet", "veil", "mask", "goggles", "apron")
CONTINUITY_LINE = "Wardrobe, hair and weapons match the opening shot."


def _costume_items(text: str) -> set[str]:
    return {w for w in COSTUME_ITEMS if re.search(rf"\b{w}s?\b", text or "", flags=re.I)}


def _scrub_costume_text(prompt: str, established: set[str]) -> tuple[str, int]:
    """删掉描述段里引入**新**穿戴道具的句子，返回 (prompt, 删除句数)。

    只动 integrated_multimodal_description，不动声音段；首段自己就是基准，不处理。
    """
    head, sep, rest = prompt.partition("overall_soundscape:")
    dropped = 0
    lines = []
    for line in head.rstrip().splitlines():
        keep = []
        for sentence in re.split(r"(?<=[.;])\s+", line.strip()):
            if _costume_items(sentence) - established:
                dropped += 1
                continue
            keep.append(sentence)
        lines.append(" ".join(keep).strip())
    body = "\n".join(line for line in lines if line)
    if dropped and not body:
        body = head.strip()          # 全删空了就退回原文，宁可留道具也不留空镜
        dropped = 0
    return (body + "\n" + sep + rest) if sep else body, dropped


def _with_continuity(prompt: str) -> str:
    """在描述段末尾补一句穿戴基准（正向陈述，不是「不要换」）。"""
    head, sep, rest = prompt.partition("overall_soundscape:")
    if not sep or CONTINUITY_LINE.lower() in head.lower():
        return prompt
    lines = head.rstrip().splitlines()
    if not lines:
        return prompt
    lines[-1] = lines[-1].rstrip() + " " + CONTINUITY_LINE
    return "\n".join(lines) + "\n" + sep + rest


_VERBSET = set(_BASE_VERBS.split("|"))


def _third_person(verb: str) -> str:
    v = verb.lower()
    if v.endswith(("s", "sh", "ch", "x", "z")):
        return v + "es"
    if v.endswith("y") and v[-2:-1] not in "aeiou":
        return v[:-1] + "ies"
    return v + "s"


def _as_sentence(text: str, subject: str = "The figure") -> str:
    """动作碎片 → 可朗读的完整句。

    Guide §4.1 要求「每个细节都对应看得见或听得到的东西」，主语不能省；
    旧版 `Stand facing each other at a distance of ten meters.` 是祈使句，
    H3 会把它当成画面外的指令而不是画面里发生的事。
    并列的第二个动词一起变位（`continue walking but glance` → `continues walking but glances`）。
    """
    t = _scrub_negative_clauses((text or "").strip().rstrip("."))
    if not t:
        return ""
    t = t[:1].upper() + t[1:]
    m = _IMPERATIVE.match(t)
    if m and not _HAS_SUBJECT.match(t):
        rest = t[m.end():]
        rest = re.sub(rf"(\b(?:and|but|then)\s+)(\w+)",
                      lambda x: x.group(1) + (_third_person(x.group(2))
                                               if x.group(2).lower() in _VERBSET else x.group(2)),
                      rest)
        t = f"{subject} {_third_person(m.group(1))}{rest}"
    return t + "."


def _beat(entry: Entry, k: int, cuts: int) -> str:
    acts = [a for a in (entry.action or []) if a and not _NEG_START.match(a.strip())]
    if not acts:
        return "the frame holds still"
    if cuts <= 0:
        return "; ".join(acts[:3])
    return acts[k % len(acts)]


PROP_WORDS = ("cup", "bowl", "whisk", "sword", "hilt", "watch", "helmet", "rail",
              "door", "window", "tea", "rain", "steel", "lantern", "strap", "trolley")
PROP_NP = {
    "cup": "the tea cup and the whisk resting across it",
    "bowl": "the bowl rim and the bamboo whisk",
    "whisk": "the bamboo tines standing in the foam",
    "sword": "the sword hilt and the hand closed on it",
    "hilt": "the hilt and the knuckles",
    "watch": "the dial and the second hand",
    "helmet": "the helmet rim and the strap",
    "rail": "the handrail and the gloved hand",
    "door": "the door frame and the threshold",
    "window": "the window and the rain running down it",
    "tea": "the tea surface and the whisk",
    "rain": "a puddle taking the rain",
    "steel": "the steel edge and the water beading on it",
    "lantern": "the lantern and the wet ground under it",
    "strap": "the strap and the buckle",
    "trolley": "the trolley wheels and the wet floor",
}
GROUND_NP = ("a puddle taking the rain", "two pairs of straw sandals planted in wet mud, "
             "the hems of the robes hanging heavy above them")


def _insert(entry: Entry, k: int = 0, ground: bool = False) -> tuple[str, str]:
    """段内插入镜：返回 (看什么, 发生了什么) 两截，供 `cuts to …` 拼接。"""
    if ground:
        return GROUND_NP[1] if "mud" in (entry.scene or "").lower() else GROUND_NP[0], ""
    acts = [a for a in (entry.action or []) if a and not _NEG_START.match(a.strip())]
    if len(acts) > k + 1:
        return "the same space from a closer angle", _as_sentence(acts[k + 1])
    hay = (entry.scene + " " + entry.sound).lower()
    prop = next((w for w in PROP_WORDS if w in hay), None)
    if prop:
        return f"a close-up of {PROP_NP.get(prop, 'the hands')}", ""
    return "a close-up of the hands", ""


BED_SENTENCES = [
    ("rain", "Rain falls steadily on stone and wet fabric, and water drips from the eaves."),
    ("tea", "Water moves in a shallow basin, and ceramic settles against wood."),
    ("tatami", "Water moves in a shallow basin, and ceramic settles against wood."),
    ("station", "A low ventilation hum runs under the creak of the hull."),
    ("corridor", "A low ventilation hum runs under the creak of the hull."),
    ("street", "Wet traffic hisses under a steady neon buzz."),
    ("road", "Wind moves across the open road with distant surf beneath it."),
    ("sea", "Wind and distant surf continue without a break."),
    ("forest", "Leaves move overhead and distant birds answer."),
    ("grass", "Wind moves through tall grass and carries distant surf."),
    ("field", "Wind moves across the open ground and carries distant surf."),
    ("kitchen", "A refrigerator hums and a tap drips once."),
    ("mud", "Rain strikes mud and standing water without a gap."),
]


def _bed(entry: Entry) -> str:
    """环境底噪写成一句话（Guide §4.6：1–4 句连续段落，不要 `Bed:/Events:` 标签）。"""
    s = (entry.scene + " " + entry.sound).lower()
    for key, line in BED_SENTENCES:
        if key in s:
            return line
    return "A continuous room tone sits under the scene."


def _soundscape(entry: Entry, *, absence: bool = False) -> str:
    """把底噪 + 事件拼成 1–4 句连续段落（Guide §4.6）。"""
    bed = _bed(entry)
    hay = (entry.scene + " " + entry.sound).lower()
    parts = [p.strip().rstrip(".") for p in re.split(r"[;,]", entry.sound or "") if p.strip()]
    out = [bed]
    keep: list[str] = []
    for p in parts:
        if _NEG_START.match(p):
            continue
        # 底噪已经覆盖的声源不再重复（底噪是 rain 就别再写 rain on stone）
        if any(k in hay and k in p.lower() for k in ("rain", "sea", "traffic")):
            continue
        keep.append(p)
    if keep:
        out.append(f"Close sounds sit over it: {', '.join(keep[:3])}.")
    if absence and len(out) < 4:
        out.append("Everything drops out for half a second before the final beat.")
    return " ".join(out)


PRODUCT_FEATURES_OFF = "The screen stays dark."


def _positive_constraints(intent: Intent) -> str:
    """把「不要」翻译成「只有」。

    H3 的 prompt 只有三个字段（integrated_multimodal_description / overall_soundscape /
    non_diegetic_music），**没有 negative 通道**——这是设计如此，不是工作流缺节点。
    所以「不要出现 X」在这里等于给 X 加权；唯一有效的写法是把约束描述成
    画面里**确实存在的东西**。旧版 `_negative_for()` 算出来的字符串没有任何去处，已删除。
    """
    out: list[str] = []
    if intent.no_fast_action:
        out.append("Both men keep their weight on the back foot, and every movement they make stays "
                   "slow and continuous.")
    if intent.lock("ending") == "cliffhanger_no_reveal":
        out.append("Beyond the glass there is only a smear of light along the hull, and the shape "
                   "stays out of focus at the edge of frame.")
    if intent.lock("product_reveal") and not intent.lock("product_features"):
        out.append(PRODUCT_FEATURES_OFF)
    return " ".join(out)


def _cast_sentence(cast_line: str) -> str:
    items = [x.strip() for x in (cast_line or "").split(";") if x.strip()]
    if not items:
        return ""
    if len(items) == 1:
        return f"The figure is {items[0]}."
    joined = ", ".join(items[:-1]) + " and " + items[-1]
    return f"Two figures hold the frame: {joined}."


ANGLE_VARIANTS = ["same space, reverse angle", "same space, closer on hands", "same space, one step wider"]


def _tod_phrase(time_of_day: str) -> str:
    """`before dawn` 不能再套 in，否则出现 `in before dawn`。"""
    t = (time_of_day or "").strip()
    if re.match(r"^(before|after|at|during|until|around|by)\b", t, re.I):
        return t
    return f"in {t}"


def _opener_and_subject(scene: str, frame_fn: str) -> tuple[str, str]:
    """场景句自带景别时（`close-up of runner's torso…`），别再让机位句重复一遍。"""
    head = _SIZE_HEAD.match(scene)
    if not head:
        return frame_fn, scene
    word = head.group(1).lower()
    rest = scene[head.end():].strip()
    if word == "macro detail":
        return "A top-down macro detail", rest
    if word == "insert":
        return "A cutaway", rest
    if word == "detail of":
        return "A detail", rest
    return "A " + word.replace("close up", "close-up"), rest


def _prompt_base(style: str, beats: list[tuple[float, str, str]], sound: str,
                 frame: str, motion: str, cast_line: str = "", positive: str = "",
                 light: str = "") -> str:
    """按 Video Prompt Writing Guide §2.2 / §4.2 组装三个字段。

    硬规则（全部来自指南，旧版逐条违反）：
    - 首镜**不写时间码**；后续镜写 `[Shot N] At 00:03.000, the camera cuts to …`
    - 风格只出现在 [Shot 1] 开头，不在每个 sub_shot 重复（这也是 prompt 超词的主因）
    - 摄影机运动是句子，不是 `50mm, low angle, locked off on sticks` 这种标签堆
    - 没有 negative 字段；约束只能写成画面里**确实有**的东西
    """
    lines: list[str] = []
    for k, (start, subject, action) in enumerate(beats):
        if k == 0:
            light_clause = f", lit by {light.strip().rstrip('.')}" if light else ""
            line = f"[Shot 1] {style}. {frame} frames {subject}{light_clause}."
            cast_sentence = _cast_sentence(cast_line)
            if cast_sentence:
                line += f" {cast_sentence}"
        else:
            line = f"[Shot {k + 1}] At {_tc(start)}, the camera cuts to {subject}."
        if action:
            line += f" {action.rstrip('.')}."
        if k == 0:
            if motion:
                line += f" {motion}"
            if positive:
                line += f" {positive}"
        lines.append(line)
    return (
        "integrated_multimodal_description:\n"
        + "\n".join(lines) + "\n"
        "overall_soundscape:\n"
        + sound + "\n"
        "non_diegetic_music:\n"
        "N/A"
    )


def _prompt_ref_product(product: str, scene: str, time_of_day: str, light: str,
                        action: str, sound: str, camera: str, *, is_watch: bool = False) -> str:
    retention = ("case geometry, bezel, crown, strap, dial, hands position and reflections unchanged"
                 if is_watch else "silhouette, material, seams, surface finish and label position unchanged")
    still = ("The product stays still; only its reflection and the second hand move."
             if is_watch else "The product stays still; only ambient light moves across its surface.")
    frame = camera.split(".")[0].strip()          # 只取景别短语，运动另起一句
    motion = camera.split(".", 1)[1].strip() if "." in camera else ""
    place = _scrub_negative_clauses(scene).strip().rstrip(".")
    if place[:4].lower() not in ("the ", "a ", "an "):
        place = "the " + place
    return (
        "subject_definitions:\n"
        f"<Subject 1> is the product referenced from <Picture 1>: {product}. "
        f"Its {retention}.\n"
        "summary:\n"
        f"[reference generation] {place}, {time_of_day}. A hand sets <Subject 1> down and leaves the frame; "
        "the screen stays dark and the watch runs on its own.\n"
        "retention_analysis:\n"
        f"<Subject 1> (appears in [Shot 1]): Full retention — {retention}.\n"
        "detailed_description:\n"
        f"[Shot 1] {STYLE['ad']}. {frame} frames {place} {_tod_phrase(time_of_day)}, "
        f"lit by {light.strip().rstrip('.')}. "
        f"{action.rstrip('.')}. {still} {motion}\n"
        "overall_soundscape:\n"
        f"{sound}\n"
        "non_diegetic_music:\n"
        "N/A"
    )


def _fmt_cast(characters: list[str]) -> str:
    return "; ".join(c.strip().rstrip(".") for c in characters if c and c.strip())


INTENSITY = [
    ("falls", 5), ("collapses", 5), ("folds", 4), ("kneels", 4), ("strikes", 5),
    ("turns away", 3), ("tightens", 3), ("steps", 2), ("draws", 3), ("lifts", 2),
    ("pours", 3), ("whisks", 3), ("runs", 3), ("waits", 1), ("stands", 1), ("holds", 1),
]


def _intensity(entry: Entry) -> int:
    text = " ".join(entry.action or []).lower()
    return sum(score for word, score in INTENSITY if word in text)


TIME_RANK = [
    ("dawn", 0.05), ("sunrise", 0.08), ("early morning", 0.12), ("morning", 0.2),
    ("midday", 0.35), ("noon", 0.35), ("afternoon", 0.5), ("late afternoon", 0.55),
    ("golden hour", 0.62), ("sunset", 0.7), ("dusk", 0.72), ("twilight", 0.76),
    ("evening", 0.82), ("nightfall", 0.87), ("night", 0.95), ("late night", 1.0),
]


def _time_rank(text: str) -> float | None:
    low = (text or "").lower()
    hits = [rank for word, rank in TIME_RANK if word in low]
    return max(hits) if hits else None


def _order_entries(pool: list[Entry], n: int, preserve: bool = False) -> list[Entry]:
    """保留台账原有的叙事顺序，只做两次必要调整：
       1) 最静的一条开场（避免一上来就是高潮）；
       2) 最强的一条放到倒数第二段（转折），收尾留给余波。
    """
    if not pool:
        return []
    seq = [pool[i % len(pool)] for i in range(n)]
    if preserve:
        return seq
    if n >= 3 and len(pool) > 2:
        hi = max(range(n), key=lambda i: _intensity(seq[i]))
        seq[n - 2], seq[hi] = seq[hi], seq[n - 2]
        lo = min(range(min(3, n)), key=lambda i: _intensity(seq[i]))
        seq[0], seq[lo] = seq[lo], seq[0]
    return seq


def _user_entry(intent: Intent, world: Entry, cast: list[str]) -> Entry | None:
    """用户明说的剧情事件，必须在分镜里发生（不是从参考作品里碰运气）。"""
    text = intent.text
    if "倒下" in text:
        return Entry(seq=900, scene=world.scene, time_of_day=world.time_of_day,
                     characters=cast, light=world.light, title="一人倒下",
                     action=["one of the two men goes down: his knees fold and he settles face-down in the standing water",
                             "the other man does not move; rain runs off his scabbard and drips"],
                     sound="a body meeting water, then only rain",
                     source_work="user brief", confidence="quoted", evidence="一人倒下", role="main")
    return None


PRODUCT_TERMS = [
    (r"\bsmartwatch\b", "clock"), (r"\bwatch strap\b", "sleeve cuff"),
    (r"\bwatch face\b", "clock face"), (r"\bthe watch\b", "the clock"),
    (r"\bwristwatch\b", "clock"), (r"\bwatch\b", "clock"),
]


def _scrub_product(text: str) -> str:
    """剧情段不许出现产品（含腕表/表带/表盘）；时间母题统一说 clock。"""
    out = text
    for pat, repl in PRODUCT_TERMS:
        out = re.sub(pat, repl, out, flags=re.I)
    return out


PRODUCT_EN = [
    ("智能手表", "smartwatch"), ("运动手表", "sports watch"), ("手表", "watch"), ("腕表", "watch"),
    ("运动鞋", "running shoes"), ("跑鞋", "running shoes"), ("耳机", "earbuds"), ("手机", "phone"),
    ("香水", "perfume"), ("口红", "lipstick"), ("相机", "camera"), ("笔记本", "laptop"),
    ("平板", "tablet"), ("音箱", "speaker"), ("键盘", "keyboard"), ("眼镜", "glasses"),
    ("背包", "backpack"), ("饮料", "drink"), ("汽车", "car"), ("咖啡", "coffee"),
]
WATCHES = ("watch", "smartwatch", "sports watch")


def _product_en(intent: Intent) -> str:
    """产品名进 prompt 必须是英文：H3 只吃英文描述。"""
    raw = str(intent.lock("product") or "product").strip()
    for zh, en in PRODUCT_EN:
        if zh in raw:
            return en
    return "product" if re.search(r"[\u4e00-\u9fff]", raw) else raw


def _product_line(intent: Intent) -> str:
    name = _product_en(intent)
    if name in WATCHES:                       # 只有确实是表，才写表壳/表圈/表带
        return f"a matte-black {name} with a round case, titanium bezel and black fluoroelastomer strap"
    return f"the {name}, exactly as it appears in <Picture 1>"


def _product_sound(intent: Intent) -> str:
    name = _product_en(intent)
    if name in WATCHES:
        return ("A near-silent room holds one clock ticking off-screen. The watch case touches wood, "
                "and the strap flexes once.")
    return (f"A near-silent room holds one continuous tone. The {name} settles onto the surface "
            "with a single soft contact.")


def _style_for(kind: str, scene: str, light: str) -> str:
    """风格由类目定基线，再由世界锚修正：霓虹/舱内不该套「muted earth」。"""
    base = STYLE.get(kind, STYLE["short_film"])
    blob = f"{scene} {light}".lower()
    if "neon" in blob:
        return "Live-action, neon-noir, wet asphalt reflections, high contrast, fine 35mm grain"
    if any(k in blob for k in ("space station", "corridor", "hull", "airlock", "cockpit")):
        return "Live-action, cold steel-cyan palette, hard contrast, fine grain"
    return base


def compose_shots(intent: Intent, quota: Quota, ledger: Ledger, craft: Craft) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    n = quota.segments
    established: set[str] = set()      # 首段建立的穿戴道具，后面各段只许沿用
    continuity_notes: list[str] = []
    world = _world(ledger)
    style = _style_for(intent.kind, world.scene, world.light)
    cast = list(world.characters) or (intent.lock("characters") or ["the subject"])
    wanted = list(intent.lock("characters") or [])
    if len(wanted) > len(cast):                 # 用户点名的人数多于台账：补齐，不静默减人
        cast = cast + wanted[len(cast):]
    world_scene = world.scene
    world_light = world.light
    phases = _time_phases(world.time_of_day, n, quota.total_s)

    pool = list(ledger.entries) or [world]
    inserts = [e for e in ledger.entries if e.role != "main"] or pool
    ranks = [r for r in (_time_rank(e.time_of_day) for e in pool) if r is not None]
    if quota.total_s >= 40 and ranks and (max(ranks) - min(ranks)) >= 0.35:
        pool = sorted(pool, key=lambda e: _time_rank(e.time_of_day) if _time_rank(e.time_of_day) is not None else 0.5)
    user_event = _user_entry(intent, world, cast)
    ordered = _order_entries(pool, n, preserve=intent.has("process_steps"))
    if user_event:
        ordered = list(ordered)
        ordered[max(0, n - 2)] = user_event          # 用户点名的转折不能丢
    shots: list[dict[str, Any]] = []
    frame_np = motion_sentence = ""
    positive = _positive_constraints(intent)
    ground_detail = bool(intent.no_fast_action)   # 禁高速动作 → 插入镜只看地面/器物
    trace: list[dict[str, Any]] = []

    steps = intent.lock("process_steps")
    product = intent.lock("product_reveal")

    for i in range(n):
        entry = ordered[i] if i < len(ordered) else pool[i % len(pool)]
        reused = i >= len(pool)
        techs = craft.for_segment(i)
        tids = [t.id for t in techs]
        duration = float(quota.durations[i])
        cuts = quota.cut_timings[i]
        is_product_shot = bool(product) and i == n - 1

        # ---- 标题：过程锚点优先，其余用片段标题 -------------------------
        if steps and i < len(SEVEN_INFUSIONS):
            name, poem, _rule = SEVEN_INFUSIONS[i]
            title = f"{name} · {poem}"
        elif is_product_shot:
            title = "终章 · 时间停在表上"
        else:
            title = entry.title or f"段 {i + 1}"

        # ---- 机位 -------------------------------------------------------
        if is_product_shot:
            move, angle, lens = "macro", "slightly above the table edge", "100mm macro"
        elif any(t.id == "T11" for t in techs):
            pick = [("100mm macro", "top-down on hands and bowl", "macro"),
                    ("50mm", "eye level across the bowl", "locked"),
                    ("35mm", "wide of the tea table, hands at the frame edge", "locked")][i % 3]
            lens, angle, move = pick
        elif any(t.id == "T13" for t in techs):
            pick = [("35mm", "chest height, rear three-quarter", "handheld_follow"),
                    ("50mm", "side profile, tracking beside him", "handheld_follow"),
                    ("24mm", "low angle, he crosses the frame left to right", "handheld_follow")][i % 3]
            lens, angle, move = pick
        elif quota.pace == "slow":
            pick = [("50mm", "low angle, horizon low in frame", "locked"),
                    ("75mm", "eye level, 3/4 side", "locked"),
                    ("100mm", "close on hands and eyes", "locked")][i % 3]
            lens, angle, move = pick
        elif quota.pace == "fast":
            pick = [("32mm", "eye level, wide", "locked_wide"),
                    ("50mm", "eye level, medium", "slow_push"),
                    ("85mm", "close, side profile", "slow_push")][i % 3]
            lens, angle, move = pick
        else:
            pick = [("50mm", "eye level", "slow_push"), ("35mm", "eye level, wide", "locked"),
                    ("85mm", "close, 3/4 side", "slow_push")][i % 3]
            lens, angle, move = pick
        if not is_product_shot:
            lens, angle, move = _lens_for_scene(entry.scene, lens, angle, move, i)
        camera = _camera(move, lens, angle)
        if is_product_shot:
            camera = _camera("locked", "100mm macro", "45 degrees above the table edge")
        frame_np = _frame(lens if not is_product_shot else "100mm macro",
                          angle if not is_product_shot else "45 degrees above the table edge")
        motion_sentence = _motion(move)

        # ---- 时间与光 ---------------------------------------------------
        time_of_day = "night" if is_product_shot else phases[i]
        light = world_light
        if is_product_shot:
            light = ("one warm practical lamp camera-right at 3000K, soft falloff, "
                     "a single specular line along the top edge")
        elif i == n - 1 and not product:
            light = world_light.rstrip(".") + "; the light has dropped half a stop since the opening"

        # ---- 动作与切点：beats = (起始秒, 看什么, 发生了什么) ----------------
        scene_np = _scrub_negative_clauses(world_scene).strip().rstrip(".")
        if scene_np.count(",") == 1:                 # "field, dead trees" → "field with dead trees"
            scene_np = scene_np.replace(", ", " with ", 1)
        if scene_np[:4].lower() not in ("the ", "a ", "an "):
            scene_np = "the " + scene_np
        beats_p: list[tuple[float, str, str]] = []
        if is_product_shot:
            name = _product_en(intent)
            tail = ("the watch lies still and the second hand sweeps once" if name in WATCHES
                    else f"the {name} stays still while ambient light crosses its surface")
            beats_p = [(0.0, "",
                        f"A hand enters from screen-right and sets <Subject 1> down on the worn wooden edge. "
                        f"The hand withdraws, and {tail}.")]
        else:
            starts = [0.0] + list(cuts)
            total_beats = len(cuts) + 1
            opener, shot1_np = _opener_and_subject(scene_np, frame_np)
            for k in range(total_beats):
                subject = f"{shot1_np} {_tod_phrase(time_of_day)}" if k == 0 else ""
                act = _beat(entry, k, len(cuts))
                if k > 0 and k % 2 == 1:
                    sub, sub_act = _insert(
                        entry if len(inserts) <= 1 else inserts[(i + k) % len(inserts)], k, ground_detail)
                    subject, act = sub, sub_act
                elif k > 0:
                    subject = "the same space from a closer angle"
                text = _as_sentence(act)
                if k == total_beats - 1 and len(cuts) > 0 and text and quota.pace == "slow":
                    text = text.rstrip(".") + ", and the movement settles and stops."
                beats_p.append((starts[k], subject, text))
            frame_np = opener

        # ---- 声音 -------------------------------------------------------
        if is_product_shot:
            sound = _product_sound(intent)
        elif intent.no_dialogue:
            sound = _soundscape(entry, absence=True)
        else:
            sound = _soundscape(entry)

        # ---- prompt -----------------------------------------------------
        if is_product_shot:
            prompt = _prompt_ref_product(
                _product_line(intent), world_scene.split(",")[0], time_of_day, light,
                beats_p[0][2], sound, camera, is_watch=_product_en(intent) in WATCHES)
        else:
            prompt = _prompt_base(style, beats_p, sound, frame_np, motion_sentence,
                                  _fmt_cast(cast), positive, light)
            if product:
                prompt = _scrub_product(prompt)

        # ---- 跨段连续性：首段定穿戴，后面的段不许引入新道具 ------------------
        if i == 0 and not is_product_shot:
            established = _costume_items(prompt)
        elif not is_product_shot:
            prompt, dropped = _scrub_costume_text(prompt, established)
            if dropped:
                continuity_notes.append(f"段{i + 1} 删 {dropped} 句新道具")
            prompt = _with_continuity(prompt)

        # ---- sub_shots --------------------------------------------------
        sub_shots = []
        end_times = list(cuts) + [duration]
        start_times = [0.0] + list(cuts)
        for k in range(len(start_times)):
            beat = beats_p[k] if k < len(beats_p) else beats_p[-1]
            sub_shots.append({
                "cut": k + 1,
                "start_s": round(start_times[k], 2),
                "end_s": round(min(end_times[k], duration), 2),
                "timing": f"{start_times[k]:.2f}s - {min(end_times[k], duration):.2f}s",
                "lens": lens,
                "shot_size": frame_np.rstrip(".").replace("A ", "").replace("An ", "")
                             if k == 0 else "closer angle",
                "action": f"{beat[1]} — {beat[2]}" if beat[1] else beat[2],            })

        # 只切不溶：assemble 的 xfade 是「两段重叠」，0.4s 的 fade_black 会让成片比镜头合计短 0.4s
        # （30s 的片子 4 个转场就短 1.6s，P01 用镜头合计查不出来）。要溶接，得先在 quota 里把重叠时间
        # 预进镜头预算，再由这里读配额——在补上那一步之前，成片时长以 cut 为准。
        transition = {"type": "cut", "duration_s": 0.0}

        shot = {
            "title": title,
            "section": _seq_name(i, n),
            "intent": (f"{entry.title or title}：{_beat(entry, 0, 0)[:80]}"),
            "camera": camera,
            "cast": [],
            "dialogue": [],
            "sound": True,
            "notes": f"entry:{entry.seq} ({entry.confidence}) | {'/'.join(tids)}"
                     + (" | reused" if reused else ""),
            "duration_s": round(duration, 2),
            "audio_slice": None,
            "sub_shots": sub_shots,
            "transition": transition,
            "generation": {"template": "r2v" if is_product_shot else "gen_video",
                           "settings": {"prompt": prompt}},
        }
        shots.append(shot)
        trace.append({
            "segment": i + 1,
            "title": title,
            "duration_s": round(duration, 2),
            "entry_seq": entry.seq,
            "entry_title": entry.title,
            "source_work": entry.source_work,
            "confidence": entry.confidence,
            "role": entry.role,
            "reused": reused,
            "techniques": tids,
            "technique_sources": [t.source for t in techs],
            "cuts": len(cuts),
            "prompt_chars": len(prompt),
            "product_shot": is_product_shot,
        })

    if continuity_notes:
        craft.notes.append("跨段连续性：" + "；".join(continuity_notes))

    return shots, trace
