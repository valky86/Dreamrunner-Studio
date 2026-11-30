"""Smooth Pipeline for Dreamrunner (Conflict-Free Design).

Reverse flow:
1. Skeleton First: Python deterministically generates the shot skeleton
   using 3 Macro-Templates (CHARACTER_OBJECT, DIALOGUE, PILLOW_BLANK).
2. Prose Second: Action and dialogue prose fill locked slots.
3. Compile-Time Invariant Injection: AnchorRegistry programmatically injects
   optical headers, character likeness, wardrobe tokens, and voice anchors.
4. Grammar-Aware Cost Evaluation: Cost adapter waives proximity penalties on
   inserts/pillows and verifies the modular hardware render ladder.
5. Strict Schema Validation: Emits plans that strictly pass validate.py (P01-P07).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .adapter import build_canonical_plan, to_canonical_plan, to_production_store_plan
from .anchors import AnchorRegistry, CharacterAnchor, ensure_ending_state, format_timestamp_ms
from .cost_adapter import (
    GrammarCostAdapter,
    check_modular_congruence,
    compute_smooth_gen_cost,
    compute_smooth_transition_cost,
    snap_to_ladder,
)
from .reconcile import (
    max_allowed_sub_shots,
    reconcile_clip_sub_shots,
    reconcile_slot_sub_cuts,
    split_duration_ms,
)
from .schemas import (
    BeatClassification,
    CompiledClip,
    LLMClipFill,
    LLMSubShotFill,
    MacroTemplateType,
    PrevClipContext,
    ShotRole,
    ShotScale,
    SkeletonPlan,
    SubCutSpec,
    TemplateSlot,
)
from .skeleton import BeatInput, build_skeleton, classify_beat, generate_skeleton
from .skill_router import SkillDefinition, SkillRecord, SkillRouter, default_skill_router
from .supervisor import (
    SpeakingRateConfig,
    SupervisionFinding,
    SupervisionReport,
    apply_surgical_patches,
    audit_tier_a,
    audit_tier_b_and_patch,
    build_storyboard_summary,
    check_anchor_and_r2v_integrity,
    check_cfg1_negatives_and_length,
    check_directing_technique,
    check_dropped_dialogue,
    check_feasibility,
    check_ladder_and_total_duration,
    check_speaking_rate,
)

logger = logging.getLogger(__name__)


def _extract_beats_from_legacy_plan(
    plan: Mapping[str, Any] | None,
    brief: Mapping[str, Any] | None = None,
) -> list[BeatClassification]:
    """Extracts dramatic beats from strategic_treatment, legacy plan shots, or defaults."""
    # 1. Prefer narrative_spine from strategic_treatment if available (Pass 1 fast path)
    treatment = (brief or {}).get("strategic_treatment") if brief else None
    if treatment and isinstance(treatment, dict) and treatment.get("narrative_spine"):
        spine = treatment["narrative_spine"]
        beats: list[BeatClassification] = []
        for i, b in enumerate(spine):
            b_desc = str(b.get("description") or b.get("visual") or b.get("beat") or b.get("action") or "")
            b_tension = float(b.get("tension", 0.5))
            b_info = float(b.get("information", 0.5))
            has_dial = bool(b.get("dialogue") or b.get("voiceover") or b.get("has_dialogue"))
            dial_line = str(b.get("dialogue") or b.get("voiceover") or b.get("dialogue_text") or "") or None
            speaker = str(b.get("speaker_id") or b.get("speaker") or "") or None
            is_packshot = bool(b.get("is_packshot") or "packshot" in b_desc.lower())
            beats.append(
                BeatClassification(
                    beat_id=f"B{i+1}",
                    tension=b_tension,
                    information=b_info,
                    has_dialogue=has_dial,
                    dialogue_text=dial_line,
                    speaker_id=speaker,
                    action_summary=b_desc,
                    is_commercial_hero_packshot=is_packshot,
                )
            )
        if beats:
            return beats

    # 2. Extract from existing legacy plan shots if provided
    if plan and plan.get("shots"):
        shots = plan.get("shots") or []
        beats = []
        for i, s in enumerate(shots):
            dialogue = s.get("dialogue") or []
            first_dial = dialogue[0] if (dialogue and isinstance(dialogue, list)) else {}
            line = first_dial.get("line") if isinstance(first_dial, dict) else None
            speaker = first_dial.get("speaker") if isinstance(first_dial, dict) else None

            intent_text = str(s.get("intent") or s.get("title") or "")
            is_packshot = ("packshot" in intent_text.lower() or "packshot" in str(s.get("title") or "").lower() or bool(s.get("is_fl2v")))

            beats.append(
                BeatClassification(
                    beat_id=f"B{i+1}",
                    tension=0.5,
                    information=0.5,
                    has_dialogue=bool(line),
                    dialogue_text=line,
                    speaker_id=speaker,
                    action_summary=str(s.get("prompt") or s.get("intent") or "")[:200],
                    is_commercial_hero_packshot=is_packshot,
                )
            )
        if beats:
            return beats

    # 3. Default dramatic arc beats
    return [
        BeatClassification(beat_id="B1", tension=0.4, information=0.5, action_summary="World introduction"),
        BeatClassification(
            beat_id="B2",
            tension=0.6,
            information=0.6,
            has_dialogue=True,
            dialogue_text="We have to move forward.",
            action_summary="Crucial confrontation",
        ),
        BeatClassification(beat_id="B3", tension=0.8, information=0.7, action_summary="Peak kinetic climax"),
        BeatClassification(beat_id="B4", tension=0.2, information=0.2, action_summary="Contemplative aftermath"),
    ]


def run_smooth_pipeline(
    brief: Mapping[str, Any],
    plan: Mapping[str, Any] | None = None,
    ledger: Any = None,
    intent: Any = None,
    outdir: Any = None,
    log: Callable[[str], None] | None = None,
    *,
    project_id: str | None = None,
    beats: Sequence[BeatClassification] | None = None,
    registry: AnchorRegistry | None = None,
    llm_fill_fn: Callable[..., Any] | None = None,
    llm_critic_fn: Callable[[str, str], Any] | None = None,
    skills_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Public execution entry point for smooth_pipeline."""
    say = log or (lambda msg: logger.info(msg))
    say("[smooth_pipeline] Stage 1: Beat classification and narrative extraction")
    parsed_beats = list(beats) if beats is not None else _extract_beats_from_legacy_plan(plan, brief=brief)

    # Setup Anchor Registry
    kind = str(brief.get("kind") or "short_film")
    benchmark_film = str(brief.get("benchmark_film") or "Spike Jonze's Her")
    if registry is None:
        registry = AnchorRegistry(
            benchmark_film=benchmark_film,
            scene_context=str(brief.get("scene_context") or "Interior minimalist architectural setting with directional daylight."),
        )

        # Register cast from brief or legacy plan if present
        cast_entries = (plan.get("cast") if plan else None) or brief.get("cast") or []
        if cast_entries:
            for c in cast_entries:
                c_name = str(c.get("name") or "Subject 1")
                c_desc = str(c.get("description") or "charcoal coat, white shirt")
                registry.register_character(
                    CharacterAnchor(
                        character_id=c_name.lower().replace(" ", "_"),
                        name=c_name,
                        actor_archetype=f"reminiscent of character in {benchmark_film}",
                        invariant_wardrobe=c_desc,
                        voice_actor_reference=f"Narrator in {benchmark_film}",
                    )
                )
        else:
            # Default archetype
            registry.register_character(
                CharacterAnchor(
                    character_id="theodore",
                    name="Theodore",
                    actor_archetype=f"reminiscent of Joaquin Phoenix in {benchmark_film}",
                    invariant_wardrobe="tailored charcoal wool jacket, crisp white cotton shirt",
                    voice_actor_reference="Joaquin Phoenix",
                )
            )

    # Attach R2V asset paths from brief if specified
    if brief.get("r2v_asset_paths") and isinstance(brief.get("r2v_asset_paths"), dict):
        registry.r2v_asset_paths.update(brief["r2v_asset_paths"])
    if brief.get("r2v_location_label"):
        registry.r2v_location_label = str(brief["r2v_location_label"])

    # Stage 2: Deterministic Skeleton Generation
    say("[smooth_pipeline] Stage 2: Deterministic Macro-Template skeleton generation")
    pid = project_id or str(brief.get("project_id") or brief.get("title") or "smooth_plan")
    skeleton = generate_skeleton(brief, parsed_beats, plan_id=pid)

    # Stage 3: Scoped Skill Retrieval & Stage 4: Constrained Fill
    say("[smooth_pipeline] Stage 3 & 4: Skill routing and prompt fill")
    router = SkillRouter.from_directory(skills_dir) if skills_dir else default_skill_router
    cost_adapter = GrammarCostAdapter()

    prev_context = PrevClipContext(
        scene_context=registry.scene_context,
        lighting_cue=getattr(registry, "lighting_spec", None) or "directional practical tungsten and soft ambient daylight",
    )
    for idx, slot in enumerate(skeleton.slots):
        # 1-2 skills
        skills = router.route_skills(slot.template_type, energy_band="mid", max_skills=2)
        slot.assigned_skills = tuple(s.skill_id for s in skills)
        skill_prose = " ".join(s.decorator_text for s in skills)

        if llm_fill_fn is not None:
            # Pluggable LLM Fill with sliding-window continuity context
            import inspect
            sig = inspect.signature(llm_fill_fn)
            if "prev_clip_context" in sig.parameters or len(sig.parameters) >= 3:
                fill = llm_fill_fn(slot, skills, prev_clip_context=prev_context)
            else:
                fill = llm_fill_fn(slot, skills)
            registry.compile_clip_fill(slot, fill)
        else:
            # Procedural / Deterministic Fill with sliding-window vector chaining
            matching_beat = next((b for b in parsed_beats if b.beat_id == slot.beat_id), None)
            action_prose = matching_beat.action_summary if matching_beat else "Subject interacts purposefully with the environment."
            if prev_context.ending_state and idx > 0 and not slot.entry_vector:
                slot.entry_vector = prev_context.transition_out

            slot.final_compiled_prompt = registry.compile_prompt(
                slot,
                character_id=slot.dialogue_speaker or None,
                action_prose=action_prose,
                extra_skills_prose=skill_prose,
            )

        # Update sliding-window context for next slot
        ending_st = slot.ending_state or (slot.sub_cuts[-1].ending_state if slot.sub_cuts else "")
        prev_context = PrevClipContext(
            slot_id=slot.slot_id,
            ending_state=ending_st,
            transition_out=slot.exit_vector or "ambient_drift",
            scene_context=registry.scene_context,
            lighting_cue=getattr(registry, "lighting_spec", None) or "directional practical tungsten and soft ambient daylight",
            last_subject_action=slot.raw_action_prose or (slot.sub_cuts[0].action_prose if slot.sub_cuts else ""),
            last_scale=slot.scale.value if hasattr(slot.scale, "value") else str(slot.scale),
        )

    # Stage 5: Cost & Congruence Validation
    say("[smooth_pipeline] Stage 5: Grammar-aware cost evaluation & modular ladder audit")
    cost_res = cost_adapter.evaluate_cost_exemptions(skeleton.slots)
    transition_cost_q1000 = sum(
        compute_smooth_transition_cost(skeleton.slots[i], skeleton.slots[i + 1])
        for i in range(len(skeleton.slots) - 1)
    )
    gen_cost_q1000 = compute_smooth_gen_cost(skeleton.slots)
    say(
        f"[smooth_pipeline] Modular congruence: {cost_res.is_congruent} | "
        f"Exemptions: {len(cost_res.proximity_penalty_exemptions)} proximity, "
        f"{len(cost_res.generation_penalty_exemptions)} gen penalty waived | "
        f"Costs: transition={transition_cost_q1000}q1000, gen={gen_cost_q1000}q1000"
    )

    # Stage 6: Two-Tier Final Supervision Gate (Tier A: Deterministic Auditor + Tier B: Single-Pass Semantic Critic)
    say("[smooth_pipeline] Stage 6: Two-tier final supervision audit")
    target_dur_s = float((brief or {}).get("duration_s") or 0.0) or None
    supervision_report = audit_tier_b_and_patch(
        skeleton,
        parsed_beats,
        registry,
        llm_critic_fn=llm_critic_fn,
        target_duration_s=target_dur_s,
    )
    say(
        f"[smooth_pipeline] Supervision audit: Tier A {'PASS' if supervision_report.tier_a_passed else 'FAIL'}, "
        f"Tier B {'PASS' if supervision_report.tier_b_passed else 'PATCHED'} "
        f"({supervision_report.error_count} errors, {supervision_report.warning_count} warnings, "
        f"{supervision_report.repaired_count} repaired/patched)"
    )

    # Stage 7: CanonicalPlan compilation & schema verification
    # UNCONDITIONALLY executed AFTER Stage 6 supervision completes all ladder bumps,
    # duration rebalancing, soft-negative repairs, and Tier B patches, ensuring
    # canonical_plan.protected_hash and to_canonical_plan() projection_sha256 are 100% synchronized.
    say("[smooth_pipeline] Stage 7: CanonicalPlan compilation & schema verification")
    canonical_plan = build_canonical_plan(skeleton, brief, registry, plan_id=pid)
    canonical_dict = to_canonical_plan(project_id=pid, compiled_clips=skeleton.slots)

    # Production store output dict
    prod_plan = to_production_store_plan(skeleton, brief, registry)
    prod_plan["canonical_plan"] = canonical_plan.to_dict()
    prod_plan["canonical_plan_hash"] = canonical_plan.protected_hash
    prod_plan["projection_sha256"] = canonical_dict["projection_sha256"]
    prod_plan["total_duration_ms"] = canonical_dict["total_duration_ms"]
    prod_plan["canonical_clips_dict"] = canonical_dict
    prod_plan["modular_congruence"] = cost_res.is_congruent
    prod_plan["supervision_report"] = supervision_report.to_dict()
    prod_plan["smooth_metadata"] = {
        "auto_pillow_inserted": skeleton.auto_pillow_inserted,
        "total_ticks": skeleton.total_ticks,
        "segment_count": len(skeleton.slots),
        "tier_a_passed": supervision_report.tier_a_passed,
        "tier_b_passed": supervision_report.tier_b_passed,
    }
    prod_plan["smooth_metrics"] = {
        "transition_cost_q1000": transition_cost_q1000,
        "gen_cost_q1000": gen_cost_q1000,
        "clip_count": len(skeleton.slots),
    }

    say(
        f"[smooth_pipeline] Complete: {len(prod_plan['shots'])} shots / "
        f"{skeleton.total_seconds:.2f}s total runtime on hardware render ladder"
    )
    return prod_plan


__all__ = [
    "run_smooth_pipeline",
    "generate_skeleton",
    "build_skeleton",
    "AnchorRegistry",
    "CharacterAnchor",
    "GrammarCostAdapter",
    "build_canonical_plan",
    "to_canonical_plan",
    "to_production_store_plan",
    "SkillRouter",
    "SkillRecord",
    "SkillDefinition",
    "BeatInput",
    "BeatClassification",
    "PrevClipContext",
    "TemplateSlot",
    "SubCutSpec",
    "LLMSubShotFill",
    "LLMClipFill",
    "CompiledClip",
    "SupervisionFinding",
    "SupervisionReport",
    "SpeakingRateConfig",
    "audit_tier_a",
    "audit_tier_b_and_patch",
    "apply_surgical_patches",
    "build_storyboard_summary",
    "snap_to_ladder",
    "check_modular_congruence",
    "compute_smooth_transition_cost",
    "compute_smooth_gen_cost",
    "format_timestamp_ms",
    "ensure_ending_state",
    "reconcile_slot_sub_cuts",
    "reconcile_clip_sub_shots",
    "max_allowed_sub_shots",
    "split_duration_ms",
]
