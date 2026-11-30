"""G01–G43 / P01–P12 迁移表与旧门禁分类。

旧门禁混了五类东西：真实服务限制、用户硬要求、适配器格式、本片风格偏好、
诊断指标。迁移的核心是分开它们：只有前两类能阻断执行。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

#: 分类含义
#: hard_structure 结构与时间硬条件；hard_user 用户明确要求；capability 真实能力；
#: adapter_format 提示词/接口格式；policy 本片策略；preference 风格偏好；diagnostic 诊断。
CATEGORIES = ("hard_structure", "hard_user", "capability", "adapter_format",
              "policy", "preference", "diagnostic")


@dataclass(frozen=True)
class LegacyGate:
    code: str
    title: str
    category: str
    blocks_execution: bool
    new_check: str
    note: str = ""


GATES: tuple[LegacyGate, ...] = (
    LegacyGate("G01", "总时长", "hard_structure", True, "film_duration_ticks",
               "含真实转场语义；独立黑场不得当作重叠"),
    LegacyGate("G02", "段长区间", "capability", True, "template_duration_domain",
               "来自能力档案，不照抄 1.5–10s 常数"),
    LegacyGate("G03", "段内同速", "preference", False, "report_only:internal_speed",
               "允许镜内动作变化"),
    LegacyGate("G04", "段间对比", "preference", False, "report_only:segment_contrast",
               "不强制每段反向变化"),
    LegacyGate("G05", "能量反向", "diagnostic", False, "report_only:dimension_curves",
               "多维曲线诊断，不再要求统一标量反向"),
    LegacyGate("G06", "非等分", "preference", False, "report_only:uneven_duration",
               "等拍剪辑可合法"),
    LegacyGate("G07", "cast 描述", "hard_user", True, "identity_roster",
               "结构化实体与身份要求"),
    LegacyGate("G08", "逐字服装", "policy", False, "identity_facts_semantic",
               "核对语义与锁定事实；逐字锚只属适配策略"),
    LegacyGate("G09", "谁是谁", "hard_structure", True, "reference_binding_roles",
               "身份与引用绑定的硬验证"),
    LegacyGate("G10", "首镜时间码", "adapter_format", True, "compiled_prompt_format",
               "按真实接口要求"),
    LegacyGate("G11", "切点语法", "adapter_format", True, "compiled_cut_syntax",
               "生成适配层时间码与计划对应检查"),
    LegacyGate("G12", "声音三类", "policy", False, "audio_policy",
               "按本次能力与音轨策略，不捏造声音"),
    LegacyGate("G13", "配乐留空", "adapter_format", False, "audio_policy",
               "仅在后期混音或接口要求时启用"),
    LegacyGate("G14", "无否定指令", "adapter_format", False, "compiled_prompt_format",
               "作用于生成指令结构；合法对白与叙事否定不全局删除"),
    LegacyGate("G15", "剪辑指令", "adapter_format", False, "compiled_prompt_format",
               "编译成适配器支持形式，不删除必要画面内容"),
    LegacyGate("G16", "空镜配额", "policy", False, "report_only:empty_shot_quota"),
    LegacyGate("G17", "开场建立", "preference", False, "report_only:opening_establish"),
    LegacyGate("G18", "收尾大景", "preference", False, "report_only:closing_wide"),
    LegacyGate("G19", "景别覆盖", "diagnostic", False, "report_only:shot_size_spread"),
    LegacyGate("G20", "机位变化", "diagnostic", False, "report_only:camera_variety"),
    LegacyGate("G21", "相邻景别", "preference", False, "transition_cost:proximity"),
    LegacyGate("G22", "模板纪律", "capability", True, "template_selection",
               "分开真实执行约束与导演样式"),
    LegacyGate("G23", "光色弧", "policy", False, "report_only:light_arc"),
    LegacyGate("G24", "介绍阶梯", "diagnostic", False, "report_only:intro_ladder",
               "允许有意延迟身份揭示"),
    LegacyGate("G25", "运动方向", "hard_structure", True, "persistent_state:direction",
               "绑定实体状态，不靠全局关键词"),
    LegacyGate("G26", "三十度规则", "preference", False, "transition_cost:category",
               "有范围的连续性约定"),
    LegacyGate("G27", "换场转场", "capability", True, "plan_transitions",
               "检查时空关系与执行能力，不强制某一种转场"),
    LegacyGate("G28", "主观镜动机", "preference", False, "report_only:pov_motivation"),
    LegacyGate("G29", "声音桥", "policy", False, "audio_policy"),
    LegacyGate("G30", "细节先于出发", "policy", False, "report_only:event_order"),
    LegacyGate("G31", "无图强锚", "hard_user", True, "reference_policy",
               "无人空景不得自动加人物"),
    LegacyGate("G32", "锚随段走", "hard_structure", True, "reference_bindings",
               "身份信息与所需片段对应"),
    LegacyGate("G33", "人脸政策", "policy", False, "render_policy:face",
               "分开用户身份约束、服务能力和旧样片风格"),
    LegacyGate("G34", "场景锚", "hard_structure", True, "persistent_state:place"),
    LegacyGate("G35", "运动连续", "hard_structure", True, "persistent_state:motion",
               "逐实体判断；词表只作疑点"),
    LegacyGate("G36", "动作密度", "preference", False, "report_only:action_density",
               "真实服务限制另列能力约束"),
    LegacyGate("G37", "型号统一", "hard_user", True, "identity_facts:model"),
    LegacyGate("G38", "每段镜数", "capability", False, "segment_shot_count",
               "核对最终计划与服务能力，不固定 2–4 镜"),
    LegacyGate("G39", "景别阶梯", "preference", False, "transition_cost:proximity"),
    LegacyGate("G40", "枕镜", "diagnostic", False, "purpose_tags",
               "分开动作细节、反应、氛围、地理用途"),
    LegacyGate("G41", "枕镜时值", "preference", False, "duration_preference",
               "按真实时间与本片目标验证"),
    LegacyGate("G42", "技法覆盖", "diagnostic", False, "report_only:technique_coverage",
               "不以招式数量作为艺术验收"),
    LegacyGate("G43", "元词清理", "adapter_format", True, "compiled_prompt_format",
               "内部术语与合法画面名词分开"),
    LegacyGate("P01", "成片总长", "hard_structure", True, "film_duration_ticks",
               "真实转场语义；独立黑场不自动当作重叠"),
    LegacyGate("P02", "单段范围", "capability", True, "template_duration_domain"),
    LegacyGate("P03", "可见镜数等于配额", "hard_user", True, "visible_shot_count",
               "对照最终计划与用户锁定镜数；quota 不能二次改排"),
    LegacyGate("P04", "无对白", "hard_user", True, "no_dialogue",
               "不自动排除旁白"),
    LegacyGate("P05", "禁高速动作", "hard_user", True, "low_subject_motion",
               "明确主体、范围与程度；不自动锁定摄影机"),
    LegacyGate("P06", "产品中段后出现", "hard_user", True, "brand_reveal_after_ticks",
               "区分实体、品牌与 packshot"),
    LegacyGate("P07", "功能不演示", "policy", False, "no_feature_demo",
               "有来源与范围时才成为硬要求"),
    LegacyGate("P08", "结尾不揭示", "policy", False, "ending_policy",
               "词表命中只作语义核查线索"),
    LegacyGate("P09", "七汤齐全", "hard_user", True, "required_process_events",
               "迁移为具体过程事件覆盖；数量不是通用常数"),
    LegacyGate("P10", "H3 段结构", "adapter_format", True, "compiled_prompt_format",
               "模板标题不决定叙事结构"),
    LegacyGate("P11", "非叙事音乐 N/A", "adapter_format", False, "audio_policy",
               "保留已有配乐能力"),
    LegacyGate("P12", "切点递增与末端", "hard_structure", True, "transition_timeline",
               "片尾不是额外切点"),
)

GATE_INDEX = {gate.code.replace(" ", ""): gate for gate in GATES}


def gate_by_id(code: str) -> LegacyGate | None:
    key = code.split()[0] if code else ""
    return GATE_INDEX.get(key)


def classify_legacy(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """把旧 gates/preflight 行迁移成新类别与 verdict，不改变原实现。

    ok=True → pass；ok=False 且类别可阻断 → fail；
    ok=False 但类别不可阻断 → report_only（记录，不阻断，也**不伪装成 pass**）。
    ok=None/skip → unverified。
    """
    out: list[dict[str, Any]] = []
    for row in rows:
        code = str(row.get("code") or row.get("id") or "")
        gate = gate_by_id(code)
        ok = row.get("ok", row.get("status"))
        if gate is None:
            out.append({"old": code, "category": "unknown", "verdict": "unverified",
                        "blocks": False, "evidence": str(row.get("detail") or ""),
                        "note": "未登记的旧门禁：按未验证处理，不阻断"})
            continue
        if ok is None or ok == "skip":
            verdict = "unverified"
        elif ok:
            verdict = "pass"
        else:
            verdict = "fail" if gate.blocks_execution else "report_only"
        out.append({
            "old": code, "title": gate.title, "category": gate.category,
            "verdict": verdict, "blocks": bool(gate.blocks_execution and verdict == "fail"),
            "new_check": gate.new_check,
            "evidence": str(row.get("detail") or ""),
            "note": gate.note if not gate.blocks_execution and not ok else "",
        })
    return out


def blocking_codes(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    return [item["old"] for item in classify_legacy(rows) if item["blocks"]]


def gate_report() -> dict[str, Any]:
    by_category: dict[str, list[str]] = {}
    for gate in GATES:
        by_category.setdefault(gate.category, []).append(gate.code)
    return {"total": len(GATES), "by_category": by_category,
            "blocking": [g.code for g in GATES if g.blocks_execution],
            "report_only": [g.code for g in GATES if not g.blocks_execution],
            "note": "阻断只保留结构/用户/能力/格式四类；风格与诊断项一律不阻断执行"}
