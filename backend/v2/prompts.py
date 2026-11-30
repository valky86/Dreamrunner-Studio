"""v2 的 Pass1 / Pass2 prompt 构造。

与现有 prompt 的差别：
- 不写裸权威词（MANDATORY/MUST/NEVER...），所有约束以 [层:rule_id] 形式出现；
- 模式语义由 mode_policy 决定，ad 语义不进入非 ad prompt；
- 输出 schema 最小化，段数/时长由契约给定，减少"模型自己算"的空间。
"""
from __future__ import annotations

import json
from typing import Any

from .contract import Resolved, UserConstraintSet, render_directives


def _brief_block(brief: dict[str, Any], ucs: UserConstraintSet) -> str:
    return json.dumps({
        "text": brief.get("text"),
        "kind": brief.get("kind"),
        "duration_s": ucs.duration_s,
        "language": ucs.language,
        "aspect": ucs.aspect,
        "resolution": ucs.resolution,
        "constraints": ucs.to_dict(),
    }, ensure_ascii=False, indent=2)


def pass1_messages(brief: dict[str, Any], ucs: UserConstraintSet,
                   resolved: Resolved, benchmark: dict[str, Any] | None) -> list[dict[str, str]]:
    spine_hint = (f"narrative_spine 恰好 {ucs.unit_count} 个 beat（对应 {ucs.unit_kind}）"
                  if ucs.unit_count else "narrative_spine 3-6 个 beat")
    refs = {}
    if benchmark:
        for b in resolved.bindings:
            refs[b.field] = {"value": b.value, "consume_as": b.consume_as}

    system = (
        "You are the planning director of Dreamrunner. Return one JSON object only, no prose.\n"
        "The DIRECTOR CONTRACT below is already resolved: [A0] locks, [A1] user constraints, "
        "[A2] reference bindings, [A3] techniques, [A4] form defaults.\n"
        "Write a strategic treatment that obeys it. Do not introduce commercial semantics "
        "unless the mode is ad.\n\n"
        + render_directives(resolved)
    )
    user = f"""BRIEF
{_brief_block(brief, ucs)}

REFERENCE (typed)
{json.dumps(refs, ensure_ascii=False, indent=2)[:4000]}

Return JSON:
{{
  "intent_archetype": "narrative_fiction | commercial_promo | experimental | documentary",
  "creative_concept": {{"title": "...", "core_theme": "...", "logline": "..."}},
  "narrative_spine": [{{"title": "...", "summary": "one sentence", "duration_hint_s": 5.0}}],
  "cast": [{{"name": "...", "role": "..."}}]
}}
Constraint: {spine_hint}. Every beat advances one causal thread; no disconnected clips.
"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def pass2_messages(brief: dict[str, Any], ucs: UserConstraintSet, resolved: Resolved,
                   treatment: dict[str, Any]) -> list[dict[str, str]]:
    lo, hi = resolved.segment_range
    count_line = (f"Exactly {resolved.unit_count} segments (unit: {resolved.unit_kind})."
                  if resolved.unit_count else f"{lo} to {hi} segments.")
    dialogue_line = {
        "none": "dialogue: [] for every shot; no <d> tags, no voiceover.",
        "vo": "each segment carries one voiceover line inside <d>...</d> with lips closed.",
        "natural": "only motivated on-camera dialogue; voiceover is optional.",
    }.get(resolved.dialogue, "")

    system = (
        "You are a storyboard planner for MiniMax-H3. Return one JSON object only, no prose.\n"
        "The DIRECTOR CONTRACT below is resolved and already accounts for conflicts. "
        "Treat each [layer:rule_id] line as binding. Do not add packshot, hero reveal or "
        "product-wrapper language unless mode=ad.\n\n"
        + render_directives(resolved)
    )
    spine = treatment.get("narrative_spine") or []
    user = f"""BRIEF
{_brief_block(brief, ucs)}

TREATMENT
{json.dumps(treatment, ensure_ascii=False)[:4000]}

PLANNING RULES
- {count_line}
- Total duration {resolved.duration_s:.1f}s; per-segment duration_s <= 10.0.
- {dialogue_line}
- Each shot prompt is a self-contained MiniMax-H3 description: subject, wardrobe,
  environment, lighting, camera, action beats with rough timestamps, diegetic sound.
- For facial micro-expressions: keep them strictly in close-up / medium close-up shots (or push-ins toward the face), use one 4-part beat (baseline -> trigger -> reaction -> settle) with body part x action x direction x magnitude x speed x timing and mouth corners/lips + gaze/eyebrows + facial state, and never cram >2-3 expression beats into one shot.
- Keep one causal thread across segments; the last segment resolves it.

Return JSON:
{{
  "title": "...",
  "outline": [{{"name": "Sequence 1", "summary": "...", "duration_s": 5.0}}],
  "shots": [
    {{"title": "...", "section": "Sequence 1", "intent": "...", "camera": "...",
      "prompt": "integrated_multimodal_description: ...",
      "dialogue": [{{"speaker": "c1", "line": "...", "note": "voiceover"}}],
      "sound": "...", "duration_s": 5.0,
      "sub_shots": [{{"title": "...", "camera": "...", "description": "..."}}]}}
  ]
}}
Spine beats to cover: {json.dumps([b.get("title") for b in spine], ensure_ascii=False)}
"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]
