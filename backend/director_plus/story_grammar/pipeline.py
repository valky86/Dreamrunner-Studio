"""Stage 1 -> Stage 2 -> Stage 3 orchestration for the Story-Grammar Pipeline."""
from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Callable

from ...prompt_compiler import prompt_compiler
from ..directing_kb import get_kb, resolve_scene_cards
from ..directing_kb.loader import format_cards_for_prompt
from .rules import enforce_director_rules, sanitize_visual_prompt
from .schemas import (
    CameraAngle,
    CameraMove,
    CastMemberSpec,
    SceneType,
    ShotDirective,
    ShotSize,
    StoryBeat,
    StoryPlan,
    StoryScene,
)
from .templates import expand_scene_to_directives

logger = logging.getLogger("story_grammar")

_SHOT_SIZE_PROSE = {
    ShotSize.ELS_LS: "extreme wide establishing framing",
    ShotSize.FS: "full-body framing head to toe",
    ShotSize.MS: "medium waist-up framing",
    ShotSize.MCU: "medium chest-up framing",
    ShotSize.CU: "tight close-up framing",
    ShotSize.ECU: "extreme macro close-up framing",
}

_ANGLE_PROSE = {
    CameraAngle.EYE_LEVEL: "eye-level camera height",
    CameraAngle.LOW: "low camera height angled gently upward",
    CameraAngle.HIGH: "elevated camera height angled gently downward",
    CameraAngle.DUTCH: "subtly canted 10-degree horizon tilt",
    CameraAngle.OVERHEAD: "overhead top-down framing",
}

_MOVE_PROSE = {
    CameraMove.STATIC: "completely stationary tripod camera",
    CameraMove.PUSH_IN: "slow steady forward camera push-in",
    CameraMove.PULL_OUT: "smooth steady backward camera pull-out",
    CameraMove.PAN_TILT: "gentle smooth lateral pan",
    CameraMove.TRACKING: "smooth lateral tracking glide matching subject pace",
    CameraMove.CRANE: "slow vertical crane rise",
    CameraMove.WHIP_PAN: "swift horizontal whip pan in the final second",
    CameraMove.ORBIT: "smooth controlled orbit arc",
    CameraMove.DOLLY_ZOOM: "subtle foreground-background perspective stretch",
    CameraMove.HANDHELD: "subtle organic handheld breathing",
    CameraMove.LONG_TAKE: "unbroken continuous smooth tracking glide",
}

_WORKFLOW_TO_TEMPLATE = {
    "T2V": "t2v",
    "I2V": "i2v",
    "R2V": "r2v",
    "FL2V": "fl2v",
}


def _extract_json_dict(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        candidate = text[start : end + 1]
        for attempt in (candidate, re.sub(r",\s*([}\]])", r"\1", candidate)):
            try:
                parsed = json.loads(attempt)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
    raise ValueError("LLM output did not contain a valid JSON object")


def _build_cast_maps(cast: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, bool], str]:
    by_key: dict[str, dict[str, Any]] = {}
    has_img: dict[str, bool] = {}
    lines: list[str] = []
    for idx, member in enumerate(cast or []):
        cid = str(member.get("id") or f"c{idx + 1}")
        name = str(member.get("name") or cid)
        role = str(member.get("role") or "character")
        desc = str(member.get("description") or "").strip()
        has_ref = bool(member.get("master") or (member.get("images") or []))
        has_img[cid] = has_ref
        by_key[cid] = member
        by_key[cid.lower()] = member
        by_key[name.lower()] = member
        lines.append(
            f"- id={cid} | name={name} | role={role} | has_reference_photo={has_ref}"
            + (f" | desc={desc[:160]}" if desc else "")
        )
    return by_key, has_img, "\n".join(lines) or "(no predefined cast)"


def _fallback_story_plan(
    brief: dict[str, Any],
    cast: list[dict[str, Any]],
    target_duration_s: float,
) -> StoryPlan:
    """Deterministic fallback Stage 1 planner when LLM is offline or returns malformed output."""
    kind = str(brief.get("kind") or "short_film").lower()
    idea = str(brief.get("text") or brief.get("script") or "A cinematic visual story").strip()
    is_ad = "ad" in kind or "commercial" in kind
    subject_ids = [
        str(c.get("id") or c.get("name"))
        for c in (cast or [])
        if str(c.get("role", "")).lower() not in ("product", "item", "demo", "place", "location")
    ][:2]
    product_ids = [
        str(c.get("id") or c.get("name"))
        for c in (cast or [])
        if str(c.get("role", "")).lower() in ("product", "item", "demo")
    ][:1]

    dur_cfg = prompt_compiler.resolve_duration_settings(brief)
    eff_min, eff_max = dur_cfg["shot_min_s"], dur_cfg["shot_max_s"]
    avg_target = dur_cfg["avg_shot_s"]
    n_beats = max(2, min(14, round(target_duration_s / avg_target)))
    avg_dur = round(max(eff_min, min(eff_max, target_duration_s / n_beats)), 2)

    place_ids = [
        str(c.get("id") or c.get("name"))
        for c in (cast or [])
        if str(c.get("role", "")).lower() in ("place", "location", "set") and (c.get("master") or c.get("images"))
    ][:1]
    base_subjects = (subject_ids[:1] + place_ids)[:2]

    if is_ad:
        scenes = [
            StoryScene(
                scene_id="scene_1",
                title="Sensory Opening",
                location="Warm sunlit studio interior",
                lighting_mood="Soft natural daylight",
                scene_type=SceneType.CHARACTER_INTRO,
                selected_cards=["sp_character_intro", "lo_soft_natural_daylight"],
                beats=[
                    StoryBeat(
                        beat_id="b1",
                        summary=f"Opening atmospheric context introducing the world of: {idea[:120]}",
                        subjects=base_subjects,
                        focus_subject=(base_subjects[0] if base_subjects else None),
                        emotion_level=2,
                        suggested_duration_s=avg_dur,
                    ),
                    StoryBeat(
                        beat_id="b2",
                        summary="Sensory environment cutaway highlighting natural texture and calm movement.",
                        subjects=[],
                        emotion_level=2,
                        suggested_duration_s=avg_dur,
                    ),
                ],
            ),
            StoryScene(
                scene_id="scene_2",
                title="Hero Craft & Packshot",
                location="Clean tactile studio plinth",
                lighting_mood="Warm rim backlight",
                scene_type=SceneType.PRODUCT_AD,
                selected_cards=["sp_product_hero_ad", "lo_rim_backlight_hero"],
                beats=[
                    StoryBeat(
                        beat_id="b3",
                        summary="Tactile craft detail highlighting material texture and light reflection.",
                        subjects=product_ids or base_subjects,
                        focus_subject=(product_ids or base_subjects or [None])[0],
                        emotion_level=4,
                        is_hero_detail=True,
                        suggested_duration_s=avg_dur,
                    ),
                    StoryBeat(
                        beat_id="b4",
                        summary="Closing hero product showcase resting cleanly in balanced studio lighting.",
                        subjects=product_ids,
                        focus_subject=product_ids[0] if product_ids else None,
                        emotion_level=4,
                        is_hero_detail=True,
                        suggested_duration_s=5.0,
                    ),
                ],
            ),
        ]
    else:
        beats = []
        for idx in range(n_beats):
            is_last = idx == n_beats - 1
            beats.append(
                StoryBeat(
                    beat_id=f"b{idx + 1}",
                    summary=f"Narrative beat {idx + 1} advancing: {idea[:140]}",
                    subjects=[] if idx == n_beats // 2 else base_subjects,
                    focus_subject=base_subjects[0] if (base_subjects and idx != n_beats // 2) else None,
                    emotion_level=4 if is_last else min(4, 2 + (idx % 3)),
                    needs_face_shot=bool(is_last and subject_ids),
                    suggested_duration_s=avg_dur,
                )
            )
        scenes = [
            StoryScene(
                scene_id="scene_1",
                title="Main Sequence",
                location="Grounded real-world environment",
                lighting_mood="Motivated natural lighting",
                scene_type=SceneType.CHARACTER_INTRO,
                selected_cards=["sp_character_intro", "lo_soft_natural_daylight"],
                beats=beats,
            )
        ]

    style_profile = prompt_compiler.resolve_brief_style(brief)
    cast_specs = [
        CastMemberSpec(
            id=str(c.get("id") or f"c{idx + 1}"),
            name=str(c.get("name") or c.get("id") or f"Character {idx + 1}"),
            role=str(c.get("role") or "character"),
            description=str(c.get("description") or "").strip(),
            voice_description=str(c.get("voice_description") or "").strip(),
        )
        for idx, c in enumerate(cast or [])
        if str(c.get("name") or c.get("id") or "").strip()
    ]
    default_bible = {
        "look": style_profile["canonical_style"],
        "palette": "Cohesive medium-locked color palette",
        "lighting": "Motivated directional key light with consistent rim separation",
        "camera": "Shot-size ladder anchored across 180-degree spatial axis",
        "notes": f"Locked medium: {style_profile['medium']}",
    }

    return StoryPlan(
        title=str(brief.get("title") or "Dreamrunner Story"),
        logline=idea[:200],
        visual_style=style_profile["canonical_style"],
        style_bible=default_bible,
        cast=cast_specs,
        scenes=scenes,
    )


def _merge_story_plan_cast(
    existing_cast: list[dict[str, Any]],
    story_plan: StoryPlan,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, bool]]:
    """Merges pre-existing cast entries with Stage 1 extracted cast specs (zero synthetic images)."""
    merged: list[dict[str, Any]] = []
    used_nums: list[int] = []
    for c in existing_cast or []:
        cid = str(c.get("id") or "").strip()
        m = re.match(r"^c(\d+)$", cid.lower())
        if m:
            used_nums.append(int(m.group(1)))
        merged.append(dict(c))
    next_num = max(used_nums, default=0) + 1

    def _find_match(spec_id: str, spec_name: str) -> dict[str, Any] | None:
        sid = spec_id.strip().lower()
        sname = spec_name.strip().lower()
        for entry in merged:
            if sid and str(entry.get("id") or "").strip().lower() == sid:
                return entry
            if sname and str(entry.get("name") or "").strip().lower() == sname:
                return entry
        return None

    for spec in story_plan.cast or []:
        name = str(spec.name or "").strip()
        if not name:
            continue
        match = _find_match(spec.id, name)
        if match is not None:
            if not match.get("locked"):
                if not str(match.get("description") or "").strip() and spec.description:
                    match["description"] = spec.description.strip()
                if not str(match.get("voice_description") or "").strip() and spec.voice_description:
                    match["voice_description"] = spec.voice_description.strip()
                if (not str(match.get("role") or "").strip() or match.get("role") == "character") and spec.role:
                    match["role"] = spec.role.strip()
        else:
            cand_id = str(spec.id or "").strip()
            existing_ids = {str(e.get("id") or "").strip().lower() for e in merged}
            if not cand_id or cand_id.lower() in existing_ids:
                cand_id = f"c{next_num}"
                next_num += 1
            merged.append(
                {
                    "id": cand_id,
                    "name": name,
                    "role": str(spec.role or "character").strip() or "character",
                    "description": str(spec.description or "").strip(),
                    "voice_description": str(spec.voice_description or "").strip(),
                }
            )

    by_key, has_img, _ = _build_cast_maps(merged)
    # Normalize beat subject keys onto canonical IDs so cast/scene linkage stays exact
    for scene in story_plan.scenes:
        for beat in scene.beats:
            norm_subs: list[str] = []
            for s in beat.subjects:
                m = by_key.get(s) or by_key.get(str(s).strip().lower())
                norm_id = str(m.get("id") or s) if m else s
                if norm_id not in norm_subs:
                    norm_subs.append(norm_id)
            beat.subjects = norm_subs
            if beat.focus_subject:
                fm = by_key.get(beat.focus_subject) or by_key.get(str(beat.focus_subject).strip().lower())
                if fm and fm.get("id"):
                    beat.focus_subject = str(fm["id"])

    return merged, by_key, has_img


def _stage1_plan_beats(
    brief: dict[str, Any],
    cast: list[dict[str, Any]],
    target_duration_s: float,
    cast_summary: str,
    lyric_timeline: list[dict[str, Any]] | None,
    real_world_context: dict[str, Any] | None,
    cinematic_benchmark: dict[str, Any] | None,
    strategic_treatment: dict[str, Any] | None,
    modelscope_client: Any,
    on_thinking: Callable[[str], None] | None,
    music_info: dict[str, Any] | None = None,
) -> StoryPlan:
    """Stage 1 (1 LLM Call): Pure narrative story beats + KB skill selection (zero camera jargon)."""
    kb = get_kb()
    if not modelscope_client or not modelscope_client.is_configured():
        return _fallback_story_plan(brief, cast, target_duration_s)

    dur_cfg = prompt_compiler.resolve_duration_settings(brief, music_info=music_info)
    eff_min, eff_max = dur_cfg["shot_min_s"], dur_cfg["shot_max_s"]
    n_target = max(2, min(14, round(target_duration_s / dur_cfg["avg_shot_s"])))
    kind = str(brief.get("kind") or "short_film")
    idea = str(brief.get("text") or "").strip()
    script = str(brief.get("script") or "").strip()
    if not idea and script:
        idea = script[:400]
    style_profile = prompt_compiler.resolve_brief_style(brief, cinematic_benchmark=cinematic_benchmark)
    style = style_profile["canonical_style"]
    tag_line = ", ".join(style_profile["style_tags"]) or "None"

    extra_ctx = []
    if strategic_treatment:
        extra_ctx.append(f"Strategic Treatment: {json.dumps(strategic_treatment, ensure_ascii=False)[:1200]}")
    if cinematic_benchmark and cinematic_benchmark.get("grounded"):
        extra_ctx.append(f"Benchmark Reference: {json.dumps(cinematic_benchmark.get('benchmark', {}), ensure_ascii=False)[:900]}")
    if real_world_context and real_world_context.get("grounded"):
        extra_ctx.append(f"Real-World Grounding: {json.dumps(real_world_context.get('references', []), ensure_ascii=False)[:800]}")
    if real_world_context and real_world_context.get("references_visual_brief"):
        extra_ctx.append(f"User Visual References Analysis:\n{str(real_world_context['references_visual_brief'])[:1000]}")
    if music_info and (music_info.get("bpm") or music_info.get("sections")):
        extra_ctx.append(
            f"Soundtrack Musical Structure: BPM={music_info.get('bpm')}, Duration={music_info.get('duration_s')}s, "
            f"Sections={json.dumps((music_info.get('sections') or [])[:10], ensure_ascii=False)[:700]}"
        )
    if lyric_timeline:
        extra_ctx.append(f"Lyric Timeline: {json.dumps(lyric_timeline[:16], ensure_ascii=False)[:900]}")

    medium_rule = (
        f"8. STRICT STYLE & CAST CONSISTENCY LOCK ({style_profile['medium'].upper()}): "
        f"Lock `visual_style` and `style_bible` strictly to ONE cohesive '{style}' look across EVERY scene. "
        + (
            "This is an ANIMATED / ANIME / STYLIZED project: specify ONE consistent studio animation look (lineart/texture weight, shading style, color palette). "
            "STRICTLY FORBID live-action photography terms, Kodak 2383/35mm film stocks, or real-world live-action actor names! "
            if style_profile["is_animation"]
            else "Maintain photorealistic live-action film aesthetics (NO anime/2D cartoon terms). "
        )
        + "Populate `cast` with EVERY recurring named character/location from Concept/Script/Cast (preserving cast `place` & `product` IDs cleanly in `beats[].subjects` whenever they appear), giving each an invariant physical & wardrobe `description` and `voice_description` (NEVER invent image filenames)."
    )

    script_rule = (
        "9. VERBATIM SCRIPT / LYRICS FIDELITY: When `Script/Lyrics` provides explicit spoken lines (`NAME: text` or narrator lines) or lyrics, "
        "keep the EXACT verbatim spoken words inside `beat.dialogue_line` and set `dialogue_speaker` (and `dialogue_voiceover: true` for NARRATOR/VO). "
        "When Cast includes a `place` or `location` with `has_reference_photo=true`, include its ID in `beat.subjects` for scenes set in that location."
    )
    locked_dlg_lang = prompt_compiler.resolve_dialogue_language(brief)
    variety_and_lang_rule = (
        f"10. SINGLE SPOKEN LANGUAGE LOCK: ALL `dialogue_line` values across EVERY beat MUST be strictly in `{locked_dlg_lang}` "
        "(matching the user's brief/script lines; NEVER mix English and Japanese/Chinese dialogue across beats).\n"
        "11. CINEMATOGRAPHY & SHOT VARIETY PLAN: Preserve any camera/shot cues in Concept (`EWS/crane`, `tracking/follow`, `orbit/rotate`, `empty/pillow`) "
        "in each beat's `camera_hint` and match scene `selected_cards` (`sp_montage_escalation` for sprints/chases, `sp_power_shift` for orbital confrontations, `sp_reveal_discovery` for threshold reveals, `cg_screen_direction` for sustained travel). "
        "Whenever total beats >= 5, include at least 1-2 `cutaway_transition` empty/pillow scenes with `subjects: []` (ZERO characters in frame). "
        "Reserve `needs_face_shot: true` ONLY for key close-up/dialogue turns (keep <= ~35% of beats so the film has wide, tracking, orbital, and empty shots)."
    )

    system_prompt = (
        "You are Stage 1 (Story Beat Planner & Skill Router) of Dreamrunner.\n"
        "RULES:\n"
        "1. Write PURE STORYTELLING ONLY — zero camera jargon inside `summary` (camera cues belong in `camera_hint` or `selected_cards`).\n"
        "2. Divide the story into ordered scenes; choose ~"
        f"{n_target} total beats across scenes matching Pacing='{dur_cfg['pacing_label']}' (~{dur_cfg['avg_shot_s']:.1f}s avg) "
        f"so total duration matches ~{target_duration_s:.1f}s "
        f"(every beat suggested_duration_s MUST be between {eff_min:.1f} and {eff_max:.1f} seconds).\n"
        "3. Tag each scene with 1 `scene_type` from: "
        "character_intro, dialogue, action_link, cutaway_transition, product_ad, vlog_travel, scene_transition.\n"
        "4. From the Skill Index Manifest below, choose per scene: 1 scene_pattern, 1 lighting_optics, "
        "0..1 camera_grammar, 0..1 edit_rhythm.\n"
        "5. If a beat needs a visible emotional facial expression or spoken lip-synced line, set needs_face_shot=true "
        "(keep most establishing, traversal, and empty beats `needs_face_shot: false`!). "
        "Keep at most ONE micro-expression transition per beat (never cram >2-3 emotional shifts into one beat; split multi-beat reactions across separate beats).\n"
        "6. For commercials (kind='ad'), follow 80/20 concealment: keep branded product packaging out of early story scenes "
        "and reserve the final beat of the final product_ad scene for the hero packshot.\n"
        "7. Output strictly valid JSON matching the requested schema.\n"
        f"{medium_rule}\n"
        f"{script_rule}\n"
        f"{variety_and_lang_rule}\n\n"
        f"{kb.manifest_text()}"
    )

    user_prompt = (
        f"Format: {kind}\n"
        f"Target Duration: {target_duration_s:.1f}s | Pacing: {dur_cfg['pacing_label']} ({dur_cfg['avg_shot_s']:.1f}s/shot, range {eff_min:.1f}s-{eff_max:.1f}s)\n"
        f"Style Tags: {tag_line}\n"
        f"Visual Medium & Locked Style: {style}\n"
        f"Locked Dialogue Language: {locked_dlg_lang}\n"
        f"Concept: {idea}\n"
        f"Script/Lyrics: {script[:3500]}\n"
        f"Cast:\n{cast_summary}\n"
        + ("\n".join(extra_ctx) + "\n" if extra_ctx else "")
        + "\nReturn JSON with exact keys:\n"
        "{\n"
        '  "title": "...",\n'
        '  "logline": "...",\n'
        f'  "visual_style": "{style}",\n'
        '  "style_bible": {"look": "...", "palette": "...", "lighting": "...", "camera": "..."},\n'
        '  "cast": [\n'
        '    {"id": "c1", "name": "...", "role": "protagonist", "description": "Invariant hair, build, facial archetype, and wardrobe matching the medium", "voice_description": "Age, vocal timbre, pitch, delivery"}\n'
        '  ],\n'
        '  "spatial_blueprint": {"left": "...", "back": "...", "right": "...", "axis": "..."},\n'
        '  "scenes": [\n'
        "    {\n"
        '      "scene_id": "scene_1",\n'
        '      "title": "...",\n'
        '      "location": "...",\n'
        '      "lighting_mood": "...",\n'
        '      "scene_type": "character_intro",\n'
        '      "selected_cards": ["sp_character_intro", "lo_soft_natural_daylight"],\n'
        '      "beats": [\n'
        "        {\n"
        '          "beat_id": "b1",\n'
        '          "summary": "Pure physical story action",\n'
        '          "subjects": ["c1"],\n'
        '          "focus_subject": "c1",\n'
        '          "emotion_level": 2,\n'
        '          "tension_break": false,\n'
        '          "dialogue_line": null,\n'
        '          "dialogue_speaker": null,\n'
        '          "dialogue_voiceover": false,\n'
        '          "is_hero_detail": false,\n'
        '          "needs_face_shot": false,\n'
        '          "camera_hint": "optional: els | fs | ms | cu | tracking | orbit | crane | push_in | pull_out | static",\n'
        '          "suggested_duration_s": 5.0\n'
        "        }\n"
        "      ]\n"
        "    }\n"
        "  ]\n"
        "}"
    )

    try:
        answer, _ = modelscope_client.chat_with_polling(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            on_thinking=on_thinking,
        )
        raw = _extract_json_dict(answer)
        plan_obj = StoryPlan.model_validate(raw)
        # Re-lock visual_style deterministically so LLM cannot accidentally drift mediums
        resolved = prompt_compiler.resolve_brief_style(
            brief,
            fallback_style=plan_obj.visual_style,
            cinematic_benchmark=cinematic_benchmark,
        )
        plan_obj.visual_style = resolved["canonical_style"]
        if not plan_obj.style_bible.get("look"):
            plan_obj.style_bible["look"] = plan_obj.visual_style
        return plan_obj
    except Exception as err:
        logger.warning(f"Stage 1 Story-Grammar LLM failed ({err}); using deterministic fallback.")
        return _fallback_story_plan(brief, cast, target_duration_s)


def _stage3_realize_directives(
    story_plan: StoryPlan,
    directives: list[ShotDirective],
    cast_by_key: dict[str, dict[str, Any]],
    modelscope_client: Any,
    on_thinking: Callable[[str], None] | None,
) -> dict[int, dict[str, Any]]:
    """Stage 3 (1 LLM Call): Fill vivid visual action, lighting, and diegetic sound inside locked specs."""
    kb = get_kb()
    if not modelscope_client or not modelscope_client.is_configured():
        return {}

    used_card_ids: list[str] = []
    for d in directives:
        for cid in d.selected_cards:
            if cid not in used_card_ids:
                used_card_ids.append(cid)

    cards_guidance = format_cards_for_prompt(kb, used_card_ids)
    spec_payload = [
        {
            "shot_index": d.shot_index,
            "scene_title": d.scene_title,
            "location": d.location,
            "lighting_mood": d.lighting_mood,
            "duration_s": d.duration_s,
            "locked_camera": (
                f"{_SHOT_SIZE_PROSE[d.shot_size]}, {_ANGLE_PROSE[d.angle]}, "
                f"{_MOVE_PROSE[d.movement]}, azimuth {d.camera_azimuth_deg} deg"
            ),
            "framing_note": d.framing_note,
            "optical_note": d.optical_note,
            "allow_face_shot": d.allow_face_shot,
            "face_rule_note": d.face_rule_note,
            "workflow": d.workflow,
            "subjects": d.beat.subjects,
            "beat_summary": d.beat.summary,
            "dialogue_line": d.beat.dialogue_line,
            "dialogue_speaker": d.beat.dialogue_speaker,
            "dialogue_voiceover": d.beat.dialogue_voiceover,
        }
        for d in directives
    ]

    cast_desc = [
        {
            "id": m.get("id"),
            "name": m.get("name"),
            "role": m.get("role"),
            "description": m.get("description", ""),
            "voice_description": m.get("voice_description", ""),
            "has_ref_photo": bool(m.get("master") or m.get("images")),
        }
        for m in {id(v): v for v in cast_by_key.values()}.values()
    ]

    system_prompt = (
        "You are Stage 3 (Visual Shot Realizer) for MiniMax-H3 / PIKA H3.\n"
        f"{kb.core_law_text()}\n\n"
        "=== ACTIVE DIRECTING SKILL GUIDANCE ===\n"
        f"{cards_guidance}\n\n"
        "STRICT OUTPUT RULES:\n"
        "1. NEVER alter locked_camera, duration_s, or workflow.\n"
        "2. FACE SHOT LAW: When allow_face_shot is false, NEVER describe eyes, lips, or front facial expressions; "
        "describe rear three-quarter, back-of-head, silhouette, or full-body posture.\n"
        "3. MICRO-EXPRESSION OPTIMIZATION (when allow_face_shot is true and facial emotion is shown): "
        "Write ONE 4-part beat (baseline -> trigger -> reaction -> settle) using body part x action x direction x magnitude x speed x timing "
        "and mouth corners/lips + gaze/eyebrows + facial state (happy: mouth corners slowly turning up, softened gaze; "
        "aggrieved: mouth corners pressing down gently, eyes gradually welling up; nervous: lips lightly pressed together, gaze briefly darting away). "
        "Never use vague shorthand like 'smirks', never issue competing per-part commands across eyebrows/eyes/nose/jaw/lips, and never cram >2-3 expression beats into one shot.\n"
        "4. NO NEGATED NOUNS: NEVER write 'no face', 'no people', 'no dials', 'no text' in visual_description.\n"
        "5. CONSISTENCY LOCK (STYLE & CAST): Every shot's `visual_description` MUST stay 100% locked to the provided "
        "`Visual Style` & `Style Bible` and repeat each appearing character's exact `description` clothing/hair tokens consistently. "
        "NEVER mix live-action cameras/film stocks into animated/anime projects, and NEVER switch between conflicting anime studios/styles.\n"
        "6. HONEST MOTION & CAMERA EXECUTION: Follow `locked_camera` literally! If a beat is static/kneeling/close-up, keep characters stationary — NEVER invent walking/running unless `locked_camera` is tracking/follow! "
        "If `locked_camera` specifies an orbit arc, describe the camera smoothly orbiting/rotating around the focal subject. "
        "If `subjects` is empty (`[]`), render a true unoccupied empty shot with ZERO human figures in `visual_description`.\n"
        "7. Write ONLY concrete physical visuals in `visual_description` and concrete foley/room tone in `overall_soundscape` (NEVER place spoken dialogue or <d> tags inside `overall_soundscape`).\n"
        "8. Output strictly valid JSON: {\"shots\": [{\"shot_index\": 0, \"title\": \"...\", "
        "\"visual_description\": \"...\", \"overall_soundscape\": \"...\"}]}"
    )

    user_prompt = (
        f"Title: {story_plan.title}\n"
        f"Visual Style: {story_plan.visual_style}\n"
        f"Style Bible: {json.dumps(story_plan.style_bible, ensure_ascii=False)}\n"
        f"Spatial Blueprint: {json.dumps(story_plan.spatial_blueprint, ensure_ascii=False)}\n"
        f"Cast: {json.dumps(cast_desc, ensure_ascii=False)}\n\n"
        f"Locked Shot Directives:\n{json.dumps(spec_payload, ensure_ascii=False, indent=1)}"
    )

    try:
        answer, _ = modelscope_client.chat_with_polling(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            on_thinking=on_thinking,
        )
        raw = _extract_json_dict(answer)
        out: dict[int, dict[str, Any]] = {}
        for item in raw.get("shots", []):
            if isinstance(item, dict) and "shot_index" in item:
                out[int(item["shot_index"])] = item
        return out
    except Exception as err:
        logger.warning(f"Stage 3 Visual Realizer LLM failed ({err}); using deterministic shot prose.")
        return {}


def _compile_shot_entry(
    d: ShotDirective,
    realized: dict[str, Any] | None,
    story_plan: StoryPlan,
    cast_by_key: dict[str, dict[str, Any]],
    brief: dict[str, Any],
    *,
    forced_dialogue_language: str | None = None,
) -> dict[str, Any]:
    """Compile a ShotDirective + realized prose into a normalized production.json shot dict."""
    camera_label = f"{_SHOT_SIZE_PROSE[d.shot_size]}, {_ANGLE_PROSE[d.angle]}, {_MOVE_PROSE[d.movement]}"
    title = str((realized or {}).get("title") or f"{d.scene_title}: Beat {d.shot_index + 1}").strip()

    is_empty = d.scene_type == SceneType.CUTAWAY_TRANSITION
    raw_desc = str((realized or {}).get("visual_description") or "").strip()
    if not raw_desc:
        raw_desc = (
            f"{camera_label}, {d.optical_note}. "
            f"{d.location + ', ' if d.location else ''}"
            f"{d.lighting_mood + '. ' if d.lighting_mood else ''}"
            f"{d.beat.summary}. {d.framing_note}."
        )
    elif _SHOT_SIZE_PROSE[d.shot_size].split()[0] not in raw_desc.lower():
        raw_desc = f"{camera_label}, {d.optical_note}. {raw_desc}"

    # Apply Stage 3 Leak Firewall & Face-Distance Guard
    clean_desc = sanitize_visual_prompt(raw_desc, allow_face_shot=d.allow_face_shot)
    if not d.allow_face_shot and d.beat.subjects and not is_empty and d.movement not in (CameraMove.TRACKING, CameraMove.ORBIT):
        if not any(k in clean_desc.lower() for k in ("rear", "behind", "back", "silhouette", "profile", "posture")):
            clean_desc = f"{clean_desc} Seen from a rear three-quarter posture."

    # Resolve cast members for slot binding (<Subject 1>, <Subject 2>); keep empty cutaways character-free
    chars_for_shot: list[dict[str, Any]] = []
    if not is_empty:
        for cid in d.beat.subjects:
            m = cast_by_key.get(cid) or cast_by_key.get(str(cid).lower())
            if m and m not in chars_for_shot:
                chars_for_shot.append(m)

    ref_chars = [c for c in chars_for_shot if c.get("master") or c.get("images")]
    has_ref_image = d.workflow in ("R2V", "I2V", "FL2V") and (bool(ref_chars) or d.is_fl2v)
    ref_count = 2 if (d.is_fl2v or len(ref_chars) >= 2) else (1 if has_ref_image else 0)

    # Dialogue assembly
    dialogue_items: list[dict[str, Any]] = []
    if d.beat.dialogue_line:
        dialogue_items.append(
            {
                "speaker": d.beat.dialogue_speaker or (chars_for_shot[0].get("name") if chars_for_shot else ""),
                "line": d.beat.dialogue_line,
                "voiceover": d.beat.dialogue_voiceover,
            }
        )

    style_profile = prompt_compiler.resolve_brief_style(brief, fallback_style=story_plan.visual_style)
    style_str = style_profile["canonical_style"]
    soundscape = str((realized or {}).get("overall_soundscape") or "").strip()

    compiled_prompt = prompt_compiler.compile_h3_shot_prompt(
        shot_title=title,
        base_prompt=clean_desc,
        camera=camera_label,
        style=style_str,
        has_ref_image=has_ref_image,
        ref_images_count=ref_count,
        has_ref_audio=False,
        dialogue_items=dialogue_items,
        characters=ref_chars or chars_for_shot,
        is_fl2v=d.is_fl2v,
        is_pillow_shot=is_empty,
        duration_s=d.duration_s,
        positive_only_pillow=is_empty,
        soundscape=soundscape,
        camera_move=d.movement.value,
        allow_locomotion=False if is_empty else None,
        forced_dialogue_language=forced_dialogue_language,
    )
    compiled_prompt = prompt_compiler.enforce_unified_style(
        compiled_prompt,
        brief_style=style_str,
        kind="animation" if style_profile["is_animation"] else str(brief.get("kind") or "short_film"),
        is_empty_shot=is_empty,
        camera_move=d.movement.value,
        allow_locomotion=False if is_empty else None,
    )

    if story_plan.spatial_blueprint and not is_empty:
        compiled_prompt = prompt_compiler.inject_canonical_spatial_blueprint(
            compiled_prompt,
            blueprint=story_plan.spatial_blueprint,
        )

    # Final post-compile Leak Firewall pass over detailed_description body
    def _scrub_dd(match: re.Match[str]) -> str:
        body = sanitize_visual_prompt(match.group(2), allow_face_shot=d.allow_face_shot)
        return f"{match.group(1)}{body}"

    compiled_prompt = re.sub(
        r"(detailed_description:\s*)(.*?)(?=\n\n(?:overall_soundscape|non_diegetic_music|Style lock):|\Z)",
        _scrub_dd,
        compiled_prompt,
        flags=re.DOTALL,
    )

    dur_cfg = prompt_compiler.resolve_duration_settings(brief)
    eff_min, eff_max = dur_cfg["shot_min_s"], dur_cfg["shot_max_s"]
    clamped_dur = 5.0 if d.is_fl2v else round(max(eff_min, min(eff_max, d.duration_s)), 2)

    return {
        "title": title,
        "section": d.scene_title or d.scene_id,
        "intent": d.beat.summary,
        "camera": camera_label,
        "cast": [c.get("id") or c.get("name") for c in chars_for_shot] if not is_empty else [],
        "dialogue": dialogue_items,
        "sound": soundscape,
        "duration_s": clamped_dur,
        "is_fl2v": d.is_fl2v,
        "directing_skills": list(d.selected_cards),
        "grammar_meta": {
            "scene_id": d.scene_id,
            "scene_type": d.scene_type.value,
            "shot_size": d.shot_size.name,
            "angle": d.angle.value,
            "movement": d.movement.value,
            "allow_face_shot": d.allow_face_shot,
            "camera_azimuth_deg": d.camera_azimuth_deg,
            "axis_side": d.axis_side,
            "workflow": d.workflow,
        },
        "generation": {
            "template": _WORKFLOW_TO_TEMPLATE[d.workflow],
            "settings": {
                "prompt": compiled_prompt,
            },
        },
    }


def _rebalance_beats_for_duration(
    story_plan: StoryPlan,
    target_duration_s: float,
    *,
    is_ad: bool,
    min_duration_s: float = 4.0,
    max_duration_s: float = 10.0,
) -> None:
    """Adjust beat counts before Stage 2 when target_duration_s is outside [min*N, max*N] bounds."""
    lo = max(4.0, min(10.0, float(min_duration_s or 4.0)))
    hi = max(lo, min(10.0, float(max_duration_s or 10.0)))
    if target_duration_s <= 0 or not story_plan.scenes:
        return

    all_beats = [(s_i, b_i, s, b) for s_i, s in enumerate(story_plan.scenes) for b_i, b in enumerate(s.beats)]
    if not all_beats:
        return

    has_fl2v_tail = is_ad and story_plan.scenes[-1].scene_type == SceneType.PRODUCT_AD
    fixed = 5.0 if has_fl2v_tail else 0.0
    n_flex = max(0, len(all_beats) - (1 if has_fl2v_tail else 0))

    # Too few beats to reach target_duration_s at max_duration_s/shot -> insert cutaway bridge beats
    guard = 0
    while n_flex * hi + fixed < target_duration_s - 0.1 and guard < 12:
        guard += 1
        insert_idx = max(0, len(story_plan.scenes) - (1 if has_fl2v_tail else 0))
        story_plan.scenes.insert(
            insert_idx,
            StoryScene(
                scene_id=f"scene_bridge_{guard}",
                title="Atmospheric Bridge",
                location=story_plan.scenes[0].location or "Surrounding environment",
                lighting_mood=story_plan.scenes[0].lighting_mood or "Natural ambient light",
                scene_type=SceneType.CUTAWAY_TRANSITION,
                selected_cards=["sp_cutaway_bridge", "lo_soft_natural_daylight"],
                beats=[
                    StoryBeat(
                        beat_id=f"bridge_{guard}",
                        summary="Quiet environmental detail allowing the moment to breathe naturally.",
                        subjects=[],
                        emotion_level=2,
                        suggested_duration_s=round((lo + hi) * 0.5, 2),
                    )
                ],
            ),
        )
        n_flex += 1

    # Too many beats to fit target_duration_s at min_duration_s/shot -> trim low-priority non-terminal beats
    while n_flex > 1 and n_flex * lo + fixed > target_duration_s + 0.1:
        trimmed = False
        # Prefer trimming cutaway or middle beats from largest scene
        for sc in sorted(story_plan.scenes, key=lambda x: len(x.beats), reverse=True):
            if len(sc.beats) <= 1:
                continue
            if has_fl2v_tail and sc is story_plan.scenes[-1] and len(sc.beats) <= 2:
                continue
            drop_idx = len(sc.beats) - 2 if (has_fl2v_tail and sc is story_plan.scenes[-1]) else len(sc.beats) // 2
            sc.beats.pop(drop_idx)
            n_flex -= 1
            trimmed = True
            break
        if not trimmed:
            break


def run_story_grammar_plan(
    brief: dict[str, Any],
    cast: list[dict[str, Any]],
    *,
    music_info: dict[str, Any] | None = None,
    lyric_timeline: list[dict[str, Any]] | None = None,
    real_world_context: dict[str, Any] | None = None,
    cinematic_benchmark: dict[str, Any] | None = None,
    strategic_treatment: dict[str, Any] | None = None,
    modelscope_client: Any = None,
    on_thinking: Callable[[str], None] | None = None,
    log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Execute the 3-stage Story-Grammar pipeline and return a production-ready plan dict."""
    kb = get_kb()
    cast_by_key, cast_has_img, cast_summary = _build_cast_maps(cast)
    dur_cfg = prompt_compiler.resolve_duration_settings(brief, music_info=music_info)
    target_dur = dur_cfg["target_duration_s"]
    eff_min, eff_max = dur_cfg["shot_min_s"], dur_cfg["shot_max_s"]
    kind = str(brief.get("kind") or "short_film").lower()
    is_ad = "ad" in kind or "commercial" in kind

    if log:
        log("Story-Grammar Stage 1: Planning pure story beats & selecting directing skill cards...")
    story_plan = _stage1_plan_beats(
        brief=brief,
        cast=cast,
        target_duration_s=target_dur,
        cast_summary=cast_summary,
        lyric_timeline=lyric_timeline,
        real_world_context=real_world_context,
        cinematic_benchmark=cinematic_benchmark,
        strategic_treatment=strategic_treatment,
        modelscope_client=modelscope_client,
        on_thinking=on_thinking,
        music_info=music_info,
    )
    merged_cast, cast_by_key, cast_has_img = _merge_story_plan_cast(cast, story_plan)
    _rebalance_beats_for_duration(
        story_plan,
        target_dur,
        is_ad=is_ad,
        min_duration_s=eff_min,
        max_duration_s=eff_max,
    )

    if log:
        log("Story-Grammar Stage 2: Expanding scenes & enforcing MiniMax-H3 cinematography rules...")
    directives: list[ShotDirective] = []
    skill_resolutions: list[str] = []
    n_scenes = len(story_plan.scenes)
    for s_idx, scene in enumerate(story_plan.scenes):
        has_detail = any(b.is_hero_detail for b in scene.beats)
        scene_has_refs = any(
            cast_has_img.get(cid, False)
            for b in scene.beats
            for cid in b.subjects
        )
        beat_texts = " ".join(b.summary for b in scene.beats)
        selection = resolve_scene_cards(
            kb,
            scene.selected_cards,
            has_hands_or_detail=has_detail,
            scene_type=scene.scene_type.value,
            is_product_scene=(scene.scene_type == SceneType.PRODUCT_AD),
            has_refs=scene_has_refs,
            beat_texts=beat_texts,
        )
        skill_resolutions.extend(selection.resolutions)
        expanded = expand_scene_to_directives(
            scene,
            selection,
            start_shot_index=len(directives),
            is_ad_project=is_ad,
            is_last_scene=(s_idx == n_scenes - 1),
        )
        directives.extend(expanded)

    directives = enforce_director_rules(
        directives,
        kb=kb,
        cast_has_image=cast_has_img,
        target_duration_s=target_dur,
        min_duration_s=eff_min,
        max_duration_s=eff_max,
    )

    if log:
        log(f"Story-Grammar Stage 3: Realizing {len(directives)} shots with locked H3 constraints...")
    realized_map = _stage3_realize_directives(
        story_plan=story_plan,
        directives=directives,
        cast_by_key=cast_by_key,
        modelscope_client=modelscope_client,
        on_thinking=on_thinking,
    )

    pseudo_shots = [
        {"dialogue": [{"line": b.dialogue_line}]}
        for sc in story_plan.scenes
        for b in sc.beats
        if b.dialogue_line
    ]
    locked_dlg_lang = prompt_compiler.resolve_dialogue_language(brief, shots=pseudo_shots)

    shots = [
        _compile_shot_entry(
            d=d,
            realized=realized_map.get(d.shot_index),
            story_plan=story_plan,
            cast_by_key=cast_by_key,
            brief=brief,
            forced_dialogue_language=locked_dlg_lang,
        )
        for d in directives
    ]

    outline = [
        {
            "name": s["section"],
            "summary": s["intent"],
            "duration_s": s["duration_s"],
        }
        for s in shots
    ]

    resolved_style = prompt_compiler.resolve_brief_style(
        brief,
        fallback_style=story_plan.visual_style,
        cinematic_benchmark=cinematic_benchmark,
    )
    style_bible = dict(story_plan.style_bible or {})
    style_bible.setdefault("look", resolved_style["canonical_style"])
    style_bible.setdefault("palette", "Unified palette across all scenes")
    style_bible.setdefault("lighting", "Consistent directional lighting across scenes")
    style_bible.setdefault("camera", "Adjacent shot-size progression across locked 180-degree axis")
    style_bible.setdefault("notes", f"Locked medium: {resolved_style['medium']}")

    return {
        "title": story_plan.title,
        "cast": merged_cast,
        "style": style_bible,
        "outline": outline,
        "shots": shots,
        "story_grammar_report": {
            "logline": story_plan.logline,
            "scenes": len(story_plan.scenes),
            "shots": len(shots),
            "total_duration_s": round(sum(s["duration_s"] for s in shots), 2),
            "skill_resolutions": skill_resolutions,
            "rules_enforced": [
                "face_only_in_cu_ecu",
                "duration_seconds_not_frames",
                "segment_bounds_4s_to_10s",
                "adjacent_shot_size_ladder",
                "30_deg_azimuth_and_180_deg_axis",
                "prompt_leak_firewall",
            ],
        },
    }


def restyle_scene(
    scene: StoryScene,
    new_cards: list[str],
    brief: dict[str, Any],
    cast: list[dict[str, Any]],
    *,
    is_last_scene: bool = False,
    prev_directive: ShotDirective | None = None,
    next_directive: ShotDirective | None = None,
    target_duration_s: float | None = None,
    modelscope_client: Any = None,
) -> list[dict[str, Any]]:
    """Re-run Stage 2 + Stage 3 for a single scene while checking adjacent scene boundaries."""
    kb = get_kb()
    cast_by_key, cast_has_img, _ = _build_cast_maps(cast)
    scene_has_refs = any(
        cast_has_img.get(cid, False)
        for b in scene.beats
        for cid in b.subjects
    )
    beat_texts = " ".join(b.summary for b in scene.beats)
    selection = resolve_scene_cards(
        kb,
        new_cards,
        has_hands_or_detail=any(b.is_hero_detail for b in scene.beats),
        scene_type=scene.scene_type.value,
        is_product_scene=(scene.scene_type == SceneType.PRODUCT_AD),
        has_refs=scene_has_refs,
        beat_texts=beat_texts,
    )
    is_ad = "ad" in str(brief.get("kind") or "").lower() or "commercial" in str(brief.get("kind") or "").lower()
    start_idx = (prev_directive.shot_index + 1) if prev_directive is not None else 0
    scene_directives = expand_scene_to_directives(
        scene,
        selection,
        start_shot_index=start_idx,
        is_ad_project=is_ad,
        is_last_scene=is_last_scene,
    )

    window: list[ShotDirective] = []
    if prev_directive is not None:
        window.append(prev_directive.model_copy(deep=True))
    window.extend(scene_directives)
    if next_directive is not None:
        window.append(next_directive.model_copy(deep=True))

    enforced_window = enforce_director_rules(
        window,
        kb=kb,
        cast_has_image=cast_has_img,
        target_duration_s=target_duration_s,
    )
    start_slice = 1 if prev_directive is not None else 0
    end_slice = len(enforced_window) - (1 if next_directive is not None else 0)
    directives = enforced_window[start_slice:end_slice]

    dummy_plan = StoryPlan(title=str(brief.get("title") or "Restyled Scene"), scenes=[scene])
    realized = _stage3_realize_directives(dummy_plan, directives, cast_by_key, modelscope_client, None)
    return [
        _compile_shot_entry(d, realized.get(d.shot_index), dummy_plan, cast_by_key, brief)
        for d in directives
    ]
