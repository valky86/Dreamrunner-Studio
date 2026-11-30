"""Stage 1.7 — 分镜连贯性：把「一段段好镜头」接成「一部片子」。

上一层的 `shotlang` 解决的是「每一段拍什么、怎么取景」。它管不到的是**段与段之间**：
第一段是空路，第二段直接给一只戴手套的手，第三段人已经在侧跟镜头里跑了——
每一段单看都对，连起来观众只会在心里问一句「她是从哪来的」。

电影不是这样接的。行业里这套东西叫 continuity editing，硬规则只有几条：
  · 建立镜头先交代空间，后面所有镜头都在这块已经建立的空间里被读解（master scene method）
  · 180° 轴线：摄影机只在一侧，人物左右关系不能翻
  · 定向连续性：上一镜从左往右，下一镜还得从左往右，否则观众以为她掉头了
  · 30° 规则：同一个人连切两镜，机位至少差 30°，否则就是跳切
  · 视线匹配：先看见「谁在看」，再看见「她看见了什么」
  · 动作匹配 / 遮挡转场 / J-cut：让切点藏在一个动作、一个前景物、一段先到的声音里
  · 覆盖阶梯：master（关系）→ medium（行为）→ close（情绪）→ insert（信息）→ reaction

本模块只做四件事：
  1. build()   给每一段算出「入口 / 出口 / 声音桥 / 运动方向 / 视线」
  2. write()   把这些写成英文硬指令，落到**实际 prompt** 的对应 [Shot n] 行与 soundscape 里
  3. audit()   对实际 prompt 反测连贯性（不是对计划字段反测）
  4. markdown() 给人看的镜头连接表

设计原则：转场要少而准。研究里一句话说得很直接——「30 秒里三个强转场，每个都成立；
十五个，一个都不成立」。所以一部 60 秒的片子只设计 2–3 个真转场，其余靠切点本身接。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .shotlang import SIZE_RANK, SIZE_TERM, Design, _body_bounds

# 地理段：靠脊柱的 beat 名与镜头文本判断。换地理段的地方必须给转场，否则观众会失去方位。
# 必须整词匹配：`pass` 会命中 "knee passing"，`sea` 会命中 "seat"，`street` 会命中 "streaming"。
_GEO_KEYS: list[tuple[str, re.Pattern[str]]] = [
    ("tunnel", re.compile(r"\b(tunnel|underpass|portal|tunnel mouth)\b", re.I)),
    ("coast", re.compile(r"\b(coast|coastal|sea|seas|ocean|shore|shoreline|guardrail|water|wave|surf)\b", re.I)),
    ("ridge", re.compile(r"\b(ridge|mountain|valley|hill|mountain pass|hairpin)\b", re.I)),
    ("city", re.compile(r"\b(city|street|urban|building|traffic|alley)\b", re.I)),
]

# 下一个空间的声音：J-cut 就是让它在上一段最后半秒先到。
_SOUND_NEXT: dict[str, str] = {
    "tunnel": "the flat concrete reverb of the tunnel mouth",
    "coast": "the open hiss of wind over water",
    "ridge": "wind coming down off the ridge",
    "city": "traffic noise from the next street",
}

# 遮挡物：换地理段时用它扫过镜头，把切点藏掉。
_OCCLUDER: dict[str, str] = {
    "tunnel": "the dark edge of the tunnel mouth",
    "coast": "a guardrail post",
    "ridge": "a rock face",
    "city": "a passing wall",
}

# 同物匹配切（graphic match）：两个镜头共用一个物件的特写，观众不会觉得「换地方了」，
# 只会觉得「镜头从这颗螺栓上抬起来了」。这是空镜接人物最省力、也最电影化的接法。
_MATCH_PROP: dict[str, str] = {
    "coast": "the rusted bolt on the guardrail",
    "tunnel": "the wet concrete of the tunnel mouth",
    "ridge": "a cracked face of rock",
    "city": "a flake of paint on the wall",
    "road": "a crack in the asphalt",
}


@dataclass
class Link:
    """一段的「接口」。入口是上一段给的，出口是给下一段的。"""

    seg: int
    geo: str
    kind: str
    move: str                 # l2r / r2l / static / pov
    entry: str                # cut / match_action / occluder / light / pov / look
    exit: str                 # cut / match_action / occluder / light / look / descend / empty
    sound_out: str            # 下一段的空间声（J-cut）
    note: str = ""
    beats: list[str] = field(default_factory=list)
    speed: int = 0            # 0 停 / 1 减速 / 2 行驶 —— 段与段之间也必须连续


def geography(text: str) -> str:
    low = text or ""
    for name, pat in _GEO_KEYS:
        if pat.search(low):
            return name
    return ""


def _design_geo(d: Design, fallback: str = "road") -> str:
    """段自己的地理线索；没有线索（细节段、压弯段）就继承上一段——它们本来就在同一个地方。"""
    return geography(" ".join([d.title, *(b.focus for b in d.beats)])) or fallback


def _design_move(d: Design) -> str:
    if any(b.state == "pov" for b in d.beats):
        return "pov"
    if any(b.move == "l2r" for b in d.beats):
        return "l2r"
    return "static"


def _next_sound(d: Design, geo: str) -> str:
    if d.kind in ("run", "push", "peak"):
        return "the engine note rising into the next stretch of road"
    if d.kind == "portrait":
        return "the engine dropping to a tick and the wind taking over"
    if d.kind == "settle":
        return "one last exhaust note thinning out"
    if d.kind == "gear":
        return "the click of an ignition button"
    if d.kind == "approach":
        return "the small tick of a hot engine cooling at the overlook"
    return _SOUND_NEXT.get(geo, "the engine note of the next stretch of road")

# 主体行进方向的反转检测。
#
# 只有当「右到左」的主语是**主体**（车、骑手、人、机器）时才算反转。
# 背景纹理（中线、纹理、砂土、水、光带）流过的方向不算——
# 跟拍时机位与车同速同向，纹理被扬向画面后方，流向与车的行进方向相反。
SUBJ_R2L = re.compile(
    r"(?:\b(?:the\s+)?(?:machine|motorcycle|bike|rider|subject|figure|car|vehicle|truck|bus|"
    r"she|he|it)\b[^.]{0,80}?\bright[- ]to[- ]left\b"
    r"|\b(?:travels?|moves?|rides?|drives?|crosses?|passes?|enters?\s+frame|"
    r"exits?\s+frame|travel(?:s|ling)?\s+across)\b[^.]{0,60}?\bright[- ]to[- ]left\b"
    r"|\bright[- ]to[- ]left\b[^.]{0,30}?\bacross\s+(?:the\s+)?frame\b"
    # 反转的另一种表达：用「从哪边进、从哪边出」写。
    # 反转的另一种表达：用「从哪边进、从哪边出」写。
    # 必须是**成对**：「从右进、从左出」才是反转；
    # 「从左进、从右出」是正常的左→右。
    r"|\b(?:enters?|entering|comes?\s+in|appears?)\b[^.]{0,30}?\bframe\s+right\b"
    r"[^.]{0,40}?\b(?:leaves?|leaving|exits?|goes?\s+out)\b[^.]{0,20}?\bframe\s+left\b"
    r"|\b(?:leaves?|leaving|exits?|goes?\s+out)\b[^.]{0,30}?\bframe\s+left\b"
    r"[^.]{0,40}?\b(?:enters?|entering|comes?\s+in|appears?)\b[^.]{0,20}?\bframe\s+right\b)",
    re.I,
)


def build(designs: list[Design]) -> list[Link]:
    """给每段算接口。确定性：同样的设计永远得到同样的接法。

    换地理段的转场不放在「地理标签变化的那一格」，而放在**新地理里第一个有人段之前**：
    观众要的是「她穿过隧道口」这个动作，不是「标签翻页」。所以先按地理切 run，
    再在每个 run 里找第一个非空段，把遮挡物压在前一段的最后一镜上。
    """
    if not designs:
        return []
    # 地理段按顺序继承：细节段与压弯段没有地点词，它们就在上一段的那个地方
    geos: list[str] = []
    cur = "road"
    for d in designs:
        cur = geography(" ".join([d.title, *(b.focus for b in d.beats)])) or cur
        geos.append(cur)
    links: list[Link] = []
    for i, d in enumerate(designs):
        nxt = designs[i + 1] if i + 1 < len(designs) else None
        links.append(Link(
            seg=d.index,
            geo=geos[i],
            kind=d.kind,
            move=_design_move(d),
            entry="cut",
            exit="cut" if nxt else "empty",
            sound_out=_next_sound(nxt, geos[i + 1]) if nxt else "",
            note=d.note,
            beats=[f"{b.size} {b.lens} {b.camera} · {b.state} · {b.angle} · {b.move}"
                   for b in d.beats],
            speed=d.speed,
        ))

    # 地理 run：coast… / tunnel… / coast…
    runs: list[list[Any]] = []
    for i, g in enumerate(geos):
        if runs and runs[-1][0] == g:
            runs[-1][2] = i
        else:
            runs.append([g, i, i])
    for prev, cur in zip(runs, runs[1:]):
        start, end = cur[1], cur[2]
        j = next((k for k in range(start, end + 1) if not designs[k].empty), start)
        a, b = links[j - 1], links[j]
        if prev[0] == "tunnel" and cur[0] != "tunnel":
            # 出隧道：不是遮挡，是洞口过曝成白——光爆比遮挡更像「豁然开朗」
            a.exit, b.entry = "light", "light"
        else:
            a.exit, b.entry = "occluder", "occluder"

    # 其余接口按类型接
    for i, d in enumerate(designs):
        if i + 1 >= len(designs):
            continue
        nxt = designs[i + 1]
        link = links[i]
        if link.exit != "cut":
            continue
        if nxt.kind == "portrait" and not d.empty:
            link.exit, links[i + 1].entry = "look", "pov"
        elif d.kind == "establish" and nxt.kind == "approach":
            link.exit, links[i + 1].entry = "match_object", "match_object"
        elif d.kind == "establish":
            link.exit = "cut"
        elif d.kind == "approach" and nxt.kind == "gear":
            link.exit, links[i + 1].entry = "match_action", "match_action"
        elif d.kind == "gear" and nxt.kind in ("run", "push"):
            link.exit, links[i + 1].entry = "match_action", "match_action"
        elif d.kind == "peak":
            link.exit = "exit_frame"
    return links


# ---------------------------------------------------------------- 写进 prompt
_DIR_CLAUSE = {
    "l2r": ("The machine travels left to right across the frame, and the camera stays on the "
            "inland side of the road."),
    "toward": ("The machine comes toward the lens along the left-to-right road, the camera "
               "holding the inland side."),
    "away": ("The machine pulls away from the lens, the road still running left to right "
             "in frame."),
}
# 运动连续性的三个词表。这不是文风问题，是**这一段到底动不动**的问题。
_SPEED_WORD = re.compile(
    r"\bat speed\b|streaming|streaking|tearing through|sliding past|running away|"
    r"enters frame|leaves frame|passes behind|under the wheels|the road is always", re.I)
_STILL_WORD = re.compile(
    r"\bat rest\b|\bparked\b|engine (?:off|dead)|comes to a stop|\bstopped\b|"
    r"silent under her|sits still", re.I)
_SLOW_WORD = re.compile(
    r"brake bites|slowing|slows|stands? up out|bleeds? off|eases? off|coming to rest|"
    r"until the frame holds still|speed bleeding", re.I)

_SPEED_IN = ("Everything in frame is in motion: the road surface under it, the air passing the lens, "
             "the horizon sliding.")
# 停车必须被「看见」，不能只是下一段突然静止。这一句是兜底：Pass 2 常常忘掉刹车镜。
_BRAKE_IN = ("The machine stands up out of the last lean and the brake bites, the guardrail coming "
             "alongside, the surface slowing under the wheels until the frame holds still.")
# 固定机位在运动段里必须是「车掠过画面」，不能是「车停在风景里」。
_PASS_BY_IN = ("The machine enters frame left and leaves frame right inside two seconds, the road "
               "holding the same framing before and after it passes.")
_STILL_IN = ("The engine has just gone quiet and the machine sits still under her, the road empty in "
             "both directions.")

_ANGLE_CLAUSE = {
    "low": "The lens sits forty centimetres above the asphalt and looks slightly up at the machine.",
    "aerial": "The lens looks down from thirty metres, the road reading as a single line.",
    "high": "The lens looks down from above head height.",
}
_LOOK_CLAUSE = {
    "off-right": "Her head turns and her gaze holds off frame right, on the water.",
    "into-lens": "Her eyes come to the lens and stay there for one beat.",
    "pov": "The frame becomes what she sees.",
}


def _exit_clause(link: Link, next_geo: str, next_kind: str = "") -> str:
    if link.exit == "occluder":
        if next_geo == "tunnel":
            # 静止机位不可能让洞口「扫过镜头」。这一段本来就是缓推，写成推进才成立。
            return ("The lens pushes into the opening until the black fills the entire frame "
                    "and holds.")
        obj = _OCCLUDER.get(next_geo, "a foreground mass")
        return (f"In the last half second {obj} sweeps across the lens and fills the frame "
                f"with black.")
    if link.exit == "match_object":
        prop = _MATCH_PROP.get(next_geo, _MATCH_PROP["road"])
        return f"The last frame pushes in until {prop} fills the whole frame."
    if link.exit == "look":
        return "She turns her head off frame right and holds on the water for the last frames."
    if link.exit == "match_action":
        if next_kind == "gear":
            return "Her thumb finds the switch and the last frame holds on it."
        return "The thumb presses and the engine catches on the last frame."
    if link.exit == "light":
        return "The tunnel mouth blows out to white and holds for the last frames."
    if link.exit == "exit_frame":
        return "The machine leaves frame right and the road holds empty for a beat."
    return ""


_ENTRY_CLAUSE = {
    "occluder": "The shot begins on black and opens into the scene.",
    "light": "The shot begins on white and resolves into the scene.",
    "match_object": "The shot opens tight on the same rusted bolt and racks focus out to the machine at the guardrail.",
    "pov": "The shot begins on what she is looking at.",
    "match_action": "The shot picks up mid-movement, the action already underway.",
}


def _append_shot(body: str, k: int, clause: str) -> tuple[str, bool]:
    """在 body 的第 k 个 [Shot n] 块末尾追加一句。k=-1 表示最后一镜。

    Pass2 经常把两个节拍并进一个 [Shot] 块，块数少于设计节拍数。
    出口句必须挂在**最后一镜**上，按节拍序号挂会挂空、转场就丢了。
    """
    parts = re.split(r"(?=\[Shot\s+\d+\])", body)
    idx = [i for i, p in enumerate(parts) if re.match(r"\[Shot\s+\d+\]", p)]
    if not idx:
        return body, False
    j = idx[-1] if k < 0 else (idx[k] if k < len(idx) else None)
    if j is None:
        return body, False
    chunk = parts[j].rstrip()
    if not clause or clause[:34].lower() in chunk.lower():
        return body, False
    parts[j] = chunk + " " + clause + "\n"
    return "".join(parts), True


_NEG_FIX = [
    # Pass2 爱写「一个不会变成正面肖像的三四机位」——否定词会让 H3 反向画出那个正面肖像
    (r"(?:,\s*)?(?:that|which)\s+never\s+[^,.;:]+", ""),
    (r"\s+never\s+(?:becomes?|held|reads?)\b[^,.;:]*", ""),
    # 空镜段最常见的一串自我否定：H3 会把里面每个名词都画出来
    (r",?\s*no (?:human|figure|person|visible person|people)[^,.;]*", ""),
    (r",?\s*no (?:vehicle|motorcycle|motorbike|machine|car)[^,.;]*", ""),
    (r",?\s*with no subject present", ""),
    (r",?\s*no subject present", ""),
    (r",?\s*no face (?:visible|readable|in frame|shown)[^,.;]*", ""),
    (r",?\s*not a full product reveal\b", ""),
    (r",?\s*not a full reveal\b", ""),
    # 删完否定会留下半句话：「with leaves drifting and.」「full contour.」
    (r",?\s*full (?:product )?contour\.", " The whole machine held in frame."),
    (r",?\s*(?:the )?full (?:product )?contour remains (?:withheld|unreadable)\.",
     " The machine reads as a silhouette."),
    (r",?\s*the face is not shown again", ", the visor stays down"),
]


def _positive(text: str) -> tuple[str, int]:
    """把 Pass2 写进去的否定句改成肯定句。H3 对「不要 X」的理解是「画 X」。"""
    n = 0
    for pat, rep in _NEG_FIX:
        text, k = re.subn(pat, rep, text, flags=re.I)
        n += k
    # 删掉从句之后常留下「… drifting and.」这种断句，顺手收干净
    # 一定要带词边界：不带 \bd 会把 "the open land." 吃成 "the open l."（"and." 在词尾）
    text = re.sub(r",?\s*\band\b\s*\.", ".", text)
    text = re.sub(r"\.{2,}", ".", text)
    text = re.sub(r",\s*\.", ".", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text, n


def _prepend_body(body: str, clause: str) -> tuple[str, bool]:
    """把入口句放在描述区**开头**，不是最后一镜的末尾。

    入口是「这一段怎么开始」：从黑里出来、从白里化出、从一颗螺栓的焦点里拉开。
    放到最后一句会被读成「这一段结尾变黑」——意思正好反了。
    """
    if not clause or clause[:34].lower() in body[:400].lower():
        return body, False
    return "\n" + clause + "\n\n" + body.lstrip("\n"), True


def _rewrite_pov(body: str, beat: Any) -> tuple[str, bool]:
    """把主观镜头的第一块改写成「她看见的东西」。

    Pass2 拿到「wide shot, 24mm, handheld: what she sees…」之后，仍然会写成
    「她站在车边，望着海」——第三人称。POV 必须由我们自己写死，否则观众看到的
    永远是「她在看」，而不是「她看见」。
    """
    parts = re.split(r"(?=\[Shot\s+\d+\])", body)
    idx = [i for i, p in enumerate(parts) if re.match(r"\[Shot\s+\d+\]", p)]
    if not idx:
        return body, False
    j = idx[0]
    focus = re.sub(r"^\s*(?:what she sees|what he sees)\s*[:,—-]\s*", "", beat.focus, flags=re.I)
    parts[j] = (f"[Shot 1] {SIZE_TERM[beat.size]}, {beat.lens}, {beat.camera}, point of view: "
                f"{focus}.\n")
    return "".join(parts), True


def _append_sound(prompt: str, cue: str) -> tuple[str, bool]:
    """把下一段的空间声接到 soundscape 的最后半秒。J-cut 在生成层的写法。"""
    if not cue:
        return prompt, False
    m = re.search(r"(overall_soundscape:\s*)(.+?)(\n\s*non_diegetic_music:|$)", prompt, re.S)
    if not m:
        return prompt, False
    text = m.group(2).rstrip()
    if "before the picture changes" in text:
        return prompt, False
    text = text.rstrip(".") + f", and in the last half second {cue} arrives before the picture changes."
    return prompt[:m.start(2)] + text + prompt[m.end(2):], True


def _subject_name(text: str, subject: str) -> str:
    """把注入句里的泛称换成具体型号。不动 "the same machine"（那是锚定义句）。"""
    def rep(m: re.Match[str]) -> str:
        w = subject
        return w[0].upper() + w[1:] if m.group(0)[0].isupper() else w

    return re.sub(r"(?<!same )\bthe machine\b", rep, text, flags=re.I)


def write(segments: list[dict[str, Any]], designs: list[Design],
          links: list[Link] | None = None, subject: str = "") -> list[str]:
    """把接口落到实际 prompt 上（就地）。返回改动清单。"""
    links = links or build(designs)
    changes: list[str] = []
    for i, (seg, d, link) in enumerate(zip(segments, designs, links)):
        prompt = seg.get("prompt") or ""
        bounds = _body_bounds(prompt)
        if not bounds:
            continue
        start, tail = bounds
        body = prompt[start:tail]
        body, fixed = _positive(body)
        if fixed:
            changes.append(f"{seg['id']} 否定句改正 {fixed} 处")
        if d.kind == "portrait" and d.beats and d.beats[0].state == "pov":
            body, ok = _rewrite_pov(body, d.beats[0])
            if ok:
                changes.append(f"{seg['id']} 主观镜头改写为「她看见的」")
        moved = 0
        dir_done = False
        for k, b in enumerate(d.beats):
            add = []
            if b.move in _DIR_CLAUSE and not d.empty and not dir_done:
                # 方向只写一次：每一镜都重复「从左到右」会把 prompt 稀释成一串口号
                add.append(_DIR_CLAUSE[b.move])
                dir_done = True
            if b.angle in _ANGLE_CLAUSE and b.size in ("EWS", "LS", "MLS", "MS"):
                add.append(_ANGLE_CLAUSE[b.angle])
            if b.look in _LOOK_CLAUSE and not (d.kind == "portrait" and b.look == "pov"):
                add.append(_LOOK_CLAUSE[b.look])
            for c in add:
                body, ok = _append_shot(body, k, c)
                moved += int(ok)
        # 运动状态兜底：这一段在跑，文字里却没有任何速度信号 → 补一句。
        # 反过来也一样：停着的段必须明确「停」，否则 H3 会接着上一段继续给运动。
        if d.speed >= 2 and not _SPEED_WORD.search(body):
            body, ok = _append_shot(body, 0, _SPEED_IN)
            moved += int(ok)
        elif d.speed == 0 and i and designs[i - 1].speed >= 2 and not _STILL_WORD.search(body):
            body, ok = _append_shot(body, 0, _STILL_IN)
            moved += int(ok)
        # 刹车：跑 → 停的唯一合法接口。Pass 2 十次有六次会忘，所以这里必须兜底，
        # 否则下一段「停着的海」在观众眼里就是画面卡住了。
        if d.speed >= 2 and i + 1 < len(designs) and designs[i + 1].speed == 0 \
                and not _SLOW_WORD.search(body):
            body, ok = _append_shot(body, -1, _BRAKE_IN)
            moved += int(ok)
        # 掠过：运动段里的固定机位不能只是「摆着看风景」，必须有车从画外进来再出去。
        if d.speed >= 2 and any(b.camera == "static" for b in d.beats) \
                and not re.search(r"enters frame|leaves frame|passes behind", body, re.I):
            k = next((j for j, b in enumerate(d.beats) if b.camera == "static"), 0)
            body, ok = _append_shot(body, k, _PASS_BY_IN)
            moved += int(ok)
        # 入口：放在描述区开头，承接上一段的出口
        if link.entry in _ENTRY_CLAUSE:
            body, ok = _prepend_body(body, _ENTRY_CLAUSE[link.entry])
            moved += int(ok)
        # 出口：这一段的最后一镜负责把观众送出去
        nxt_geo = links[i + 1].geo if i + 1 < len(links) else "road"
        nxt_kind = links[i + 1].kind if i + 1 < len(links) else ""
        ex = _exit_clause(link, nxt_geo, nxt_kind)
        if ex:
            body, ok = _append_shot(body, -1, ex)
            moved += int(ok)
        if moved or fixed:
            seg["prompt"] = prompt[:start] + body + prompt[tail:]
            changes.append(f"{seg['id']} 接点 {moved} 处（{link.exit}）")
        if link.sound_out:
            seg["prompt"], ok = _append_sound(seg["prompt"], link.sound_out)
            if ok:
                changes.append(f"{seg['id']} 声音桥 → {link.sound_out[:34]}")
        if subject:
            # 连贯性层注入的句子含 "the machine"。如果 cast 给了型号，这里统一换成型号，
            # 否则每段又多出一个「重新想象这台车」的机会——G37 抓的就是这个。
            seg["prompt"] = _subject_name(seg["prompt"], subject)
        seg["link"] = {"geo": link.geo, "exit": link.exit, "entry": link.entry,
                       "sound_out": link.sound_out, "move": link.move}
    return changes


# ---------------------------------------------------------------- 反测
def audit(segments: list[dict[str, Any]], designs: list[Design],
          links: list[Link] | None = None, subject: str = "") -> dict[str, Any]:
    """对**实际 prompt** 反测连贯性。六个量，每一个都对应一条行业硬规则。"""
    links = links or build(designs)
    n = len(segments)
    missing: list[str] = []

    # 1. 介绍阶梯：第一个有人段之前必须有空镜；这一段里必须有「人 + 车」同框的远景
    first_human = next((i for i, d in enumerate(designs) if not d.empty), None)
    prior_empty = sum(1 for d in designs[:first_human or 0] if d.empty)
    two_shot = False
    if first_human is not None:
        text = segments[first_human].get("prompt") or ""
        # prompt 里人是 <Subject 1>/<Subject 2>，名字和身份只在 subject_definitions 里出现一次。
        # 所以先解析定义，再按 [Shot n] 分块看「同一镜里有没有人和车」。
        defs = dict(re.findall(r"<Subject\s+(\d+)>\s+is\s+[^(]+\(([^)]*)\)", text))
        human_ids = {k for k, v in defs.items()
                     if re.search(r"\b(rider|woman|man|girl|boy|driver|she|he)\b", v, re.I)}
        for block in re.split(r"(?=\[Shot\s+\d+\])", text):
            ids = set(re.findall(r"<Subject\s+(\d+)>", block))
            # 产品不占图槽时会被改写成文字（"the colour-contrasting motorcycle"），
            # 所以「车在不在这一镜里」不能只看 <Subject n>，还要看名词。
            # 无图时人是**名字**（Mei），不是 "the rider"；只按角色词判会把
            # 「Mei is seated on the Ducati」这句人车同框判成没有人。
            cast_names = [str(x) for x in (segments[first_human].get("cast_screen") or [])]
            has_human = (bool(human_ids & ids)
                         or any(re.search(rf"\b{re.escape(x)}\b", block) for x in cast_names)
                         or bool(re.search(r"\b(rider|woman|man|girl|she|figure)\b", block, re.I)))
            has_object = len(ids) >= 2 or bool(
                re.search(r"\b(machine|motorcycle|motorbike|bike|vehicle|car)\b", block, re.I)
                # 型号也是车出现在画面里的证据：`the Ducati SportClassic 1000` 里没有
                # "motorcycle" 这个词，但它比任何泛称都更像一台车。
                or re.search(r"\b[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2}\s+\d{3,4}\b", block)
                # 型号不一定带数字：「the Triumph Thruxton R」也算车在画面里。
                or (subject and subject.lower() in block.lower()))
            if has_human and has_object and re.search(
                    r"wide shot|medium long|long shot|medium shot", block, re.I):
                two_shot = True
                break
        if not two_shot:  # 没有图槽的段（T2V）用名词兜底
            for sent in re.split(r"(?<=[.!?])\s+", text):
                low = sent.lower()
                if ("rider" in low and ("machine" in low or "motorcycle" in low or "bike" in low)
                        and re.search(r"wide shot|medium long|long shot", low)):
                    two_shot = True
                    break
    wide_enough = bool(first_human is not None and first_human < len(designs)
                       and any(b.size in ("EWS", "LS", "MLS") for b in designs[first_human].beats))
    intro_ok = bool(prior_empty >= 1 and first_human is not None
                    and first_human >= 1 and two_shot and wide_enough)
    if not prior_empty:
        missing.append("第一个有人段之前没有空镜：观众不知道这是哪")
    if first_human == 0:
        missing.append("第 1 段就有人物：没有建立镜头")
    if first_human and not two_shot:
        missing.append(f"s{first_human + 1} 没有「人+车+空间」同框的远景")

    # 2. 运动方向：不许无故反转
    flips = []
    for a, b in zip(links, links[1:]):
        if a.move == "l2r" and b.move == "r2l":
            flips.append(f"s{a.seg}→s{b.seg}")
    r2l_text = [s["id"] for s in segments if SUBJ_R2L.search(s["prompt"] or "")]
    if flips or r2l_text:
        missing.append("运动方向反转：" + ", ".join(flips + r2l_text))

    # 3. 30° 规则：同段相邻镜不得同景别同机位
    same_cut = []
    for d in designs:
        for a, b in zip(d.beats, d.beats[1:]):
            if a.size == b.size and a.camera == b.camera:
                same_cut.append(f"s{d.index}.{a.n}")
    if same_cut:
        missing.append("同景别同机位硬切：" + ", ".join(same_cut[:4]))

    # 4. 换地理段必须有遮挡/光爆/同物匹配转场。
    #    转场不放在「标签翻页」那一格，而放在新地理里第一个有人段之前，所以允许跨一格找。
    device_at = {s["id"]: bool(re.search(
        r"sweeps across the lens|fills the (?:entire |whole )?frame|blows out to white",
        s.get("prompt") or "", re.I)) for s in segments}
    geo_gaps = []
    for a, b in zip(links, links[1:]):
        if a.geo == b.geo:
            continue
        window = [f"s{k}" for k in range(a.seg, b.seg + 1)]
        if not any(device_at.get(x) for x in window):
            geo_gaps.append(f"s{a.seg}({a.geo})→s{b.seg}({b.geo})")
    if geo_gaps:
        missing.append("换场没有转场装置：" + ", ".join(geo_gaps))

    # 5. 主观镜头必须有动机：前一段得有人「在看」
    pov_unmotivated = []
    for link, seg in zip(links, segments):
        if link.move != "pov":
            continue
        prev = next((l for l in links if l.seg == link.seg - 1), None)
        prev_seg = segments[link.seg - 2] if link.seg >= 2 else None
        has_look = bool(prev and prev.exit == "look") or bool(
            prev_seg and re.search(r"gaze|turns her head|looks", prev_seg.get("prompt") or "", re.I))
        if not has_look:
            pov_unmotivated.append(f"s{link.seg}")
    if pov_unmotivated:
        missing.append("主观镜头没有视线动机：" + ", ".join(pov_unmotivated))

    # 6. 声音桥：每个段界都要有下一段的声音先到
    bridges = [l.seg for l in links[:-1]
               if "before the picture changes" in (segments[l.seg - 1].get("prompt") or "")]
    if len(bridges) < max(1, n - 2):
        missing.append(f"声音桥只有 {len(bridges)}/{n - 1} 个段界")

    # 7. 细节在出发之前：insert 不能出现在人物已经跑起来之后
    gear_at = next((i for i, d in enumerate(designs) if d.kind == "gear"), None)
    run_at = next((i for i, d in enumerate(designs) if d.kind in ("run", "push")), None)
    order_ok = gear_at is not None and run_at is not None and gear_at < run_at
    if gear_at is not None and run_at is not None and gear_at > run_at:
        missing.append(f"细节段 s{gear_at + 1} 在出发段 s{run_at + 1} 之后")

    # 8. 运动连续：车在跑的时候，段落必须连续地跑。
    #    上一版最刺眼的问题就是这个：run → 三段静止的海 → run。观众看到的不是剪辑，
    #    是幻灯片。三条规则：
    #      ① 「跑 → 停」的转折必须由一个减速镜头承接，否则下一段停着的海是凭空静止的
    #      ② 运动中的段里不许出现「停着」的描述
    #      ③ 运动中的固定机位必须是「车掠过画面」，不是「车停在画面里」
    motion_breaks, still_in_speed, static_no_by = [], [], []
    for i, d in enumerate(designs):
        text = segments[i].get("prompt") or "" if i < len(segments) else ""
        if d.speed >= 2:
            if _STILL_WORD.search(text):
                still_in_speed.append(f"s{d.index}")
            if any(b.camera == "static" for b in d.beats) and not re.search(
                    r"enters frame|leaves frame|passes behind|locked-off", text, re.I):
                static_no_by.append(f"s{d.index}")
        if i + 1 < len(designs) and d.speed >= 2 and designs[i + 1].speed == 0:
            # 窗口必须取**描述区**的尾部：整段 prompt 的尾巴是 overall_soundscape，
            # 刹车句落在它前面几百字，取 text[-560:] 会永远读不到。
            b = _body_bounds(text)
            desc = text[b[0]:b[1]] if b else text
            if not _SLOW_WORD.search(desc):
                motion_breaks.append(f"s{d.index}→s{d.index + 1}")
    if motion_breaks:
        missing.append("运动突然停住（没有减速镜头承接）：" + ", ".join(motion_breaks))
    if still_in_speed:
        missing.append("行驶段里写了「停着」：" + ", ".join(still_in_speed))
    if static_no_by:
        missing.append("行驶段的固定机位没有写成「车掠过」：" + ", ".join(static_no_by))

    sizes = [SIZE_RANK[b.size] for d in designs for b in d.beats]
    jumps = sum(1 for a, b in zip(sizes, sizes[1:]) if abs(a - b) >= 4)
    return {
        "first_human": (first_human + 1) if first_human is not None else None,
        "prior_empty": prior_empty,
        "intro_two_shot": two_shot,
        "intro_ok": intro_ok,
        "dir_flips": len(flips) + len(r2l_text),
        "same_size_cuts": len(same_cut),
        "geo_gaps": len(geo_gaps),
        "pov_unmotivated": len(pov_unmotivated),
        "sound_bridges": len(bridges),
        "bridges_expected": max(0, n - 1),
        "detail_before_departure": order_ok,
        "size_jumps": jumps,
        "speeds": [d.speed for d in designs],
        "motion_breaks": len(motion_breaks),
        "still_in_speed": len(still_in_speed),
        "static_without_pass_by": len(static_no_by),
        "geos": [l.geo for l in links],
        "exits": [l.exit for l in links],
        "missing": missing,
        "ok": bool(intro_ok and not flips and not r2l_text and not same_cut
                   and not geo_gaps and not pov_unmotivated
                   and not motion_breaks and not still_in_speed and not static_no_by
                   and len(bridges) >= max(1, n - 2) and (order_ok or gear_at is None)),
    }


def render_markdown(designs: list[Design], links: list[Link],
                    result: dict[str, Any] | None = None) -> str:
    lines = [
        "# 分镜连贯性 · 镜头怎么接",
        "",
        "| 段 | 地理 | 类型 | 运动 | 入口 | 出口 | 声音先到 |",
        "|---|---|---|---|---|---|---|",
    ]
    for l in links:
        lines.append(f"| {l.seg} | {l.geo} | {l.kind} | {l.move} | {l.entry} | {l.exit} | "
                     f"{l.sound_out[:28]} |")
    for d, l in zip(designs, links):
        lines += ["", f"### {d.index}. {d.kind}（{l.geo}）", "",
                  " → ".join(l.beats), "",
                  f"> 出口：{l.exit}，" + (f"下一段先听到 {l.sound_out}" if l.sound_out else "全片结束")]
    if result:
        lines += ["", f"介绍阶梯 {'✓' if result['intro_ok'] else '✗'}（首个人物段 s{result['first_human']}，"
                      f"之前 {result['prior_empty']} 段空镜，人车同框 {'✓' if result['intro_two_shot'] else '✗'}），"
                      f"方向反转 {result['dir_flips']} 次，换场缺口 {result['geo_gaps']} 处，"
                      f"主观镜头失据 {result['pov_unmotivated']} 处，声音桥 {result['sound_bridges']}/{result['bridges_expected']}"]
        if result["missing"]:
            lines += ["", "**问题**"] + [f"- {x}" for x in result["missing"]]
    return "\n".join(lines) + "\n"
