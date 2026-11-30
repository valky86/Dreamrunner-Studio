"""Stage 2B & Stage 3 Gatekeeper: Deterministic rules, MiniMax-H3 face/duration guards, and Prompt Leak Firewall."""
from __future__ import annotations

import re
from typing import Any

from ..directing_kb.loader import DirectingKB, merge_hard_constraints
from .schemas import (
    CameraAngle,
    CameraMove,
    SceneType,
    ShotDirective,
    ShotSize,
)

# Tokens that must NEVER leak into MiniMax-H3 diffusion text prompts
_SKILL_ID_RE = re.compile(r"\b(?:sp|cg|lo|er|h3)_[a-z0-9_]+\b", re.I)
_JARGON_RE = re.compile(
    r"\b(?:OTS|ECU|MCU|ELS_LS|ELS|180-degree\s+rule|30-degree\s+rule|axis_side|shot_size)\b"
)
# Negative noun phrases in positive visual descriptions cause H3 to hallucinate the negated noun
_NEGATED_NOUN_RE = re.compile(
    r"(?i)(?:(?:,\s*|\s+)(?:with|and|featuring|showing|having))?\s*\b(?:"
    r"no\s+human\s+face(?:\s+in\s+frame)?|no\s+face(?:s)?|without\s+face|"
    r"no\s+person(?:\s+visible)?|no\s+people|no\s+vehicle(?:s)?|no\s+dials|no\s+gauges|"
    r"no\s+text|no\s+lettering|no\s+logos?|no\s+watermarks?"
    r")\b(?:\s+in\s+frame)?[,.]?\s*"
)
# Close-up facial feature tokens stripped from wide/medium shots where H3 cannot resolve faces
_WIDE_FACE_DETAIL_RE = re.compile(
    r"(?i)\b(?:close-up\s+on\s+(?:his|her|their)\s+face|facial\s+expression|eyes\s+glistening|"
    r"subtle\s+smile|lips\s+trembling|detailed\s+eyes|micro-expression|"
    r"mouth\s+corners?\s+(?:slowly\s+)?(?:turning|lifting|pressing)|lower\s+eyelids?\s+lifting|"
    r"eyes\s+(?:gradually\s+)?welling\s+up|smirks?)\b[,.]?\s*"
)

_SIZE_FRAMING_FALLBACK = {
    ShotSize.ELS_LS: "Extreme wide framing establishing environment and scale.",
    ShotSize.FS: "Full-body framing showing posture within the environment.",
    ShotSize.MS: "Medium waist-up framing capturing upper-body posture and interaction.",
    ShotSize.MCU: "Medium chest-up framing focusing on shoulders and movement.",
    ShotSize.CU: "Close-up framing capturing subtle expression or focal detail.",
    ShotSize.ECU: "Extreme macro close-up isolating key texture, gaze, or mechanism.",
}


def sanitize_visual_prompt(text: str, *, allow_face_shot: bool) -> str:
    """G06 Leak Firewall + MiniMax-H3 positive-only & face-distance sanitation."""
    clean = str(text or "").strip()
    clean = _SKILL_ID_RE.sub("", clean)
    clean = _JARGON_RE.sub("", clean)
    clean = _NEGATED_NOUN_RE.sub(" ", clean)
    if not allow_face_shot:
        clean = _WIDE_FACE_DETAIL_RE.sub(" ", clean)
    clean = re.sub(r"\s{2,}", " ", clean)
    clean = re.sub(r"\s+([,.;:])", r"\1", clean)
    clean = re.sub(r"([,;:])\s*\.", ".", clean)
    clean = re.sub(r"\b(?:with|and)\s*\.", ".", clean, flags=re.I)
    return clean.strip(" ,;")


def distribute_durations(
    shots: list[ShotDirective],
    target_duration_s: float | None,
    *,
    min_duration_s: float = 4.0,
    max_duration_s: float = 10.0,
) -> list[ShotDirective]:
    """Scale non-FL2V shot durations to fit target_duration_s while respecting [min_duration_s, max_duration_s] (clamped to [4.0, 10.0]s)."""
    lo = max(4.0, min(10.0, float(min_duration_s or 4.0)))
    hi = max(lo, min(10.0, float(max_duration_s or 10.0)))
    if not shots or not target_duration_s or target_duration_s <= 0:
        for s in shots:
            s.duration_s = 5.0 if s.is_fl2v else round(max(lo, min(hi, s.duration_s)), 2)
        return shots

    fixed_total = sum(5.0 for s in shots if s.is_fl2v)
    flex_shots = [s for s in shots if not s.is_fl2v]
    if not flex_shots:
        for s in shots:
            s.duration_s = 5.0
        return shots

    flex_target = max(lo * len(flex_shots), min(hi * len(flex_shots), target_duration_s - fixed_total))
    raw_sum = sum(max(lo, min(hi, s.duration_s)) for s in flex_shots) or ((lo + hi) * 0.5 * len(flex_shots))

    for s in flex_shots:
        scaled = (max(lo, min(hi, s.duration_s)) / raw_sum) * flex_target
        s.duration_s = round(max(lo, min(hi, scaled)), 2)

    # Multi-pass residual redistribution across flex shots with available headroom
    for _ in range(max(4, len(flex_shots) * 2)):
        drift = round(flex_target - sum(s.duration_s for s in flex_shots), 2)
        if abs(drift) < 0.01:
            break
        candidates = [
            s for s in flex_shots
            if ((hi - s.duration_s >= 0.01) if drift > 0 else (s.duration_s - lo >= 0.01))
        ]
        if not candidates:
            break
        share = drift / len(candidates)
        progressed = False
        for s in candidates:
            room = (hi - s.duration_s) if drift > 0 else (s.duration_s - lo)
            step = min(room, abs(share))
            if step < 0.01 and abs(drift) >= 0.01:
                step = min(room, abs(drift))
            adj = round(step * (1 if drift > 0 else -1), 2)
            if abs(adj) >= 0.01:
                s.duration_s = round(max(lo, min(hi, s.duration_s + adj)), 2)
                drift = round(flex_target - sum(x.duration_s for x in flex_shots), 2)
                progressed = True
            if abs(drift) < 0.01:
                break
        if not progressed:
            break

    for s in shots:
        if s.is_fl2v:
            s.duration_s = 5.0
    return shots


def _rebalance_sequence_cinematography(shots: list[ShotDirective]) -> None:
    """Sequence-level choreography balancer before G01-G07 enforcement.

    Ensures longer sequences (>= 4-5 shots) include real spatial & camera variety
    (wide/full shots, camera orbit rotations, tracking follow shots, and pure empty cutaways)
    instead of collapsing into repetitive CU + static medium alternating cuts.
    """
    if not shots:
        return

    # 1. Cutaway/pillow shots must remain truly unoccupied empty compositions
    for s in shots:
        if s.scene_type == SceneType.CUTAWAY_TRANSITION:
            s.beat.subjects = []
            s.beat.focus_subject = None
            s.allow_face_shot = False
            s.workflow = "T2V"

    non_pack = [s for s in shots if not s.is_fl2v]
    if len(non_pack) < 4:
        return

    # 2. Prevent >55% CU/ECU collapse across sequences when beats aren't explicit face-on dialogue
    cu_candidates = [
        s for s in non_pack
        if s.shot_size >= ShotSize.CU
        and s.scene_type != SceneType.CUTAWAY_TRANSITION
        and (not s.beat.dialogue_line or s.beat.dialogue_voiceover)
        and not s.beat.is_hero_detail
    ]
    total_cu = sum(1 for s in non_pack if s.shot_size >= ShotSize.CU)
    cycle_sizes = [ShotSize.FS, ShotSize.MS, ShotSize.ELS_LS]
    c_i = 0
    while cu_candidates and (total_cu / len(non_pack)) > 0.55:
        target = cu_candidates.pop(0)
        new_sz = ShotSize.ELS_LS if target.shot_index == 0 else cycle_sizes[c_i % len(cycle_sizes)]
        c_i += 1
        target.shot_size = new_sz
        target.beat.needs_face_shot = False
        target.framing_note = _SIZE_FRAMING_FALLBACK[new_sz]
        total_cu -= 1

    # 3. Guarantee at least one establishing wide/crane shot when missing on long sequences
    moves = {s.movement for s in non_pack}
    sizes = {s.shot_size for s in non_pack}
    if ShotSize.ELS_LS not in sizes or (CameraMove.CRANE not in moves and CameraMove.PULL_OUT not in moves):
        wide_cand = next(
            (s for s in non_pack if s.scene_type == SceneType.CUTAWAY_TRANSITION),
            next((s for s in non_pack if s.shot_index == 0 and (not s.beat.dialogue_line or s.beat.dialogue_voiceover)), None),
        )
        if wide_cand is not None:
            wide_cand.shot_size = ShotSize.ELS_LS
            if CameraMove.CRANE not in moves:
                wide_cand.movement = CameraMove.CRANE
            wide_cand.framing_note = "Elevated wide establishing crane shot revealing architectural scale and atmospheric depth."
            moves = {s.movement for s in non_pack}

    # 4. Guarantee at least one following/tracking shot when travel/motion beats exist
    if CameraMove.TRACKING not in moves:
        travel_kw = ("run", "sprint", "dash", "cross", "follow", "chase", "stride", "rush", "fog", "travel", "move")
        track_cand = next(
            (
                s for s in non_pack
                if s.scene_type != SceneType.CUTAWAY_TRANSITION
                and not s.beat.dialogue_line
                and any(k in (s.beat.summary or "").lower() for k in travel_kw)
            ),
            None,
        )
        if track_cand is not None:
            if track_cand.shot_size >= ShotSize.CU:
                track_cand.shot_size = ShotSize.FS
            track_cand.movement = CameraMove.TRACKING
            track_cand.framing_note = "Dynamic lateral tracking follow shot moving smoothly with the character's stride."
            moves = {s.movement for s in non_pack}

    # 5. Guarantee at least one camera rotation (ORBIT) on >=4-shot sequences
    if CameraMove.ORBIT not in moves:
        orbit_cand = next(
            (
                s for s in non_pack[1:]
                if s.scene_type not in (SceneType.CUTAWAY_TRANSITION,)
                and s.movement not in (CameraMove.TRACKING, CameraMove.CRANE)
                and (not s.beat.dialogue_line or s.beat.tension_break)
            ),
            None,
        )
        if orbit_cand is not None:
            if orbit_cand.shot_size == ShotSize.ECU:
                orbit_cand.shot_size = ShotSize.MS
            orbit_cand.movement = CameraMove.ORBIT
            orbit_cand.framing_note = "Smooth controlled orbital camera rotation arcing around the focal subject and lighting."


def enforce_director_rules(
    shots: list[ShotDirective],
    *,
    kb: DirectingKB | None = None,
    cast_has_image: dict[str, bool] | None = None,
    target_duration_s: float | None = None,
    min_duration_s: float = 4.0,
    max_duration_s: float = 10.0,
) -> list[ShotDirective]:
    """Deterministic Stage 2B gatekeeper enforcing G01-G07 and MiniMax-H3 hardware rules."""
    if not shots:
        return shots

    _rebalance_sequence_cinematography(shots)

    cast_ref_map = cast_has_image or {}
    ecu_count_by_scene: dict[str, int] = {}
    dutch_count_by_scene: dict[str, int] = {}
    dolly_zoom_used = False
    non_eye_count = 0

    for i, shot in enumerate(shots):
        prev = shots[i - 1] if i > 0 else None
        same_scene = prev is not None and prev.scene_id == shot.scene_id

        if kb and shot.selected_cards:
            hc = merge_hard_constraints(kb, shot.selected_cards)
        else:
            from ..directing_kb.schema import HardConstraints
            hc = HardConstraints()

        wants_face = bool(
            shot.beat.needs_face_shot
            or (shot.beat.dialogue_line and not shot.beat.dialogue_voiceover)
        )

        original_size = shot.shot_size

        # G01: Adjacent shot-size ladder (delta <= 1 on same subject within same scene on hard cut)
        if (
            same_scene
            and shot.scene_type not in (SceneType.CUTAWAY_TRANSITION, SceneType.SCENE_TRANSITION)
            and prev.scene_type not in (SceneType.CUTAWAY_TRANSITION, SceneType.SCENE_TRANSITION)
            and shot.beat.focus_subject == prev.beat.focus_subject
            and prev.transition_out == "cut"
        ):
            delta = int(shot.shot_size) - int(prev.shot_size)
            if abs(delta) >= 2:
                step = 1 if delta > 0 else -1
                candidate = ShotSize(int(prev.shot_size) + step)
                # Never downgrade a required face shot below CU
                if wants_face and candidate < ShotSize.CU:
                    shot.shot_size = ShotSize.CU
                else:
                    shot.shot_size = candidate

        # G04A: ECU budget (max 1-2 per scene, peak or hero detail only)
        if shot.shot_size == ShotSize.ECU:
            used_ecu = ecu_count_by_scene.get(shot.scene_id, 0)
            if used_ecu >= hc.max_ecu_in_scene or (shot.beat.emotion_level < 4 and not shot.beat.is_hero_detail):
                shot.shot_size = ShotSize.CU
            else:
                ecu_count_by_scene[shot.scene_id] = used_ecu + 1

        # G04B: Dutch angle budget & 80% eye_level target
        if shot.angle == CameraAngle.DUTCH:
            used_dutch = dutch_count_by_scene.get(shot.scene_id, 0)
            if used_dutch >= max(1, hc.max_dutch_in_scene) or shot.beat.emotion_level < 4:
                shot.angle = CameraAngle.EYE_LEVEL
            else:
                dutch_count_by_scene[shot.scene_id] = used_dutch + 1

        if shot.angle != CameraAngle.EYE_LEVEL:
            # Keep non-eye-level angles around <= 20-25% except explicit product ad hero angles
            if (non_eye_count + 1) / max(4, len(shots)) > 0.25 and not shot.is_fl2v:
                shot.angle = CameraAngle.EYE_LEVEL
            else:
                non_eye_count += 1

        # G04C: Dolly zoom capped at 1 per production
        if shot.movement == CameraMove.DOLLY_ZOOM:
            if dolly_zoom_used or shot.beat.emotion_level < 5:
                shot.movement = CameraMove.PUSH_IN
            else:
                dolly_zoom_used = True

        # G02: 30-degree azimuth rule on same subject within same scene
        if same_scene and shot.beat.focus_subject == prev.beat.focus_subject:
            diff = abs(shot.camera_azimuth_deg - prev.camera_azimuth_deg) % 360
            diff = min(diff, 360 - diff)
            if diff < hc.min_azimuth_shift_deg:
                shot.camera_azimuth_deg = (prev.camera_azimuth_deg + max(45, hc.min_azimuth_shift_deg)) % 360

        # G03: 180-degree axis lock for multi-character or axis-locked scenes
        if same_scene and (hc.lock_180_axis or prev.axis_side is not None):
            shot.axis_side = prev.axis_side or f"{shot.scene_id}_A_side"
            if prev.screen_direction and shot.screen_direction is None:
                shot.screen_direction = prev.screen_direction

        # G05: MiniMax-H3 Face Shot Law + Optical Depth
        # Face shots can ONLY appear in CU (4) and ECU (5).
        has_subjects = bool(shot.beat.subjects) and shot.scene_type != SceneType.CUTAWAY_TRANSITION
        if wants_face and has_subjects and shot.shot_size < ShotSize.CU:
            shot.shot_size = ShotSize.CU

        # Keep framing_note synchronized whenever rules adjust shot_size
        if shot.shot_size != original_size:
            shot.framing_note = _SIZE_FRAMING_FALLBACK[shot.shot_size]

        shot.allow_face_shot = has_subjects and (shot.shot_size in (ShotSize.CU, ShotSize.ECU))
        if shot.allow_face_shot:
            shot.face_rule_note = (
                "Close-up / extreme close-up framing: visible facial expression, eyes, and natural lip motion permitted."
            )
        elif has_subjects:
            shot.face_rule_note = (
                "Wide/medium framing: show character strictly in rear three-quarter, back-of-head, silhouette, "
                "or full-body posture; do NOT describe eyes, lips, or front facial features."
            )
        else:
            shot.face_rule_note = (
                "Atmospheric/environment framing with no characters; describe physical objects, light, and surfaces positively."
            )

        if shot.shot_size >= ShotSize.MCU:
            shot.optical_note = (
                "mid-telephoto lens compression, wide-aperture shallow depth of field, "
                "softly blurred background isolating the focal subject"
            )
        else:
            shot.optical_note = "natural wide-to-normal lens perspective, deep spatial focus"

        # G07: MiniMax-H3 duration bounds (4.0s-10.0s; 5.0s FL2V) & Workflow routing
        if shot.is_fl2v or shot.workflow == "FL2V":
            shot.is_fl2v = True
            shot.workflow = "FL2V"
            shot.duration_s = 5.0
        else:
            shot.duration_s = round(max(4.0, min(10.0, float(shot.duration_s))), 2)
            if shot.scene_type in (SceneType.CUTAWAY_TRANSITION, SceneType.SCENE_TRANSITION) or not shot.beat.subjects:
                shot.workflow = "T2V"
            else:
                # Route to R2V if at least one referenced cast member has an image; else T2V with text archetype
                ref_count = sum(1 for cid in shot.beat.subjects if cast_ref_map.get(cid, False))
                shot.workflow = "R2V" if ref_count >= 1 else "T2V"

    return distribute_durations(
        shots,
        target_duration_s,
        min_duration_s=min_duration_s,
        max_duration_s=max_duration_s,
    )
