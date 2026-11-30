"""Stage 9–10 — 编排与落盘。

DirectorPlus 是「第三个导演」：输入 brief，输出与 ProductionStore 兼容的 plan。
它不 import 修改任何既有模块；产物写到自己的 run 目录，是否采纳由外部决定。
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

from ..modelscope_client import modelscope_client
from ..store import ProductionStore
from .compose import compose_shots
from .craft import SKILL, Craft, infer_techniques, preflight
from .intent import SEVEN_INFUSIONS, extract_intent
from .quota import decide_quota
from .research import Entry, Ledger, build_ledger, build_llm

SPECIFIC_TOKENS = [
    r"\b\d{2,3}\s?mm\b", r"\b\d{3,4}\s?K\b", r"\blocked\b", r"\bhandheld\b", r"\bmacro\b",
    r"\beye level\b", r"\blow angle\b", r"\btop-down\b", r"\bfollow\b", r"\bpush-in\b",
    r"\b\d+(?:\.\d+)?s\b", r"\bno fill\b", r"\bbacklight\b", r"\brim light\b",
]


def _synthetic_entries(intent) -> list[Entry]:
    """台账为空时的最后兜底：只写意图里已有的东西，不假装检索到了。"""
    concept = intent.lock("concept")
    if concept:
        scene, time_of_day, light = ("a rain-slicked neon street, wet asphalt, closed shutters",
                                     "night", "practical neon: magenta screen-left, cyan screen-right, no fill")
        chars = ["a courier in a black rain shell and a scuffed helmet"]
    elif intent.kind == "ad":
        scene, time_of_day, light = ("a narrow apartment hallway, a kitchen counter, a station platform",
                                     "early morning", "cool window light camera-left, 5600K, soft")
        chars = ["a man in his early thirties, charcoal coat over a rumpled shirt"]
    elif intent.kind == "trailer":
        scene, time_of_day, light = ("a cramped space station corridor, ribbed metal, cable bundles",
                                     "night", "one cold ceiling panel overhead, 6500K, hard shadows")
        chars = ["an astronaut in a scuffed white-grey pressure suit"]
    else:
        scene, time_of_day, light = ("an interior with a single window", "day", "soft daylight from frame-left")
        chars = list(intent.lock("characters") or ["the subject"])
    return [Entry(seq=i + 1, scene=scene, time_of_day=time_of_day, characters=chars, light=light,
                  title=f"段 {i + 1}", action=[], sound="room tone", confidence="inferred",
                  source_work="—", role="main") for i in range(3)]


class DirectorPlus:
    def __init__(self, out_dir: str | Path, *, packet_path: str | Path | None = None,
                 llm: Callable[[str, str, str], str] | None = None,
                 use_search: bool = True, apply_store: bool = True,
                 on_progress: Callable[[str], None] | None = None):
        self.out = Path(out_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.prompt_dir = self.out / "prompts"
        self.prompt_dir.mkdir(exist_ok=True)
        self.packet_path = packet_path
        self.llm = llm if llm is not None else (build_llm(modelscope_client) if use_search else None)
        self.use_search = use_search
        self.apply_store = apply_store
        self.say = on_progress or (lambda msg: print(msg, flush=True))
        self.started = time.time()

    # ------------------------------------------------------------------ plan
    def plan(self, brief: dict[str, Any]) -> dict[str, Any]:
        t0 = time.time()
        intent = extract_intent(brief)
        self.say(f"[S0] 意图：{intent.kind} {intent.duration_s:g}s 约束 {len(intent.constraints)} 条")

        quota0 = decide_quota(intent)
        ledger = build_ledger(intent, quota0, packet_path=self.packet_path, llm=self.llm)
        if not ledger.entries:
            ledger.entries = _synthetic_entries(intent)
            ledger.notes.append("台账为空：用意图兜底条目（confidence=inferred），不冒充检索结果")
        quota = decide_quota(intent, ledger.entries)
        self.say(f"[S0.5] 配额：{quota.segments} 段 / {quota.cut_total} 切点 / "
                 f"{min(quota.durations):.1f}–{max(quota.durations):.1f}s / {quota.pace}")

        craft = infer_techniques(intent, quota, ledger)
        shots, trace = compose_shots(intent, quota, ledger, craft)
        checks = preflight(shots, intent, quota)
        failed = [c for c in checks if c["status"] == "fail"]
        self.say(f"[S6] 手法 {len(craft.techniques)} 条，溯源 {craft.traceability:.0%}；"
                 f"门 {len(checks) - len(failed)}/{len(checks)} 通过")

        metrics = self._metrics(shots, ledger, craft, quota, trace)
        plan = {"outline": self._outline(shots), "cast": self._cast(intent, ledger), "shots": shots}

        # energy 请求级可选层：默认 off（不构造请求、不改 shots）。
        # off 下这一段只是读一次 config.json，其余行为与接入前完全一致。
        energy_row = None
        try:
            from .energy import hooks as energy_hooks
            energy_outcome = energy_hooks.run_director_plus(brief, plan, intent=intent,
                                                            outdir=self.out, log=self.say)
            if energy_outcome is not None:
                if isinstance(energy_outcome, dict):
                    # smooth_energy directly returns the ProductionStore plan dict
                    plan["shots"] = energy_outcome.get("shots", plan.get("shots"))
                    if "cast" in energy_outcome:
                        plan["cast"] = energy_outcome["cast"]
                    if "outline" in energy_outcome:
                        plan["outline"] = energy_outcome["outline"]
                    plan["canonical_plan_hash"] = energy_outcome.get("canonical_plan_hash")
                    plan["projection_sha256"] = energy_outcome.get("projection_sha256")
                    plan["smooth_metadata"] = energy_outcome.get("smooth_metadata")
                    plan["smooth_metrics"] = energy_outcome.get("smooth_metrics")
                    self.say(f"[smooth_pipeline:applied] 采用 smooth energy 计划：{len(plan['shots'])} 段 / "
                             f"{plan.get('canonical_plan_hash', '')[:16] if plan.get('canonical_plan_hash') else '-'}")
                else:
                    energy_row = {
                        "mode": energy_outcome.mode, "status": energy_outcome.status,
                        "business_status": energy_outcome.report.get("business_status"),
                        "render_admission": (energy_outcome.report.get("compiled") or {}).get("render_admission"),
                        "blockers": list(energy_outcome.blockers),
                        "plan_id": energy_outcome.report.get("plan_id"),
                        "protected_hash": energy_outcome.report.get("protected_hash"),
                        "artifacts_dir": energy_outcome.report.get("artifacts_dir"),
                    }
                    # 只有 active 且准入通过才替换结构；assist 只留提案，shadow 什么都不改。
                    if (energy_outcome.status == "applied" and energy_outcome.shots
                            and energy_outcome.applied):
                        plan["shots"] = energy_outcome.shots
                        plan["energy"] = energy_row
                        self.say(f"[energy:active] 采用 energy 计划：{len(plan['shots'])} 段 / "
                                 f"{energy_row['protected_hash'][:16] if energy_row['protected_hash'] else '-'}")
                    else:
                        self.say(f"[energy:{energy_outcome.mode}] {energy_outcome.status} / "
                                 f"{energy_row['business_status']} / blockers={energy_row['blockers'][:3]}")
        except Exception as exc:  # noqa: BLE001
            self.say(f"[energy] 已跳过：{type(exc).__name__}: {exc}")

        if self.apply_store:
            self._apply(plan, brief, intent)
            # store 规范化（并可能重写 id/时间）后的结果才是真值：
            # 返回给调用方、写进报告、再算总时长，都必须用同一份。
            shots = plan["shots"]

        self._write(intent, quota, ledger, craft, shots, trace, checks, metrics, plan, brief)
        elapsed = round(time.time() - t0, 1)
        total_s = round(sum(float(s.get("duration_s") or 0) for s in shots), 1)
        self.say(f"[S10] 完成：{len(shots)} 段 / {total_s:g}s 成片 / 计划耗时 {elapsed}s → {self.out}")
        return {"intent": intent.to_dict(), "quota": quota.to_dict(), "ledger": ledger.to_dict(),
                "craft": craft.to_dict(), "shots": shots, "trace": trace, "checks": checks,
                "metrics": metrics, "elapsed_s": elapsed,
                **({"energy": energy_row} if energy_row else {})}

    # ------------------------------------------------------------------ store
    def _cast(self, intent, ledger: Ledger) -> list[dict[str, Any]]:
        world = ledger.main_entries()[0] if ledger.entries else None
        chars = (world.characters if world else []) or list(intent.lock("characters") or [])
        cast = []
        for i, desc in enumerate(chars):
            name = desc.split(",")[0].strip()
            cast.append({
                "name": name[:40] or f"Character {i + 1}",
                "role": "lead" if i == 0 else "support",
                "description": desc,
                "looks": [{"name": "principal look", "description": desc,
                           "sections": ["起", "承", "转", "合"], "shots": []}],
            })
        return cast

    def _apply(self, plan: dict[str, Any], brief: dict[str, Any], intent) -> None:
        try:
            store = ProductionStore(root=self.out)
            prod = store.create(
                title=brief.get("title") or "DirectorPlus",
                kind=intent.kind,
                text=intent.text,
                duration_s=intent.duration_s,
                aspect=intent.aspect,
                language=intent.language,
            )
            ops: list[dict[str, Any]] = []
            for member in plan["cast"]:
                ops.append({"op": "add_cast", "fields": member})
            ops.append({"op": "replace_plan", "shots": plan["shots"]})
            prod.apply(ops, by="director")
            snap = prod.snapshot()
            (self.out / "production_snapshot.json").write_text(
                json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
            # 以 store 的规范化为准回写：这样 plan.json 里也带 id / 默认字段，和真实生产一致
            if snap.get("shots"):
                plan["shots"] = snap["shots"]
            plan["production_id"] = prod.id
            self.say(f"[S10] ProductionStore 接受 plan：{prod.id}")
        except Exception as exc:
            plan["store_error"] = str(exc)
            self.say(f"[S10] ProductionStore 拒绝：{exc}")

    def _outline(self, shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
        sections: list[dict[str, Any]] = []
        for s in shots:
            name = str(s.get("section") or "起")
            if not sections or sections[-1]["name"] != name:
                sections.append({"name": name, "summary": "", "shots": []})
            sections[-1]["shots"].append({"id": s.get("id", "")})
        return sections

    # ------------------------------------------------------------------ metrics
    def _metrics(self, shots, ledger, craft, quota, trace) -> dict[str, Any]:
        prompts = [str((s.get("generation") or {}).get("settings", {}).get("prompt") or "") for s in shots]
        words = sum(len(p.split()) for p in prompts) or 1
        tokens = sum(len(re.findall(pat, p, flags=re.I)) for p in prompts for pat in SPECIFIC_TOKENS)
        craft_words = sum(len(re.findall(r"\blocked\b|\bhandheld\b|\bmacro\b|\bfollow\b|\bpush-in\b|\bon sticks\b", p, flags=re.I))
                          for p in prompts)
        by_seq = {e.seq: e for e in ledger.entries}
        basis = 0
        for s, t in zip(shots, trace):
            entry = by_seq.get(t["entry_seq"])
            p = str((s.get("generation") or {}).get("settings", {}).get("prompt") or "").lower()
            if entry and (entry.scene.split(",")[0][:18].lower() in p or
                          any(a[:24].lower() in p for a in (entry.action or []) if a)):
                basis += 1
        # 成片同源：相邻 prompt 是否共享同一个世界锚（compose 强制，属结构指标）
        world = (ledger.main_entries()[0].scene.split(",")[0][:18].lower() if ledger.entries else "")
        same = 0
        for a, b in zip(prompts, prompts[1:]):
            if world and world in a.lower() and world in b.lower():
                same += 1
        # 台账离散度：原始片段本身散在几个不同场景（越高说明越需要世界锚）
        scenes = {e.scene.split(",")[0].strip().lower() for e in ledger.entries} if ledger.entries else set()
        spread = round(len(scenes) / len(ledger.entries), 3) if ledger.entries else 0.0
        return {
            "specificity_per_100w": round(tokens * 100 / words, 2),
            "entry_basis_rate": round(basis / max(1, len(shots)), 3),
            "same_source_rate": round(same / max(1, len(trace) - 1), 3),
            "ledger_scene_spread": spread,
            "technique_per_100w": round(craft_words * 100 / words, 2),
            "technique_traceability": craft.traceability,
            "ledger_coverage": ledger.coverage,
            "trusted_ratio": ledger.trusted_ratio,
            "cut_total": quota.cut_total,
            "segment_count": quota.segments,
            "duration_total": round(sum(float(s["duration_s"]) for s in shots), 2),
            "prompt_words_avg": round(words / max(1, len(prompts)), 1),
            "definitions": {
                "specificity_per_100w": "每 100 词中可拍摄 token（mm / K / 机位 / 运镜 / 秒）数量",
                "entry_basis_rate": "prompt 里能追到台账条目的镜头比例",
                "same_source_rate": "相邻 prompt 共享同一世界锚的比例（compose 强制，结构指标）",
                "ledger_scene_spread": "台账里不同 scene 前缀数 / 片段数；越高说明素材越散、越依赖世界锚",
                "technique_per_100w": "每 100 词中显式手法词（locked/handheld/macro/follow/push-in）数量，1–2 为佳",
            },
        }

    # ------------------------------------------------------------------ write
    def _write(self, intent, quota, ledger, craft, shots, trace, checks, metrics, plan, brief) -> None:
        def dump(name: str, data: Any):
            (self.out / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

        dump("intent.json", intent.to_dict())
        dump("quota.json", quota.to_dict())
        dump("ledger.json", ledger.to_dict())
        dump("craft.json", craft.to_dict())
        dump("trace.json", trace)
        dump("preflight.json", checks)
        dump("metrics.json", metrics)
        dump("plan.json", plan)
        dump("brief.json", brief)

        for i, s in enumerate(shots, 1):
            prompt = str((s.get("generation") or {}).get("settings", {}).get("prompt") or "")
            slug = re.sub(r"[^\w\u4e00-\u9fff]+", "_", str(s["title"]))[:40] or f"shot_{i:02d}"
            (self.prompt_dir / f"{i:02d}_{slug}.md").write_text(
                f"# {i:02d} · {s['title']}\n\n"
                f"- duration: {s['duration_s']}s\n- camera: {s['camera']}\n"
                f"- cuts: {len(s.get('sub_shots') or [])}\n- notes: {s.get('notes')}\n\n"
                f"```text\n{prompt}\n```\n", encoding="utf-8")

        all_prompts = ["# 全部 shot prompts\n"]
        for i, s in enumerate(shots, 1):
            prompt = str((s.get("generation") or {}).get("settings", {}).get("prompt") or "")
            all_prompts.append(f"\n## {i:02d} · {s['title']}（{s['duration_s']}s / {s['camera']}）\n\n```text\n{prompt}\n```\n")
        (self.out / "prompts_all.md").write_text("\n".join(all_prompts), encoding="utf-8")

        report = self._report(intent, quota, ledger, craft, shots, trace, checks, metrics)
        (self.out / "report.md").write_text(report, encoding="utf-8")

    def _report(self, intent, quota, ledger, craft, shots, trace, checks, metrics) -> str:
        ok = sum(1 for c in checks if c["status"] == "pass")
        lines = [
            f"# {intent.title} · director_plus 计划报告\n",
            f"- brief：{intent.text}",
            f"- 类型：{intent.kind}  |  时长：{intent.duration_s:g}s  |  段/切点：{quota.segments}/{quota.cut_total}  |  节奏：{quota.pace}",
            f"- 检索：{ledger.provider}  |  片段 {len(ledger.entries)} 条（丢弃 {len(ledger.dropped)}）  |  "
            f"可信占比 {ledger.trusted_ratio:.0%}  |  主作品：{ledger.main_work}",
            f"- 手法：{len(craft.techniques)} 条  |  溯源率 {craft.traceability:.0%}",
            f"- 门：{ok}/{len(checks)} 通过" + ("" if ok == len(checks) else "  ⚠ 未通过项见下"),
            "",
            "## 约束→落点",
            "",
            "| 约束 | 值 | 消费方式 | 落到哪 |",
            "|---|---|---|---|",
        ]
        for c in intent.constraints:
            where = {
                "duration_s": "compose 配额 + P01",
                "cut_count": "quota.cut_total + P03",
                "dialogue": "shots[].dialogue=[] + P04",
                "motion": "craft T01–T04 + P05",
                "product_reveal": "craft T07/T08 + compose 末段 + P06",
                "product_features": "T08 + P07",
                "ending": "craft T05/T06 + P08",
                "process_steps": "compose 标题 + P09",
                "sound": "overall_soundscape 三层",
                "cut_mode": "quota + T21",
                "characters": "cast + 每段 wardrobe 复述",
                "concept": "T17/T18 + 世界锚定",
            }.get(c.field, "—")
            value = c.value
            if isinstance(value, list):
                value = "、".join(map(str, value)) or "（空）"
            elif isinstance(value, dict):
                value = json.dumps(value, ensure_ascii=False)
            lines.append(f"| {c.field} | {value} | {c.kind} / {c.source} | {where} |")

        lines += ["", "## 片段台账", "", "| # | 标题 | 场景 | 时间 | 光 | 动作 | 出处 | 可信 |", "|---|---|---|---|---|---|---|---|"]
        for e in ledger.entries:
            lines.append(f"| {e.seq} | {e.title} | {e.scene[:34]} | {e.time_of_day} | {e.light[:30]} | "
                         f"{len(e.action)} 拍 | {e.source_work} | {e.confidence} |")
        if ledger.dropped:
            lines += ["", "丢弃："] + [f"- {d['why']}：{d.get('missing')}" for d in ledger.dropped[:6]]

        lines += ["", "## 分镜", "", "| # | 标题 | 秒 | 机位 | 切 | 手法 | 来源 |", "|---|---|---|---|---|---|---|"]
        for t in trace:
            lines.append(f"| {t['segment']} | {t['title']} | {t['duration_s']} | "
                         f"{shots[t['segment'] - 1]['camera'][:34]} | {t['cuts']} | "
                         f"{'/'.join(t['techniques'])} | entry:{t['entry_seq']} {t['confidence']} |")

        lines += ["", "## 指标", ""]
        for k, v in metrics.items():
            if k != "definitions":
                lines.append(f"- {k}: {v}")
        lines += ["", "## 复核门", ""]
        for c in checks:
            mark = {"pass": "✅", "fail": "❌", "skip": "⏭"}[c["status"]]
            lines.append(f"- {mark} {c['id']}：{c['detail']}")
        lines += ["", "## skill 依据", ""]
        for k, v in SKILL.items():
            lines.append(f"- {k}：{v}")
        return "\n".join(lines) + "\n"
