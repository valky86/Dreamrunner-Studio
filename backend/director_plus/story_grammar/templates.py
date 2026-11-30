"""Stage 2A: Deterministic scene-template expansion into ShotDirectives."""
from __future__ import annotations

from ..directing_kb import SceneSkillSelection
from .schemas import (
    CameraAngle,
    CameraMove,
    SceneType,
    ShotDirective,
    ShotSize,
    StoryBeat,
    StoryScene,
)


def _clamp_dur(val: float) -> float:
    return round(max(4.0, min(10.0, float(val))), 2)


def _pick_angle(
    default_angle: CameraAngle,
    beat: StoryBeat,
    scene_type: SceneType,
    is_last_beat: bool,
    selected_cards: list[str],
) -> CameraAngle:
    """Default ~80% to eye_level; override only on clear dramatic triggers."""
    if scene_type == SceneType.ACTION_LINK and beat.is_hero_detail and beat.emotion_level <= 2:
        return CameraAngle.OVERHEAD
    if "cg_unsettling_tension" in selected_cards and beat.emotion_level >= 4:
        return CameraAngle.DUTCH
    if scene_type == SceneType.PRODUCT_AD and is_last_beat:
        return CameraAngle.LOW
    if beat.emotion_level == 5 and scene_type in (SceneType.DIALOGUE, SceneType.CHARACTER_INTRO):
        return CameraAngle.DUTCH if "cg_unsettling_tension" in selected_cards else default_angle
    return default_angle


_TRACK_KEYWORDS = (
    "run", "sprint", "dash", "chase", "follow", "crossing", "crosses", "race",
    "escape", "stride", "striding", "gallop", "bolt", "flee", "rush", "gale",
)
_LANDSCAPE_KEYWORDS = (
    "courtyard", "citadel", "fortress", "ruins", "city", "forest", "mountain",
    "sky", "horizon", "valley", "ocean", "bridge", "street", "viaduct", "wasteland",
)
_ORBIT_KEYWORDS = (
    "orbit", "circle", "rotate", "turn", "turns", "facing", "confront",
    "reveal", "awaken", "barrier", "aegis", "halo", "flashback", "surround",
)
_DETAIL_KEYWORDS = (
    "hand", "scarf", "charm", "astrolabe", "cup", "tea", "key", "ring",
    "hilt", "blade", "ember", "spark", "lens", "eyes", "fingers", "wrist",
)


def _pick_move(
    default_move: CameraMove,
    beat: StoryBeat,
    prev_emotion: int,
    is_last_beat: bool,
    selected_cards: list[str],
) -> CameraMove:
    """Choose a single clean camera trajectory vector without crushing tracking/orbit/crane diversity."""
    if "cg_static_observational" in selected_cards:
        return CameraMove.STATIC

    summary_low = (beat.summary or "").lower()
    preserved_dynamic = {CameraMove.TRACKING, CameraMove.ORBIT, CameraMove.CRANE, CameraMove.WHIP_PAN}
    if "cg_screen_direction" in selected_cards and default_move not in preserved_dynamic:
        if any(k in summary_low for k in _TRACK_KEYWORDS):
            return CameraMove.TRACKING

    if default_move in preserved_dynamic:
        return default_move

    if "cg_emotional_push_pull" in selected_cards:
        if is_last_beat and beat.emotion_level <= prev_emotion:
            return CameraMove.PULL_OUT
        if beat.emotion_level > prev_emotion:
            return CameraMove.PUSH_IN
    if beat.emotion_level == 5 and "cg_unsettling_tension" in selected_cards and not is_last_beat:
        return CameraMove.DOLLY_ZOOM
    if beat.emotion_level > prev_emotion and default_move == CameraMove.STATIC:
        return CameraMove.PUSH_IN
    return default_move


def _apply_camera_hint(
    hint: str | None,
    shot_size: ShotSize,
    angle: CameraAngle,
    move: CameraMove,
    framing_note: str,
) -> tuple[ShotSize, CameraAngle, CameraMove, str]:
    """Honors optional Stage 1 camera_hint (e.g. from user storyboard tables)."""
    if not hint:
        return shot_size, angle, move, framing_note
    h = hint.strip().lower()
    if any(k in h for k in ("ews", "els", "extreme wide", "wide establishing")):
        shot_size = ShotSize.ELS_LS
        framing_note = framing_note or "Extreme wide establishing framing revealing world scale"
    elif h in ("fs", "full", "full shot") or "full shot" in h:
        shot_size = ShotSize.FS
    elif h in ("ms", "medium", "medium shot") or "medium shot" in h:
        shot_size = ShotSize.MS
    elif h in ("mcu", "medium close"):
        shot_size = ShotSize.MCU
    elif h in ("cu", "close", "close-up", "close up"):
        shot_size = ShotSize.CU
    elif h in ("ecu", "extreme close", "macro"):
        shot_size = ShotSize.ECU

    if "orbit" in h or "rotat" in h or "360" in h or "180" in h or "circle" in h:
        move = CameraMove.ORBIT
        framing_note = "Smooth orbital camera rotation arcing around the subject/focal anchor"
    elif "track" in h or "follow" in h or "dolly" in h:
        move = CameraMove.TRACKING
        framing_note = "Dynamic lateral or rear tracking follow shot keeping pace with movement"
    elif "crane" in h or "aerial" in h or "boom" in h:
        move = CameraMove.CRANE
        framing_note = "Sweeping crane camera rise or descent unveiling vertical space and scale"
    elif "whip" in h:
        move = CameraMove.WHIP_PAN
    elif "pull" in h:
        move = CameraMove.PULL_OUT
    elif "push" in h or "creep" in h:
        move = CameraMove.PUSH_IN
    elif "handheld" in h:
        move = CameraMove.HANDHELD
    elif "pan" in h or "tilt" in h:
        move = CameraMove.PAN_TILT
    elif "static" in h:
        move = CameraMove.STATIC

    if "low" in h:
        angle = CameraAngle.LOW
    elif "high" in h:
        angle = CameraAngle.HIGH
    elif "overhead" in h or "top" in h:
        angle = CameraAngle.OVERHEAD
    elif "dutch" in h or "tilt" in h and "canted" in h:
        angle = CameraAngle.DUTCH
    return shot_size, angle, move, framing_note


def expand_scene_to_directives(
    scene: StoryScene,
    selection: SceneSkillSelection,
    *,
    start_shot_index: int = 0,
    is_ad_project: bool = False,
    is_last_scene: bool = False,
) -> list[ShotDirective]:
    """Expand a StoryScene's beats into deterministic ShotDirectives."""
    beats = scene.beats
    if not beats:
        return []

    n = len(beats)
    stype = scene.scene_type
    cards = selection.all_card_ids
    directives: list[ShotDirective] = []
    tension_broken = False
    prev_emotion = beats[0].emotion_level

    for idx, beat in enumerate(beats):
        is_first = idx == 0
        is_last = idx == n - 1
        wants_face = bool(
            beat.needs_face_shot
            or (beat.dialogue_line and not beat.dialogue_voiceover)
        )

        # Base progression per SceneType
        shot_size = ShotSize.MS
        angle = CameraAngle.EYE_LEVEL
        move = CameraMove.STATIC
        framing_note = ""
        azimuth = (idx * 45) % 360
        axis_side: str | None = None
        screen_dir: str | None = "left_to_right" if "cg_screen_direction" in cards else None
        transition_out = "cut"
        is_fl2v = False

        sp_card = selection.scene_pattern
        summary_low = (beat.summary or "").lower()
        has_kinetic = any(k in summary_low for k in _TRACK_KEYWORDS) or ("cg_screen_direction" in cards)
        has_landscape = any(k in f"{summary_low} {scene.location.lower()}" for k in _LANDSCAPE_KEYWORDS)
        has_orbit = any(k in summary_low for k in _ORBIT_KEYWORDS)
        has_detail = beat.is_hero_detail or any(k in summary_low for k in _DETAIL_KEYWORDS)

        if stype == SceneType.CUTAWAY_TRANSITION:
            # Always true empty/pillow shot: alternate wide vista crane/pull-out & close sensory texture
            if (idx % 3 == 0 and n >= 2) or has_landscape:
                shot_size = ShotSize.ELS_LS
                move = CameraMove.CRANE if (start_shot_index + idx) % 2 == 0 else CameraMove.STATIC
                framing_note = "Empty wide environmental vista establishing space, weather, and atmospheric light"
            elif idx % 2 == 1:
                shot_size = ShotSize.CU
                move = CameraMove.PAN_TILT
                framing_note = "Empty atmospheric macro detail of texture, wind-blown cloth/ash, droplets, or glowing embers"
            else:
                shot_size = ShotSize.MS
                move = CameraMove.PULL_OUT if is_last else CameraMove.STATIC
                framing_note = "Quiet unoccupied medium composition with natural environmental motion"

        elif sp_card == "sp_montage_escalation":
            # Escalating chase/sprint/montage rhythm: Wide tracking -> Medium tracking -> Orbit/Push-in -> Apex
            phase = idx % 4
            if phase == 0:
                shot_size = ShotSize.FS
                move = CameraMove.TRACKING
                framing_note = "Dynamic full-body lateral tracking follow shot capturing propulsive forward stride"
            elif phase == 1:
                shot_size = ShotSize.MS
                angle = CameraAngle.LOW
                move = CameraMove.TRACKING
                framing_note = "Low-angle medium follow shot tracking waist-up momentum past passing foreground obstacles"
            elif phase == 2:
                shot_size = ShotSize.FS if not wants_face else ShotSize.CU
                move = CameraMove.ORBIT if (has_orbit or not has_kinetic) else CameraMove.WHIP_PAN
                framing_note = "Orbital arc / swift whipping camera pan heightening momentum through the space"
            else:
                shot_size = ShotSize.ECU if beat.is_hero_detail else ShotSize.CU
                move = CameraMove.PUSH_IN
                framing_note = "Tight kinetic close-up holding focused determination or decisive impact detail"

        elif sp_card == "sp_power_shift":
            phase = idx % 3
            if phase == 0:
                shot_size = ShotSize.FS
                angle = CameraAngle.LOW
                move = CameraMove.CRANE if has_landscape else CameraMove.PUSH_IN
                framing_note = "Full-body low-angle power framing establishing scale and confrontation geometry"
            elif phase == 1:
                shot_size = ShotSize.MS
                move = CameraMove.ORBIT
                framing_note = "Controlled 90-to-180 degree camera orbit circling the confrontation to reveal shifting light"
            else:
                shot_size = ShotSize.CU
                move = CameraMove.PUSH_IN
                framing_note = "Close-up reaction landing on the shift in resolve"

        elif sp_card == "sp_reveal_discovery":
            phase = idx % 3
            if phase == 0:
                shot_size = ShotSize.MS
                move = CameraMove.PAN_TILT
                framing_note = "Obstructed medium frame sliding past a blurred foreground pillar, doorway, or curtain"
            elif phase == 1:
                shot_size = ShotSize.FS
                move = CameraMove.ORBIT if has_orbit else CameraMove.CRANE
                framing_note = "Sweeping orbital or crane reveal unveiling the wider space and lit focal figure"
            else:
                shot_size = ShotSize.CU
                move = CameraMove.PUSH_IN
                framing_note = "Close-up landing cleanly on the uncovered object or character realization"

        elif stype == SceneType.CHARACTER_INTRO:
            if is_first:
                if has_landscape or start_shot_index == 0:
                    shot_size = ShotSize.ELS_LS
                    move = CameraMove.CRANE
                    framing_note = "Wide establishing crane movement sweeping down over the environment before finding the distant silhouette"
                else:
                    shot_size = ShotSize.FS
                    move = CameraMove.TRACKING if has_kinetic else CameraMove.HANDHELD
                    framing_note = "Full-body spatial introduction grounding posture within the scene"
            elif has_kinetic and not wants_face:
                shot_size = ShotSize.FS if idx % 2 == 1 else ShotSize.MS
                move = CameraMove.TRACKING
                framing_note = "Lateral or rear-quarter following shot keeping steady pace with the character's movement"
            elif wants_face or (is_last and beat.emotion_level >= 3):
                shot_size = ShotSize.CU
                move = CameraMove.PUSH_IN
                framing_note = "Intimate close-up framing facial expression and subtle eye line"
            else:
                shot_size = ShotSize.MS
                move = CameraMove.ORBIT if (has_orbit or idx % 2 == 1) else CameraMove.PAN_TILT
                framing_note = "Medium framing with motivated orbital arc or lateral pan showing action and silhouette"

        elif stype == SceneType.DIALOGUE:
            axis_side = f"{scene.scene_id}_A_side"
            if beat.tension_break:
                tension_broken = True
            if is_first and not wants_face:
                shot_size = ShotSize.MS
                move = CameraMove.STATIC if n <= 2 else CameraMove.PAN_TILT
                framing_note = "Balanced two-shot establishing physical distance and spatial geometry"
            elif tension_broken:
                shot_size = ShotSize.ECU if (beat.is_hero_detail and is_last) else ShotSize.CU
                move = CameraMove.ORBIT if (beat.emotion_level >= 4 and idx % 2 == 1) else CameraMove.PUSH_IN
                framing_note = "Isolated single close-up with slow orbit or push-in underscoring psychological separation"
            else:
                shot_size = ShotSize.CU if wants_face else ShotSize.MCU
                move = CameraMove.PULL_OUT if (is_last and beat.emotion_level <= 2) else (CameraMove.PUSH_IN if idx % 2 == 1 else CameraMove.STATIC)
                side_edge = "left" if idx % 2 == 1 else "right"
                framing_note = (
                    f"Over-the-shoulder profile framed past the listener's soft-focus foreground shoulder "
                    f"occupying ~25% of the {side_edge} frame edge"
                )
            screen_dir = "looking_right" if idx % 2 == 1 else "looking_left"

        elif stype == SceneType.ACTION_LINK:
            azimuth = (idx * 45) % 360
            if has_kinetic and not has_detail:
                # Full-body / medium dynamic action & camera tracking instead of locking every action beat into static CU!
                shot_size = ShotSize.FS if idx % 2 == 0 else ShotSize.MS
                move = CameraMove.ORBIT if has_orbit else (CameraMove.WHIP_PAN if (beat.emotion_level >= 4 and is_last) else CameraMove.TRACKING)
                framing_note = "Dynamic following or orbital shot capturing full-body momentum, costume motion, and passing scenery"
            elif beat.is_hero_detail and is_last:
                shot_size = ShotSize.ECU
                move = CameraMove.PUSH_IN
                framing_note = "Tight macro detail on the completed physical mechanism or contact surface"
            elif idx % 3 == 1:
                shot_size = ShotSize.MCU
                move = CameraMove.ORBIT
                framing_note = "Controlled partial camera rotation arcing around the focal action and props"
            else:
                shot_size = ShotSize.CU
                move = CameraMove.PAN_TILT if idx % 2 == 1 else CameraMove.STATIC
                framing_note = "Close framing focused on tool/object contact point and surface shadow"

        elif stype == SceneType.PRODUCT_AD:
            if is_last and is_last_scene:
                shot_size = ShotSize.CU
                angle = CameraAngle.LOW
                move = CameraMove.PULL_OUT
                is_fl2v = True
                framing_note = "Centered hero commercial packshot resting cleanly on surface for 5.0s FL2V lock"
            elif is_first:
                shot_size = ShotSize.MS
                move = CameraMove.TRACKING
                framing_note = "Atmospheric human lifestyle context without branded packaging visible"
            elif beat.is_hero_detail:
                shot_size = ShotSize.ECU
                move = CameraMove.PUSH_IN
                framing_note = "Extreme close-up on material craftsmanship, specular highlight, or liquid/steam detail"
            else:
                shot_size = ShotSize.CU
                angle = CameraAngle.LOW
                move = CameraMove.ORBIT
                framing_note = "Controlled smooth orbit showcasing silhouette and tactile quality"

        elif stype == SceneType.VLOG_TRAVEL:
            if is_first:
                shot_size = ShotSize.MS
                move = CameraMove.TRACKING
                framing_note = "Walking medium follow from rear three-quarter angle with gentle organic handheld sway"
            elif idx == 1 and n >= 3:
                shot_size = ShotSize.ELS_LS
                angle = CameraAngle.HIGH
                move = CameraMove.PAN_TILT
                framing_note = "Elevated panoramic sweep showing street scale and architectural depth"
            elif is_last or wants_face:
                shot_size = ShotSize.CU
                move = CameraMove.HANDHELD
                framing_note = "Close-up candid reaction with natural breathing and shallow background bokeh"
            else:
                shot_size = ShotSize.CU if beat.is_hero_detail else ShotSize.MS
                move = CameraMove.STATIC
                framing_note = "Grounded local texture or street moment"

        elif stype == SceneType.SCENE_TRANSITION:
            shot_size = ShotSize.MS
            if beat.emotion_level >= 4:
                move = CameraMove.WHIP_PAN
                transition_out = "whip_pan"
                framing_note = "Dynamic horizontal whip pan bridging locations with clean directional motion blur"
            else:
                move = CameraMove.PULL_OUT
                transition_out = "pull_out"
                framing_note = "Slow lyrical pull-out revealing the wider environment for smooth closure"

        # Apply explicit beat.camera_hint before final face-distance rule
        shot_size, angle, move, framing_note = _apply_camera_hint(
            beat.camera_hint, shot_size, angle, move, framing_note
        )

        # MiniMax-H3 Face Shot Law: face shots ONLY in CU/ECU (never force tracking sprints into CU)
        is_tracking_travel = move == CameraMove.TRACKING and has_kinetic and not beat.dialogue_line
        if wants_face and not is_tracking_travel and shot_size < ShotSize.CU:
            shot_size = ShotSize.CU
            if "close-up" not in framing_note.lower():
                framing_note = "Close-up framing facial expression and eye contact with shallow background blur"

        angle = _pick_angle(angle, beat, stype, is_last, cards)
        move = _pick_move(move, beat, prev_emotion, is_last, cards)

        if "er_seamless_transitions" in cards and is_last and transition_out == "cut":
            transition_out = "whip_pan" if beat.emotion_level >= 4 else "pull_out"

        dur = 5.0 if is_fl2v else _clamp_dur(beat.suggested_duration_s)

        directives.append(
            ShotDirective(
                shot_index=start_shot_index + idx,
                scene_id=scene.scene_id,
                scene_title=scene.title,
                scene_type=stype,
                location=scene.location,
                lighting_mood=scene.lighting_mood,
                beat=beat,
                shot_size=shot_size,
                angle=angle,
                movement=move,
                framing_note=framing_note,
                camera_azimuth_deg=azimuth,
                axis_side=axis_side,
                screen_direction=screen_dir,
                transition_out=transition_out,
                is_fl2v=is_fl2v,
                workflow="FL2V" if is_fl2v else "T2V",
                duration_s=dur,
                selected_cards=list(cards),
            )
        )
        prev_emotion = beat.emotion_level

    return directives
