"""Stage 1.5 — 导演语法：先定「镜头怎么摆」，再让 Pass 2 写每一镜的内容。

原来的分层缺了第三层：
  · 叙事脊柱回答「这一拍发生什么」
  · 戏剧曲线回答「这一段多长、切多快」
  · **没有人回答「镜头是什么景别、机位在哪、焦段多长、这一段要不要有人」**

于是模型写了一部「11 段人骑车」，每段都对，合起来不是电影。本模块补这一层。

三件事：
  1. plan()       曲线 → 每段一个视觉类型 + 逐镜配方（景别/主体/机位/焦段/看点）
  2. directive()  设计 → 给 Pass 2 的硬指令（英文，与 plan_production 同语言）
  3. apply()/audit()  落到**实际 prompt** 上，并对实际 prompt 反测（不是对计划字段反测）

为什么是这些类型，而不是「景别按能量轮转」：
  · 第一段必须无人的建立镜头。地理先于人物——观众不知道这是哪里，人物动得再快也只在
    一个抽象的灰色空间里跑。
  · 呼吸靠空镜。空镜低于 25%，观众全程被人推着走，没有停顿就没有节奏，只剩「加长的产品 demo」。
  · 细节代替台词。手套/漆面/轮圈/面罩反光承担叙事；人脸只给一次，给多了就不值钱。
  · 收尾是环境包住主体，人变小。产品怼脸是硬广语法，短片用它会瞬间掉档。
  · 光色必须走一条弧。同一场光拍完 60 秒，画面再美也是平的。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .curve import Curve, shot_count

# ---------------------------------------------------------------- 词表
# size -> 检测用正则（用于判断 prompt 里到底有没有这个景别）
SIZE_PATTERNS: dict[str, str] = {
    "EWS": r"(extreme wide|establishing shot|very wide|aerial wide)",
    "LS": r"(wide shot|long shot|wide angle)",
    "MLS": r"(medium long|medium-wide|medium wide)",
    "MS": r"(medium shot)",
    "MCU": r"(medium close)",
    "CU": r"(close-up|close up)",
    "ECU": r"(extreme close|macro)",
    "INSERT": r"(insert shot|detail insert|detail shot)",
}

# size -> 写进 prompt 的英文名（越靠前越「大」）
SIZE_TERM: dict[str, str] = {
    "EWS": "extreme wide shot",
    "LS": "wide shot",
    "MLS": "medium long shot",
    "MS": "medium shot",
    "MCU": "medium close-up",
    "CU": "close-up",
    "ECU": "extreme close-up",
    "INSERT": "detail insert",
}

# 从大到小，用于「相邻不同景别」的落差判断与覆盖统计
SIZE_RANK = {k: i for i, k in enumerate(["EWS", "LS", "MLS", "MS", "MCU", "CU", "ECU", "INSERT"])}

CAMERA_TERMS = ("drone", "static", "tracking", "handheld", "car mount", "crane", "orbit", "whip pan")

# 空镜段在片中的目标占比。低于 25% 就不是短片，是长广告。
EMPTY_SHARE = 0.27


@dataclass
class Beat:
    """一个内部镜头（= prompt 里的一行 [Shot n]）。

    「景别 + 机位 + 焦段」只决定这一镜好不好看；连贯性靠后面四个字段：
      state  人物状态：absent / trace / present / moving / stopped —— 状态只能按顺序推进，
             不能从 absent 直接跳到 moving，否则观众不知道她是从哪来的。
      angle  机位高度：aerial / high / eye / low —— 相邻同景别必须换高度或换角度。
      look   视线：none / off-left / off-right / into-lens —— 主观镜头必须由它motivate。
      move   运动方向：l2r / r2l / toward / away / static —— 全片一个方向，不许无故反转。
    """

    n: int
    size: str
    subject: str          # empty / figure / hand / product / landscape
    camera: str
    lens: str
    focus: str
    state: str = "present"   # absent / trace / present / moving / stopped
    angle: str = "eye"       # aerial / high / eye / low
    look: str = "none"
    move: str = "static"
    face: str = "hidden"     # shown 只允许出现在 <5s、1080p 的单独段；中远景必须是背身/面罩
    speed: int = 0           # 0 停着 / 1 减速 / 2 在跑 —— 车一旦跑起来，中间不许插静物
    dur_hint: float = 0.0    # 这一镜想要的时长（秒）；0 = 按段长均分。枕镜用 1.5-2.5s。
    pillow: bool = False     # segment-internal Ozu pillow (atmosphere cutaway, no human face)
    tech: str = ""           # technique name (lateral tracking / rack focus / 3-shot chop ...)


@dataclass
class Design:
    """一段的视觉设计。段数、时长与曲线严格对齐，只改「这段拍什么、怎么拍」。"""

    index: int
    kind: str             # establish/approach/gear/run/breathe/push/peak/portrait/settle
    empty: bool           # 画面里没有人物主体
    refs_off: bool        # 不挂人物参考图（空镜、远景小点、局部物件）
    light: str
    note: str
    beats: list[Beat] = field(default_factory=list)
    title: str = ""       # 叙事脊柱的这一拍（用来判地理段：Tunnel / Coast …）
    speed: int = 0        # 段级运动状态：0 停 / 1 减速 / 2 行驶

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["sizes"] = [b.size for b in self.beats]
        return d


# ---------------------------------------------------------------- 配方
# {m1}/{m2}/{m3} 由 motifs 填；没有 motifs 时用通用兜底词。
# 每条都是正向表述——空镜不能说「没有人物」，要说「画面里只有路、天和移动的空气」。
_RECIPES: dict[str, list[tuple[str, str, str, str, str, str]]] = {
    # 每一格是 (景别, 主体, 机位, 焦段, 画面内容, 手法名)。
    # 手法名会写进给 Pass 2 的指令——原项目手册 §2 把「用了哪些技巧」当成调度的一半：
    # 光换景别不算调度，景别 + 手法一起换才算。
    "establish": [
        ("EWS", "empty", "drone", "24mm",
         "the geography first: {m1}, the road's line cut through the land, sky holding the upper third of frame, "
         "the surface of the earth reading as texture",
         "aerial establishing"),
        ("LS", "empty", "static", "35mm",
         "{m2}, the road running from the depth of frame toward the lens, air visibly moving over the surface",
         "locked-off"),
        ("ECU", "empty", "static", "100mm",
         "{m3}, wind pushing loose grit across the ground in slow horizontal streaks",
         ""),
    ],
    # 这是全片最重要的一段：观众必须在这里同时看见「人、车、空间」，并且读懂三者的关系。
    # 以前这一段被写成「手套 → 油箱 → 轮圈」，人还没出现过就先给了她的局部——
    # 观众只会觉得「这是谁的手」。顺序必须是：地点里有一辆车 → 人走到车边 → 人车同框 → 才给局部。
    #
    # 这一段也是原项目「3-Shot Chop」的标准样本：
    #   A 建立 2.5s（地点 + 车 + 人同一帧）→ B 插入 1.5s（只留接触点）→ C 反应 2.5s（动作完成）
    # A 这一镜额外用「借焦转移」：焦点从近处的护栏穿过去落到后面的车上，
    # 一刀同时交代前景、中景、背景——这是原项目 faux-candid 观察式画法的标准起手。
    "approach": [
        ("LS", "empty", "static", "50mm",
         "the guardrail in the near plane soft, the focus pulling through it to the machine standing at the "
         "edge of the land with a figure beside it and a helmet under one arm, the place still holding two "
         "thirds of the frame",
         "establishing + rack focus"),
        ("MCU", "hand", "static", "85mm",
         "a black-gloved hand resting on the bar, the machine quiet under her, the sleeve edge pressed "
         "against the grip",
         "contact detail"),
        ("MLS", "figure", "static", "35mm",
         "the rider seated on the machine, both boots flat on the road, one gloved hand resting on the bar, "
         "the sea behind her and the road leaving frame right, the two of them reading together in one frame",
         "reaction"),
    ],
    # 第二个 3-Shot Chop 样本。仪表盘一律不拍：表盘上必然有数字和字母，H3 会把它们画成
    # 乱码（"SMMH"/"MAHETTY"），而 ECU 的主体就是那块表，满屏乱码无法后期救。开机的信息交给声音。
    "gear": [
        ("MS", "figure", "static", "50mm",
         "the rider seen from behind, seated on the machine, the back of the helmet and the shoulders above "
         "the tank, the bars and one boot at the left of frame, the sea flat behind",
         "establishing"),
        ("ECU", "hand", "static", "100mm",
         "the ignition barrel under the tank: a black-gloved thumb turning the key, the chrome ring of the "
         "barrel catching the flat light, the shallow shadow of the tank falling across the metal",
         "contact detail"),
        ("MCU", "figure", "static", "135mm",
         "the closed full-face helmet in profile, the chin bar locked and the visor down, the road sliding "
         "across dark glass as a cold reflection, the shell left plain and unmarked, one continuous "
         "curve of light along its crown",
         "reaction"),
    ],
    "run": [],   # 见 _RUN_POOL：连续的行进段必须换机位家族，不能把同一组镜头复制三遍
    # 车**停着**时的呼吸空镜。只能用在车确实停下之后（减速段之后、收尾）。
    "breathe": [
        ("LS", "empty", "static", "35mm",
         "{m2}, light moving slowly across the frame, the whole surface breathing at its own speed",
         "locked-off"),
        ("ECU", "empty", "static", "85mm",
         "{m3}, wind pressing the small growth flat for a moment and letting it rise again",
         ""),
        ("EWS", "empty", "drone", "24mm",
         "{m1}, the road following the edge of the land in one long curve, cloud shadow sliding across the ridge",
         "aerial establishing"),
    ],
    # 车**在跑**时的呼吸空镜。画面里同样没有人物主体，但运动不能断：
    # 三条都是「路在动 / 车掠过 / 车在景里跑」，不是一张静止的风景。
    "breathe_moving": [
        ("LS", "empty", "static", "35mm",
         "a locked-off camera at the verge, the machine enters frame left and leaves frame right inside "
         "two seconds with the rider on it, the empty road holding the same framing before and after it passes",
         "locked-off pass-by"),
        ("ECU", "empty", "tracking", "85mm",
         "a low lens close to the surface, the painted centre line breaking into a rhythm of dashes as it "
         "streams under the frame, the road grain running hard and horizontal",
         ""),
        ("EWS", "empty", "drone", "24mm",
         "{m1}, the road running one long curve through the land, one small machine with its rider moving along it",
         "aerial establishing"),
    ],
    "push": [
        ("LS", "figure", "tracking", "24mm",
         "the camera rides at road level alongside the machine, the surface streaming under the lens, "
         "the horizon held low in frame",
         "lateral tracking"),
        ("INSERT", "product", "car mount", "35mm",
         "from a camera car running at the same speed, the front wheel and the fork legs filling the frame, "
         "the rider's knee and boot above them, the head of the rider kept above the top edge of frame, "
         "the cliff wall sliding past behind",
         "car mount / low angle"),
        ("CU", "product", "tracking", "100mm",
         "the contact patch where rubber meets road, the sidewall loaded against the surface, the road grain "
         "streaking past at the edge of focus",
         ""),
    ],
    # 高潮：碎切、多机位、一记航拍给全景几何，最后一刀必须是**减速**。
    # 它是「车停下」唯一的物理承接镜头；少了它，下一段那个停着的海就是凭空静止的。
    "peak": [
        ("MLS", "figure", "tracking", "35mm",
         "the machine leaning through the curve as one rigid body, the horizon tilting as the camera tilts "
         "with it, the whole silhouette held against the sea",
         "lateral tracking + motivated tilt"),
        ("ECU", "product", "tracking", "100mm",
         "the front tyre and the guardrail posts close to the surface, the posts passing in a hard rhythm",
         "low tracking insert"),
        ("LS", "figure", "drone", "24mm",
         "from above, the machine drawing one continuous coloured line through the curve, the whole geometry "
         "of the road readable",
         "aerial geometry"),
        ("MS", "figure", "tracking", "50mm",
         "the machine stands up out of the last lean and the brake bites, the guardrail coming alongside, "
         "the surface slowing under the wheels until the frame holds still",
         "motivated deceleration"),
    ],
    # 主观 → 反应：先给她看见的东西，再给她的脸。脸不是凭空出现的，是被上一镜的视线托出来的。
    # 原项目禁「重复正面大头特写」，所以唯一一次露脸用 **90° 纯侧脸**：
    # 颧骨到下颌的侧轮廓比正面更耐看，也更符合这部片子的调性。
    "portrait": [
        ("LS", "empty", "static", "24mm",
         "what she sees over the guardrail: the coast road falling away below, the sea holding a hard bright "
         "band at the horizon, the frame breathing with the engine at rest",
         "point of view"),
        ("MCU", "figure", "static", "135mm",
         "a 90 degree pure side profile: her visor pushed up, her face given to the lens for the only time in "
         "the film, the cheekbone and jaw line read against soft-focus blue coast, the lens holding one "
         "unblinking frame on her",
         "90 degree pure side profile"),
        ("ECU", "empty", "static", "85mm",
         "the bright band on the sea breaking into slow white lines, the light leaving the water",
         ""),
    ],
    # 收尾：先拉远揭示（后撤穿过前景），再摇臂升起（人变小），最后落在机器的漆面上。
    "settle": [
        ("EWS", "figure", "tracking", "24mm",
         "the camera travels backward through a gap in the roadside brush until the machine and the rider "
         "are a single small mark on the road and the land takes the frame back",
         "pull-out reveal"),
        ("MS", "figure", "crane", "35mm",
         "the camera cranes slowly upward from the road surface, the rider standing beside the machine with "
         "one hand on the tank, the sky opening above the land",
         "pedestal & crane"),
        ("CU", "product", "static", "85mm",
         "the rear of the machine and the tyre standing on the warm asphalt, the paint holding the last light",
         ""),
    ],
}

# 段内枕镜 —— 原项目 TECH-01：Ozu 式空镜，1.5-2.5s，「no human face in frame」。
#
# 它是**段与段之间的标点**，不是一整段。原来我们只有整段空镜（establish / breathe），
# 片子于是变成「一段素材接一段素材」；有了段内枕镜，每一段的尾巴上才有一下「拔出来」，
# 观众才有换气的位置——这就是原项目里"between character scenes"的调度手法。
#
# 关键约束：车在跑的时候，枕镜也必须在动。
# 一段行驶中插一个静止的风景空镜，正是「一会儿运动一会儿静物」那种违和感的来源。
_PILLOW_STILL = [
    ("ECU", "empty", "static", "100mm",
     "{m3}, light crossing the surface in one slow band and leaving it",
     ""),
    ("CU", "empty", "static", "85mm",
     "the edge of one shadow crossing a flat surface, the texture of it in sharp focus",
     ""),
    ("LS", "empty", "static", "35mm",
     "{m2} holding the frame on its own, the wind moving over it",
     ""),
]

_PILLOW_MOVING = [
    ("ECU", "empty", "tracking", "85mm",
     "a low lens close to the surface, the painted centre line breaking into a rhythm of dashes as it "
     "streams under the frame, the road grain running hard and horizontal",
     ""),
    ("LS", "empty", "static", "35mm",
     "a locked-off camera at the verge, the machine enters frame left and leaves frame right inside two "
     "seconds with the rider on it, the empty road holding the same framing before and after it passes",
     ""),
]

# 行进段的机位家族池。
#
# 全部只写**机位 + 速度 + 背景**，一句身体姿态都不写。原因：
#   · H3 不会演「骑车」。写「重心比车早半拍移动」「身体挂在弯内侧」这类细节，它会把
#     人画成三截、或者让身体和车脱开。写得越多，动作越假。
#   · 速度不是靠人演出来的，是靠**背景流动**和**机位运动**读出来的。
#   · 「车在开」只有两种合法镜头：①镜头自己在动（跟拍/车载/航拍）②镜头不动、车快速
#     驶过（固定机位 pass-by）。两种交替，运动感才连续。
#
# 池子的排列是 motion / static 交替的：任意连续取 3 条都不会出现「连续两个固定机位」，
# 也不会出现「整段没有一个运动镜头」。
_RUN_POOL: list[tuple[str, str, str, str, str, str]] = [
    # 上一版把「身体姿态」全部删光，结果模型画出了一辆**没有骑手**的车在跑。
    # 删的应该只是「过程动作」（跨腿、压弯、重心转移），不是「车上有人」这个静态事实。
    # 所以每条都必须带一句人在车上的事实，且不能让镜头正对脸。
    #
    # 排列顺序 = 优先级。连续的行进段按段号错开两位取用，所以排在前面的一定进片子：
    # 原项目手册里最有辨识度的几招（侧跟、环绕、蠕推）必须占住前三位。
    # ① 侧跟：镜头和车同速，背景横向流动
    ("MLS", "figure", "tracking", "50mm",
     "a 50mm side tracking shot running level with the machine at speed, the rider's helmet and shoulders "
     "solid above the tank, the guardrail posts and the cliff face streaming past in the background, "
     "the machine held clean and whole at the centre of frame",
     "lateral tracking"),
    # ② 环绕弧线：原项目的「surround/orbital arcs」。机位绕着车走一段，
    #    背景绕着主体扫过去——同一个距离上换出第三种运动方式。
    ("MLS", "figure", "orbit", "40mm",
     "a 40mm orbit arc around the machine at speed, the background sweeping behind it in one continuous "
     "curve, the rider's back and shoulders turning away from the lens, the plain back shell of the "
     "helmet facing the camera the whole way round",
     "orbital arc"),
    # ③ 蠕推：原项目的「slow creep-in pushes」。极慢推近，速度感来自
    #    背景压缩而不是整帧模糊——Drive 那种冷调速感就是这么来的。
    ("MLS", "figure", "tracking", "135mm",
     "a 135mm slow creep-in on the machine while it runs, the guardrail posts compressing tighter behind it "
     "frame by frame, the rider's back and the tail hump growing in the frame, the horizon steady",
     "slow creep-in"),
    # ④ 固定机位掠过：镜头不动，车从画外冲进来再冲出去（用户要的「固定镜头里快速驶过」）
    ("LS", "figure", "static", "35mm",
     "a locked-off camera at road level, the machine enters frame left and leaves frame right inside two "
     "seconds with the rider upright on it, the empty road holding the same framing before and after it passes",
     "locked-off pass-by"),
    # ⑤ 低机位前轮：镜头在车前方同速后退，但**头部在画外**——正面机位一律不拍脸
    ("INSERT", "product", "car mount", "35mm",
     "a low front three-quarter from a camera car running at the same speed, the front wheel and the fork "
     "legs filling the frame with the rider's knee and boot above them, the head deliberately above the top "
     "edge of frame, the cliff wall sliding past behind",
     "car mount / low angle"),
    # ⑥ 手持呼吸：原项目「Handheld Organic Breathing」。有机浮动 + 细微重构图，
    #    给纪录式亲密感；全片只用一次，用多了就成晃。
    ("CU", "figure", "handheld", "85mm",
     "a handheld camera running at the rider's shoulder height, the frame breathing with the operator's "
     "steps, the sea flickering through the gaps of the silhouette, the background always shifting by a hair",
     "handheld organic breathing"),
    # ⑦ 后 3/4 拉远：镜头在车后，车朝消失点远去
    ("MLS", "figure", "tracking", "85mm",
     "a rear three-quarter from a camera car at speed, the rider's back and the back of the helmet filling "
     "the near plane, the road opening toward the horizon as the machine runs away down the centre line",
     "rear follow"),
    # ⑧ 前景遮挡掠过：固定机位，车被前景吃掉再吐出来（遮罩转场的物理载体）
    ("MS", "figure", "static", "50mm",
     "a locked-off camera behind a roadside rock, the machine passes behind the rock with the rider on it "
     "and comes out the other side, both the entry and the exit inside the same fixed frame",
     "foreground obstruction"),
    # ⑨ 轮胎特写：贴地跟拍，路面颗粒横向拉丝
    ("ECU", "product", "tracking", "100mm",
     "the contact patch at speed, the front tyre loaded into the surface, the road grain streaming past in "
     "a hard horizontal blur at the edge of focus",
     "low tracking insert"),
    # ⑩ 前导跟拍：原项目「forward lead tracking」。镜头在车前面跑，车追上来。
    ("LS", "figure", "tracking", "24mm",
     "a forward lead from a camera car running ahead of the machine, the road unwinding between the lens and "
     "the rider, the head of the rider kept above the top edge of frame, the cliff wall sliding past",
     "forward lead tracking"),
]


# ---------------------------------------------------------------- 调度
#
# 原项目手册 §2「Dynamic Music-Driven Pacing and Shot Division」：
#   · 每段 2-4 个内切（TECH-03），每刀 1.5-3.5s，「避免长静止单镜头」
#   · 低能量段（开场/间奏/余韵）：7-10s，2-3 刀，每刀 2.5-4.0s
#   · 高能量段（副歌/drop）：4.0-8.0s，2-4 刀，每刀 1.5-2.5s
#   · 枕镜（TECH-01）：1-2 个/段，1.5-2.5s，题材匹配
#   · 3-Shot Chop：A 建立 2.5s → B 插入 1.5s → C 反应 2.5s
#
# 段型 → (剧情刀数, 枕镜位置)
#   剧情刀数 = 不含枕镜的镜头数；枕镜位置 = 第几刀（0 起），None = 本段没有，
#   "tail" = 挂在段尾。总刀数必须落在 2-4。
_KIND_PILLOW_AT: dict[str, object] = {
    "establish": 2,        # 配方第三镜本身就是大气空镜
    "breathe": 1,
    "breathe_moving": 1,
    "approach": 1,         # 3-Shot Chop 的 B（接触点插入）就是枕镜
    "gear": 1,
    "push": 2,
    "portrait": 2,
    "settle": 2,
    "peak": None,          # 高潮的刹车收束不能被一刀空镜拆开
}


def _cut_plan(kind: str, duration_s: float, energy: float) -> tuple[int, object]:
    """→ (剧情刀数, 枕镜位置)。总刀数 = 剧情刀数 + 1（有枕镜时）。

    刀数必须由**这一段的预算能装几刀**决定，不是配方表有几条就切几刀。
    原项目手册 §2：每刀 1.5s-3.5s（低能量 2.5-4.0s，高能量 1.5-2.5s）。
    4.4s 的段切 3 刀 = 每刀 1.4s，比手册最短切点还短——
    观众看到的是一串同样长度的快切，不是被调度过的段落。
    """
    d = float(duration_s or 0.0)
    # 本档的剧情镜切点下限
    lo = 2.5 if float(energy) <= 0.55 else 1.5
    if kind == "peak":
        # 高潮是全片最该碎切的一段：4s-8s / 2-4 刀 / 每刀 1.5-2.5s
        n = 4 if d >= 5.0 else 3
        n = max(2, min(n, int(d // 1.5)))
        return n, None
    if kind == "run":
        # 行进段：剧情刀 + 段尾一记运动中的枕镜
        n = max(2, min(3, shot_count(d, energy)))
        # 预算不够放 n 刀 + 枕镜时，减刀
        while n > 2 and d < n * lo + 1.5:
            n -= 1
        return n, "tail"
    if kind in ("approach", "gear"):
        # 3-Shot Chop 是结构，不是刀数：预算不够就砍到 2 刀（保 A 建立 + C 反应）。
        n = 3
        while n > 2 and d < n * lo + 1.5:
            n -= 1
        return n, min(_KIND_PILLOW_AT[kind], n - 1)
    recipe = _RECIPES.get(kind) or _RUN_POOL
    n = len(recipe)
    pillow_at = _KIND_PILLOW_AT.get(kind)
    # 配方表有多长是一回事，这一段装得下几刀是另一回事
    pillow_len = 1.9 if pillow_at is not None else 0.0
    while n > 2 and d < n * lo + pillow_len:
        n -= 1
    if isinstance(pillow_at, int):
        pillow_at = min(pillow_at, n - 1)
    return n, pillow_at


def _content_weights(kind: str, d: float, energy: float, n: int,
                     inline_pillow: bool) -> list[float]:
    """剧情刀的时长权重——这一组决定「切点不均分」的形状。"""
    if kind in ("approach", "gear"):
        # 3-Shot Chop：A 长 / B 短 / C 长。段短的时候把 B 往回收，别让插入镜变成闪光。
        r = 0.60 if d >= 6.0 else 0.78
        return ([1.0, r, 1.0] + [1.0] * n)[:n]
    if kind == "portrait":
        # 脸是全片唯一一次露脸，给它最多时间
        return ([1.0, 1.55] + [1.0] * n)[:n]
    if kind == "peak":
        # 末刀是刹车收束，它必须落得住
        return ([1.0, 0.92, 0.86, 1.08] + [1.0] * n)[:n]
    if energy > 0.55:
        return [1.0 - 0.06 * k for k in range(n)]      # 高能量：越切越快
    if inline_pillow:
        return [1.0] * n                             # 段内枕镜自己制造了起伏
    return [1.0 + (0.18 if k % 2 == 0 else -0.15) for k in range(n)]


def _plan_durations(kind: str, duration: float, energy: float, n: int,
                    pillow_at: object) -> list[float]:
    """→ 每一刀的时长（合计正好 = duration）。

    切点时长必须落在原项目手册 §2 的区间里：
      · 低能量段：每刀 2.5s-4.0s
      · 高能量段：每刀 1.5s-2.5s
    以前这里是「按权重把预算除一遍」，于是 4.4s 的段分出 1.4s 的刀——
    比手册允许的最短切点还短。观众看到的是一串同样长度的快切，
    不是一部被调度过的电影。

    所以现在分两步：
      1. 先算出**剧情镜的合法下限**（低能量 2.5s / 高能量 1.5s），
         再看这一段的预算够不够放下 n 刀剧情镜 + 枕镜。
      2. 够 → 每刀都不低于下限；不够 → **少切几刀**
         （宁可少切一刀，也不要切出 1.2s 的碎镜头）。

    返回值的长度 = 实际刀数（剧情镜 + 枕镜）。刀数不足时**从尾部删**，
    删掉的是权重最小的那几刀 —— 调用方会按返回长度重建镜头列表。
    """
    d = max(0.5, float(duration or 0.0))
    if n <= 0:
        return []
    has_pillow = pillow_at is not None
    inline = isinstance(pillow_at, int)
    # 剧情镜的切点区间（手册 §2）
    lo, hi = (2.5, 4.0) if float(energy) <= 0.55 else (1.5, 2.5)
    if has_pillow:
        # TECH-01：枕镜 1.5-2.5s。段很短的时候压到 1.3s，不然它会把剧情镜挤没。
        pillow_len = min(1.9, max(1.5, d * 0.30))
        if d < 4.6:
            pillow_len = max(1.40, min(1.70, d * 0.34))
        if kind in ("approach", "gear"):
            # 3-Shot Chop 的 B 固定 1.5s（手册原值），多出来的秒数给 A 和 C
            pillow_len = 1.5
    else:
        pillow_len = 0.0
    budget = max(0.6, d - pillow_len)

    # ---- 第 1 步：这一段最多能切几刀剧情镜 ----
    # 剧情镜数 × 下限 ≤ 预算。装不下就减刀。
    max_story = max(1, int(budget // lo))
    story_n = min(n, max_story)
    # 减刀要从权重最小的开始（尾部），保���建立镜与反应镜
    weights = _content_weights(kind, d, energy, n, inline)
    if inline and pillow_at < len(weights):
        weights = list(weights)
        weights[pillow_at] = 0.0
    order = sorted(range(n), key=lambda i: (weights[i] if i < len(weights) else 1.0, -i))
    keep = sorted(order[:story_n])
    dropped = sorted(set(range(n)) - set(keep))

    # ---- 第 2 步：分配预算 ----
    w = [weights[i] if i < len(weights) else 1.0 for i in keep]
    tot = sum(w) or 1.0
    lens = [budget * x / tot for x in w]
    # 每刀抬到下限，多出来的按权重分回去
    deficit = sum(max(0.0, lo - v) for v in lens)
    if deficit > 1e-6:
        if deficit <= budget + 1e-6:
            for i in range(len(lens)):
                if lens[i] < lo:
                    lens[i] = lo
            extra = budget - sum(lens)
            if extra > 0:
                for i in range(len(lens)):
                    lens[i] += extra * w[i] / tot
        else:
            # 真的装不下（lo 已经被 budget 吃光）：给满下限，剩下的归第一刀
            lens = [lo] * len(lens)
            over = sum(lens) - budget
            lens[0] = max(0.05, lens[0] - over)

    # ---- 装回枕镜 ----
    out: list[float] = []
    ki = 0
    for i in range(n):
        if i in dropped:
            continue
        if inline and i == pillow_at:
            out.append(pillow_len)
        else:
            out.append(lens[ki])
            ki += 1
    if pillow_at == "tail":
        out.append(pillow_len)

    q = [round(round(x / 0.05) * 0.05, 3) for x in out]
    # 误差分摊：给有富余的剧情镜，不要全压在一刀上
    drift = round(d - sum(q), 3)
    story_pos = [i for i in range(len(q))
                 if not (inline and i == pillow_at) and not (pillow_at == "tail" and i == len(q) - 1)]
    if abs(drift) >= 0.05 and story_pos:
        slack = [i for i in story_pos if q[i] + drift <= hi + 1e-6]
        if not slack:
            slack = story_pos
        k = 0
        while abs(drift) >= 0.05 and k < 400:
            i = slack[k % len(slack)]
            nv = round(q[i] + (0.05 if drift > 0 else -0.05), 3)
            if nv >= 0.05:
                q[i] = nv
                drift = round(d - sum(q), 3)
            k += 1
    q[-1] = round(q[-1] + (d - sum(q)), 3)
    return q


_DEFAULT_MOTIFS = [
    "the land meeting the sky in a hard horizontal",
    "the surface of the road, its grain and its stains",
    "light crossing a curved surface",
]

# 手法名 → 画面语言。
#
# 手法本身保留在 Beat.tech 里（G42 数手法覆盖用它），
# 但出现在指令文本里的必须是**画面**。
# 模型会把指令里的词原字复制进镜头描述，
# H3 再照着这些词去画。“环绕弧线”被拉进画里就会变成一条弧线；
# “lateral tracking”被拉进画里就会变成一面旗子。
# 所以这里把每一招改成一句「镜头在干什么」的画面描述，
# 模型拄走的时候拉到的就是画面。
_TECH_PICTURE: dict[str, str] = {
    "lateral tracking": "the camera running level with the subject, the background sliding past behind",
    "lateral tracking + motivated tilt": "the camera running level with the subject while the horizon tilts with the lean",
    "orbital arc": "the camera travelling around the subject in one continuous curve",
    "slow creep-in": "the camera pushing in very slowly, the background compressing frame by frame",
    "pull-out reveal": "the camera travelling backward through foreground into a wider frame",
    "pedestal & crane": "the camera rising vertically, lifting the figure toward the land and the sky",
    "rack focus": "the focus pulling through a foreground barrier onto the subject",
    "establishing + rack focus": "the focus pulling forward through the near foreground onto the subject",
    "car mount / low angle": "a low camera on a vehicle running at the same speed as the subject",
    "forward lead tracking": "the camera running ahead, the subject closing on the lens",
    "rear follow": "the camera trailing behind, the road opening toward the horizon",
    "foreground obstruction": "the subject swallowed by a mass in the near foreground and released out the other side",
    "handheld organic breathing": "the frame breathing with the operator, a small float and micro-reframing",
    "locked-off": "the camera completely fixed",
    "locked-off pass-by": "the camera completely fixed while the subject crosses the whole frame in two seconds",
    "aerial establishing": "the camera high above, the land and the road in one frame",
    "aerial geometry": "the camera high above, the road reading as one coloured line",
    "low tracking insert": "a lens close to the surface, the road grain streaking past horizontally",
    "motivated deceleration": "the brake biting, the surface slowing until the frame holds still",
    "motivated push-in": "the camera pushing in slowly toward the subject",
    "contact detail": "a tight frame on the point where the hand meets the object",
    "establishing": "one frame holding the whole situation",
    "reaction": "the subject's response to what has just happened",
    "point of view": "what the subject sees",
    "90 degree pure side profile": "the face in pure side profile, one cheekbone and jaw line to the lens",
    "whip pan": "the camera swinging fast across the space",
    # 以下是「名词短语」形式的手法名——它们在原项目的 system prompt 里
    # 是以短语形式出现的，请求边界的清洗器要用它们做字展替换。
    # 所以这里另存一份短语形式（语法上能插回句子中间）。
    "car mount / low angle": "a low camera on a vehicle running at the same speed",
    "establishing + rack focus": "the focus pulled through the near foreground onto the subject",
    "lateral tracking + motivated tilt": "the camera running level with the subject while the horizon tilts with the lean",
    "dolly zoom": "a vertigo zoom",
    "crane": "a rising camera move",
}

# 短语形式：用于「把手法名替换成画面」的字展替换。
# 原词是名词短语，替换词也得是名词短语，否则会留下
# 「… frame by frame push on an 85mm lens」这种语法残渣。
TECH_PHRASE: dict[str, str] = {
    # 这些是**不带了载字**的名词短语。原词是名词短语，换成动词短语会留下
    # 「… frame by frame push on an 85mm lens」这种语法残渣；而带了载字在输出里又会破语法
    # （「35mm low a camera on a vehicle」）。所以这里一律不带 a/an/the。
    "lateral tracking": "side-on tracking",
    "side tracking": "side-on tracking",
    "side-on tracking": "side-on tracking",
    "lateral tracking + motivated tilt": "side-on tracking with the horizon tilting",
    "orbital arc": "continuous arc",
    "orbit arc": "continuous arc",
    "surround/orbital arc": "continuous arc",
    "surround/orbital arcs": "continuous arcs",
    "orbital arcs": "continuous arcs",
    "slow creep-in": "slow push in",
    "slow creep-in push": "slow push in",
    "slow creep-in pushes": "slow pushes in",
    "creep-in push": "slow push in",
    "creep-in pushes": "slow pushes in",
    "pull-out reveal": "backward move into a wider frame",
    "pull-out reveals": "backward moves into wider frames",
    "pull out reveal": "backward move into a wider frame",
    "pedestal & crane": "rising camera move",
    "crane": "rising camera move",
    "crane shot": "rising camera move",
    "crane shots": "rising camera moves",
    "crane move": "rising camera move",
    "dolly zoom": "vertigo zoom",
    "dolly zooms": "vertigo zooms",
    "rack focus": "focus pull",
    "car mount": "camera on a vehicle",
    "car mount / low angle": "low camera on a vehicle",
    "forward lead tracking": "run ahead of the subject",
    "rear follow": "camera trailing behind",
    "rear follow shot": "camera trailing behind",
    "rear follow shots": "cameras trailing behind",
    "foreground obstruction": "foreground wipe",
    "handheld organic breathing": "handheld frame",
    "locked-off pass-by": "fixed pass-by",
    "motivated tilt": "tilt on the lean",
    "motivated deceleration": "braking slowdown",
    "motivated push-in": "slow push in",
    "low tracking insert": "low insert",
    "aerial geometry": "high-angle read",
    "aerial establishing": "high-angle establishing view",
    "90 degree pure side profile": "pure side profile",
    "90-degree pure side profile": "pure side profile",
    "90 degree pure side profiles": "pure side profiles",
    "90-degree pure side profiles": "pure side profiles",
    "3-shot chop": "three-cut sequence",
    "3-shot chops": "three-cut sequences",
    "three-shot chop": "three-cut sequence",
    "contact detail": "tight frame on the point of contact",
    "point of view": "subjective view",
    "whip pan": "fast pan",
    "whip pans": "fast pans",
    # 这些不是手法名，是会被模型煥进画面的实体词——直接删掉。
    # yasujiro 后面可能跟 Ō / o / O，再跟空格或连字符的 ozu。
    "yasujiro ozu": "",
    "yasujiroozu": "",
    "yasujiro-ozu": "",
    "yasujiro-o z u": "",
    "yasujiro": "",
    "ozu pillow": "",
    "pillow shots": "cutaways of place",
    "pillow shot": "cutaway of place",
    "pillow cuts": "cutaways of place",
    "pillow cut": "cutaway of place",
    "pillow motion": "cutaway of place",
    "pillow cutaway": "cutaway of place",
    "pillow atmosphere": "cutaway of place",
    "pillow": "cutaway of place",
}

# 给 Pass 2 的英文版注释（请求是英文的，混中文会稀释指令权重）
_NOTES_EN = {
    "establish": "Geography before character: road, sky and ground only. The audience must know where they are before anyone moves.",
    "approach": "The relation before the detail: the machine is already in the landscape and the rider is beside it. This is the first frame in which person, machine and place are read together — everything after it is a closer look at something the audience has already met.",
    "gear": "Objects carry the line instead of dialogue: glove, paint, hardware. The hand carries it, the face stays behind.",
    "run": "Travel beat: side tracking, speed carried by the background moving rather than by whole-frame blur.",
    "breathe": "Breathing room: both figure and machine leave the frame; the rhythm changes gear here.",
    "breathe_moving": "Breathing room in motion: the frame holds the road and the land while the person stays off camera, and the machine still passes — the rhythm changes gear without the movement ever stopping.",
    "push": "Push: low road-level or car mount; speed read off the surface passing under the lens.",
    "peak": "Peak: fast cuts, several angles, one aerial to give the whole geometry, and one look at the eye.",
    "portrait": "The only time the face is given to the lens: visor up, the eye taking the light.",
    "settle": "Settle: the machine stops, the figure shrinks, the land takes the frame back.",
}


def _motifs(grammar: dict[str, Any] | None) -> list[str]:
    got = [str(x) for x in ((grammar or {}).get("pillow_motifs") or []) if str(x).strip()]
    return (got + _DEFAULT_MOTIFS)[:3]


def _lights(grammar: dict[str, Any] | None, n: int) -> list[str]:
    arc = [str(x) for x in ((grammar or {}).get("light_arc") or []) if str(x).strip()]
    if not arc:
        arc = ["cool overcast daylight, low contrast, grey palette",
               "hard directional light cutting through shadow",
               "warm low sun, long shadows, saturated highlights"]
    # 把 3 段弧线摊到 n 段上，前 1/3 第一段、中 1/3 第二段、后 1/3 第三段
    out = []
    for i in range(n):
        k = min(len(arc) - 1, int(i * len(arc) / max(1, n)))
        out.append(arc[k])
    return out


def _beats_for(kind: str, duration_s: float, pace: str, motifs: list[str],
               variant: int = 0, energy: float = 0.5) -> list[Beat]:
    """段型 + 段长 + 能量 → 这一段该怎么切。

    输出的每一刀都带三个调度信息：
      dur_hint  这一刀多长（切点计划，交给 onepass 落到时间码上）
      pillow    这一刀是不是段内 Ozu 枕镜
      tech      这一刀用的手法（原项目手册 §2 的运镜调色板）
    """
    pool = _RUN_POOL if kind == "run" else (_RECIPES.get(kind) or _RUN_POOL)
    n_content, pillow_at = _cut_plan(kind, duration_s, energy)
    want = min(len(pool), n_content)
    if want <= 0:
        return []

    if kind == "run":
        # 连续两个 run 段错开取镜头，保证换了机位家族而不是换个顺序。
        # 同一段内不许出现「同景别 + 同机位」（那是跳切），也不许相邻两刀同景别
        # （那是「只换镜头不换距离」——观众感觉不到剪辑）。
        start = (variant * 2) % len(_RUN_POOL)
        picked: list[tuple] = []
        k = 0
        while len(picked) < want and k < len(_RUN_POOL) * 3:
            cand = _RUN_POOL[(start + k) % len(_RUN_POOL)]
            # 只禁「同景别 + 同机位」——那是真的跳切。
            # 同景别换机位家族（侧跟 → 环绕）是原项目 30 度规则允许的：
            # 机位差超过 30 度时，不必再动景别。
            same_pair = any((cand[0], cand[2]) == (p[0], p[2]) for p in picked)
            if not same_pair:
                picked.append(cand)
            k += 1
    elif kind == "peak":
        recipe = _RECIPES["peak"]
        if want >= 4:
            picked = list(recipe[:4])
        elif want == 3:
            # 高潮段的末镜必须是**减速**。它是「车停下」唯一的物理承接镜头；
            # 少了它，下一段那个停着的海就是凭空静止的——观众会以为片子卡住了。
            # 所以宁可丢掉轮胎特写，也要保住「航拍全景 + 刹车」。
            picked = [recipe[0], recipe[2], recipe[3]]
        else:
            picked = [recipe[0], recipe[3]]
    else:
        picked = list(pool[:want])

    # 段尾挂一记枕镜（原项目 TECH-01）。车在跑的那几段，枕镜也必须在动——
    # 行驶中插一个静止的风景空镜，正是「一会儿运动一会儿静物」的来源。
    if pillow_at == "tail":
        moving = kind in ("run", "push", "peak", "breathe_moving")
        pillow_pool = _PILLOW_MOVING if moving else _PILLOW_STILL
        used = {(p[0], p[2]) for p in picked}
        cand = [q for q in pillow_pool if (q[0], q[2]) not in used]
        if cand:
            picked = list(picked) + [cand[variant % len(cand)]]
        else:
            pillow_at = None

    content_n = len(picked) - (1 if pillow_at == "tail" else 0)
    lens = _plan_durations(kind, duration_s, energy, content_n, pillow_at)
    # _plan_durations 会按「这一段的预算装得下几刀」裁掉多余的刀
    # （宁可少切一刀，也不要切出比手册下限还短的碎镜头）。
    # 镜头列表必须跟着裁——否则会留下 0 秒的空镜，或者
    # 时长与镜头对不上（lens 有 4 个、picked 有 5 个）。
    if len(lens) < len(picked):
        keep_lens = [i for i in range(len(picked))
                     if not (isinstance(pillow_at, int) and i == pillow_at)][:len(lens) - 1] \
            if isinstance(pillow_at, int) else list(range(len(lens)))
        # 有段内枕镜时，剧情镜要跳过枕镜那一格再取
        if isinstance(pillow_at, int):
            keep_lens = []
            li = 0
            for i in range(len(picked)):
                if i == pillow_at:
                    keep_lens.append(i)
                elif li < len(lens) - 1:
                    keep_lens.append(i)
                    li += 1
        picked = [picked[i] for i in keep_lens if i < len(picked)]

    out: list[Beat] = []
    for i, (size, subject, camera, lens_mm, focus, tech) in enumerate(picked, 1):
        text = focus
        for j2, m in enumerate(motifs, 1):
            text = text.replace(f"{{m{j2}}}", m)
        text = re.sub(r"\{m\d\}", _DEFAULT_MOTIFS[0], text)
        state, angle, look, move = _meta_for(kind, i, camera)
        face = "shown" if (kind == "portrait" and i >= 2 and size in ("MCU", "CU")) else "hidden"
        # 方向不能一律写「从左到右」：后 3/4 是「远去」，前 3/4 是「迎面」，
        # 两个方向词同时出现，模型会拍出一辆又远又横着走的车。
        if kind in ("run", "push", "peak"):
            if re.search(r"rear.three.quarter|pulling away|travels backward", text, re.I):
                move = "away"
            elif re.search(r"front.three.quarter|toward the lens|head-on|forward lead", text, re.I):
                move = "toward"
            elif subject == "product":
                move = "static"
        # 段内运动状态：行进的段每一镜都在跑，但 peak 的末镜是减速（1）。
        beat_speed = {"run": 2, "push": 2, "peak": 2, "breathe_moving": 2}.get(kind, 0)
        if kind == "peak" and i == len(picked):
            beat_speed = 1
        is_pillow = (pillow_at == "tail" and i == len(picked)) or \
                    (isinstance(pillow_at, int) and i - 1 == pillow_at)
        out.append(Beat(n=i, size=size, subject=subject, camera=camera, lens=lens_mm,
                        focus=text, state=state, angle=angle, look=look, move=move, face=face,
                        speed=beat_speed,
                        dur_hint=(lens[i - 1] if i - 1 < len(lens) else 0.0),
                        pillow=is_pillow, tech=tech))
    return out


def _meta_for(kind: str, n: int, camera: str) -> tuple[str, str, str, str]:
    """(state, angle, look, move)。状态只能按 absent→trace→present→moving 推进，
    这是「她是从哪来的」这个问题的唯一答案。"""
    if kind == "portrait":
        return ("pov", "eye", "pov", "static") if n == 1 else ("stopped", "eye", "into-lens", "static")
    state = {"establish": "absent", "breathe": "absent", "breathe_moving": "absent",
             "approach": "trace", "gear": "present",
             "run": "moving", "push": "moving", "peak": "moving",
             "settle": "stopped"}.get(kind, "present")
    if kind == "approach" and n >= 2:
        state = "present"
    if kind == "settle" and n == 1:
        state = "moving"
    angle = "aerial" if camera in ("drone", "crane") else (
        "low" if camera == "static" and kind in ("run", "peak", "gear") else "eye")
    move = "l2r" if kind in ("run", "push", "peak") else "static"
    look = "none"
    return state, angle, look, move



# ---------------------------------------------------------------- 规划
def plan(
    curve: Curve,
    brief: dict[str, Any] | None = None,
    *,
    human_casts: int = 1,
    grammar: dict[str, Any] | None = None,
) -> list[Design]:
    """曲线 → 每段的视觉类型。确定性，同输入同输出。

    分配顺序（先占位，再填空，最后保证配额）：
      1. 第一段 = establish（空镜），最后一段 = settle（人变小）
      2. 高潮 = 能量最高的一段；它前面一段做 breathe（呼吸），后面一段做余韵
      3. 空镜配额 = max(2, round(n * 0.27))，不足时在中间均匀补齐
      4. 露脸只给一次，放在 settle 前；装备细节段放在第一次推进之前
      5. 其余按能量分：≥0.7 push / ≥0.45 run / 其余 approach
    """
    n = len(curve.sections)
    if n <= 0:
        return []
    energy = [float(s.energy) for s in curve.sections]
    durs = [float(s.duration_s) for s in curve.sections]
    paces = [s.pace for s in curve.sections]
    kinds = [""] * n

    peak = max(range(n), key=lambda i: (energy[i], -i))
    kinds[0] = "establish"
    kinds[-1] = "settle" if n > 1 else "establish"
    if n >= 3 and peak in (0, n - 1):
        peak = max(range(1, n - 1), key=lambda i: energy[i])

    # ---------------------------------------------------------------- 段序骨架
    # 这一版把段序从「按能量排」改成「按车动不动排」。上一版拍出来最大的问题是
    # **运动被打断**：车在跑 → 插三段静止的海 → 又切回车在跑。观众看到的是「一会儿
    # 运动一会儿静物」，这不是剪辑，这是幻灯片。
    #
    # 正解是电影里最普通的一条：**运动段落必须是连续的**。
    #   静止准备（介绍人车）→ 连续行驶（中间只允许「运动中的空镜」）→ 减速 → 停车 → 收尾
    # 所以 peak 必须是**最后一个运动段**，portrait（停车摘面罩露脸）必须紧接在 peak 之后，
    # 而不是插在两段 run 中间。
    if n >= 6:
        peak = min(max(peak, 3), n - 3)
        kinds[peak] = "peak"
        # 停车露脸：peak 之后那一段。全片只有这里车是停的。
        kinds[peak + 1] = "portrait"
        # 介绍阶梯吃前三段：地点 → 人车同框 → 局部细节。人物必须先被介绍，不能被切进来。
        ladder = ["approach", "gear"][: max(0, min(2, peak - 1))]
        for i, k in enumerate(ladder, 1):
            kinds[i] = k

    # 空镜配额：开场 + 收尾前的余韵。配额内的空镜如果落在运动段之间，
    # 它会被写成「运动中的空镜」（车掠过 / 路在流动），而不是一张静止的风景。
    target_empty = max(2, min(4, int(round(n * EMPTY_SHARE))))
    empties: list[int] = [0]
    after = [i for i in range(peak + 2, n - 1)] if n >= 6 else []
    if after:
        empties.append(after[0])
    if len(empties) < target_empty:
        # 补在运动段的中间：这些位置必须承载运动（breathe_moving）
        step = max(2, (peak - 1) // max(1, target_empty - len(empties) + 1))
        for i in range(2, peak, step):
            if len(empties) >= target_empty:
                break
            if i not in empties and not kinds[i]:
                empties.append(i)
    for i in sorted(set(empties)):
        if not kinds[i]:
            kinds[i] = "establish" if i == 0 else "breathe"

    for i in range(n):
        if kinds[i]:
            continue
        if i == peak:
            kinds[i] = "peak"
            continue
        e = energy[i]
        kinds[i] = "push" if e >= 0.70 else "run"

    # 运动状态：由段型推出，空镜按前后最近的运动段推断。
    #   run/push/peak = 2（在跑）  portrait/settle/approach/gear = 0（停着）
    #   breathe：前后都在跑 → 2（运动中的空镜）；否则 0（停车后的静物）
    speeds = [{"run": 2, "push": 2, "peak": 2}.get(k, 0) for k in kinds]
    for i, k in enumerate(kinds):
        if k != "breathe":
            continue
        prev = next((speeds[j] for j in range(i - 1, -1, -1) if kinds[j] != "breathe"), 0)
        nxt = next((speeds[j] for j in range(i + 1, len(kinds)) if kinds[j] != "breathe"), 0)
        speeds[i] = 2 if (prev == 2 and nxt == 2) else 0

    motifs = _motifs(grammar)
    lights = _lights(grammar, n)
    notes = {
        "establish": "地理先于人物：这一段只有路、天、地，观众要先知道故事在哪里发生",
        "approach": "先给关系：车在景里、人在车边，观众第一次同时读懂人、车、空间",
        "gear": "用物件代替台词：手套、漆面、金属件，人物只给局部",
        "run": "行进段：侧跟为主，速度由背景流动表达，不做全画面模糊",
        "breathe": "呼吸空镜（车停着）：让人和车都退出画面，节奏在这里换气",
        "breathe_moving": "呼吸空镜（车在跑）：画面里没有人，但路在动、车掠过——运动不能断",
        "push": "推进：低机位或车载，速度感来自路面而不是拖影",
        "peak": "高潮：碎切、多机位、航拍给全景，露一次眼睛",
        "portrait": "全片唯一一次给脸：面罩推开，眼睛接住光",
        "settle": "收束：机器停下，人变小，土地重新占回画面",
    }

    designs: list[Design] = []
    run_seq = 0
    for i in range(n):
        kind = kinds[i] or "run"
        speed = speeds[i]
        # 「空镜」有两种：车停着看风景，和车在跑时让镜头空出来。后者一样没有人物主体，
        # 但画面里的路必须在流动——否则观众看到的就是「运动被一段静物打断」。
        recipe_kind = "breathe_moving" if (kind == "breathe" and speed == 2) else kind
        empty = kind in ("establish", "breathe")
        # 只有空镜与「局部物件」不挂人物参考图。settle 以前也被关掉，可它的第二镜写着
        # 「骑手靠在车上」——不挂图却让她出现，等于给了个没有身份的人。收尾必须有她。
        refs_off = empty or kind == "gear"
        # run 段按「第几个 run」取镜头，不按绝对段号：第一段出发用侧跟，隧道里用前景遮挡，
        # 出隧道用后 3/4 拉远——同一段路的三个角度，不是同一组镜头复制三遍。
        variant = run_seq if kind == "run" else i
        if kind == "run":
            run_seq += 1
        designs.append(
            Design(
                index=i + 1,
                kind=kind,
                empty=empty,
                refs_off=refs_off,
                light=lights[i],
                note=notes.get(kind, ""),
                beats=_beats_for(recipe_kind, durs[i], paces[i], motifs, variant=variant,
                               energy=curve.sections[i].energy),
                title=curve.sections[i].beat or f"Segment {i + 1}",
                speed=speed,
            )
        )

    # 连续同类型的段：换母题，不换镜序。
    # 以前是把镜头数组整体转一位——那会把 3-Shot Chop 的 A/B/C 顺序转坏
    # （插入镜跑到建立镜前面），也会把枕镜从中段挪走。现在只轮换母题：
    # 结构（刀数 / 切点 / 枕镜位置）保持不变，说的话换一套。
    seen_kind: dict[str, int] = {}
    for d in designs:
        k = seen_kind.get(d.kind, 0)
        seen_kind[d.kind] = k + 1
        if k and d.beats:
            rot = k % 3
            mo = _motifs(grammar)
            rotated = mo[rot:] + mo[:rot]
            for b in d.beats:
                for j2, m in enumerate(rotated, 1):
                    b.focus = b.focus.replace(f"{{m{j2}}}", m)
                b.focus = re.sub(r"\{m\d\}", rotated[0], b.focus)
    # 洞口前的呼吸段：最后一镜必须是能承载「遮挡转场」的地面镜头。
    # 航拍大景收不了「洞口扫过镜头」——飞机不会从隧道里穿过去。转场得有物理载体。
    for i in range(len(designs) - 1):
        nxt = curve.sections[i + 1].beat or ""
        if designs[i].kind == "breathe" and re.search(r"tunnel|portal|underpass|洞口", nxt, re.I):
            beats = designs[i].beats
            old = beats[-1]
            beats[-1] = Beat(
                n=len(beats), size="MLS", subject="empty", camera="tracking", lens="50mm",
                focus=("the lens pushes slowly toward the tunnel mouth, the opening growing until "
                       "it holds a hard black shape at the centre of the frame, the guardrail "
                       "leading the eye in"),
                state="absent", angle="eye", look="none", move="static",
                speed=designs[i].speed,
                dur_hint=old.dur_hint, pillow=old.pillow, tech="motivated push-in")
    return designs


# ---------------------------------------------------------------- 指令
def directive(designs: list[Design], grammar: dict[str, Any] | None = None,
              facts: list[str] | None = None) -> str:
    """设计 → 追加给 Pass 2 的硬指令。英文，因为 plan_production 的 system prompt 是英文。"""
    if not designs:
        return ""
    n = len(designs)
    empt = [d.index for d in designs if d.empty]
    lines = [
        "- DIRECTOR'S SHOT GRAMMAR (MANDATORY — governs WHAT each segment shows and how it is framed;",
        "  the soundtrack blueprint above governs only durations and cut timing):",
        f"  * This production is a SHORT FILM, not a product commercial. There is NO packshot, NO product",
        f"    demonstration segment, and NO FL2V first-frame/last-frame interpolation anywhere in it.",
        f"    The last segment settles on the landscape with the subject small in frame, and the film ends there.",
        f"  * Segment-by-segment visual assignment ({n} segments, index: type — required shot sizes / camera / lens):",
    ]
    for d in designs:
        seq = " → ".join(f"{b.size} {b.lens} {b.camera}" for b in d.beats)
        who = ("PLACE ONLY (landscape only)" if d.empty
               else ("DETAIL ONLY (hands and objects)" if d.refs_off else "figure present"))
        pillow = [b for b in d.beats if b.pillow]
        lengths = " + ".join(f"{b.dur_hint:.1f}s" for b in d.beats)
        cut_line = f"{len(d.beats)} internal cuts, lengths {lengths}"
        for p in pillow:
            if p.tech == "contact detail":
                # 3-Shot Chop 的 B 是「接触点插入」，不是大气空镜——
                # 把它叫 atmosphere 会让模型写风景，而不是写那只手。
                cut_line += (f"; shot {p.n} is the {p.dur_hint:.1f}s insert on the point of contact "
                             f"({SIZE_TERM[p.size]}, the hand and the object it touches)")
            else:
                cut_line += (f"; shot {p.n} is a {p.dur_hint:.1f}s cutaway of place, surface and light "
                             f"({SIZE_TERM[p.size]})")
        lines.append(f"      {d.index}. {d.kind.upper()} — {seq} — {who}")
        lines.append(f"         · {cut_line}")
        lines.append(f"         · {_NOTES_EN.get(d.kind, d.note)}")
        for b in d.beats:
            # 手法名只写「镜头在干什么」，不写「它是第几刀 / 它是什么类别的镜」——
            # 模型会把这一列抄进镜头描述，H3 再照着抄进去的词去画。
            # 枕镜那一刀干脆不给手法名，只挂一个标签。
            # 这一列只能有画面。模型会把它原字抄进镜头描述，
            # H3 再照着拉的词去画——手法名是类别标签，一定会泄。
            # 因此每一刀只写「尺度 + 镜头 + 机位 + 画面」，
            # 手法本身写在上面的调度清单里，不在这一行里。
            lines.append(f"         · [Shot {b.n}] {SIZE_TERM[b.size]}, {b.lens}, {b.camera}"
                         f" — {b.focus}")
    lines += [
        "  * INTERNAL CUT SCHEDULING (this is the film's rhythm, write it exactly):",
        "      - Every segment runs 2 to 4 internal cuts. A segment that plays as one long static take is a",
        "        defect, not a style.",
        "      - The per-segment cut lengths are listed above and they are the score: land each cut on the",
        "        length written there, and let the last cut of a segment run into the next one.",
        "      - Cut lengths must NOT be uniform. Vary them by at least a third inside one segment, and put the",
        "        longer cut where the scene turns.",
        "      - Where a cutaway of place is listed above, it holds only the place, the surface and the",
        "        light, 1.5s-2.5s, and it must come from the motif list so it belongs to this world.",
        "        Write it as a positive description of what the lens sees; MiniMax-H3 paints every noun",
        "        it reads, including the nouns you meant to keep out of the frame.",
        "  * CAMERA MOVEMENT PALETTE (this film's own palette; the moves scheduled for each segment are",
        "    listed in the CAMERA MOVES section below — use those, and keep every move inside that list).",
        "    Each entry reads as a picture of what the lens does; write your shot that way and leave the",
        "    the bracketed shorthand — MiniMax-H3 paints every noun it reads:",
        "      - the camera runs level with the subject, the background carrying the speed [side-on run]",
        "      - a fixed camera, the subject crossing the whole frame inside two seconds [fixed pass-by]",
        "      - an 85mm-135mm push that compresses the background frame by frame [slow push]",
        "      - the camera travels around the subject in one continuous curve [arc round]",
        "      - a low camera on a vehicle running at the same speed, the head above the frame edge [car rig]",
        "      - the camera runs ahead and the machine closes on the lens [ahead of the subject]",
        "      - the camera trails behind, the road opening toward the horizon [behind the subject]",
        "      - a fixed camera, the subject swallowed by a rock or a railing and released out the other",
        "        side inside one frame [passing behind a mass]",
        "      - a subtle float and micro-reframing, living documentary realism [handheld]",
        "      - the focal plane pulled through a foreground barrier onto the subject [focus pull]",
        "      - a vertical lift linking the figure to the land and the sky [rising]",
        "      - the camera travelling backward through foreground into a wider frame [pulling back]",
        "      - what the rider sees, motivated by the shot before it [her view]",
        "      - the single portrait beat in pure side profile, a frontal head-on close-up is out [side face]",
        "      - a high angle where the road reads as one coloured line [high angle]",
        "      - a lens close to the surface, the road grain streaking horizontally [low to the ground]",
        "      - the camera tilting with the lean, or from the hands up to the gaze [tilt]",
        "      - the brake biting, the surface slowing until the frame holds still [slowing to a stop]",
        "      - three cuts in a row: first the place, then the point of contact, then the response",
        "      - place, surface and light only, 1.5s-2.5s [cutaway of place]",
        "  * THE THREE-CUT SEQUENCE (segments 2 and 3 are cut this way, exactly):",
        "      - Shot A (establishing, about 2.5s): the action initiates; one frame holds the place, the",
        "        machine and the rider together.",
        "      - Shot B (macro insert or side close-up, about 1.5s): the physical contact point is isolated —",
        "        only the hand and the object it touches are in frame, the background cropped away.",
        "      - Shot C (reverse angle or reaction, about 2.5s): the action is complete — the machine has",
        "        woken, the helmet is closed, the rider is settled.",
        "  * DISTANCE-AWARE FACE PROTOCOL (the model gives distant figures almost no pixels, so a frontal",
        "    face at a distance is always broken):",
        "      - 24mm and 35mm (wide and long): the face stays out of view. Rear three-quarter, the back",
        "        of the helmet, the shoulders, the boots. Write 'facial features naturally soft in the distance'.",
        "      - 50mm (medium): a 90 degree pure side profile or a 3/4 angle framed by hair and shadow; drive",
        "        the shot through hands and upper-body action instead of the camera staring back.",
        "      - 85mm, 100mm and 135mm (close and side close): the only places where skin texture, lip",
        "        movement and eye gaze may be described.",
        "  * MICRO-ACTION FRAMING (diffusion models break complex finger anatomy):",
        "      - Describe local physical contact evidence — a sleeve edge, a wrist against a grip, a key",
        "        entering a barrel, the load on a tyre — and the environment's reaction to it.",
        "      - Keep the hand described by contact evidence, at the scale of a sleeve edge or a wrist.",
        "  * SHOT SIZE LADDER: inside one segment, two consecutive cuts must differ by at least two steps",
        "      on the scale EWS→LS→MLS→MS→MCU→CU→ECU→INSERT, OR change camera position by more than 30",
        "      degrees (a different camera family counts). Two adjacent cuts on the same size AND the",
        "      same camera read as a defect, and every cut changes the camera position, not only the lens.",
        "  * CONTINUITY — the audience always knows where she came from:",
        "      - INTRODUCTION LADDER: the rider may not be cut into a moving shot before the film has shown,",
        "        in one frame, (a) the place, (b) the machine standing in it, and (c) the rider beside/on it.",
        "        Segment 2 must contain that wide two-shot; segment 3 may only give details OF A SUBJECT THE",
        "        AUDIENCE HAS ALREADY MET; from segment 4 on she may move.",
        "      - SCREEN DIRECTION: the machine always travels LEFT TO RIGHT across frame. Its direction holds",
        "        direction between shots unless a neutral head-on or static shot separates the two.",
        "      - 30 DEGREE RULE: two consecutive shots of the same subject must differ by at least 30 degrees",
        "        of camera angle OR by at least two shot sizes. Never cut medium shot to medium shot.",
        "      - MOTIVATED CUTS: a POV or a look at something must be preceded by a shot that shows WHO is",
        "        looking; a detail insert must be preceded by the wide that contains that detail.",
        "      - SOUND LEADS PICTURE: at every segment boundary the next space's signature sound is already",
        "        audible under the last half second of the outgoing segment.",
        "      - Each segment must END on a hand-off: the machine passing behind a foreground mass, the",
        "        tunnel mouth darkening the lens, a head turning off frame, or a light blowing out to white.",
        "        Never end a segment on a neutral composition that simply stops.",
        "  * FACE POLICY (the video model smears any face smaller than a close-up — this is a hard limit):",
        "      - Every figure at wide, long, medium-long or medium shot is seen FROM BEHIND, or behind a",
        "        full-face helmet / mask / visor. Write the back of the helmet, the shoulders, the hands.",
        "      - Exactly ONE segment shows a face, in medium close-up or close-up, and that segment is",
        "        under five seconds and is rendered on its own at 1080p. No other face anywhere.",
        "      - A face seen at medium distance is a defect, not a stylistic choice.",
        "  * HARD QUOTAS for the whole film (verify before you output):",
        f"      - At least {len(empt)} of {n} segments are EMPTY: segments {', '.join(str(x) for x in empt)}.",
        "      - Segment 1 holds geography, road, sky and weather only. The audience must know",
        "        where they are before anyone moves.",
        "      - At least 5 internal shots across the film are extreme close-ups or detail inserts.",
        "      - At least 2 internal shots are aerial or high-angle drone shots.",
        "      - Adjacent segments must not repeat the same dominant shot size; the film must travel",
        "        wide → medium → close → wide, not sit in one distance for 60 seconds.",
    ]
    # 本片真正用到的手法 → 出现在哪几段。写清楚「哪一段用哪一招」，
    # 比列一串通用名词有用得多：模型会照着「这一段第 2 刀是环绕」去写。
    used: dict[str, list[int]] = {}
    for d in designs:
        for b in d.beats:
            if b.tech:
                used.setdefault(b.tech, []).append(d.index)
    if used:
        # 这一段也只说「镜头在干什么」。写成「环绕弧线」这类标签，
        # 模型会把它当成画面里的物体，而不是一个镜头动作。
        lines.append("  * SCHEDULED CAMERA MOVES FOR THIS FILM (segment numbers in brackets):")
        for t, segs in used.items():
            ss = sorted(set(segs))
            pic = _TECH_PICTURE.get(t)
            lines.append(f"      - {pic} [{', '.join(str(x) for x in ss)}]" if pic
                         else f"      - {t} [{', '.join(str(x) for x in ss)}]")
    arc = [str(x) for x in ((grammar or {}).get("light_arc") or []) if str(x).strip()]
    if arc:
        lines.append(f"      - Lighting arc across the film (one look per act, no uniform light): {' → '.join(arc)}.")
    forbid = [str(x) for x in ((grammar or {}).get("forbid") or []) if str(x).strip()]
    lines += [
        "      - Forbidden: repeated frontal head-on close-ups; any single static take longer than 5 seconds;",
        "        a product packshot ending; a segment whose only content is the machine travelling.",
    ]
    for f in forbid:
        lines.append(f"      - Forbidden by this production's bible: {f}.")
    if facts:
        lines.append("  * VISUAL DISCIPLINE FROM THE PRODUCTION BIBLE (treat as hard law, they override taste):")
        for x in facts[:8]:
            lines.append(f"      - {x}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------- 落地
def _strip_figures(text: str, names: list[str]) -> str:
    """空镜段：删掉以人物为主语的句子与 <Subject n> 指代，保留手/靴/肩这类局部。"""
    out: list[str] = []
    for sent in re.split(r"(?<=[.!?])\s+", text or ""):
        if not sent.strip():
            continue
        has_name = any(re.search(rf"\b{re.escape(n)}\b", sent, re.I) for n in names if n)
        has_slot = bool(re.search(r"<Subject\s+\d+>", sent))
        if has_name or has_slot:
            if re.search(r"\b(hand|hands|glove|gloves|boot|boots|shoulder|shoulders|wrist|knee)\b",
                         sent, re.I) and not re.search(r"\b(face|eyes|gaze|head)\b", sent, re.I):
                out.append(sent)
            continue
        out.append(sent)
    return " ".join(out).strip()


def _compose(design: Design) -> str:
    """兜底：剥人名剥空了，就按配方直接写一段（不含任何人名）。"""
    return " ".join(f"{SIZE_TERM[b.size]}, {b.lens}, {b.camera}: {b.focus}." for b in design.beats)


_STAMP_HEAD = re.compile(
    r"(\[Shot\s+(\d+)\]\s*(?:At\s+\d{1,2}:\d{2}(?:\.\d{1,3})?\s*,\s*the camera cuts to\s*)?)",
    re.I,
)


def stamp(prompt: str, design: Design, *, takeover: bool = False) -> tuple[str, int]:
    """在实际 prompt 上补景别。返回 (新 prompt, 补了几处)。

    只在该行完全没有景别词时补，避免与模型自己写的 "85mm medium close-up" 打架。
    takeover=True 时（设计标为空镜但 prompt 里还留着人）直接按配方重写描述区。
    """
    if not prompt or not design.beats:
        return prompt, 0
    head = "detailed_description:" if "detailed_description:" in prompt else "integrated_multimodal_description:"
    i = prompt.find(head)
    if i < 0:
        return prompt, 0
    body_start = i + len(head)
    tail_at = min([x for x in (prompt.find("overall_soundscape:"), prompt.find("non_diegetic_music:"))
                   if x > 0] or [len(prompt)])
    body = prompt[body_start:tail_at]
    if takeover:
        body = "\n" + _compose(design) + "\n\n"
    marks = list(_STAMP_HEAD.finditer(body))
    if not marks:
        # 没有 [Shot n] 结构：整段按配方重写
        body = "\n" + _compose(design) + "\n\n"
        return prompt[:body_start] + body + prompt[tail_at:], len(design.beats)
    out, cursor, added = [], 0, 0
    for k, m in enumerate(marks):
        end = marks[k + 1].start() if k + 1 < len(marks) else len(body)
        line = body[m.start():end]
        beat = design.beats[min(k, len(design.beats) - 1)]
        has_size = any(re.search(p, line, re.I) for p in SIZE_PATTERNS.values())
        if not has_size:
            seg_head = m.group(1)
            rest = line[len(seg_head):]
            art = "an" if SIZE_TERM[beat.size].startswith("extreme") else "a"
            # 只补缺的：模型自己已经写了 24mm / drone 的行，再塞一遍会变成
            # "An extreme wide shot on a 24mm lens, drone, a 24mm aerial drone establishes…"
            bits = [f"{art} {SIZE_TERM[beat.size]}"]
            if not re.search(r"\b\d{2,3}\s?mm\b", line):
                bits.append(f"on a {beat.lens} lens")
            if not any(re.search(rf"\b{re.escape(c)}\b", line, re.I) for c in CAMERA_TERMS):
                bits.append(beat.camera)
            clause = ", ".join(bits) + ", "
            if re.search(r"the camera cuts to\s*$", seg_head, re.I):
                line = f"{seg_head}{clause}{rest}"
            else:
                tail = rest[0].lower() + rest[1:] if rest else rest
                line = f"{seg_head}{clause[0].upper() + clause[1:]}{tail}"
            added += 1
        out.append(body[cursor:m.start()])
        out.append(line)
        cursor = end
    out.append(body[cursor:])
    return prompt[:body_start] + "".join(out) + prompt[tail_at:], added


def _body_bounds(prompt: str) -> tuple[int, int] | None:
    """→ (描述区起点, 描述区终点)。只在这段里做增删，别碰字段标签与声音段。"""
    for tag in ("detailed_description:", "integrated_multimodal_description:"):
        i = prompt.find(tag)
        if i >= 0:
            tail = min([x for x in (prompt.find("overall_soundscape:"), prompt.find("non_diegetic_music:"))
                        if x > i] or [len(prompt)])
            return i + len(tag), tail
    return None


def _strip_in_body(prompt: str, names: list[str]) -> tuple[str, str]:
    """空镜段：在描述区里删掉以人物为主语的句子。

    返回 (新 prompt, 说明)。说明为 "empty" 表示剥完几乎没内容，调用方要按配方接管。
    只动描述区——动到 `detailed_description:` 标签就等于把 prompt 结构毁了。
    剥掉整句会留下空号，所以重编号；新的首镜不能带时间码（H3 的首镜从 0 开始）。
    """
    bounds = _body_bounds(prompt)
    if not bounds:
        return prompt, ""
    start, tail = bounds
    body = prompt[start:tail]
    new = _strip_figures(body, names)
    new = re.sub(r"<Subject\s+\d+>\s*(?:is|appears)[^.\n]*\.\s*", "", new)
    # 空镜段里最坏的一句，是 Pass2 写的「There is no human face, no human subject, no vehicle,
    # no product reveal…」——一串否定在 H3 里会反向生效。后面的环境描写已经在说「画什么」，
    # 这句列举只需要消失。
    new = re.sub(r"\bThere (?:is|are) no [^.]*\.\s*", "", new)
    # 句中否定也换成正向：H3 会照着 "no figure enters" 里那个 figure 去画一个人
    new = re.sub(r"no figure enters and no machine crosses,?\s*", "", new, flags=re.I)
    new = re.sub(r"no (?:figure|human|person) (?:is )?(?:visible|in frame)[^.,;]*", "the frame holds only the place itself", new, flags=re.I)
    if len(new.strip()) < 40:
        return prompt, "empty"
    if re.search(r"\[Shot\s+\d+\]", new):
        parts = re.split(r"\[Shot\s+\d+\]", new)
        rebuilt = []
        for k, p in enumerate(parts[1:], 1):
            if k == 1:
                p = re.sub(r"^\s*At\s+\d{1,2}:\d{2}(?:\.\d{1,3})?\s*,\s*"
                           r"(?:the camera cuts to|the shot transitions to|we cut to)\s*", " ", p)
            rebuilt.append(f"[Shot {k}]{p}")
        new = parts[0] + "".join(rebuilt)
    note = f"剥离人物主语 {len(body) - len(new)} 字" if new.strip() != body.strip() else ""
    return prompt[:start] + "\n" + new.strip() + "\n\n" + prompt[tail:], note


def strip_in_body(prompt: str, names: list[str]) -> tuple[str, str]:
    """公开入口：转写**之前**先剥人名。

    因为 `rewrite_prompt` 会按剩余的镜头数重新定时；先剥再转，cuts 才与实际镜头对得上。
    反过来（先转再剥）会留下一个空号，节奏反测就失真了。
    """
    return _strip_in_body(prompt, names)


def apply(
    segments: list[dict[str, Any]],
    designs: list[Design],
    names: list[str],
    placeholder: str = "",
) -> list[str]:
    """把设计落到 segments 上（就地）。返回改动清单，供操作日志引用。

    做三件事：
      1. 空镜/局部段：cast 指向一个**没有参考图的场地成员**（`placeholder`），不是置空。
         置空会撞上 `director.py:747-759` 的「cast 继承」——没写 cast 的段自动继承相邻段
         或 lead，参考图一挂，T2V 立刻变成 R2V，空镜里必然多一个人。给个无图的场地成员：
         cast 非空（不触发继承），valid_chars 为空（不挂图），模板仍是 T2V。
      2. 空镜段：删掉 prompt 里以人物为主语的句子，避免 T2V 仍画出一个人。
      3. 每段：在缺景别词的 [Shot n] 行上补景别，让「电影感」真的进到 prompt 里。
    """
    changes: list[str] = []
    for seg, d in zip(segments, designs):
        seg["visual"] = {"kind": d.kind, "empty": d.empty, "light": d.light,
                         "sizes": [b.size for b in d.beats], "note": d.note}
        if d.refs_off:
            before = list(seg.get("cast") or [])
            seg["cast"] = [placeholder] if placeholder else []
            seg["refs"] = []
            changes.append(f"{seg['id']} cast {before or '[]'} → {seg['cast'] or '[]'}"
                           f"（{d.kind}，不挂参考图）")
        if d.empty:
            old = seg.get("prompt") or ""
            # subject_definitions / retention_analysis 也一起去掉：不挂图的段落留着它们，
            # T2V 还是照着图里那个人写，画面上就凭空多一个「被图片定义过」的人。
            old = re.sub(r"subject_definitions:.*?(?=(?:summary:|detailed_description:"
                         r"|integrated_multimodal_description:))", "", old, flags=re.S)
            old = re.sub(r"retention_analysis:.*?(?=(?:detailed_description:"
                         r"|integrated_multimodal_description:))", "", old, flags=re.S)
            new, note = _strip_in_body(old, names)
            if note == "empty":
                bounds = _body_bounds(old)
                if bounds:
                    start, tail = bounds
                    seg["prompt"] = old[:start] + "\n" + _compose(d) + "\n\n" + old[tail:]
                    changes.append(f"{seg['id']} 空镜段内容不足，按配方重写（{d.kind}）")
            elif note:
                seg["prompt"] = new
                changes.append(f"{seg['id']} 空镜段{note}")
        text, added = stamp(seg.get("prompt") or "", d)
        if added:
            seg["prompt"] = text
            changes.append(f"{seg['id']} 补景别 {added} 处（{'/'.join(b.size for b in d.beats)}）")
        seg["sizes"] = [b.size for b in d.beats]
    return changes


# ---------------------------------------------------------------- 反测
def audit(segments: list[dict[str, Any]], designs: list[Design],
          names: list[str] | None = None) -> dict[str, Any]:
    """对**实际 prompt** 反测镜头语言，不看计划字段。

    六个量：
      空镜配额    empty 段数 / 总段数 ≥ 25%
      开场建立    第 1 段无人物，且出现 EWS/LS
      收尾大景    最后一段出现 EWS/LS，或主体在远景里
      景别覆盖    全片出现 ≥ 5 种景别，且 ECU/INSERT ≥ 5 次
      相邻落差    相邻段主景别不得相同
      机位变化    全片 ≥ 3 种机位
    """
    n = len(segments)
    rows: list[dict[str, Any]] = []
    sizes_seen: dict[str, int] = {}
    cameras: set[str] = set()
    empty_idx: list[int] = []
    ecu_count = 0
    missing: list[str] = []
    for seg, d in zip(segments, designs):
        text = seg.get("prompt") or ""
        hits = {k: bool(re.search(p, text, re.I)) for k, p in SIZE_PATTERNS.items()}
        for k, ok in hits.items():
            if ok:
                sizes_seen[k] = sizes_seen.get(k, 0) + 1
        if hits.get("ECU") or hits.get("INSERT"):
            ecu_count += 1
        for c in CAMERA_TERMS:
            if re.search(rf"\b{re.escape(c)}\b", text, re.I):
                cameras.add(c)
        names = [x for x in (names or []) if x]
        has_figure = bool(re.search(r"<Subject\s+\d+>", text)) or any(
            re.search(rf"\b{re.escape(x)}\b", text, re.I) for x in names if x)
        if d.empty:
            empty_idx.append(d.index)
            if has_figure:
                missing.append(f"s{d.index} 标为空镜但 prompt 里仍有人物主语")
        row = {"i": d.index, "kind": d.kind, "empty": d.empty,
               "sizes": [k for k, ok in hits.items() if ok], "figure": has_figure}
        rows.append(row)
        if not any(hits.values()):
            missing.append(f"s{d.index} prompt 里没有任何景别词")
    share = len(empty_idx) / n if n else 0.0
    opening = bool(segments and designs and designs[0].empty
                   and re.search(SIZE_PATTERNS["EWS"] + "|" + SIZE_PATTERNS["LS"],
                                 segments[0].get("prompt") or "", re.I))
    closing = bool(segments and re.search(
        SIZE_PATTERNS["EWS"] + "|" + SIZE_PATTERNS["LS"], segments[-1].get("prompt") or "", re.I))
    adjacent_same = 0
    for a, b in zip(designs, designs[1:]):
        if a.beats and b.beats and a.beats[0].size == b.beats[0].size:
            adjacent_same += 1
    spread_ok = len(sizes_seen) >= 5 and ecu_count >= 5

    # ---- 调度反测（原项目 TECH-01/03 + 手册 §2 的运镜调色板）----
    techs: dict[str, int] = {}
    pillow_segs: list[int] = []
    cut_rows: list[dict[str, Any]] = []
    plan_bad: list[str] = []
    for d in designs:
        ts = [b.tech for b in d.beats if b.tech]
        for t in ts:
            techs[t] = techs.get(t, 0) + 1
        has_pillow = any(b.pillow for b in d.beats)
        if has_pillow:
            pillow_segs.append(d.index)
        n = len(d.beats)
        lens = [round(b.dur_hint, 2) for b in d.beats]
        cut_rows.append({"i": d.index, "kind": d.kind, "cuts": n, "lengths": lens,
                         "pillow": has_pillow, "techniques": ts})
        if not 2 <= n <= 4:
            plan_bad.append(f"s{d.index}={n}")
        # 枕镜要落在 TECH-01 的 1.5-2.5s 区间，而且不能抢戏：
        # 它可以比剧情镜长一点点（观众就该在那儿换口气），但不能长出一截。
        if has_pillow:
            pl = [b for b in d.beats if b.pillow]
            others = [b.dur_hint for b in d.beats if not b.pillow]
            for b in pl:
                if not 1.35 <= b.dur_hint <= 2.6:
                    plan_bad.append(f"s{d.index} 枕镜 {b.dur_hint:.2f}s 不在 1.5-2.5s 区间")
                if others:
                    avg = sum(others) / len(others)
                    if b.dur_hint > avg * 1.25 + 1e-6:
                        plan_bad.append(f"s{d.index} 枕镜 {b.dur_hint:.2f}s 抢了剧情镜的戏")
    return {
        "rows": rows,
        "cut_plan": cut_rows,
        "techniques": techs,
        "technique_kinds": len(techs),
        "pillow_segments": pillow_segs,
        "plan_ok": not plan_bad,
        "empty_index": empty_idx,
        "empty_share": round(share, 3),
        "opening_establish": opening,
        "closing_wide": closing,
        "sizes_seen": sizes_seen,
        "size_kinds": len(sizes_seen),
        "ecu_count": ecu_count,
        "cameras": sorted(cameras),
        "adjacent_same": adjacent_same,
        "missing": missing,
        "quota_ok": share >= 0.25,
        "spread_ok": spread_ok,
        "camera_ok": len(cameras) >= 3,
        "adjacent_ok": adjacent_same <= max(1, n // 5),
        "ok": bool(share >= 0.25 and opening and closing and spread_ok
                   and len(cameras) >= 3 and adjacent_same <= max(1, n // 5)),
    }


def render_markdown(designs: list[Design], result: dict[str, Any] | None = None) -> str:
    lines = [
        "# 导演语法 · 每段拍什么、怎么拍",
        "",
        "| 段 | 类型 | 空镜 | 光 | 景别序列 |",
        "|---|---|---|---|---|",
    ]
    for d in designs:
        lines.append(
            f"| {d.index} | {d.kind} | {'✓' if d.empty else '—'} | {d.light[:24]} | "
            f"{' → '.join(b.size for b in d.beats)} |"
        )
    for d in designs:
        lens = " + ".join(f"{b.dur_hint:.1f}s" for b in d.beats)
        lines += ["", f"### {d.index}. {d.kind}", "", f"> {d.note}", "",
                  f"> {len(d.beats)} 刀 · {lens} · 手法：" +
                  " / ".join(b.tech for b in d.beats), ""]
        for b in d.beats:
            mark = " · 枕镜" if b.pillow else ""
            lines.append(f"- **{SIZE_TERM[b.size]}** / {b.lens} / {b.camera} "
                         f"（{b.dur_hint:.1f}s{mark}）— {b.focus}")
    if result:
        lines += [
            "",
            f"实测：空镜 {result['empty_share']:.0%}（{len(result['empty_index'])} 段），"
            f"景别 {result['size_kinds']} 种 / ECU {result['ecu_count']} 次，"
            f"机位 {len(result['cameras'])} 种，相邻同景别 {result['adjacent_same']} 处",
            "",
            f"开场建立 {'✓' if result['opening_establish'] else '✗'}，"
            f"收尾大景 {'✓' if result['closing_wide'] else '✗'}，"
            f"空镜配额 {'✓' if result['quota_ok'] else '✗'}，"
            f"景别覆盖 {'✓' if result['spread_ok'] else '✗'}，"
            f"机位变化 {'✓' if result['camera_ok'] else '✗'}",
        ]
        if result["missing"]:
            lines += ["", "**问题**"] + [f"- {x}" for x in result["missing"]]
    return "\n".join(lines) + "\n"
