"""Stage 2–6 — 按原项目的两趟协议出片，再按指南改语法。

三层分工（这是上一轮没做对的地方）：
  策略抄代码：Pass 1 战略处理（叙事脊柱 + 角色矩阵）→ Pass 2 `plan_production` 一次成篇；
              `music_info.sections` 作为节奏治理通道，把戏剧曲线变成段长与切点的硬约束。
  身份抄 cast：稳定名（Qing / Bai）+ 逐字服装 token（约 7 件）+ 原型锚（补足，不替代描述）
              + 每段标出「谁是谁、站哪边、穿什么」。图可有可无，描述必须有。
  语法抄指南：三/六字段、首镜无时间码、切点写成 `At 00:03.000, the camera cuts to ...`、
              声音三类声源、无否定指令、无剪辑指令。

不 import 修改 `backend/` 既有逻辑；只在旁路调用它们。
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..intent_classifier import IntentClassifier
from ..modelscope_client import modelscope_client
from .curve import CUT_RANGE, Curve, audit as audit_curve, from_spine, render_markdown, shot_count
from .shotlang import (TECH_PHRASE, Design, SIZE_RANK, apply as apply_language, audit as audit_language,
                       directive as language_directive, plan as plan_language,
                       render_markdown as render_language, strip_in_body)
from .continuity import (audit as audit_continuity, build as build_links,
                         render_markdown as render_continuity, write as write_continuity)

# ---------------------------------------------------------------- 服装词表
_CLOTH = re.compile(
    r"\b(robe|kimono|hakama|obi|saya|geta|sandals?|boots?|sneakers?|loafers?|shoes?|hat|cap|"
    r"beanie|hood|cloak|coat|overcoat|trench|parka|jacket|blazer|cardigan|sweater|hoodie|"
    r"shirt|blouse|tie|trousers|pants|jeans|skirt|dress|gown|suit|hanfu|beizi|qipao|sash|"
    r"belt|gloves?|gauntlets?|armou?r|veil|scarf|apron|uniform|helmet|mask|bag|satchel|"
    r"tote|watch|necklace|earring|hairpin|pin|sleeve|hem|collar|cuff|shawl|vest|"
    r"waistcoat|suspenders|socks|stockings|leggings|raincoat|poncho|turban|bandana|"
    r"panels?|padding|shoulder pad|racing leathers|leathers)\b",
    re.I,
)
_DRESS_LEAD = re.compile(r"^(?:he|she|they)?\s*(?:is\s+)?(?:wears?|wearing|dressed in|in)\s+", re.I)

# FL2V 画布必须能被 32 整除。MiniMax H3 的 patchify 把 latent 再切 2×2（model.py:42），
# latent = 像素/16，所以像素高宽都得是 32 的倍数；项目分辨率表里的 1280×720 不满足
# （720/16=45 是奇数 → reshape 报 "shape [1,24,1,1,22,2,13,2] is invalid"）。
# 1280×704 是实测通过的等价画布，只比 720 少 16 行。
_CANVAS_32 = {
    ("16:9", "720p"): (1280, 704),
    ("16:9", "1080p"): (1920, 1088),
    ("9:16", "720p"): (704, 1280),
    ("9:16", "1080p"): (1088, 1920),
}


def _split_clauses(text: str) -> list[str]:
    return [c.strip(" .") for c in re.split(r"[,;，；.。]", text or "") if c.strip(" .")]


def _clean_token(t: str) -> str:
    t = _DRESS_LEAD.sub("", t.strip())
    t = re.sub(r"^(?:and|&)\s+", "", t.strip(), flags=re.I)
    t = re.sub(r"^(?:a|an|the)\s+", "", t, flags=re.I)
    return t.strip(" .")


def extract_wardrobe(description: str, limit: int = 7) -> list[str]:
    """从 cast 描述里抽出可逐字复用的服装串。保留原词序，不改写用词。"""
    tokens: list[str] = []
    for clause in _split_clauses(description):
        if _CLOTH.search(clause):
            tok = _clean_token(clause)
            if 3 <= len(tok) <= 90 and tok.lower() not in {x.lower() for x in tokens}:
                tokens.append(tok)
    if len(tokens) < limit:
        # 描述里没有明显服装词时，退而保留 "wearing ..." 之后的短句
        m = re.search(r"(?:wearing|dressed in)\s+(.+)", description or "", re.I)
        if m:
            for clause in _split_clauses(m.group(1)):
                tok = _clean_token(clause)
                if tok and tok.lower() not in {x.lower() for x in tokens}:
                    tokens.append(tok)
    return tokens[:limit]


@dataclass
class CastSpec:
    """一个可以被逐字复述的人物。图是可选，描述是必需。"""

    name: str
    role: str = ""
    epithet: str = ""
    description: str = ""
    wardrobe: list[str] = field(default_factory=list)
    archetype: str = ""
    screen_side: str = ""
    has_image: bool = False
    master: str = ""          # 参考图相对路径（相对案例目录）；有图走 R2VA，无图走 T2VA
    anchors: list[str] = field(default_factory=list)   # 无图时的强锚：像某片某人/某景点
    # 具体型号。这是「举一反三」的核心：人物靠「像谁」钉，产品靠**型号**钉。
    # 「一台对比色的摩托车」是一句形容词，模型每段都会重新想象一台；
    # 「Ducati SportClassic 1000」是一个可以逐字复述、且训练数据里有确定外形的东西。
    model: str = ""

    @property
    def anchored(self) -> bool:
        return bool(self.master) or len(self.anchors) >= 2

    @property
    def tokens(self) -> str:
        return ", ".join(self.wardrobe)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["tokens"] = self.tokens
        return d


_MODEL_IN_ANCHOR = re.compile(
    r"\b(?:is|like)\s+(?:an?\s+)?([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,3}\s+\d{3,4})\b")


def _model_of(explicit: str, anchors: list[str]) -> str:
    """产品的具体型号。brief 显式给了就用，没给就从锚里抠（"is a Ducati SportClassic 1000"）。

    型号是唯一能被逐字复述、又对应到确定外形的东西。没有型号，产品只能靠形容词，
    而形容词在十一段里会漂成十一台不同的车。
    """
    if explicit and str(explicit).strip():
        return str(explicit).strip()
    for a in anchors or []:
        m = _MODEL_IN_ANCHOR.search(str(a))
        if m:
            return m.group(1).strip()
    return ""


def _strip_anchor_sentences(desc: str) -> str:
    """删掉 cast 描述里的锚句与元指令，只留「谁是谁 + 逐字服装」。

    锚由 `_identity_block` 每段重写一次；描述里再留一份就是重复，
    而且会把 `_epithet_of` 取到的短身份污染成半句话。
    """
    text = desc or ""
    pats = [
        r"[A-Z][\w'-]*'s face looks like[^.]*\.",
        r"(?:Her|His|Their) [^.]{0,60}? is cut like[^,.]*[,.]?",
        r"The (?:machine|motorcycle|bike|car) looks like[^.]*\.",
        r"The paint is masked[^.]*\.",
        r",?\s*(?:the )?helmet stays? (?:closed|on)[^,.;]*",
        r",?\s*until the portrait segment[^,.;]*",
        r",?\s*(?:and )?never (?:removed|shown)[^,.;]*",
    ]
    for pat in pats:
        text = re.sub(pat, "", text, flags=re.I)
    text = re.sub(r"\s{2,}", " ", text)
    text = re.sub(r"^[\s,;]+", "", text)
    text = re.sub(r"[\s,;]+$", "", text)
    return text.strip()


def _epithet_of(description: str) -> str:
    """取「谁是谁」里最短的可辨认前缀：the older swordsman。"""
    head = re.split(r"[:：,，;；]", (description or "").strip(), maxsplit=1)[0].strip()
    head = re.sub(r"^(?:character\s+)", "", head, flags=re.I)
    words = head.split()
    if len(words) > 7:
        head = " ".join(words[:7])
    return head.strip(" .")


def _archetype_of(description: str) -> str:
    m = re.search(
        r"(?:reminiscent of|echo(?:es)? the [\w\s]{0,24}archetype of|in the (?:spirit|manner) of)\s+([^.;]{3,90})",
        description or "", re.I)
    return m.group(1).strip(" ,") if m else ""


def freeze_cast(
    plan_cast: list[dict[str, Any]],
    treatment: dict[str, Any] | None,
    benchmark: dict[str, Any] | None,
    first_prompt: str = "",
    seed_cast: list[dict[str, Any]] | None = None,
) -> list[CastSpec]:
    """把计划里的人物描述冻结成「稳定名 + 逐字服装 + 原型锚」。

    plan_cast 是 Pass 2 的产物，只有名字/角色/描述；参考图在 brief 的 `_cast` 里（seed_cast），
    必须按名字合并回来，否则下游 `_task_shoot` 拿不到 master，整片会退化成 T2V。
    """
    matrix = ((treatment or {}).get("role_allocation_matrix") or {})
    by_name = {}
    for _cid, info in matrix.items():
        if isinstance(info, dict) and info.get("name"):
            by_name[str(info["name"]).strip().lower()] = info
    seeds = {str(m.get("name") or "").strip().lower(): m for m in (seed_cast or []) if m.get("name")}
    bm = ((benchmark or {}).get("benchmark") or {})
    specs: list[CastSpec] = []
    for member in plan_cast or []:
        name = (member.get("name") or "").strip()
        if not name:
            continue
        seed = seeds.get(name.lower(), {})
        if not seed:
            # Pass2 偶尔会自己给人物改名。名字对不上时按角色认领唯一的那一个，
            # 否则参考图/强锚全丢，整片退化成无锚的 T2V。
            role_low = str(member.get("role") or "").strip().lower()
            same = [m for m in (seed_cast or [])
                    if str(m.get("role") or "").strip().lower() == role_low and role_low]
            if len(same) == 1:
                seed = same[0]
        # 无图成员的描述以 seed（用户/制片写的那份）为准：它是逐字服装的唯一出处，
        # 交给模型续写只会丢件数（"black socks / thin black belt" 最先蒸发）。
        if not (member.get("master") or seed.get("master")) and seed.get("description"):
            desc = str(seed["description"]).strip()
        else:
            desc = (member.get("description") or seed.get("description") or "").strip()
        info = by_name.get(name.lower(), {})
        arche = (
            info.get("famous_actor_reference")
            or info.get("character_archetype_text")
            or bm.get("famous_actor_reference")
            or bm.get("character_archetype")
            or ""
        )
        master = str(member.get("master") or seed.get("master") or "")
        images = member.get("images") or seed.get("images") or []
        anchors = member.get("anchors") or seed.get("anchors") or []
        if isinstance(anchors, dict):
            anchors = list(anchors.values())
        anchors = [str(a).strip() for a in anchors if str(a).strip()]
        # 定妆句归我们统一写（段首、逐字、每段一致）。模型在描述里自己复述的那一份必须删掉：
        # 否则 ①同一句锚一段里出现两遍；②`the rider, Mei's face looks like …` 会被当成
        # epithet，"Mei (Mei's face looks like Gong Li in)" 这种句子就出来了。
        desc = _strip_anchor_sentences(desc)
        specs.append(
            CastSpec(
                name=name,
                role=(seed.get("role") or member.get("role") or info.get("ontological_role") or "").strip(),
                epithet=_epithet_of(desc) or name,
                description=desc,
                wardrobe=extract_wardrobe(desc),
                archetype=str(arche).strip() or _archetype_of(desc),
                has_image=bool(master or images),
                master=master,
                anchors=anchors,
                model=_model_of(member.get("model") or seed.get("model") or "", anchors),
            )
        )
    # 谁站哪边：优先读计划首段，读不到就按出场顺序定左右（180° 轴一旦定下不改）
    sides: dict[str, str] = {}
    for m in re.finditer(r"\b([A-Z][\w'-]{1,24})\b[^.]{0,40}?screen-(left|right)", first_prompt):
        sides.setdefault(m.group(1), f"screen-{m.group(2)}")
    for i, spec in enumerate(specs):
        spec.screen_side = sides.get(spec.name) or ("screen-left" if i % 2 == 0 else "screen-right")
    return specs


# ---------------------------------------------------------------- benchmark
def benchmark_from_packet(packet: dict[str, Any]) -> dict[str, Any]:
    """本地资料包 → plan_production 认得的 benchmark 结构（不联网）。"""
    works = packet.get("works") or []
    main = next((w for w in works if w.get("role") == "main"), works[0] if works else {})
    aux = [w for w in works if w is not main][:2]
    title = main.get("title") or "Cinematic Reference"
    title_en = main.get("title_en") or ""
    film = f"{title_en or title} ({main.get('year', '')})".strip()
    notes = main.get("notes") or []
    aux_note = "；".join(f"{w.get('title')}：{(w.get('why') or '')}" for w in aux)

    # 电影感不在「拍了什么」，在「怎么拍」。这几项以前全部留空，于是 Pass 2 手里
    # 只有剧情、没有镜头语法规矩——11 段全是一个距离上的跟拍。这里把 packet 的
    # 视觉纪律（光弧、空镜母题、机位调色板、facts）写进 cinematic_summary，
    # 因为 `plan_production` 只读 cinematic_summary 这一段，别的字段进不去 prompt。
    g = packet.get("grammar") or {}
    motifs = [str(x) for x in (g.get("pillow_motifs") or []) if str(x).strip()]
    arc = [str(x) for x in (g.get("light_arc") or []) if str(x).strip()]
    palette = [str(x) for x in (g.get("palette") or []) if str(x).strip()]
    cams = [str(x) for x in (g.get("camera_palette") or []) if str(x).strip()]
    facts = [str(x) for x in (packet.get("facts") or []) if str(x).strip()]

    lines = [f"• Benchmark Film Reference: {film}"]
    lines += [f"• {n}" for n in notes[:6]]
    if aux_note:
        lines.append(f"• Auxiliary Reference: {aux_note}")
    if cams:
        lines.append(f"• Camera Movement Palette: {', '.join(cams)}")
    if arc:
        lines.append(f"• Lighting & Colour Arc (one look per act, never uniform): {' → '.join(arc)}")
    if palette:
        lines.append(f"• Palette & LUT: {', '.join(palette)}")
    if motifs:
        lines.append(f"• Atmospheric Cutaway Motifs (empty shots of place, no figure): {', '.join(motifs)}")
    lines += [f"• Visual Discipline: {f}" for f in facts[:6]]
    summary = "\n".join(lines)
    return {
        "grounded": True,
        "category_key": packet.get("case", "packet"),
        "benchmark": {
            "benchmark_film": film,
            "why_closest": main.get("why") or "",
            "scene_staging_reference": (notes[0] if notes else ""),
            "narrative_treatment_borrowing": (notes[1] if len(notes) > 1 else ""),
            "famous_actor_reference": "",
            "lighting": " → ".join(arc),
            "palette_and_lut": ", ".join(palette),
            "character_archetype": "",
            "locked_wardrobe": "",
            "directorial_grammar": "; ".join(cams),
            "pillow_shot_motifs": motifs,
        },
        "cinematic_summary": summary,
    }


# ---------------------------------------------------------------- Pass 1 / 2
def _is_generic(treatment: dict[str, Any]) -> bool:
    if not treatment:
        return True
    logline = str(((treatment.get("creative_concept") or {}).get("logline")) or "")
    spine = treatment.get("narrative_spine") or []
    first = str((spine[0].get("title") if spine else "") or "")
    return logline.startswith("A cohesive") or first in {"World Setup & Inciting Overload"}


def _fallback_spine(brief: dict[str, Any]) -> list[dict[str, str]]:
    """Pass 1 失败时的最小戏剧脊柱：从 brief 的事実推，不用广告模板。"""
    text = str(brief.get("text") or "")
    kind = str(brief.get("kind") or "").lower()
    low = text.lower()
    duel = any(k in text for k in ("对峙", "决斗", "剑", "刀", "duel", "standoff"))
    ride = any(k in low for k in (
        "ride", "rider", "motorcycle", "motorbike", "coast", "coastal", "highway",
        "road trip", "骑", "公路", "海岸", "摩托", "机车"))
    if duel:
        return [
            {"title": "Stillness", "description": "Two armed figures hold their ground in heavy weather; neither closes the distance."},
            {"title": "Measurement", "description": "Weight shifts; hands settle near the weapon; the gap is read and re-read."},
            {"title": "Pressure", "description": "The weather thickens; the distance closes by one step and stops again."},
            {"title": "Decision", "description": "One controlled motion passes between them and is over before it reads."},
            {"title": "Aftermath", "description": "One figure is down; the survivor stands still while the weather keeps falling."},
        ]
    if ride:
        # 体验型：静 → 动 → 更快 → 峰值 → 静。第一拍必须是**空镜**：地理先于人物，
        # 观众不知道这是哪里，人物动得再快也只在抽象灰空间里跑。
        # 最后一拍也回到空镜：土地重新占回画面，不拿产品定版收尾（那是硬广语法）。
        return [
            {"title": "Land before subject",
             "description": "The coastal road holds its own line between rock and water before anyone arrives: sea glare, "
                            "guardrail rust, wind crossing the asphalt, water sounding under everything."},
            {"title": "One stripe in shadow",
             "description": "A gloved hand closes a zipper at the wrist; the machine waits in cold industrial shadow with one "
                            "stripe of colour catching the only light; then the engine takes the soundscape."},
            {"title": "Pull out",
             "description": "She pulls out of the industrial edge road; speed rises for the first time, the body folding forward, "
                            "the tunnel mouth ahead reading as a black rectangle in the grey morning."},
            {"title": "Tunnel",
             "description": "Hard light bands sweep across the tank and the colour stripe; the road narrows to a corridor and the "
                            "sound compresses with it."},
            {"title": "Coast",
             "description": "The tunnel releases into open coast; the colour temperature jumps, sea and sky turn bright, and the "
                            "colour of the machine finally reads against blue."},
            {"title": "Lean",
             "description": "One long coastal curve: the machine banks, the horizon tilts, the knee passes close to the surface, "
                            "the visor lifts once and the eye takes the light."},
            {"title": "Settle into land",
             "description": "She stops above the water and the engine dies. The camera keeps pulling back until the machine is a "
                            "small mark on the road; land and water take the frame back, and the film ends on the landscape."},
        ]
    if "ad" in kind:
        return [
            {"title": "Stillness", "description": "Two armed figures hold their ground in heavy weather; neither closes the distance."},
            {"title": "Measurement", "description": "Weight shifts; hands settle near the weapon; the gap is read and re-read."},
            {"title": "Pressure", "description": "The weather thickens; the distance closes by one step and stops again."},
            {"title": "Decision", "description": "One controlled motion passes between them and is over before it reads."},
            {"title": "Aftermath", "description": "One figure is down; the survivor stands still while the weather keeps falling."},
        ]
    if "ad" in kind:
        return [
            {"title": "World", "description": "The world that keeps beating the protagonist."},
            {"title": "Friction", "description": "The same failure repeats, smaller and more specific."},
            {"title": "Turn", "description": "A decision changes the pattern."},
            {"title": "Breath", "description": "A still, quiet beat of relief."},
            {"title": "Reveal", "description": "The product arrives as the answer, without demonstrating features."},
        ]
    return [
        {"title": "Setup", "description": "Establish the world and the pressure."},
        {"title": "Turn", "description": "The situation changes direction."},
        {"title": "Peak", "description": "The decisive moment lands."},
        {"title": "Release", "description": "What is left after the decision."},
    ]


def pass1_treatment(
    brief: dict[str, Any],
    cast: list[dict[str, Any]],
    benchmark: dict[str, Any] | None,
    log: Callable[[str], None] | None = None,
    *,
    force: bool = False,
) -> dict[str, Any]:
    say = log or (lambda _m: None)
    t0 = time.time()
    if force:
        # 跳过模型：Pass1 的 system prompt 强制写旁白、输出极长，纯视觉广告不适用
        spine = _fallback_spine(brief)
        matrix: dict[str, Any] = {}
        for i, m in enumerate(cast or []):
            if not m.get("name"):
                continue
            matrix[str(m.get("id") or i + 1)] = {
                "name": m["name"],
                "ontological_role": m.get("role") or "",
                "character_archetype_text": "",
                "famous_actor_reference": "",
                "locked_wardrobe": m.get("description") or "",
            }
        say(f"[Pass1] 跳过模型（fast），按 brief 推脊柱 {len(spine)} 拍")
        return {
            "creative_concept": {"title": brief.get("title") or "", "logline": "", "core_theme": ""},
            "narrative_spine": [
                {"beat": i + 1, "title": b["title"], "description": b["description"]}
                for i, b in enumerate(spine)
            ],
            "role_allocation_matrix": matrix,
            "_spine_source": "brief",
            "_pass1": "skipped",
        }
    try:
        treatment = IntentClassifier.classify_and_treat(
            brief, cast, modelscope_client, cinematic_benchmark=benchmark
        )
        if _is_generic(treatment):
            say(f"[Pass1] {time.time() - t0:.0f}s 返回了通用模板脊柱，改用 brief 推的脊柱")
            treatment = treatment or {}
            treatment["narrative_spine"] = [
                {"beat": i + 1, "title": b["title"], "description": b["description"]}
                for i, b in enumerate(_fallback_spine(brief))
            ]
            treatment["_spine_source"] = "brief"
        else:
            treatment["_spine_source"] = "llm"
            say(f"[Pass1] 战略处理 {time.time() - t0:.0f}s，"
                f"脊柱 {len(treatment.get('narrative_spine') or [])} 拍")
        return treatment or {}
    except Exception as exc:  # noqa: BLE001
        say(f"[Pass1] 失败：{exc}")
        return {}


_TIMEOUT_PATCHED = False


def patch_client_timeout(read_s: float = 1200.0) -> None:
    """给原项目的 OpenAI 客户端加长超时（只在本进程替换符号，不改原文件）。

    `modelscope_client.acquire_client()` 用 `OpenAI(base_url, api_key)` 构造，
    吃 SDK 默认 read=600s / max_retries=2。Pass2 一次要写 11 段、约 25k completion tokens，
    实测 363s；一旦网关在流中途断一次，`chat_with_polling` 的 `except` 会静默换 key
    从头再生成一遍（2 个 key ≈ 12 分钟），最后把断流包装成 "All ModelScope keys in pool
    failed"，真实原因被吞掉。这里把 read 放宽并把重试关掉，让失败一次就暴露。
    """
    global _TIMEOUT_PATCHED
    if _TIMEOUT_PATCHED:
        return
    import backend.modelscope_client as msc

    raw = msc.OpenAI

    def factory(*args: Any, **kwargs: Any):
        kwargs.setdefault("timeout", read_s)
        kwargs.setdefault("max_retries", 0)
        return raw(*args, **kwargs)

    msc.OpenAI = factory
    _TIMEOUT_PATCHED = True


_SURGERY: list[tuple[re.Pattern[str], str]] = [
    # 原项目对 commercial 的硬规则：最后一段必须 FL2V 定版。短片没有这一段。
    (re.compile(r"[ \t]*\* MANDATORY FL2V FOR COMMERCIAL PACKSHOT:[^\n]*\n?"),
     "  * NO PACKSHOT AND NO FL2V: this production is a narrative short film. There is no product packshot "
     'segment and no first-frame/last-frame interpolation. Never set "template": "fl2v" and never set '
     '"is_fl2v": true. The film ends on the landscape with the subject small in frame.\n'),
    (re.compile(r"and the final shot delivers the clean Hero Packshot\.?"),
     "and the final shot settles into the landscape with the subject small in frame."),
    (re.compile(r"include at least one or two motivated pillow shots \(duration ~1\.5s - 2\.5s,[^)]*\)"),
     "include the standalone EMPTY segments assigned by the DIRECTOR'S SHOT GRAMMAR below "
     "(each is a whole segment with no human subject, planned as pure T2VA)"),
]


# 手法名 → 画面。这里做的是**请求边界的最后一道清洗**。
#
# 原项目的 system prompt 里散着《运镜手法与专业拍摄技术》，里面写着
# `slow creep-in` / `orbital arc` / `pedestal & crane` / `rack focus`。模型会把这些词原字拄进镜头描述，
# H3 再照着它去画。
#
# 其中有一类更危险：**某些手法名里的词在画面中有实体指代**。
# `crane` 会画出鹤，`dolly` 会画出家具，`whip` 会画出鞭子，`pillow` 会画出抱夹。
# 这些必须从请求里消掉；其余的标签词（slow creep-in / orbital arc……）
# 虽然不会画出异物，但会让镜头描述变成副本。两类都换。
#
# 映射表在 shotlang.TECH_PHRASE（单一真相源，与指令里的 _TECH_PICTURE 同地）。
_TECH_NAME_RE = re.compile(
    r"\b(?:slow creep-in pushes|slow creep-in push|slow creep-in|creep-in pushes|creep-in push|"
    r"surround/orbital arcs|surround/orbital arc|orbital arcs|orbital arc|orbit arc|"
    r"pull-out reveals|pull-out reveal|pull out reveal|"
    r"pedestal ?& ?crane|crane shots?|crane move|"
    r"dolly zooms?|dolly zoom|"
    r"rack focus|car mount|forward lead tracking|rear follow shots|rear follow|"
    r"foreground obstruction|handheld organic breathing|locked-off pass-by|"
    r"lateral tracking|side tracking|side-on tracking|motivated tilt|"
    r"motivated deceleration|motivated push-in|"
    r"low tracking insert|aerial geometry|aerial establishing|"
    r"90[- ]degree pure side profiles|90[- ]degree pure side profile|"
    r"3-shot chops|3-shot chop|three-shot chop|"
    r"contact detail|point of view|whip pans?|whip pan|"
    r"yasujir(?:o|\u014d|\u014f)(?:[\s\-]?)(?:o|\u014d|\u014f)zu|yasujir(?:o|\u014d|\u014f)|ozu pillow|pillow shots?|pillow cut|pillow motion|"
    r"pillow cutaway|pillow atmosphere|pillow)\b",
    re.I,
)


def _tech_phrase_of(word: str) -> str:
    """查 TECH_PHRASE 的 key。

    key 统一走 **ASCII 折叠**：长音 Ō（U+014D / U+014F）在 `.lower()` 下
    会被 Unicode 折叠成另一个码位，而表里存的是 ASCII 形式，
    三处对不上就查不到 —— 手法名会残留到 prompt 里。
    所以这里先把非 ASCII 字母折成 ASCII，再小写。
    """
    key = unicodedata.normalize("NFKD", word)
    key = "".join(c for c in key if not unicodedata.combining(c))
    return key.lower()


def _surgery_text(text: str) -> tuple[str, list[str]]:
    hits: list[str] = []
    for pat, repl in _SURGERY:
        text, n = pat.subn(repl, text)
        if n:
            hits.append(pat.pattern.strip("[]").split(":")[0][:40])
    # 手法名 → 画面。这是请求边界的第三件事：拆 FL2V 条款、追加导演语法、清手法名。
    text, n = _TECH_NAME_RE.subn(
        lambda m: TECH_PHRASE.get(_tech_phrase_of(m.group(0)), m.group(0)), text)
    if n:
        hits.append(f"手法名→画面 x{n}")
    # 替换后可能留下重复空格或全空括号（pillow 是整个词被删掉的）
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"\s+([,;:.])", r"\1", text)
    text = re.sub(r"\(\s*[,;]\s*", "(", text)
    return text, hits


def _surgeon(messages: list[dict[str, Any]], extra: str) -> tuple[list[dict[str, Any]], list[str]]:
    """在请求边界改 prompt：不改 `modelscope_client.py` 一个字，只改这一次请求的文本。

    两件事：
      1. 拆掉原项目给 commercial 准备的 FL2V/packshot 条款（它是硬广范式，会覆盖短片语法）
      2. 追加本片自己的导演语法（shot grammar + 视觉纪律），拼在 user 消息末尾
    """
    out: list[dict[str, Any]] = []
    notes: list[str] = []
    appended = False
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            parts = []
            for p in c:
                if isinstance(p, dict) and isinstance(p.get("text"), str):
                    t, h = _surgery_text(p["text"])
                    notes += h
                    parts.append({**p, "text": t})
                else:
                    parts.append(p)
            c = parts
        elif isinstance(c, str):
            c, h = _surgery_text(c)
            notes += h
            if extra and m.get("role") == "user" and not appended:
                c = c.rstrip() + "\n\n" + extra
                appended = True
        out.append({**m, "content": c})
    if extra and not appended:
        for m in reversed(out):
            if m.get("role") == "user":
                c = m.get("content")
                if isinstance(c, list):
                    c.append({"type": "text", "text": extra})
                else:
                    m["content"] = (c or "") + "\n\n" + extra
                break
    return out, notes


def pass2_plan(
    brief: dict[str, Any],
    cast: list[dict[str, Any]],
    benchmark: dict[str, Any] | None,
    treatment: dict[str, Any] | None,
    curve: Curve,
    log: Callable[[str], None] | None = None,
    *,
    designs: list[Design] | None = None,
    grammar: dict[str, Any] | None = None,
    facts: list[str] | None = None,
) -> dict[str, Any]:
    say = log or (lambda _m: None)
    patch_client_timeout()

    t0 = time.time()
    beat = {"chars": 0, "at": 0.0}

    def _thinking(chunk: str) -> None:
        # 首字前的思考阶段可长达 3–4 分钟；不心跳就完全看不出进程还活着
        beat["chars"] += len(chunk)
        now = time.time() - t0
        if now - beat["at"] >= 20:
            beat["at"] = now
            say(f"[Pass2] 思考中 {now:.0f}s / {beat['chars']} 字（首字前无正文输出属正常）")

    extra = language_directive(designs or [], grammar, facts)
    if extra:
        kinds = "、".join(f"{d.index}:{d.kind}" for d in (designs or []))
        say(f"[Pass2] 导演语法已拼进请求：{len(designs or [])} 段 / 空镜 "
            f"{sum(1 for d in (designs or []) if d.empty)} 段 → {kinds}")
    say(f"[Pass2] 请求已发出：曲线 {len(curve.sections)} 段，thinking=xhigh + 联网；"
        f"按实测这种体量首字要 2–4 分钟，中途每 20s 报一次进度")

    # 再包一层 chat_with_polling：① 正文阶段也报进度 ② 换 key 时显式喊出来
    # ③ 请求文本手术（拆掉硬广条款、追加导演语法）
    raw_poll = modelscope_client.chat_with_polling
    state: dict[str, Any] = {"attempt": 0, "answer": 0, "at": 0.0, "surgical": []}

    def _answer(chunk: str) -> None:
        state["answer"] += len(chunk)
        now = time.time() - t0
        if now - state["at"] >= 20:
            state["at"] = now
            say(f"[Pass2] 正文 {now:.0f}s / {state['answer']} 字")

    def _poll(messages: list[dict[str, Any]], **kwargs: Any):
        state["attempt"] += 1
        if state["attempt"] > 1:
            say(f"[Pass2] 第 {state['attempt']} 次尝试：前一次在 {time.time() - t0:.0f}s 处断了，"
                f"原实现会静默换 key 从头再生成一遍")
        msgs, notes = _surgeon(messages, extra)
        if notes and not state["surgical"]:
            state["surgical"] = notes
            say(f"[Pass2] 请求手术 {len(notes)} 处：FL2V/packshot 条款已拆、导演语法已追加")
        kwargs.setdefault("on_answer", _answer)
        return raw_poll(msgs, **kwargs)

    modelscope_client.chat_with_polling = _poll
    try:
        plan = modelscope_client.plan_production(
            brief,
            cast,
            music_info=curve.to_music_info(),
            lyric_timeline=None,
            real_world_context=None,
            cinematic_benchmark=benchmark,
            strategic_treatment=treatment or None,
            on_thinking=_thinking,
        )
    finally:
        modelscope_client.chat_with_polling = raw_poll
    say(f"[Pass2] 一次成篇 {time.time() - t0:.0f}s，{len(plan.get('shots') or [])} 段 / "
        f"{len(plan.get('outline') or [])} 幕")
    return plan


def spine_of(treatment: dict[str, Any], plan: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    spine = (treatment or {}).get("narrative_spine") or []
    if spine:
        return [
            {"title": b.get("title") or f"Beat {i + 1}", "description": b.get("description") or ""}
            for i, b in enumerate(spine)
        ]
    outline = (plan or {}).get("outline") or []
    return [
        {"title": o.get("name") or f"Sequence {i + 1}", "description": o.get("summary") or ""}
        for i, o in enumerate(outline)
    ]


# ---------------------------------------------------------------- 转写
_BLOCK = re.compile(r"\[Shot\s+(\d+)\]\s*(?:At\s+(\d{1,2}:\d{2}(?:\.\d{1,3})?)\s*,)?\s*", re.I)
_META = re.compile(
    r"(as the (?:cut|segment|transition) (?:approaches|concludes|takes place)|"
    r"before the (?:cut|transition)|the cut takes place|wardrobe remains (?:invariant|unchanged)|"
    r"as the camera cut)",
    re.I,
)
_NEG_START = re.compile(r"^(?:do not|don't|never|avoid|must not|should not|no)\b", re.I)
_NEG_INLINE = re.compile(
    r"\b(?:no (?:fast|sudden|quick|abrupt|rapid)|without (?:any )?(?:fast|sudden|quick|abrupt)|"
    r"nothing (?:moves|happens)|keep(?:s)? (?:the )?(?:movement|action) (?:slow|minimal))\b",
    re.I,
)
_CUT_LEAD = re.compile(
    # 每一刀的带入句都要剥掉，否则进层再加一个 "the camera cuts to" 就口吝。
    # 模型自己也会写 "the shot cuts to" / "the frame cuts to" ——这些也要在列。
    r"^(?:the camera cuts to|the shot cuts to|the frame cuts to|the view cuts to|"
    r"the shot transitions to|we cut to|the camera pans to|"
    r"cut to|the camera reveals|the shot ends on|the shot opens on|the shot moves to|"
    r"the shot settles on|the shot settles into|the camera moves to|the camera settles on)\s+",
    re.I,
)
_SHOT_BECOMES = re.compile(r"^the (?:shot|lens|frame|camera|view|angle) becomes\s+", re.I)
# 手法名不是画面。模型会把指令栏里的类别词抄进镜头描述（「pillow motion」这种），
# H3 再照着这个词去找实体——「pillow」会画出枕头，「chop」会画出斧劈。
# 所以这些词在输出侧一律换成画面语言，句子结构不变。
# 输出侧手法名清洗。
#
# 请求边界的清洗器只管输入（指令文本），管不到模型自己写出来的手法名。
# 实测：模型在镜头描述里自己写了「35mm low car mount running at the same speed」——
# 这个词模型学习过、不需要指令教，但它会泄进画面。
# 所以输出侧用同一张表（`shotlang.TECH_PHRASE`）再清一遍。
#
# 注意：这里的替换词必须是**不带了载字**的名词短语。带了载字就会破语法：
# 「35mm low car mount」换成「35mm low a camera on a vehicle」就不成句了。
_TECH_META_REWRITE = [
    (re.compile(r"\b(?:pillow|yasujir(?:o|\u014d|\u014f)(?:[\s\-]?)(?:o|\u014d|\u014f)zu)\s+"
                r"(?:shot|cut|cutaway|motion|atmosphere)\b", re.I),
     "cutaway of place"),
    (re.compile(r"\b(?:pillow|yasujir(?:o|\u014d|\u014f)(?:[\s\-]?)(?:o|\u014d|\u014f)zu)\b", re.I),
     "cutaway of place"),
    (re.compile(r"\b3[-\s]shot\s+chop\b", re.I), "three-cut sequence"),
    (re.compile(r"\bthe\s+chop\b", re.I), "the cut sequence"),
    (re.compile(r"\bchop\b", re.I), "cut"),
]
_NEG_REWRITE = [
    # 中段的否定词是 H3 的雷：它读到 "never" 就会去找那个被否掉的东西。
    # 这些都是镜头描述里常出现的说法，逐条改成正向。
    (re.compile(r"\bnever quite steady\b", re.I), "always shifting by a hair"),
    (re.compile(r"\bnever still\b", re.I), "always drifting"),
    (re.compile(r"\bnever motionless\b", re.I), "always in motion"),
    (re.compile(r"\bnever (?:facing|towards|toward) the (?:camera|lens)\b", re.I),
     "turned away from the camera"),
    (re.compile(r"\bnever fully\b", re.I), "always only partly"),
    (re.compile(r"\b(?:he|she|they|the \w+)\s+(?:does not|doesn't|never|do not|don't)\s+pose[s]?\b", re.I),
     "stays absorbed in the moment"),
    (re.compile(r"\b(?:does not|doesn't|never|do not|don't)\s+(?:look|looks|stare|stares)\s+(?:at|into)\s+the\s+(?:camera|lens)\b", re.I),
     "looks past the lens"),
    (re.compile(r"\bno (?:fast|sudden|quick|abrupt) (?:movement|action|motion)s?\b", re.I),
     "movement stays slow and continuous"),
    (re.compile(r"\bis never crossed\b", re.I), "stays on one side"),
    (re.compile(r"\bnever frontal\b", re.I), "rear and side angles only"),
    (re.compile(r"\bnever violent\b", re.I), "gentle throughout"),
    (re.compile(r"\bnever (?:shows?|reveals?|cuts?)\b", re.I), "stays off the frame edge"),
]
_SOUND_HUMAN = re.compile(r"\b(breath\w*|pant\w*|sigh\w*|groan\w*|laugh\w*|exhal\w*|inhal\w*|"
                          r"murmur\w*|whisper\w*|gasp\w*)\b", re.I)


def _tc(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    m = int(seconds // 60)
    s = seconds - m * 60
    return f"{m:02d}:{s:06.3f}"


def _split_fields(prompt: str) -> tuple[str, str, str, str]:
    """→ (前缀, 描述区, 声音段, 模式)。模式为 t2v / ref2v。"""
    text = prompt or ""
    mode = "ref2v" if "detailed_description:" in text else "t2v"
    header = "detailed_description:" if mode == "ref2v" else "integrated_multimodal_description:"
    i_head = text.find(header)
    prefix = text[:i_head].rstrip() + "\n\n" if i_head > 0 else ""
    body_start = i_head + len(header) if i_head >= 0 else 0
    i_sound = text.find("overall_soundscape:")
    i_music = text.find("non_diegetic_music:")
    end_body = min([x for x in (i_sound, i_music) if x > 0] or [len(text)])
    body = text[body_start:end_body]
    sound = ""
    if i_sound > 0:
        sound = text[i_sound + len("overall_soundscape:"): (i_music if i_music > i_sound else len(text))]
    return prefix, body, sound.strip(), mode


def _clean_text(text: str) -> str:
    """删剪辑指令与否定指令；保留 "wears no hat" 这类名词性否定。"""
    out = []
    text = re.sub(r"\s+([.;,:])", r"\1", text or "")
    # Pass 2 自己已经写了 "the camera cuts to"，我们按切点又加了一遍 "the camera cuts to"。
    # 结果就是 "the camera cuts to the shot cuts to an 85mm…"，读起来像口吃。
    text = re.sub(r"\b(?:the camera |the shot )?cuts? to (?:the shot )?cuts? to\b",
                  "the camera cuts to", text, flags=re.I)
    text = re.sub(r"\bthe (?:shot|lens|frame|view) becomes\s+(a|an)\b",
                  r"the camera cuts to \1", text, flags=re.I)
    for sent in re.split(r"(?<=[.])\s+", text.strip()):
        if not sent.strip():
            continue
        sent = re.sub(r"\b(?:Opening|Closing) declaration(?: for (?:the )?cut)?:\s*", "", sent, flags=re.I)
        for pat, repl in _TECH_META_REWRITE:
            sent = pat.sub(repl, sent)
        # 通用手法名清洗（与请求边界同一张表）。模型自己写的手法名也要清。
        sent = _TECH_NAME_RE.sub(
            lambda m: TECH_PHRASE.get(_tech_phrase_of(m.group(0)), m.group(0)), sent)
        # 替换后的重复空格与失踩的孤立冠词（模型写「a low car mount」这种时会留下「a low」）
        sent = re.sub(r"\b(?:a|an|the)\s+(?=camera on a vehicle)", "", sent)
        sent = re.sub(r"\s{2,}", " ", sent)
        for pat, repl in _NEG_REWRITE:
            sent = pat.sub(repl, sent)
        if _NEG_START.match(sent.strip()) and "no human face" not in sent.lower():
            continue
        if _META.search(sent):
            sent = _META.sub("", sent)
            sent = re.sub(r"\s{2,}", " ", sent).strip(" ,;")
            sent = re.sub(r"[;,]\s*\.", ".", sent)
            sent = re.sub(r";\s*(?=$)", "", sent)
            sent = re.sub(r"\s+([.;,:])", r"\1", sent)
            if not sent or len(sent.split()) < 3:
                continue
        if _NEG_INLINE.search(sent):
            continue
        # 兜底：句子里还剩的 never 直接去掉。上面几条已经处理了会出事的搭配，
        # 剩下的（"the background never quite steady" 这类）去掉之后画面不受影响。
        sent = re.sub(r"\bnever\b\s*", "", sent)
        sent = re.sub(r"\s{2,}", " ", sent).strip()
        if not sent:
            continue
        out.append(sent)
    return " ".join(out).strip()


def _cut_lengths(seg: dict[str, Any], n_blocks: int) -> list[float]:
    cuts = seg.get("cuts") or []
    lens = [float(c.get("duration_s") or 0) for c in cuts if float(c.get("duration_s") or 0) > 0]
    dur = float(seg.get("duration_s") or 0)
    if len(lens) != n_blocks or not lens:
        lens = [dur / max(1, n_blocks)] * n_blocks
    return lens


def _render_ref(desc: str, sound: str, refs: list[CastSpec], title: str) -> str:
    """R2VA 头：告诉模型「图里是谁」，再给保留要求。原项目 director.py:604-624 同构。"""
    lines = ["subject_definitions:"]
    for i, s in enumerate(refs, 1):
        who = f"{s.name} ({s.epithet})" if s.epithet else s.name
        # 服装必须逐字复述：图上看得见，但 H3 的文本通道才管“这一段要不要换衣”。
        # 以前只写在 Pass2 的描述段里，正文用 <Subject 1> 指代时名字不出现，
        # 服装断言就整体落空（G08 在 s1/s2/s3/s5 报缺）——挂在主体定义行上最稳。
        cloth = [w for w in (s.wardrobe or []) if w][:7]
        wear = f", wearing {', '.join(cloth)}" if _is_human(s) and len(cloth) >= 3 else ""
        lines.append(f"<Subject {i}> is {who}{wear}, the visual content referenced from <Picture {i}>.")
    lines += ["", "summary:", f"[reference generation] {title}", "", "retention_analysis:"]
    for i, _s in enumerate(refs, 1):
        lines.append(f"<Subject {i}>: Full retention — appearance, clothing, accessories, and hairstyle unchanged.")
    lines += ["", f"detailed_description:\n{desc}", "", f"overall_soundscape:\n{sound}", "",
              "non_diegetic_music:\nN/A"]
    return "\n".join(lines)


def _appears_in(text: str, spec: CastSpec) -> bool:
    """该段是否出现这个人/物。人靠名字，产品靠描述里的实词（prompt 常写 the motorcycle 而不写 Bike）。"""
    if re.search(rf"\b{re.escape(spec.name)}\b", text or ""):
        return True
    if _is_human(spec):
        return False
    keys = [w for w in re.findall(r"[a-z]{5,}", (spec.description or "").lower())][:10]
    low = (text or "").lower()
    return any(k in low for k in keys)


def rewrite_prompt(
    prompt: str,
    seg: dict[str, Any],
    specs: list[CastSpec],
    style: str = "",
    *,
    first_segment: bool = False,
    ref_names: tuple[str, ...] = (),
    drop: dict[str, str] | None = None,
    scene_anchor: str = "",
    identity: tuple[str, ...] = (),
    dur_hints: list[float] | None = None,
    cut_plan: list[dict[str, Any]] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """把计划自己写的 prompt 改成指南语法，并按该段步调给切点重新定时。

    只做两件事：改说法、改切点时刻。**不新增镜头**；切点超配时只合并（内容全部保留）。
    `drop` 用于把没拿到图槽的主体编号换成文字指代（<Subject 2> → the motorcycle）。
    `identity` 是无参考图时的人物/产品定妆句（像谁、穿什么），写在所有镜头之前——
    模型读到的第一件事就该是「这是谁」，而不是第三镜里突然出现的一个名字。
    """
    for key, phrase in (drop or {}).items():
        prompt = prompt.replace(key, phrase)
    prefix, body, sound, mode = _split_fields(prompt)
    # 产品的模糊指代 → 具体型号。必须放在 drop 之后：`<Subject 2>` 已经被换成
    # "the machine"，这里再把它换成 "the Ducati SportClassic 1000"，编号才算真正落地。
    body = _canonize(body, specs)
    blocks: list[tuple[int, str]] = []
    marks = list(_BLOCK.finditer(body))
    preamble = body[: marks[0].start()].strip() if marks else body.strip()
    preamble = _clean_text(preamble)
    if scene_anchor:
        # 场景也必须有强锚：不是「一条海岸公路」，是「太平洋海岸公路 Big Sur 段、
        # Bixby Creek Bridge 之前那一段」。地名越具体，段与段之间越像同一个地方。
        preamble = f"{scene_anchor.strip()} {preamble}".strip()
    if identity:
        # 顺序：先地点、再人物、最后才是运镜。地点定了才有人站的地方。
        preamble = f"{preamble} {' '.join(x for x in identity if x)}".strip()
    # Pass 2 自己写的锚句和我们拼的那一份只留一句。
    preamble = _dedupe_sentences(preamble)
    # 任何入画的文字都会被画成乱码：表盘数字、车标、头盔品牌、车牌、路牌。
    # 这一句必须出现在每一段的段首，因为 H3 对「负面指令」只在段级 preamble 里才稳定生效。
    preamble = f"{preamble} {_NO_LETTERING}".strip()
    if not marks:
        blocks = [(1, _pose_strip(_clean_text(body)))]
    else:
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
            text = body[m.end(): end].strip()
            # 姿态句在这里删：Pass 2 很喜欢写「重心比车早半拍移动」，H3 照做就是三条腿。
            blocks.append((int(m.group(1)), _pose_strip(_clean_text(text))))

    # ---- 切点计划 ----
    # shotlang 已经算好了这一段该切几刀、每刀多长、哪一刀是枕镜。
    # 这里做三件事：把模型多写的刀并回计划、把模型少写的刀按计划补上
    # （补的正是枕镜，所以 TECH-01 的「每段至少一记换气」不会因为模型偷懒而丢）、
    # 然后把计划里的时长按比例落到时间码上。
    plan = list(cut_plan or [])
    target = len(plan) or None
    blocks = _split_multi_shot(blocks)
    raw_n = len(blocks)
    if target:
        for p in range(len(blocks), target):
            blocks.append((p + 1, str((plan[p] or {}).get("focus") or "")))
    keep = {i for i, b in enumerate(plan) if b.get("pillow")}
    blocks = _conform_cuts(blocks, seg, target=target, keep=keep)
    # 模型多写了一刀、并刀之后，枕镜那一格可能被并掉——把计划里的枕镜写回那一格。
    # 计划里的枕镜是本片自己的素材（路面、海面、锁芯上的光），比模型临时编的更贴；
    # 模型刀数正好时不动它的文本（模型写得可能更细）。
    if raw_n > (target or raw_n):
        for i in keep:
            txt = str((plan[i] or {}).get("focus") or "")
            if txt and 0 <= i < len(blocks):
                blocks[i] = (blocks[i][0], txt)
    hints = ([float((plan[i] or {}).get("dur") or 0.0) for i in range(len(blocks))]
             if plan else list(dur_hints or []))
    lens = _conform_lens(float(seg.get("duration_s") or 0), len(blocks),
                          float(seg.get("energy") or 0.4), hints=hints)
    # 定妆句里也有名字：只看 body 会把「这一段只有 POV、人不在镜头里」的段判成没人，
    # 于是服装串一句都不补，G08 立刻红。谁在场要连段首的定妆句一起看。
    present = [s for s in specs
               if _is_human(s) and re.search(rf"\b{re.escape(s.name)}\b", f"{preamble}\n{body}")]
    refs = [s for s in specs if s.master and s.name in ref_names][:2]

    rendered: list[str] = []
    cuts: list[dict[str, Any]] = []
    cursor = 0.0
    for idx, (num, text) in enumerate(blocks):
        text = _CUT_LEAD.sub("", text).strip()
        text = re.sub(r"^\d{1,2}:\d{2}(?:\.\d{1,3})?\s*,?\s*", "", text)
        if idx == 0:
            # 首镜不加时间码；标出谁是谁、站哪边、穿什么
            head = text
            for spec in present:
                head = _label_once(head, spec)
            if first_segment and len(present) >= 2:
                head = _blocking(head, present)
            head = _reassert_wardrobe(head, present)
            head = head[0].upper() + head[1:] if head else head
            rendered.append(f"[Shot {num}] {head}".strip())
        else:
            rendered.append(f"[Shot {num}] At {_tc(cursor)}, the camera cuts to {_cut_join(text)}".strip())
        length = float(lens[idx]) if idx < len(lens) else 0.0
        cuts.append({
            "index": idx + 1,
            "start_s": round(cursor, 3),
            "duration_s": round(length, 3),
            "lens": "",
            # 枕镜标记：G03 的「段内同速」要把枕镜排除在外——
            # 枕镜本来就是标点，它跟剧情镜的时长差得开，正是设计要的。
            "pillow": bool(plan and idx < len(plan) and (plan[idx] or {}).get("pillow")),
        })
        cursor += length

    desc = "\n".join([x for x in [preamble] + rendered if x])
    desc = re.sub(r";\s*(?=\n|$)", "", desc)
    desc = re.sub(r"[;,]+\s*\.\s*", ". ", desc)
    desc = re.sub(r"\ba (?=(?:8\d|11\d|18\d)mm\b)", "an ", desc)
    fixed_sound = _fix_sound(sound, present)
    if not refs and mode == "ref2v":
        # 这一段不挂参考图（空镜 / 局部物件 / 远景小点）：丢掉 subject_definitions，
        # 并把字段名换成 T2VA 的。留着 `detailed_description:` 会让下游按 R2VA 解析
        # ——一个没有图的 R2VA，H3 拿不到主体定义，画面就会飘。
        prefix = ""
        mode = "t2v"
    if refs:
        text = _render_ref(desc, fixed_sound, refs, str(seg.get("title") or ""))
    elif mode == "ref2v":
        text = f"{prefix}detailed_description:\n{desc}\n\noverall_soundscape:\n{fixed_sound}\n\nnon_diegetic_music:\nN/A"
    else:
        text = f"integrated_multimodal_description:\n{desc}\n\noverall_soundscape:\n{fixed_sound}\n\nnon_diegetic_music:\nN/A"
    return text, cuts


_CUT_VERB = re.compile(
    r"^(a|an)\s+(.{4,70}?)\s+(finds|holds|frames|catches|shows|reveals|registers|watches)\b",
    re.I,
)


def _cut_join(text: str) -> str:
    """`cuts to a 135mm ECU finds the helmet` 读不通：第二个谓语要补个 that。"""
    return _CUT_VERB.sub(lambda m: f"{m.group(1)} {m.group(2)} that {m.group(3)}", text, count=1)


_LENS_SPEC = re.compile(r"\b\d{2,3}mm\b", re.I)


def _split_multi_shot(blocks: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """一个 [Shot] 块里塞进两三个镜头，模型只能挑一个演——于是画面就脏了。

    s1 的第二块同时写了「35mm 路边广角」和「100mm 护栏螺栓推近」，
    生成结果是一条带着白色色带和锯齿重影的怪路。凡是块里出现第二个焦距，
    就在那一句的句首切开，交给 _conform_cuts 按步调重新限量。
    """
    out: list[str] = []
    for _num, text in blocks:
        hits = [m.start() for m in _LENS_SPEC.finditer(text)]
        if len(hits) >= 2:
            cut_at = -1
            for m in re.finditer(r"[.;:]\s+", text[: hits[1]]):
                cut_at = m.end()
            if cut_at > 30:
                out.append(text[:cut_at].strip())
                out.append(text[cut_at:].strip())
                continue
        out.append(text)
    return [(i + 1, t) for i, t in enumerate(out)]


def _band(energy: float) -> tuple[float, float]:
    for limit, lo, hi, _pace in CUT_RANGE:
        if energy <= limit:
            return lo, hi
    return 1.3, 2.3


def _conform_cuts(blocks: list[tuple[int, str]], seg: dict[str, Any],
                   target: int | None = None,
                   keep: set[int] | None = None) -> list[tuple[int, str]]:
    """切点数超过该步调允许的上限时，只合并相邻两镜，直到落回区间。

    上限优先用 shotlang 排好的切点计划（`target`）；没有计划时才按
    curve.shot_count（原项目 TECH-03：4-6s 两刀，6-10s 两到四刀）现算。
    原来用的是曲线切距表，慢段下限 2.6s，把 7.5s 的一段压成两刀——
    于是整片都压在同一个距离上，看着像一段段素材而不是一部被调度过的电影。

    `keep` 是要保住的刀位（段内枕镜）。合并时优先绕开它：枕镜被并掉，
    这一段的换气就没了（TECH-01）。
    """
    dur = float(seg.get("duration_s") or 0)
    energy = float(seg.get("energy") or 0.5)
    if target:
        n_max = max(1, int(target))
    else:
        n_max = max(2, min(4, shot_count(dur, energy) + 1))
    protect = set(keep or ())
    blocks = list(blocks)
    while len(blocks) > n_max:
        # 合并内容最短的一对，尽量少损失信息
        cands = [i for i in range(len(blocks) - 1)
                 if i not in protect and (i + 1) not in protect]
        if not cands:
            cands = list(range(len(blocks) - 1))
        idx = min(cands,
                  key=lambda i: len(blocks[i][1]) + len(blocks[i + 1][1]))
        a, b = blocks[idx], blocks[idx + 1]
        raw = b[1].strip()
        tail = _CUT_LEAD.sub("", raw).strip()
        tail = re.sub(r"^\d{1,2}:\d{2}(?:\.\d{1,3})?\s*,?\s*", "", tail)
        # b 以 "the shot becomes an 85mm ..." 开头时，"The camera drifts to" 接不住它，
        # 会拼出 "drifts to the shot becomes an 85mm"。这种情况退回句号直连。
        was_shot_spec = bool(_SHOT_BECOMES.match(tail))
        if was_shot_spec:
            tail = _SHOT_BECOMES.sub("", tail).strip()
        tail = tail[0].lower() + tail[1:] if tail else tail
        # 合并后不是硬切，是一次连续运镜：把切点改写成可拍的横移
        if was_shot_spec or not _CUT_LEAD.match(raw):
            merged = f"{a[1].rstrip(' .')}. {tail[:1].upper()}{tail[1:]}".strip()
        else:
            merged = f"{a[1].rstrip(' .')}. The camera drifts to {tail}".strip()
        # 合并要是又拼出「两个焦距」的块，模型会在两个构图之间来回摇摆。
        # 处理办法不是丢掉内容，而是把前一个镜头的焦距摘掉——它现在是一次连续运镜的起点。
        if len(_LENS_SPEC.findall(merged)) >= 2:
            head = _LENS_SPEC.sub("", a[1], count=1)
            head = re.sub(r"\b(?:static|locked-off|locked off)\s+", "", head, count=1)
            head = re.sub(r"\s{2,}", " ", head).strip().rstrip(" .,")
            merged = f"{head}, the camera drifting to {tail}".strip()
        blocks[idx: idx + 2] = [(a[0], merged)]
    return [(i + 1, text) for i, (_num, text) in enumerate(blocks)]


def _conform_lens(duration: float, n: int, energy: float,
                  hints: list[float] | None = None) -> list[float]:
    """把段长分给各个内切。

    规矩：
      1. **计划优先**。shotlang 已经按原项目手册算好了这一段的切点计划
         （每一刀多长、哪一刀是枕镜），那个计划就是这段的节奏，按比例落下来。
         以前这里只把「枕镜那一刀」当固定值，其余按权重摊——等于把算好的
         调度又搅散了，于是每一段都回到「一刀长一刀短」的模糊状态。
      2. 枕镜是换气不是内容：它必须比同段任何一刀都短。
      3. 没有计划时（老路径）：剧情镜之间也不许等分，相邻两刀至少差三分之一。
    """
    if n <= 0:
        return []
    plan = [float(h) for h in (hints or [])][:n]
    if len(plan) < n:
        plan += [0.0] * (n - len(plan))
    if sum(plan) > 0.5:
        s = sum(plan)
        lens = [x * duration / s for x in plan]
    else:
        weights = []
        for k in range(n):
            w = 1.0 + (0.18 if k % 2 == 0 else -0.14)
            if energy >= 0.7 and n >= 3:
                w += 0.06 * ((n - 1) / 2 - k)
            weights.append(w)
        total = sum(weights)
        lens = [max(0.35, duration * w / total) for w in weights]
    lens = [round(round(x / 0.05) * 0.05, 3) for x in lens[:-1]] + [0.0]
    lens[-1] = round(duration - sum(lens[:-1]), 3)
    return [round(x, 3) for x in lens]


def _label_once(text: str, spec: CastSpec) -> str:
    """第一次出现时补上「这个人是谁」，之后只留名字。"""
    if not spec.master and spec.anchors:
        # 段首定妆句已经写过「Mei is the rider」，镜头里再插一次就是结巴。
        return text
    if re.search(rf"\b{re.escape(spec.name)}\s*\(", text):
        return text
    pat = re.compile(rf"\b{re.escape(spec.name)}\b")
    m = pat.search(text)
    if not m:
        return text
    if text[m.end(): m.end() + 2] == "'s":
        # 「Mei (the rider)'s black-gloved thumb」：所有格后面塞注释会读成两个主语。
        # 段首的定妆句已经交代过她是谁，这里只留名字。
        return text
    label = f"{spec.name} ({spec.epithet})" if spec.epithet else spec.name
    return text[: m.start()] + label + text[m.end():]


def _blocking(text: str, present: list[CastSpec]) -> str:
    if re.search(r"screen-(?:left|right)", text, re.I):
        return text
    a, b = present[0], present[1]
    return f"{text} {a.name} holds {a.screen_side}, {b.name} holds {b.screen_side}."


_WARD_ARTICLES = {"a", "an", "the"}
# 连接词是语法胶水，不是服装本体。模型写「black leather racing suit, high mandarin collar」
# 和服装串里的「...with a high mandarin collar」指的是同一件衣服，不能因此判缺。
_WARD_CONNECTORS = {"with", "of", "over", "under"}
_WARD_WORD_RE = re.compile(r"[A-Za-z0-9]+")


def _ward_words(s: str) -> list[str]:
    """切词：保留大小写（型号词靠大小写判定），去掉冠词与连接词。"""
    return [w for w in _WARD_WORD_RE.findall(s or "")
            if w.lower() not in _WARD_ARTICLES and w.lower() not in _WARD_CONNECTORS]


def _is_model_word(w: str) -> bool:
    """像不像一个型号词：首字母大写（品牌/型号）或含数字。"""
    return bool(w) and (w[0].isupper() or any(c.isdigit() for c in w))


def _ward_eq(a: str, b: str) -> bool:
    """服装词相等判定。单复数差异不算换装：gloves / glove 是同一件。"""
    x, y = a.lower(), b.lower()
    if x == y:
        return True
    return x.rstrip("s") == y.rstrip("s") and min(len(x), len(y)) >= 4


def _wardrobe_hit(token: str, prompt: str) -> bool:
    """服装串是否出现在 prompt 里。

    两种情况都算命中：
      1. 归一化后逐字连续包含。
      2. 顺序子序列匹配，且**跳过的词里有型号词**。

    为什么要有第 2 条：cast 的服装串往往比它自己的锚更粗。
    cast 写「matte black full-face helmet」，锚里写的是
    「matte black Shoei X-Fourteen full-face」——模型照着锚写，
    变成「matte black Shoei X-Fourteen full-face helmet」。
    这是**更精确**，不是缺失。旧判据只做逐字包含，把这种情况判成缺装。

    第 2 条不能放宽成「随便跳过几个词」：那会让「matte black open-face helmet」
    也算命中——换成 3/4 盔是真正的服装漂移，必须被抓出来。
    所以限定：跳过的词最多 4 个，且其中至少有一个是型号词。
    """
    if not token:
        return True
    tw = _ward_words(token)
    pw = _ward_words(prompt)
    if not tw:
        return True
    if len(tw) == 1:
        return tw[0].lower() in {w.lower() for w in pw}
    # 规则 1：连续包含（冠词与标点已归一）
    low_tw = [w.lower() for w in tw]
    low_pw = [w.lower() for w in pw]
    for i in range(len(low_pw) - len(low_tw) + 1):
        if all(_ward_eq(low_pw[i + k], low_tw[k]) for k in range(len(low_tw))):
            return True
    # 规则 2：有序子序列 + 至多 4 个插入词 + 插入词里至少有一个型号词
    max_extra = 4
    memo: dict[tuple[int, int, int], bool] = {}

    def walk(i: int, j: int, extra: int, saw_model: bool) -> bool:
        if i == len(tw):
            return saw_model
        if j >= len(pw) or extra > max_extra:
            return False
        key = (i, j, extra)
        if key in memo:
            return memo[key]
        ok = False
        if _ward_eq(pw[j], tw[i]) and walk(i + 1, j + 1, extra, saw_model):
            ok = True
        if not ok and extra < max_extra and walk(
                i, j + 1, extra + 1, saw_model or _is_model_word(pw[j])):
            ok = True
        memo[key] = ok
        return ok

    return walk(0, 0, 0, False)


def _norm_words(s: str) -> str:
    s = re.sub(r"\b(?:a|an|the)\b", " ", (s or "").lower())
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _reassert_wardrobe(text: str, present: list[CastSpec]) -> str:
    """每段首镜把服装串逐字再说一遍——这是跨段一致性的唯一杠杆。

    无参考图的身份不在这里补：它已经在段首的定妆句里（_identity_block），
    在两处重复说同一个「像谁」只会把 prompt 撑爆，还会让模型把形容词当构图。
    """
    add = []
    low = _norm_words(text)
    for spec in present:
        if not spec.master:
            # 无图成员的服装已经在段首定妆句里逐字写过一遍；再写一次是重复，
            # 还会被 POV 重写和空镜剥离顺手删掉。有图的才需要在镜头里复述。
            continue
        missing = [t for t in spec.wardrobe if _norm_words(t) not in low]
        if missing:
            add.append(f"{spec.name} wears {', '.join(missing)}.")
    return (text + " " + " ".join(add)).strip() if add else text


def _identity_block(spec: CastSpec) -> str:
    """无参考图时的定妆句：先说「谁是谁」，再说「像谁 / 像哪台车」。

    有图靠 <Picture>，无图只能靠一句话把身份钉住。这句话要写在镜头之前、每段都写、
    一字不改——它是跨段一致性的唯一杠杆。写在镜头**里面**会出事：模型会把它当成
    那一镜的构图要求（「她的脸像巩俐」变成「画面里出现巩俐」）。
    """
    if spec.master or not spec.anchors:
        return ""
    body = " ".join(a if a.endswith(".") else a + "." for a in spec.anchors)
    if not _is_human(spec):
        return body
    # 服装串也要在这里逐字给全：POV 段、空镜段的镜头块会被重写/剥离，
    # 挂在 [Shot 1] 上的服装串保不住；挂在段首的这一句谁也动不了。
    wears = f"{spec.name} wears {', '.join(spec.wardrobe)}." if spec.wardrobe else ""
    return f"{spec.name} is {spec.epithet}. {body} {wears}".strip()


def _append_note(prompt: str, note: str) -> str:
    """把一句「全段通用」的说明接到描述区末尾（soundscape 之前）。

    不能挂到最后一镜里：最后一镜说「她的脸只在这一镜给镜头」，再补一句
    「全程头盔闭合」，模型会以为结尾要揭面。整段说明必须独立成句。
    """
    if not note:
        return prompt
    key = _norm_words(note)[:34]
    if key and key in _norm_words(prompt):
        return prompt
    m = re.search(r"\n\s*overall_soundscape:", prompt)
    if not m:
        return prompt.rstrip() + " " + note
    return prompt[:m.start()] + "\n" + note + prompt[m.start():]


# 中远景不许露脸：H3 在这个景别上会把五官糊成一团。全盔是唯一不穿帮的解法，
# 而且它本来就属于赛车服——所以不是规避，是造型。措辞必须是肯定的（写清楚有什么），
# 不是「no face」——否定的名词 H3 会照画。
# 「全盔」不够——模型会自己换成 3/4 盔再把面罩推上去（s4 就是这么漏出一张侧脸的）。
# 必须把「下巴护板」和「面罩锁死」写到，并且说清楚脸被整个挡住。
_FACE_NOTE = ("Throughout this shot the helmet is a closed full-face helmet with the chin bar "
              "locked and the visor down, the whole face covered behind dark glass.")


def _face_policy_note(text: str) -> str:
    return _append_note(text, _FACE_NOTE)


# 产品在 prompt 里的所有模糊叫法。这些词每出现一次，模型就多一次「重新想象这台车」的机会。
_VAGUE_PRODUCT = re.compile(
    r"\b(?:the|a|an|that|this|her|his|its)\s+"
    # 修饰词可以叠好几个："the sleek colour-contrasting motorcycle"
    r"(?:(?:colour-contrasting|color-contrasting|sleek|stylish|two-tone|striking|matte|"
    r"black|dark|chrome|polished)\s+){0,4}"
    r"(?:motorcycle|motorbike|bike|machine|vehicle)\b", re.I)

# 画面里的文字一定会被画成乱码：表盘刻度、车标、头盔品牌、车牌、路牌、贴纸。
# 唯一的解法是"什么都不许写"——不是"写对型号"。
_NO_LETTERING = (
    "Surfaces are clean: no lettering, no badges, no logos, no model names, no emblems, "
    "no number plates and no printed numbers anywhere on the machine, the helmet, the leathers or the road signs."
)

# 身体的**过程动作**。H3 演不出来，写进去只会得到三条腿和一个脱开的身体。
# 只删过程，不删静态事实（seated / standing / both boots flat 是姿势，不是动作）。
_POSE = re.compile(
    r",?\s*(?:"
    r"the body (?:folded|hunched|tucked|lowered)[^,.;]*"
    r"|(?:her|his|the rider'?s?) (?:weight|body|posture) (?:shifting|shifts|shifting forward|"
    r"moving|moves|folded|folding|lowers|lowered)[^,.;]*"
    r"|hanging off the inside[^,.;]*|hangs? off the inside[^,.;]*"
    r"|counter-?steer\w*[^,.;]*"
    r"|she (?:leans?|tucks?|crouches?|folds?|settles?|swings?)[^,.;]*"
    r"|folding forward[^,.;]*"
    r"|leaning (?:her|his) weight[^,.;]*"
    r")", re.I)


def _canonize(text: str, specs: list[CastSpec]) -> str:
    """把产品的模糊指代全部换成**具体型号**。

    「the motorcycle / the bike / the machine」这种词在十一段里出现了几十次，
    每一次都是模型重新发明这台车的机会——于是车身在段与段之间从复古跑车滑到现代街车。
    型号是唯一能跨段锁住外形的东西：它有确定的油箱形状、确定的座高、确定的轮圈。

    只在**第一次**出现时写全名，之后用短名（去掉品牌前缀），否则每句都拖一个长名字，
    读起来像库存清单。
    """
    for spec in specs:
        if _is_human(spec) or not spec.model:
            continue
        full = spec.model.strip()
        parts = full.split()
        # "Ducati SportClassic 1000" → "SportClassic 1000"：去掉品牌前缀，保留能认形的部分。
        short_name = " ".join(parts[1:]) if len(parts) >= 3 else full
        seen = {"n": 0}

        def _sub(m: re.Match[str]) -> str:
            # 「The motorcycle **is a** Ducati SportClassic 1000」是定义句，不是指代。
            # 换成「the Ducati ... is a Ducati ...」会读成同义反复。
            tail = text[m.end():m.end() + 70]
            if re.match(rf"\s+(?:is|was)\s+(?:an?\s+)?{re.escape(full)}", tail, re.I):
                return m.group(0)
            seen["n"] += 1
            return f"the {full}" if seen["n"] == 1 else f"the {short_name}"

        text = _VAGUE_PRODUCT.sub(_sub, text)
    return text


def _dedupe_sentences(text: str) -> str:
    """同一句锚定义段落里出现两遍时只留一遍。

    Pass 2 读了「无图必须带强锚」的指令，会自己写一句 "The motorcycle is a …"；
    我们又在段首拼了一次同样的话。两句一模一样连在一起，读起来像卡带。
    """
    parts = re.split(r"(?<=[.!?])\s+", text)
    out: list[str] = []
    seen: set[str] = set()
    for x in parts:
        key = _norm_words(x)[:80]
        if key and key in seen:
            continue
        seen.add(key)
        out.append(x)
    return " ".join(out)


def _pose_strip(text: str) -> str:
    """删掉身体的过程动作，只留机位与速度。

    实测：写「重心比车早半拍移动」→ 模型让人和车脱开；写「身体挂在弯内侧」→ 三条腿。
    运动感应该由**镜头怎么动、背景怎么流**承担，而不是由骑手怎么扭承担。
    """
    out = _POSE.sub("", text)
    out = re.sub(r",\s*,", ",", out)
    out = re.sub(r"\s{2,}", " ", out)
    out = re.sub(r",?\s*\band\b\s*\.", ".", out)
    return out.strip()


def _subject_map(prompt: str, specs: list[CastSpec]) -> dict[str, str]:
    """从 subject_definitions 里读出 <Subject N> 到底是谁。

    以前是按「有图的成员顺序」硬猜的——一张图都没有时这个列表是空的，
    于是 `<Subject 1>` 原样留在 T2V 的 prompt 里：模型读到一个没有定义的编号，
    画面里就会出现一个没有身份的人。定义是 Pass 2 自己写的，直接读它最可靠。
    """
    defs = re.findall(r"<Subject\s+(\d+)>\s+is\s+([^,\n]+)", prompt or "")
    by_name = {s.name.lower(): s for s in specs}
    out: dict[str, CastSpec] = {}
    for num, raw in defs:
        head = raw.strip().strip(".,;")
        spec = by_name.get(head.lower())
        if not spec:
            spec = next((s for s in specs if s.name.lower() in head.lower()), None)
        if not spec:
            spec = next((s for s in specs
                         if s.epithet and s.epithet.lower().strip() and s.epithet.lower() in head.lower()), None)
        if not spec and re.search(r"\b(motorcycle|motorbike|machine|bike|car|vehicle)\b", head, re.I):
            # 定义写成「the motorcycle」这种泛称时，全片只有一个产品就直接认领它
            prods = [s for s in specs
                     if not _is_human(s) and (s.role or "").lower() != "place"]
            if len(prods) == 1:
                spec = prods[0]
        if not spec:
            continue
        out[f"<Subject {num}>"] = spec
    return out


def _drop_map(tags: dict[str, CastSpec], refs: list[str], *, empty: bool) -> dict[str, str]:
    """编号 → 文字。空镜段里人不在画面，只能写「画外的车/人」，不能写名字。"""
    out: dict[str, str] = {}
    for tag, spec in tags.items():
        if spec.name in refs:
            continue
        if _is_human(spec):
            # 人必须留名字（G09「谁是谁」就是靠名字判的）；空镜段留「the rider」，
            # 因为这时候她的引擎声在画外，人不在画面里。
            out[tag] = (spec.epithet or spec.name) if empty else spec.name
        else:
            # 「Bike」这个词进到句子里会变成「Bike swings a leg over」。
            out[tag] = "the machine" if empty else (spec.epithet or spec.name)
    return out


def _fix_sound(sound: str, present: list[CastSpec]) -> str:
    text = re.sub(r"\b(music|score|soundtrack|melody|underscore)\b[^.;]*[.;]?", "", sound or "", flags=re.I)
    text = re.sub(r"\s{2,}", " ", text).strip(" ,;")
    if not text:
        text = "steady room tone and distant weather under the scene."
    if present and not _SOUND_HUMAN.search(text):
        text = text.rstrip(" .") + ". Quiet breathing stays audible under it."
    text = text[0].upper() + text[1:] if text else text
    if not text.endswith((".", "!", "?")):
        text += "."
    return text


# ---------------------------------------------------------------- 计划整形
def _timing_pair(timing: str) -> tuple[float, float] | None:
    m = re.findall(r"(\d+(?:\.\d+)?)\s*s?", timing or "")
    if len(m) >= 2:
        return float(m[0]), float(m[1])
    return None


def normalize_plan(plan: dict[str, Any], curve: Curve, specs: list[CastSpec]) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    cursor = 0.0
    for i, shot in enumerate(plan.get("shots") or []):
        dur = round(float(shot.get("duration_s") or 0), 3)
        sec = curve.sections[i] if i < len(curve.sections) else curve.sections[-1]
        cuts: list[dict[str, Any]] = []
        subs = shot.get("sub_shots") or []
        pair = _timing_pair(subs[0].get("timing") if subs else "")
        n = max(1, len(subs))
        bounds = [0.0]
        if subs and all(_timing_pair(s.get("timing") or "") for s in subs):
            bounds = [0.0] + [round(_timing_pair(s["timing"])[1], 3) for s in subs]  # type: ignore[index]
        else:
            bounds = [round(dur * k / n, 3) for k in range(n + 1)]
        for k in range(n):
            start = bounds[k] if k < len(bounds) else 0.0
            end = bounds[k + 1] if k + 1 < len(bounds) else dur
            cuts.append({
                "index": k + 1,
                "start_s": round(start, 3),
                "duration_s": round(max(0.1, end - start), 3),
                "lens": subs[k].get("lens") if k < len(subs) else "",
            })
        segments.append({
            "id": f"s{i + 1}",
            "index": i + 1,
            "title": shot.get("title") or f"Segment {i + 1}",
            "section": shot.get("section") or "",
            "intent": shot.get("intent") or "",
            "camera": shot.get("camera") or "",
            "cast": [s.name for s in specs if re.search(rf"\b{re.escape(s.name)}\b", shot.get("prompt") or "")],
            "plan_cast": [str(n) for n in (shot.get("cast") or []) if str(n)],
            "duration_s": dur,
            "start_s": round(cursor, 3),
            "end_s": round(cursor + dur, 3),
            "energy": sec.energy,
            "pace": sec.pace,
            "weight": sec.weight,
            "cuts": cuts,
            "cut_count": len(cuts),
            "prompt": shot.get("prompt") or "",
        })
        cursor += dur
    return segments


_NON_HUMAN_ROLES = {"product", "item", "place", "location", "set", "vehicle"}


def _is_human(spec: CastSpec) -> bool:
    """产品/场地不适用「七件服装」，它们靠外形 token 而不是穿着被复述。"""
    return (spec.role or "").strip().lower() not in _NON_HUMAN_ROLES


def gates(segments: list[dict[str, Any]], curve: Curve, specs: list[CastSpec],
          target_s: float, pacing: dict[str, Any], *,
          designs: list[Design] | None = None,
          lang: dict[str, Any] | None = None,
          brief: dict[str, Any] | None = None,
          cont: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    z = pacing.get("measured") or {}
    humans = [s for s in specs if _is_human(s)]

    def add(code: str, ok: bool, detail: str, basis: str) -> None:
        rows.append({"code": code, "ok": bool(ok), "detail": detail, "basis": basis})

    total = round(sum(s["duration_s"] for s in segments), 2)
    add("G01 总时长", abs(total - target_s) <= max(0.1, target_s * 0.01),
        f"{total}s vs {target_s}s", "user:dur")
    add("G02 段长区间", all(1.5 <= s["duration_s"] <= 10.0 for s in segments),
        f"{min((s['duration_s'] for s in segments), default=0)}–"
        f"{max((s['duration_s'] for s in segments), default=0)}s", "H3 1.5–10s")

    add("G03 段内同速", pacing.get("same_speed_ok"),
        "；".join(x for x in pacing.get("issues") or [] if "快慢混排" in x) or "每段最长/最短 ≤ 1.9",
        "一段一步调")
    add("G04 段间对比", pacing.get("contrast_ok"),
        f"切距跨度 {z.get('cut_spread')}×，相邻变化 {z.get('adjacent_changes')} 处",
        "快慢有对比")
    add("G05 能量反向", pacing.get("direction_ok"),
        f"能量-切距 r={z.get('energy_vs_cut_r')}（高潮应更短）", "剧情编排")
    add("G06 非等分", pacing.get("uneven_ok"),
        f"段长 σ={z.get('duration_stdev')}s", "非机械切分")

    bad_cast = []
    for spec in humans:
        if not spec.name or len(spec.wardrobe) < 5:
            bad_cast.append(f"{spec.name}:{len(spec.wardrobe)}件")
    add("G07 cast 描述", not bad_cast,
        "；".join(bad_cast) or f"{len(humans)} 人各 ≥5 件逐字服装", "cast 必有描述")

    miss_token, miss_label = [], []
    for seg in segments:
        low = _norm_words(seg["prompt"] or "")
        for spec in humans:
            if spec.name not in seg["cast"]:
                continue
            if any(not _wardrobe_hit(t, seg["prompt"] or "") for t in spec.wardrobe):
                miss_token.append(f"{seg['id']}/{spec.name}")
            if spec.name.lower() not in (seg["prompt"] or "").lower():
                miss_label.append(f"{seg['id']}/{spec.name}")
    add("G08 逐字服装", not miss_token, "缺：" + ", ".join(miss_token[:4]) if miss_token else "全部命中",
        "七柱 #3")
    add("G09 谁是谁", not miss_label, "缺：" + ", ".join(miss_label[:4]) if miss_label else "每段有名有姓",
        "cast 标注")

    no_tc, bad_cut = [], []
    for seg in segments:
        p = seg["prompt"]
        if re.search(r"\[Shot\s+1\]\s*\d{1,2}:\d{2}", p):
            no_tc.append(seg["id"])
        for m in re.finditer(r"\[Shot\s+(\d+)\]", p):
            if int(m.group(1)) == 1:
                continue
            tail = p[m.end(): m.end() + 28]
            if not re.match(r"\s+At\s+\d{1,2}:\d{2}\.\d{3},", tail):
                bad_cut.append(seg["id"])
                break
    add("G10 首镜无时间码", not no_tc, ", ".join(no_tc) or "全部合规", "Guide §4.2")
    add("G11 切点语法", not bad_cut, ", ".join(bad_cut) or "At 00:03.000, the camera cuts to …",
        "Guide §4.2")

    sound_bad = []
    for seg in segments:
        m = re.search(r"overall_soundscape:\s*(.+?)(?:\n\s*non_diegetic_music:|$)", seg["prompt"], re.S)
        text = (m.group(1).strip() if m else "")
        sents = [x for x in re.split(r"(?<=[.!?])\s+", text) if x.strip()]
        sources = [x for x in re.split(r"[,;]", text) if len(x.strip()) > 3]
        has_music = bool(re.search(r"\b(music|score|soundtrack)\b", text, re.I))
        if not (1 <= len(sents) <= 4) or len(sources) < 3 or has_music:
            sound_bad.append(f"{seg['id']}({len(sents)}句/{len(sources)}源)")
    add("G12 声音三类", not sound_bad, ", ".join(sound_bad) or "1–4 句，≥3 声源，无音乐词", "Guide §4.6")
    add("G13 配乐留空", all("non_diegetic_music:\nN/A" in s["prompt"] for s in segments),
        "全部 N/A", "Guide §4.7")

    neg = [s["id"] for s in segments
           if re.search(r"\b(do not|never|avoid|no fast|without any)\b", s["prompt"], re.I)]
    add("G14 无否定指令", not neg, ", ".join(neg) or "全部正向", "Guide §4.4")
    meta = [s["id"] for s in segments
            if re.search(r"as the cut approaches|before the transition|the cut takes place", s["prompt"], re.I)]
    add("G15 无剪辑指令", not meta, ", ".join(meta) or "全部干净", "Guide §4.2")

    # G43 手法元词零残留：导演语法里的**类别名**不是画面。
    # 「pillow cutaway」「3-shot chop」这类词一旦被模型抄进镜头描述，
    # H3 就照着名词去找实体——pillow 画出枕头，chop 画出斧劈。
    # 判据：最终 prompt 里不能出现任何调度术语本身。
    tech_leak: list[str] = []
    _LEAK = re.compile(
        r"\b(?:pillow|yasujir(?:o|\u014d|\u014f)(?:[\s\-]?)(?:o|\u014d|\u014f)zu|3[-\s]shot\s+chop|the\s+chop|"
        r"atmospheric\s+cutaway|establishing\s*\+\s*rack\s+focus|contact\s+detail|"
        r"lateral\s+tracking|orbital\s+arc|slow\s+creep[-\s]?in|rack\s+focus|"
        r"pedestal\s*&\s*crane|pull[-\s]out\s+reveal|car\s+mount|"
        r"forward\s+lead\s+tracking|rear\s+follow|foreground\s+obstruction|"
        r"handheld\s+organic\s+breathing|motivated\s+push[-\s]?in)\b",
        re.I,
    )
    for seg in segments:
        hits = sorted({m.group(0).lower() for m in _LEAK.finditer(seg["prompt"] or "")})
        if hits:
            tech_leak.append(f"{seg['id']}({', '.join(hits[:3])})")
    add("G43 无手法元词", not tech_leak,
        ", ".join(tech_leak[:5]) or "画面里只有画面，没有调度术语", "H3 语义安全")

    # ---- 导演手法：这一组是为「没有空镜、没有电影感」补的，测的是实际 prompt
    if lang:
        empt = lang.get("empty_index") or []
        add("G16 空镜配额", bool(lang.get("quota_ok")),
            f"{len(empt)}/{len(segments)} 段 = {float(lang.get('empty_share') or 0):.0%}"
            f"（段 {', '.join(str(x) for x in empt)}）", "shotlang §1")
        add("G17 开场建立", bool(lang.get("opening_establish")),
            "第 1 段无人 + EWS/LS" if lang.get("opening_establish") else "第 1 段不是无人建立镜头",
            "shotlang §1")
        add("G18 收尾大景", bool(lang.get("closing_wide")),
            "末段 EWS/LS，主体变小" if lang.get("closing_wide") else "末段没有大景别，收在近处",
            "shotlang §1")
        seen = lang.get("sizes_seen") or {}
        add("G19 景别覆盖", bool(lang.get("spread_ok")),
            f"{lang.get('size_kinds', 0)} 种 / ECU·INSERT {lang.get('ecu_count', 0)} 次："
            + (", ".join(f"{k}×{v}" for k, v in sorted(seen.items())) or "—"), "shotlang §2")
        add("G20 机位变化", bool(lang.get("camera_ok")),
            f"{len(lang.get('cameras') or [])} 种：{', '.join(lang.get('cameras') or []) or '—'}",
            "shotlang §2")
        add("G21 相邻景别", bool(lang.get("adjacent_ok")),
            f"相邻同景别 {lang.get('adjacent_same', 0)} 处", "shotlang §2")

    fl2v_n = sum(1 for s in segments if s.get("fl2v"))
    allow = bool((brief or {}).get("allow_fl2v"))
    add("G22 模板纪律", fl2v_n == 0 or allow,
        f"fl2v {fl2v_n} 段" + ("（brief 显式允许）" if allow else "（短片不使用 FL2V）"), "用户规则")
    if designs:
        lights = {d.light for d in designs if d.light}
        add("G23 光色三弧", len(lights) >= 2,
            f"{len(lights)} 种光：{' / '.join(sorted(lights)[:3])}", "shotlang §3")

    # ---- 连贯性：这一组是为「分镜接不上、人物凭空出现」补的，测的是实际 prompt
    if cont:
        add("G24 介绍阶梯", bool(cont.get("intro_ok")),
            f"首个人物段 s{cont.get('first_human')}，其前 {cont.get('prior_empty')} 段空镜，"
            f"人车同框 {'✓' if cont.get('intro_two_shot') else '✗'}", "continuity §1")
        add("G25 运动方向", int(cont.get("dir_flips") or 0) == 0,
            f"方向反转 {cont.get('dir_flips')} 次（全片同一方向）", "continuity §2")
        add("G26 三十度规则", int(cont.get("same_size_cuts") or 0) == 0,
            f"同景别同机位硬切 {cont.get('same_size_cuts')} 处", "continuity §3")
        add("G27 换场转场", int(cont.get("geo_gaps") or 0) == 0,
            f"地理段 {' → '.join(cont.get('geos') or [])}；缺口 {cont.get('geo_gaps')} 处",
            "continuity §4")
        add("G28 主观镜头动机", int(cont.get("pov_unmotivated") or 0) == 0,
            f"失据 {cont.get('pov_unmotivated')} 处（POV 前必须有人在看）", "continuity §5")
        add("G29 声音桥", int(cont.get("sound_bridges") or 0) >= max(1, len(segments) - 2),
            f"{cont.get('sound_bridges')}/{cont.get('bridges_expected')} 个段界有下一段的声音先到",
            "continuity §6")
        add("G30 细节先于出发", bool(cont.get("detail_before_departure")),
            "insert 在人物跑起来之前" if cont.get("detail_before_departure") else "细节段在出发段之后",
            "continuity §7")

    # ---- 一致性：无参考图必须有强锚；人脸只能出现在单独一段
    unanchored = [s.name for s in specs
                  if (s.role or "").lower() != "place" and not s.master and len(s.anchors) < 2]
    add("G31 无图强锚", not unanchored,
        "缺锚：" + ", ".join(unanchored[:4]) if unanchored else
        "无图成员均有 ≥2 条强锚（像某片某人 / 某景点）", "用户规则 #1")
    miss_anchor = []
    for s in specs:
        if s.master or (s.role or "").lower() == "place" or not s.anchors:
            continue
        key = _norm_words(s.anchors[0])[:36]
        for seg in segments:
            if s.name in (seg.get("cast") or []) and key not in _norm_words(seg["prompt"]):
                miss_anchor.append(f"{seg['id']}/{s.name}")
    add("G32 锚随段走", not miss_anchor,
        "锚未随段：" + ", ".join(miss_anchor[:4]) if miss_anchor else "每个出现该成员的段都带同一条强锚",
        "用户规则 #1")

    face_segs = [s for s in segments if s.get("face_shot")]
    figures = [s for s in segments if any(_is_human(x) and x.name in (s.get("cast") or []) for x in specs)]
    face_bad = []
    if len(face_segs) > 1:
        face_bad.append(f"露脸 {len(face_segs)} 段")
    for s in face_segs:
        w, h = (s.get("canvas") or [0, 0])
        # 露脸的时间 = 真正给脸的那一刀，不是整段。
        # 旧口径按整段算，于是段里多切两刀（主观 + 空气空镜）就把这条门顶红了；
        # 原项目的原意是「脸在屏幕上不超过 5 秒」。
        face_len = float(s["duration_s"])
        kk = next((j for j, x in enumerate(segments) if x["id"] == s["id"]), -1)
        dd = designs[kk] if designs and 0 <= kk < len(designs) else None
        if dd:
            shown = [b.dur_hint for b in dd.beats if b.face == "shown"]
            if shown:
                face_len = max(shown)
        if face_len >= 5.0:
            face_bad.append(f"{s['id']} 露脸时长 {face_len:.1f}s ≥5s")
        if w * h < 2_000_000:
            face_bad.append(f"{s['id']} 画布 {w}x{h} <2.0MP")
    for s in figures:
        if s.get("face_shot"):
            continue
        # 只有「手 / 局部」的段不算有人脸风险：一只戴手套的手没有五官可糊。
        # 门要测的是真正把人拍进去的段，否则这条门会逼着插入镜头也写全盔，画面反而变脏。
        k = next((j for j, x in enumerate(segments) if x["id"] == s["id"]), -1)
        d = designs[k] if designs and 0 <= k < len(designs) else None
        if d and not any(b.subject == "figure" and b.face != "shown" for b in d.beats):
            continue
        if not re.search(r"\b(helmet|visor|mask|from behind|back of the|back-facing|seen from behind)\b",
                         s["prompt"], re.I):
            face_bad.append(f"{s['id']} 中远景无背身/遮挡词")
    add("G33 人脸政策", not face_bad,
        "；".join(face_bad[:4]) if face_bad else
        f"唯一露脸段 {', '.join(s['id'] for s in face_segs) or '—'}：1080p 且 <5s，其余段背身/全盔",
        "用户规则 #2")

    scene = str((brief or {}).get("scene_anchor") or "").strip()
    if scene:
        key = _norm_words(scene)[:30]
        hit = sum(1 for s in segments if key in _norm_words(s["prompt"]))
        add("G34 场景锚", hit >= len(segments) - 1, f"{hit}/{len(segments)} 段带同一地名", "用户规则 #1")

    # G35 运动连续：车在跑的时候，段落必须连续地跑。
    # 上一版最刺眼的问题就是这个——run → 三段静止的海 → run。
    if cont:
        add("G35 运动连续", (int(cont.get("motion_breaks") or 0) == 0
                            and int(cont.get("still_in_speed") or 0) == 0
                            and int(cont.get("static_without_pass_by") or 0) == 0),
            f"速度链 {'/'.join(str(x) for x in (cont.get('speeds') or []))}；"
            f"断裂 {cont.get('motion_breaks')}、静止混入 {cont.get('still_in_speed')}、"
            f"固定机位未掠过 {cont.get('static_without_pass_by')}", "user rule #1 (motion)")

    # G36 动作密度：骑车的过程动作每多写一句，模型就多一次把人画坏的机会。
    # 只要机位、速度、背景写对了，观众读到的「她在骑」比任何姿态描写都强。
    _pose = re.compile(
        r"\b(body folded|weight shifting|weight shifts|hangs? off|hanging off|counter-?steer|"
        r"tucks? in|her posture|folding forward|leans into|leaning into)\b", re.I)
    dense = [(s["id"], len(_pose.findall(s["prompt"]))) for s in segments]
    over = [f"{i} 有 {c} 处" for i, c in dense if c > 1]
    add("G36 动作密度", not over,
        "；".join(over[:4]) if over else
        f"全片姿态句 {sum(c for _, c in dense)} 处（≤1/段），运动由机位与背景承担",
        "user rule #3 (natural motion)")

    # G37 型号统一：产品必须是同一个型号，不能一会儿「摩托车」一会儿「车」。
    # 只查镜头块——preamble 里的锚定义句本来就该写「The motorcycle is a …」。
    models = [x.model for x in specs if not _is_human(x) and getattr(x, "model", "")]
    if models:
        model = models[0]
        # 只要求「画面里真的有产品」的段写型号。开场的地理空镜、POV 看海、人脸特写里
        # 本来就没有车，强行要求它们写型号只会让文案变成库存清单。
        # 只看**具体部件**：泛称（machine / bike）在锚定义句里必然出现，拿它当线索
        # 会让每一段都被要求写型号，包括那张纯风景的开场。
        # "frame" 和 "engine" 是歧义词："inside the frame" 是画框，"engine at rest" 是声音。
        # 只认**不可能属于别的东西**的部件词，否则开场那张纯风景也会被要求写车型。
        # "painted" 也不能单列：路面标线是 "the painted centre line"，那是路，不是车。
        need = re.compile(
            r"\b(tank|paintwork|wheel|tyre|tire|trellis|headlight|exhaust|"
            r"fender|fairing|throttle|instrument|saddle)\b|\bframe under\b|"
            r"\bpaint(?:ed)?\s+(?:tank|panel|fender|body|side|bodywork)\b|"
            + re.escape(model.lower()), re.I)
        hits, vague, required = 0, [], 0
        for s in segments:
            shots = "\n".join(l for l in s["prompt"].split("\n") if l.strip().startswith("[Shot"))
            body = shots or s["prompt"]
            if not need.search(body):
                continue
            required += 1
            if model.lower() in body.lower():
                hits += 1
            # 「The motorcycle is a Ducati SportClassic 1000」是定义句：这里的类别名是
            # 必要的，不是模糊指代。只数**非定义句**里的泛称。
            n_vague = sum(
                1 for m in _VAGUE_PRODUCT.finditer(body)
                if not re.match(rf"\s+(?:is|was)\s+(?:an?\s+)?{re.escape(model)}",
                                body[m.end():m.end() + 70], re.I))
            if n_vague:
                vague.append(f"{s['id']}×{n_vague}")
        add("G37 型号统一", hits >= required and not vague,
            f"「{model}」出现在 {hits}/{required} 个含产品的段；模糊指代 {', '.join(vague) or '0'}",
            "user rule #2 (model as anchor)")

    # G38 内切调度：原项目 TECH-03「每段 2-4 个内切」。
    # 一段只有一刀 = 一整块素材，剪辑点全在段边界上，片子会像一组片段而不是一部电影。
    cut_bad = [f"{s['id']}={s.get('cut_count')}" for s in segments
               if not 2 <= int(s.get("cut_count") or 0) <= 4]
    add("G38 内切调度", not cut_bad,
        ", ".join(cut_bad) or "每段 2-4 刀",
        "original TECH-03")

    # G39 段内景别阶梯：相邻两刀不能「同景别 + 同机位」——那才是跳切。
    # 同景别但机位家族不同（航拍 → 侧跟）是原项目允许的：机位差已经超过 30 度。
    ladder_bad: list[str] = []
    same_size = 0
    for idx, s in enumerate(segments):
        beats = designs[idx].beats if designs and idx < len(designs) else []
        sizes = [b.size for b in beats]
        cams = [b.camera for b in beats]
        for k in range(1, len(sizes)):
            if sizes[k] == sizes[k - 1]:
                same_size += 1
            if sizes[k] == sizes[k - 1] and cams[k] == cams[k - 1]:
                ladder_bad.append(f"{s['id']}[{sizes[k-1]}+{cams[k-1]}]")
    add("G39 段内景别阶梯", not ladder_bad,
        (", ".join(ladder_bad[:5]) or f"无同景别同机位相邻；同景别不同机位 {same_size} 处"),
        "original TECH-03 / 30-degree rule")

    # G40 枕镜：原项目 TECH-01 的段内 Ozu 空镜。它是段与段之间的换气位，
    # 所以判据不是「每段都有」，而是「有人的段不能连续两段都不给观众换气」。
    pillow_missing: list[str] = []
    prev_figure_no_pillow = False
    # 只有"讲人的段"才需要换气。portrait 的主观→脸配对、peak 的刹车收束，
    # 都不能被一刀空镜拆开——它们自己的结构就是节奏。
    pillow_kinds = {"run", "push", "approach", "gear", "settle"}
    for idx, s in enumerate(segments):
        d = designs[idx] if designs and idx < len(designs) else None
        if not d or not d.beats or d.kind not in pillow_kinds:
            continue
        has = any(b.pillow for b in d.beats)
        if not has:
            if prev_figure_no_pillow:
                pillow_missing.append(s["id"] + "(连续)")
            prev_figure_no_pillow = True
        else:
            prev_figure_no_pillow = False
    add("G40 段内枕镜", not pillow_missing,
        ", ".join(pillow_missing) or "讲人的段之间没有连续两段缺枕镜",
        "original TECH-01")

    # G41 枕镜必须是全段最短的一刀。枕镜是换气不是内容——它要是跟剧情镜一样长，
    # 观众就没有换气的位置，这一段就还是「一刀接一刀的素材」。
    pillow_long: list[str] = []
    for idx, s in enumerate(segments):
        d = designs[idx] if designs and idx < len(designs) else None
        if not d or not d.beats:
            continue
        pl = [b for b in d.beats if b.pillow]
        if not pl:
            continue
        others = [b.dur_hint for b in d.beats if not b.pillow]
        avg = (sum(others) / len(others)) if others else 0.0
        for b in pl:
            # TECH-01：枕镜 1.5-2.5s；它可以比剧情镜长一点点（观众就在那儿换气），
            # 但不能长出一截——那是抢戏，不是换气。
            if not 1.35 <= b.dur_hint <= 2.6:
                pillow_long.append(f"{s['id']}({b.dur_hint:.2f}s 不在区间)")
            elif avg and b.dur_hint > avg * 1.25 + 1e-6:
                pillow_long.append(f"{s['id']}({b.dur_hint:.2f}s vs 剧情均值 {avg:.2f}s)")
    add("G41 枕镜时值", not pillow_long,
        ", ".join(pillow_long[:5]) or "每一记枕镜都在 1.5-2.5s 区间且不抢戏",
        "original TECH-01")

    # G42 手法覆盖：原项目手册 §2 的运镜调色板。光换景别不算调度——
    # 观众要看到的是「这一段换了机位家族、换了运动方式」。
    tech_kinds: dict[str, int] = {}
    thin: list[str] = []
    for idx, s in enumerate(segments):
        d = designs[idx] if designs and idx < len(designs) else None
        if not d or not d.beats:
            continue
        ts = {b.tech for b in d.beats if b.tech}
        for t in ts:
            tech_kinds[t] = tech_kinds.get(t, 0) + 1
        if len(ts) < 2:
            thin.append(f"{s['id']}({len(ts)})")
    add("G42 手法覆盖", len(tech_kinds) >= 8 and not thin,
        f"全片 {len(tech_kinds)} 种手法；手法不足 2 种的段：{', '.join(thin) or '无'}",
        "original manual §2")

    return rows


# ---------------------------------------------------------------- 主流程
def run_case(
    case: str,
    brief: dict[str, Any],
    packet: dict[str, Any],
    outdir: Path,
    *,
    log: Callable[[str], None] | None = None,
    tone: str = "heavy",
    bpm: int = 72,
    repost: bool = False,
    fast: bool = False,
) -> dict[str, Any]:
    say = log or (lambda _m: None)
    outdir.mkdir(parents=True, exist_ok=True)
    # Pass 1：先有「谁、要什么、怎么变」，再谈分段
    cast_seed = brief.pop("_cast", [])
    _write(outdir / "brief.json", brief)

    # 这部片自己的导演笔记：光弧、空镜母题、机位调色板、视觉纪律
    grammar = packet.get("grammar") or {}
    facts = [str(x) for x in (packet.get("facts") or []) if str(x).strip()]
    human_casts = sum(
        1 for c in cast_seed
        if str(c.get("role") or "").strip().lower()
        not in {"product", "item", "place", "location", "set", "vehicle"}
    )

    if repost and (outdir / "plan_raw.json").is_file():
        benchmark = json.loads((outdir / "benchmark.json").read_text(encoding="utf-8"))
        treatment = json.loads((outdir / "treatment.json").read_text(encoding="utf-8"))["treatment"]
        plan = json.loads((outdir / "plan_raw.json").read_text(encoding="utf-8"))
        say("[repost] 复用 plan_raw / treatment / benchmark，不调用 LLM")
    else:
        benchmark = benchmark_from_packet(packet)
        _write(outdir / "benchmark.json", benchmark)

        treatment = pass1_treatment(brief, cast_seed, benchmark, log=say, force=fast)
        _write(outdir / "treatment.json", {"treatment": treatment, "spine": spine_of(treatment)})

        # Pass 2：一次成篇，分段由曲线治理，镜头语言由 shotlang 治理
        curve = from_spine(spine_of(treatment), float(brief.get("duration_s") or 30),
                           bpm=bpm, tone=tone)
        _write(outdir / "curve.json", curve.to_dict())
        designs = plan_language(curve, brief, human_casts=human_casts, grammar=grammar)
        _write(outdir / "shotlang.json", {"designs": [d.to_dict() for d in designs]})
        plan = pass2_plan(brief, cast_seed, benchmark, treatment, curve, log=say,
                          designs=designs, grammar=grammar, facts=facts)
        _write(outdir / "plan_raw.json", plan)

    # 曲线：把叙事脊柱变成能量的起伏，再变成每段的时长与切点预算
    curve = from_spine(spine_of(treatment), float(brief.get("duration_s") or 30), bpm=bpm, tone=tone)
    _write(outdir / "curve.json", curve.to_dict())
    designs = plan_language(curve, brief, human_casts=human_casts, grammar=grammar)
    _write(outdir / "shotlang.json", {"designs": [d.to_dict() for d in designs]})

    first_prompt = ((plan.get("shots") or [{}])[0].get("prompt") or "")
    specs = freeze_cast(plan.get("cast") or cast_seed, treatment, benchmark, first_prompt, seed_cast=cast_seed)
    # 空镜 / 局部段会撞上 Director 的「cast 继承」（director.py:747-759）：**没写 cast 的段
    # 会自动继承相邻段或 lead**，参考图一挂，T2V 立刻变 R2V——空镜里必然多出女主角。
    # 所以不能置空，要给一个没有参考图的场地成员：cast 非空 → 不触发继承；
    # 无 master → valid_chars 为空 → ref_path=None → 仍然是 T2V。
    PLACE = "Place"
    if any(d.refs_off for d in designs) and not any(s.name == PLACE for s in specs):
        specs.append(CastSpec(name=PLACE, role="place", epithet="the place",
                              description="the location itself, no person in frame", wardrobe=[]))
    known = {s.name for s in specs}
    names = [s.name for s in specs if s.name != PLACE]

    segments = normalize_plan(plan, curve, specs)
    # 编号是全片一致的：某一段（尤其是空镜段）没写 subject_definitions，
    # 不代表 <Subject 2> 就失效了——它还是那台车。用全片的定义兜底。
    global_tags: dict[str, CastSpec] = {}
    for _s in segments:
        for _k, _v in _subject_map(_s["prompt"], specs).items():
            global_tags.setdefault(_k, _v)
    anchored = 0
    face_notes: list[str] = []
    for i, seg in enumerate(segments):
        # 谁在场，以 Pass 2 自己写的 cast 为准（它知道这一段有没有人、有没有产品）。
        # 以前只靠「prompt 里出没出现名字」判断，人名从不出现在 prompt 里，就把主角全丢了；
        # 产品又靠描述实词匹配，几乎每段都命中，于是 11 段全被标成单车——下游会全被推成 FL2V。
        seg["cast"] = [n for n in seg.get("plan_cast") or [] if n in known]
        if not seg["cast"]:
            seg["cast"] = [s.name for s in specs if _appears_in(seg["prompt"], s) and _is_human(s)]

        # 图槽分配：R2VA/FL2V 一共两个 <Picture>，FL2V 时 <Picture 1> 还是首帧。
        # 人 + 产品同场时把图槽全给人、产品改用文字描述（Pass 2 已写全颜色/材质/结构），
        # 否则 director 一见产品就把整段推成 FL2V（director.py:849-874），首帧变成产品图，
        # 人的身份反而丢了——第 10 段就是这么崩的。
        on_set = [s for s in specs if s.name in seg["cast"]]
        human_on = [s for s in on_set if _is_human(s)]
        humans = [s for s in human_on if s.master]
        products = [s for s in on_set if not _is_human(s)]
        slots = (humans or [s for s in products if s.master])[:2]
        refs = [s.name for s in slots]
        # 导演语法裁决：空镜 / 局部物件 / 远处小点，这一段不挂参考图。
        # 不挂图 = Director 侧走 T2V（cast 空 → ref_path=None）；同时避免 role=product
        # 的成员把整段推成 FL2V（director.py:854 只要见 product 成员就 is_fl2v=True）。
        d = designs[i] if i < len(designs) else None
        refs_off = bool(d and d.refs_off)
        if refs_off:
            slots, refs = [], []
        seg["cast_screen"] = [s.name for s in on_set]          # 记录本段实际有谁
        if refs_off:
            seg["cast"] = [PLACE]
        elif human_on:
            # 无参考图时也**必须写人**，不能退而写产品：director.py:843 只要这一段的
            # cast 里出现 role=product 的成员，就把整段推成 FL2V 并锁死 5.0s；
            # 而 FL2V 需要首尾帧，没有图的首尾帧只会拍出一段漂移的空镜。
            seg["cast"] = [s.name for s in (humans or human_on)]
        else:
            seg["cast"] = [s.name for s in products if s.master] or [PLACE]
        # 编号表要在剥人名**之前**读：strip 会把 subject_definitions 里带人名的那一行删掉，
        # 剩下的 <Subject 2> 就成了一个没有定义的编号，模型会照着它画一个「没身份的人」。
        subj_tags = _subject_map(seg["prompt"], specs) or global_tags
        if refs_off and d and d.empty:
            # 先剥人名、再转写：转写按剩余镜头重新定时，顺序反了 cuts 就对不上
            seg["prompt"] = strip_in_body(seg["prompt"], names)[0]
        drop = _drop_map(subj_tags, refs, empty=bool(d and d.empty))
        # 无参考图 = 没有 <Picture> 可挂，身份只剩一句话可以说。这句话放在**段首**、
        # 每段一字不改：先地点、再「她是谁/像谁」，最后才是这一镜怎么拍。
        # 局部细节段（gear）不挂参考图，但画面里全是产品本身：仪表、漆面、头盔。
        # 不把型号写进段首，这几镜就会变成「某个不知名零件的特写」。
        extra = ([x for x in specs if not _is_human(x) and x.model and x.name != PLACE]
                 if (d and d.kind == "gear") else [])
        identity = tuple(b for b in (_identity_block(x) for x in (on_set + extra)) if b)
        if identity:
            anchored += len(identity)
        text, cuts = rewrite_prompt(
            seg["prompt"], seg, specs,
            style=brief.get("style") or "",
            first_segment=(i == 0),
            ref_names=tuple(refs),
            drop=drop,
            scene_anchor=str(brief.get("scene_anchor") or ""),
            identity=identity,
            dur_hints=[b.dur_hint for b in (d.beats if d else [])],
            cut_plan=[{"dur": b.dur_hint, "pillow": b.pillow, "focus": b.focus}
                      for b in (d.beats if d else [])],
        )
        # 人脸政策：这一段有「人」（不是只有一只手），又没有分配露脸镜，就必须把
        # 全盔状态写死。漏掉一句，H3 就会在这个景别上给一张糊掉的脸。
        # 这句要等连贯性写完再接——否则它会被出口句顶到倒数第二句，读起来像构图要求。
        if human_on and d and any(b.face != "shown" and b.subject == "figure" for b in d.beats):
            face_notes.append(seg["id"])
        seg["prompt"] = text
        seg["refs"] = refs
        seg["cuts"] = cuts
        seg["cut_count"] = len(cuts)

    # 把设计落到**实际 prompt** 上：空镜段剥离人物主语、缺景别的地方补景别。
    # 必须放在转写之后、反测之前——否则门测的是计划字段，不是成片真正会用的文本。
    changes = apply_language(segments, designs, names, placeholder=PLACE)
    if changes:
        say(f"[语法] 落地 {len(changes)} 处：{changes[0]}" + (" …" if len(changes) > 1 else ""))

    # 分镜连贯性：把「段」接成「片」。语法层只管一段之内怎么取景，
    # 观众觉得「不流畅」是段与段之间没有接口——谁看谁、往哪个方向、从哪进从哪出、声音谁先到。
    links = build_links(designs)
    # 产品型号：连贯性层注入的句子也要说同一个型号，不能一段 "the machine" 一段型号。
    prod_model = next((x.model for x in specs
                       if not _is_human(x) and x.model and x.name != PLACE), "")
    joint = write_continuity(segments, designs, links,
                             subject=f"the {prod_model}" if prod_model else "")
    for seg in segments:
        if seg["id"] in face_notes:
            seg["prompt"] = _face_policy_note(seg["prompt"])
    if joint:
        say(f"[连贯] 接点 {len(joint)} 处：{joint[0]}" + (" …" if len(joint) > 1 else ""))
    cont = audit_continuity(segments, designs, links,
                            subject=f"the {prod_model}" if prod_model else "")
    _write(outdir / "continuity.json", {
        "links": [l.__dict__ for l in links], "audit": cont})

    # FL2V 默认关闭。它是硬广的「产品定版」工具：首尾帧把人物与运镜一起锁死，
    # 叙事短片没有任何一段需要它。只有 brief 显式写 allow_fl2v、该段只有产品没有人物、
    # 且是最后一段时才放行。另一条必须在 brief 层规避的：director.py:854 只要 kind
    # 含 "ad" 且是最后一段，就会无条件强推 FL2V 并把段长锁成 5.0s。
    allow_fl2v = bool(brief.get("allow_fl2v"))
    canvas = _CANVAS_32.get((str(brief.get("aspect") or "16:9"), str(brief.get("resolution") or "720p")))
    for i, seg in enumerate(segments):
        on_screen = seg.get("cast") or []
        has_product = any((not _is_human(s)) and s.name in on_screen for s in specs)
        has_human = any(_is_human(s) and s.name in on_screen for s in specs)
        fl2v = allow_fl2v and has_product and not has_human and i == len(segments) - 1
        seg["fl2v"] = bool(fl2v)
        # 运动状态落盘：渲染层与验收都靠它判断「这一段该不该动」。
        seg["speed"] = int(designs[i].speed) if i < len(designs) else 0
        if fl2v and canvas:
            seg["canvas"] = list(canvas)

    # 人脸政策：H3 在中远景会把脸糊掉，所以整片只允许一段露脸，且那一段必须
    # 单独用 1080p（2.0MP）生成、时长 <5s。其余段一律背身或全盔，脸不进中远景。
    face_canvas = _CANVAS_32.get((str(brief.get("aspect") or "16:9"), "1080p"))
    face_segs = []
    for i, seg in enumerate(segments):
        d = designs[i] if i < len(designs) else None
        if d and any(b.face == "shown" for b in d.beats):
            seg["face_shot"] = True
            if face_canvas and not seg.get("fl2v"):
                seg["canvas"] = list(face_canvas)
            face_segs.append(seg["id"])
    if face_segs:
        say(f"[人脸] 唯一露脸段 {', '.join(face_segs)}：1080p / "
            f"{min((s['duration_s'] for s in segments if s.get('face_shot')), default=0):.1f}s")

    pacing = audit_curve(segments, curve, designs)
    lang = audit_language(segments, designs, names)
    _write(outdir / "shotlang_audit.json", lang)

    # energy 请求级可选层：默认 off（不构造请求、不改 segments）。
    # 失败必须被隔离——energy 出问题不能让整条 pass2 结果作废。
    energy_row = None
    try:
        from .energy import hooks as energy_hooks
        energy_outcome = energy_hooks.run_onepass(brief, segments, specs, outdir, log=say)
        if energy_outcome is not None:
            energy_row = {
                "mode": energy_outcome.mode,
                "status": energy_outcome.status,
                "business_status": energy_outcome.report.get("business_status"),
                "render_admission": (energy_outcome.report.get("compiled") or {}).get("render_admission"),
                "blockers": list(energy_outcome.blockers),
                "plan_id": energy_outcome.report.get("plan_id"),
                "protected_hash": energy_outcome.report.get("protected_hash"),
                "artifacts_dir": energy_outcome.report.get("artifacts_dir"),
                "production_effect": energy_outcome.report.get("production_effect"),
                "active_effect": energy_outcome.report.get("active_effect"),
            }
            _write(outdir / "energy.json", energy_row)
    except Exception as exc:  # noqa: BLE001
        say(f"[energy] 已跳过：{type(exc).__name__}: {exc}")

    gate_rows = gates(segments, curve, specs, float(brief.get("duration_s") or 30), pacing,
                      designs=designs, lang=lang, brief=brief, cont=cont)

    # 门禁迁移：只对旧行做分类标注，不改变 gates() 自身的判定与 plan.json 的 shots。
    if energy_row is not None:
        try:
            from .energy import gates as energy_gates
            migrated = energy_gates.classify_legacy(gate_rows)
            blocking = energy_gates.blocking_codes(gate_rows)
            energy_row["gate_migration"] = {
                "legacy_total": len(gate_rows),
                "blocking": blocking,
                "report_only": sum(1 for m in migrated if m["verdict"] == "report_only"),
                "unverified": sum(1 for m in migrated if m["verdict"] == "unverified"),
            }
            _write(outdir / "energy_gates.json", migrated)
            _write(outdir / "energy.json", energy_row)
        except Exception as exc:  # noqa: BLE001
            say(f"[energy] 门禁迁移跳过：{type(exc).__name__}: {exc}")

    _write(outdir / "cast.json", [s.to_dict() for s in specs])
    _write(outdir / "pacing.json", pacing)
    _write(outdir / "gates.json", gate_rows)
    _write(outdir / "plan.json", {
        "production_id": f"{case}-v4",
        "case": case,
        "brief": brief,
        "outline": plan.get("outline") or [],
        "cast": [s.to_dict() for s in specs],
        "shots": [
            {
                "id": s["id"],
                "index": s["index"],
                "title": s["title"],
                "duration_s": s["duration_s"],
                "start_s": s["start_s"],
                "end_s": s["end_s"],
                "energy": s["energy"],
                "pace": s["pace"],
                "weight": s["weight"],
                "speed": s.get("speed", 0),
                "transition": {"type": "cut", "duration_s": 0.0},
                "cast": s["cast"],
                "cast_screen": s.get("cast_screen") or s["cast"],
                "visual": s.get("visual") or {},
                "sizes": s.get("sizes") or [],
                "sub_shots": s["cuts"],
                "generation": {
                    "template": "fl2v" if s.get("fl2v") else ("r2v" if s.get("refs") else "gen_video"),
                    "settings": {
                        "prompt": s["prompt"],
                        "refs": s.get("refs") or [],
                        **({"width": s["canvas"][0], "height": s["canvas"][1]} if s.get("canvas") else {}),
                    },
                },
            }
            for s in segments
        ],
        **({"energy": energy_row} if energy_row else {}),
    })

    md = [
        f"# {case} · v4 一次成篇（按剧情节奏治理分段）",
        "",
        f"- 幕：{[o.get('name') for o in (plan.get('outline') or [])]}",
        f"- 曲线：{len(curve.sections)} 段 / span {curve.metrics()['energy_span']} / "
        f"台阶 {curve.metrics()['max_step']}",
        f"- 门：{sum(1 for g in gate_rows if g['ok'])}/{len(gate_rows)}",
        "",
        render_markdown(curve, pacing),
        "",
        "---",
        "",
        render_language(designs, lang),
        "",
        "---",
        "",
        render_continuity(designs, links, cont),
    ]
    for spec in specs:
        md += ["", f"## {spec.name}（{spec.role}）", "",
               f"- 是谁：{spec.epithet}", f"- 原型锚（补足）：{spec.archetype or '—'}",
               f"- 逐字服装：{spec.tokens}"]
    md += ["", "## 逐段 prompt", ""]
    for seg in segments:
        md += [f"### {seg['index']}. {seg['title']}（{seg['duration_s']}s / {seg['pace']}）",
               "", "```", seg["prompt"], "```", ""]
    (outdir / "report.md").write_text("\n".join(md), encoding="utf-8")

    ok = sum(1 for g in gate_rows if g["ok"])
    say(f"[{case}] 门 {ok}/{len(gate_rows)}；曲线 {len(curve.sections)} 段；"
        f"span={curve.metrics()['energy_span']}")
    for g in gate_rows:
        if not g["ok"]:
            say(f"   ✗ {g['code']} {g['detail']}")
    return {
        "case": case,
        "treatment": treatment,
        "curve": curve,
        "plan": plan,
        "cast": specs,
        "segments": segments,
        "pacing": pacing,
        "gates": gate_rows,
        **({"energy": energy_row} if energy_row else {}),
    }


def _write(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
