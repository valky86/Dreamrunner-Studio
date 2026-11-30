"""Stage 1–2 — 两跳检索与片段台账。

一跳：意图 → 作品候选（电影/纪录片/广告/MV/剧集），带体裁与「为什么像」
二跳：作品 → 片段（scene / time_of_day / characters / light 四项必填，缺一即弃）

三种来源，按可信度降级，永不冒充：
  packet   本地已核实的资料包（带 source_url）        → quoted / paraphrased
  http     维基/百科实时抓取（本机不可达时自动跳过）  → paraphrased
  llm      模型自有知识（无出处）                     → inferred

confidence 不是标注，是裁决输入：
  quoted / paraphrased → 可以绑 camera / light / duration（A2）
  inferred             → 只兜底，不覆盖导演判断（A2 降级为 modulate）
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Any, Callable

REQUIRED = ("scene", "time_of_day", "characters", "light")
CONFIDENCE = ("quoted", "paraphrased", "inferred")
MAX_ENTRIES = 16


@dataclass
class Entry:
    seq: int
    scene: str
    time_of_day: str
    characters: list[str]
    light: str
    title: str = ""
    action: list[str] = field(default_factory=list)
    sound: str = ""
    duration_hint_s: float | None = None
    source_work: str = ""
    source_kind: str = ""
    confidence: str = "inferred"
    evidence: str = ""
    source_url: str = ""
    role: str = "aux"

    def missing(self) -> list[str]:
        miss = []
        for key in REQUIRED:
            val = getattr(self, key)
            if isinstance(val, str) and not val.strip():
                miss.append(key)
            if isinstance(val, list) and not val:
                miss.append(key)
        return miss

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Ledger:
    works: list[dict[str, Any]] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)
    dropped: list[dict[str, Any]] = field(default_factory=list)
    provider: str = "llm"
    main_work: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def coverage(self) -> float:
        total = len(self.entries) + len(self.dropped)
        return round(len(self.entries) / total, 3) if total else 0.0

    @property
    def trusted_ratio(self) -> float:
        if not self.entries:
            return 0.0
        trusted = sum(1 for e in self.entries if e.confidence in ("quoted", "paraphrased"))
        return round(trusted / len(self.entries), 3)

    def main_entries(self) -> list[Entry]:
        main = [e for e in self.entries if e.role == "main"]
        return main or list(self.entries)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "main_work": self.main_work,
            "coverage": self.coverage,
            "trusted_ratio": self.trusted_ratio,
            "works": self.works,
            "entries": [e.to_dict() for e in self.entries],
            "dropped": self.dropped,
            "notes": self.notes,
        }


def _parse_json(text: str) -> Any:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text).strip()
    start, end = text.find("["), text.rfind("]")
    if start >= 0 and end > start:
        body = text[start:end + 1]
        for cand in (body, re.sub(r",\s*([}\]])", r"\1", body)):
            try:
                return json.loads(cand)
            except Exception:
                continue
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        body = text[start:end + 1]
        for cand in (body, re.sub(r",\s*([}\]])", r"\1", body)):
            try:
                return json.loads(cand)
            except Exception:
                continue
    raise ValueError("检索输出不是合法 JSON")


def _salvage_array(text: str) -> list[Any] | None:
    """被截断的 JSON 数组：只保留最后一个完整对象，宁可少几条也不整批丢弃。"""
    start = text.find("[")
    if start < 0:
        return None
    depth, in_str, esc, last_good = 0, False, False, -1
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                last_good = i
    if last_good <= start:
        return None
    try:
        return json.loads(text[start:last_good + 1] + "]")
    except Exception:
        return None


_FORMAT_FIX = (
    "\n\n【格式纠正】上一次输出无法解析为 JSON。这次只输出 JSON 本体："
    "不要 markdown 代码块标记（```），不要任何解释、前言、后记；"
    "字符串内部不要出现换行符；最后一个元素后面不要留逗号；条目太多就减到更少条。"
)


def _ask_json(llm: Callable[..., str], tag: str, prompt: str, system: str, *,
              retries: int = 2, salvage_list: bool = False) -> Any:
    """结构化抽取的统一入口：解析失败时带着纠正提示重问，最后才尝试截断打捞。"""
    last = ""
    for attempt in range(retries + 1):
        answer = llm(tag if attempt == 0 else f"{tag}_retry{attempt}",
                     prompt if attempt == 0 else prompt + _FORMAT_FIX, system=system)
        last = answer or ""
        try:
            return _parse_json(last)
        except Exception:                                  # noqa: BLE001
            continue
    if salvage_list:
        got = _salvage_array(last)
        if got:
            return got
    raise ValueError(f"{tag} 检索输出不是合法 JSON（已重试 {retries} 次）")


def load_packet(path: str | Path | None) -> dict[str, Any] | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _norm_confidence(value: str, has_evidence: bool) -> str:
    v = str(value or "").strip().lower()
    if v not in CONFIDENCE:
        v = "paraphrased" if has_evidence else "inferred"
    if v in ("quoted", "paraphrased") and not has_evidence:
        v = "inferred"          # 没有证据不许自封可信
    return v


_FRAGMENT_PROMPT = """你是电影研究助理，为一部 {kind} 短片整理「可拍摄片段台账」。

用户意图：
{intent}

导演已定的前提（必须遵守）：
{concept}

已选定的参考作品（只能从这里取材，不得新增作品）：
{works}

关于这些作品的资料（这是唯一的证据来源；资料没写的，不许当作事实）：
{notes}

任务：写出 {want} 条「片段」。每条片段必须是**这个作品里一个具体场面**，不是影片风格概括。
硬规则（先读）：
0. 除 title 外，所有字段用**英文**写。scene / time_of_day / light / action / sound 出现中文即作废。
0b. characters 必须是**用户 brief 里的人物**，不是参考片的主角；参考片只提供空间、光、动作结构。
0c. 不要写任何品牌、产品型号、表盘、UI——产品是否出现由导演层决定，不由片段决定。

必须写清四项（缺一不可）：
- title：4–6 个汉字的小标题（例：雨落石阶 / 手按刀柄 / 乳雾汹涌）
- scene：具体空间（例：oil-lamp lit tea room, 4.5 tatami mats, low wooden table）
- time_of_day：具体时刻（例：late afternoon, overcast）
- characters：画面里有谁（用可拍摄的描述，例：a 60-year-old tea master in a grey hemp kimono）
- light：光源 + 方向 + 质感（例：single window camera-left, 4300K overcast daylight, soft falloff, no fill）

再加：
- action：2–4 个连续可拍的动作节拍，**每一条都必须是完整句**（主语 + 动词 + 宾语，第三人称、现在时），
  例如 "He wraps the tea cake in clean paper."。禁止祈使句（"Wrap the cake."），禁止否定句（"He does not move."）——
  H3 的 prompt 没有 negative 字段，否定句只会给被否定的东西加权
- sound：这一段的同期声（不做音乐）
- duration_hint_s：这段自然需要几秒（1.5–10）
- source_work：只写作品名，例如「刺客聂隐娘」；不要带年份、不要带 main/aux
- confidence：quoted（资料里有原话/明确镜头描述）/ paraphrased（资料有场面，细节是你补的）/ inferred（资料没写，你按作品常识推的）
- evidence：一句资料原文或「inferred」

硬规则：
1. 不要写镜头焦距、T 值、具体机型——资料不会写，写了就是编。
2. 不要写「电影感」「氛围感」这类形容词，只写看得见的东西。
3. 如果资料不足以支撑某个作品的片段，就少写几条，不要凑数。
4. 只输出 JSON 数组，不要 markdown。

格式：
[{{"title":"...","scene":"...","time_of_day":"...","characters":["..."],"light":"...","action":["...","..."],"sound":"...","duration_hint_s":6,"source_work":"...","confidence":"paraphrased","evidence":"..."}}]
"""

_WORK_PROMPT = """为下面的短片意图找 3 个参考作品（电影/纪录片/广告/MV/剧集均可）。

意图：{intent}

要求：
- 至少 1 个「主作品」：它的影调、空间、服装能定整条片子的基调。
- 其余为「辅作品」：只借一个结构或一个单镜手法。
- 不要选和意图无关的「名作」；要能说出「像在哪里」。
- 只输出 JSON 数组：[{{"title":"...","year":2000,"kind":"film","role":"main|aux","why":"一句话"}}]
"""


def _llm_works(intent, llm) -> list[dict[str, Any]]:
    concept = intent.lock("concept")
    prompt = _WORK_PROMPT.format(
        intent=f"{intent.title} / {intent.kind} / {intent.text}"
               + (f"\n导演已定概念（参考作品必须服务这个概念）：{concept}" if concept else ""))
    data = _ask_json(llm, "research_works", prompt, "你是电影研究助理，只输出 JSON。",
                     salvage_list=True)
    works = []
    for item in data if isinstance(data, list) else []:
        title = str(item.get("title") or "").strip()
        if title:
            works.append({
                "title": title, "year": item.get("year"), "kind": item.get("kind", "film"),
                "role": "main" if item.get("role") == "main" else "aux",
                "why": item.get("why", ""), "source_url": "", "notes": [],
            })
    if works and not any(w["role"] == "main" for w in works):
        works[0]["role"] = "main"
    return works[:4]


def _llm_fragments(intent, quota, works, notes, llm) -> list[dict[str, Any]]:
    want = max(8, min(MAX_ENTRIES, quota.segments + 5))
    works_text = "\n".join(
        f"- {w['title']}（{w.get('year') or '?'}，{w.get('kind')}，{w.get('role')}）：{w.get('why','')}"
        for w in works)
    notes_text = notes.strip() or "（无外部资料；只能按作品常识推断，confidence 必须写 inferred）"
    constraints = "；".join(f"{c.field}={c.value}" for c in intent.constraints
                           if c.field not in ("duration_s", "cut_count"))
    concept = (intent.lock("concept") or "") + ("｜" if intent.lock("concept") else "") + constraints
    prompt = _FRAGMENT_PROMPT.format(
        kind=intent.kind, intent=f"{intent.title} / {intent.text}",
        concept=concept or "（无额外约束）",
        works=works_text, notes=notes_text, want=want)
    data = _ask_json(llm, "research_fragments", prompt, "你是电影研究助理，只输出 JSON 数组。",
                     salvage_list=True)
    return data if isinstance(data, list) else []


def build_ledger(intent, quota, *, packet_path: str | Path | None = None,
                 llm: Callable[[str, str, str], str] | None = None) -> Ledger:
    packet = load_packet(packet_path)
    ledger = Ledger(provider="llm")

    if packet and packet.get("works"):
        ledger.works = packet["works"]
        ledger.provider = "packet"
        ledger.notes.append(f"资料包：{Path(packet_path).name}")
    elif llm:
        ledger.works = _llm_works(intent, llm)
        ledger.provider = "llm"
        ledger.notes.append("无资料包：作品由模型知识给出，全部按 inferred 处理")

    if not ledger.works:
        ledger.works = [{"title": "—", "year": None, "kind": "film", "role": "main",
                         "why": "", "source_url": "", "notes": []}]
        ledger.notes.append("没有任何参考作品：台账将为空，compose 只能按用户约束写")

    title_to_work = {str(w["title"]): w for w in ledger.works}

    def _resolve_work(raw_title: str) -> dict[str, Any] | None:
        """模型常把整行（含年份/role）抄进 source_work：按包含关系还原到作品。"""
        t = str(raw_title or "").strip()
        if t in title_to_work:
            return title_to_work[t]
        t2 = re.split(r"[（(]", t)[0].strip()
        if t2 in title_to_work:
            return title_to_work[t2]
        for name, work in title_to_work.items():
            if name and (name in t or t2 in name):
                return work
        return None
    ledger.main_work = next((str(w["title"]) for w in ledger.works if w.get("role") == "main"),
                            str(ledger.works[0]["title"]))

    # 证据文本：packet notes + 事实
    note_lines: list[str] = []
    for w in ledger.works:
        for n in w.get("notes") or []:
            note_lines.append(f"[{w['title']}] {n}")
    for f in (packet or {}).get("facts") or []:
        note_lines.append(f"[fact] {f}")
    notes = "\n".join(note_lines)

    raw: list[dict[str, Any]] = []
    if packet and packet.get("fragments"):
        raw = packet["fragments"]
        ledger.notes.append(f"资料包内含 {len(raw)} 条已核实片段")
    elif llm:
        raw = _llm_fragments(intent, quota, ledger.works, notes, llm)

    # 校验：四项齐备 + 作品可追 + 证据匹配
    seen: set[tuple] = set()
    for item in raw:
        try:
            title = str(item.get("source_work") or "").strip()
            work = _resolve_work(title)
            if work:
                title = str(work["title"])
            entry = Entry(
                seq=len(ledger.entries) + 1,
                scene=str(item.get("scene") or "").strip(),
                time_of_day=str(item.get("time_of_day") or "").strip(),
                characters=[str(c).strip() for c in (item.get("characters") or []) if str(c).strip()],
                light=str(item.get("light") or "").strip(),
                title=str(item.get("title") or "").strip(),
                action=[str(a).strip() for a in (item.get("action") or []) if str(a).strip()],
                sound=str(item.get("sound") or "").strip(),
                duration_hint_s=(float(item["duration_hint_s"]) if item.get("duration_hint_s") else None),
                source_work=title,
                source_kind=str((work or {}).get("kind") or ""),
                confidence=_norm_confidence(item.get("confidence"), bool(item.get("evidence"))),
                evidence=str(item.get("evidence") or "").strip(),
                source_url=str((work or {}).get("source_url") or ""),
                role="main" if title == ledger.main_work else "aux",
            )
            miss = entry.missing()
            if miss:
                ledger.dropped.append({"raw": item, "missing": miss,
                                       "why": "四项必填缺项，按规则丢弃"})
                continue
            if not work:
                # 出处写不清的一律降级：不冒充有据可查，只当「常识推得」的备选素材
                if entry.confidence != "inferred":
                    ledger.dropped.append({"raw": item, "missing": ["source_work"],
                                           "why": f"作品「{title}」不在候选里，不可追溯"})
                    continue
                entry.source_work = "—"
                entry.role = "aux"
                entry.evidence = entry.evidence or "common staging knowledge; no work attribution"
            key = (entry.scene[:24], entry.time_of_day[:12], tuple(entry.characters))
            if key in seen:
                continue
            seen.add(key)
            ledger.entries.append(entry)
        except Exception as exc:                       # 单条坏数据不拖垮整层
            ledger.dropped.append({"raw": item, "missing": ["parse"], "why": str(exc)})

    # 排序：主作品在前，其余按原序，保证相邻段同源
    ledger.entries.sort(key=lambda e: (0 if e.role == "main" else 1, e.seq))
    for i, e in enumerate(ledger.entries, 1):
        e.seq = i

    if llm and any(_has_cjk(" ".join([e.scene, e.light, e.sound] + e.action)) for e in ledger.entries):
        _translate_entries(ledger, llm)

    if len(ledger.entries) < quota.segments:
        ledger.notes.append(
            f"可用片段 {len(ledger.entries)} 条 < 需要 {quota.segments} 段：compose 会复用片段并改变机位/动作，"
            "复用会记入 provenance")
    return ledger


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


_TRANSLATE_PROMPT = """把下面的片段台账逐条译成英文。只译 scene / time_of_day / light / action / sound 五个字段；
title 保留中文；不要增删信息，不要改动作顺序。

输入：
{payload}

输出 JSON 数组，元素与输入一一对应：
[{{"title":"...","scene":"...","time_of_day":"...","light":"...","action":["..."],"sound":"..."}}]
"""


def _translate_entries(ledger: Ledger, llm) -> None:
    payload = json.dumps([{"title": e.title, "scene": e.scene, "time_of_day": e.time_of_day,
                           "light": e.light, "action": e.action, "sound": e.sound}
                          for e in ledger.entries], ensure_ascii=False, indent=1)
    try:
        data = _parse_json(llm("research_translate", _TRANSLATE_PROMPT.format(payload=payload),
                               "你是电影场记，只输出 JSON。"))
        for e, item in zip(ledger.entries, data if isinstance(data, list) else []):
            e.scene = str(item.get("scene") or e.scene)
            e.time_of_day = str(item.get("time_of_day") or e.time_of_day)
            e.light = str(item.get("light") or e.light)
            e.action = [str(a) for a in (item.get("action") or e.action)]
            e.sound = str(item.get("sound") or e.sound)
        ledger.notes.append("台账含中文，已整批译成英文（title 保留中文）")
    except Exception as exc:                              # noqa: BLE001
        ledger.notes.append(f"翻译失败，保留原文：{exc}")


def build_llm(modelscope_client, timeout_s: float = 200.0) -> Callable[[str, str, str], str]:
    """把 modelscope 客户端包成 (tag, prompt, system) -> answer，带超时与耗时记录。

    检索是结构化抽取，不需要思维链：thinking=False 把单次调用从数分钟压到数十秒。
    """
    import queue
    import threading

    calls: list[dict[str, Any]] = []

    def call(tag: str, prompt: str, system: str = "") -> str:
        t0 = time.time()
        messages = ([{"role": "system", "content": system}] if system else []) + \
                   [{"role": "user", "content": prompt}]
        box: "queue.Queue[tuple[str, Any]]" = queue.Queue()

        def run():
            try:
                answer, _thinking = modelscope_client.chat_with_polling(messages, thinking=False)
                box.put(("ok", answer))
            except Exception as exc:                      # noqa: BLE001
                box.put(("err", exc))

        threading.Thread(target=run, daemon=True).start()
        try:
            kind, value = box.get(timeout=timeout_s)
        except queue.Empty:
            raise TimeoutError(f"{tag} 超过 {timeout_s:.0f}s 未返回")
        if kind == "err":
            raise value
        calls.append({"tag": tag, "elapsed_s": round(time.time() - t0, 1),
                      "prompt_chars": len(prompt), "answer_chars": len(value)})
        return value

    call.calls = calls          # type: ignore[attr-defined]
    return call
