"""Deterministic anchor registry and prompt compilation for smooth_pipeline.

MiniMax H3 Native Directorial Rules:
1. Drop Negative Phrasing (CFG 1 Compliance):
   - In ComfyUI, MiniMax H3 runs at cfg 1 with no negative branch.
   - Never inject negative constraints ("No human face in frame", "no extra objects", "cropped out").
   - Enforce positive-only framing for PILLOW_BLANK (e.g., "Unoccupied wooden table, curling tea steam against a blurred window, shallow depth of field").
2. Run the "3-Shot Chop" Inside a Single Clip:
   - Pack 3 cuts into one 5.875s (or 6.583s) clip using single timestamps
     ([Shot 1] At 00:00.000 ..., [Shot 2] At 00:02.333, the camera cuts to ..., [Shot 3] At 00:03.958, the camera cuts to ...).
3. Lock "One Action + One Camera Move + One Ending State":
   - Every cut/shot describes: One simple subject action, One principal camera move, and an explicit closing composition ("End with...").
4. Always Fill overall_soundscape on Silent / Pillow Shots:
   - Explicitly populate overall_soundscape with 1–2 sentences of concrete diegetic ambience, and set non_diegetic_music: N/A.
5. Invariant Zero-Reference Anchors:
   - 35mm optical header, actor likeness, and wardrobe repeated verbatim.
   - Spoken lines strictly inside <d>[Language] ...</d>, voice actor outside <d>.
6. Micro-Expression Optimization (Close-Up / Medium Close-Up Only):
   - Use a single 4-part beat: baseline -> trigger -> reaction -> settle (one transition, no competing per-part instructions).
   - Specify body part x action x direction x magnitude x speed x timing and mouth corners/lips + gaze/eyebrows + facial state; max 1-2 beats per shot.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from .schemas import MacroTemplateType, ShotRole, TemplateSlot

#: Standard live-action optical header
STANDARD_OPTICAL_HEADER: str = (
    "Live-action, photorealistic 35mm film cinematography, authentic human skin texture, "
    "Kodak 2383 35mm film print LUT, practical cinematic lighting, 16:9 frame."
)

#: Still-life optical header (omits skin texture for CFG 1 safety)
STILL_LIFE_OPTICAL_HEADER: str = (
    "Live-action, photorealistic 35mm film cinematography, "
    "Kodak 2383 35mm film print LUT, practical cinematic lighting, 16:9 frame."
)

#: Banned style and anime tokens that break photorealism
BANNED_STYLE_REGEX: re.Pattern = re.compile(
    r"\b(anime|cartoon|animated|illustration|3D CGI|render|cel-shaded|unreal engine|octane render|blender 3d)\b",
    re.IGNORECASE,
)

#: Banned negative phrasing that summons unwanted features at CFG 1
BANNED_NEGATIVE_REGEX: re.Pattern = re.compile(
    r"\b(no human face in frame|no human face|no faces?|no extra objects?|no people|no dialogue|characters stay silent|lips remain closed and silent|silent shot|do not read prompt|facial features cropped out)\b",
    re.IGNORECASE,
)


def format_timestamp_ms(ms: int) -> str:
    """Formats integer milliseconds as mm:ss.mmm for MiniMax H3 internal cuts."""
    minutes, rem = divmod(ms, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{minutes:02d}:{seconds:02d}.{millis:03d}"


def ensure_ending_state(text: str) -> str:
    """Enforces strict 'End with...' closing composition syntax without repetition."""
    cleaned = re.sub(r"\s{2,}", " ", text).strip()
    if not cleaned:
        return "End with a steady, balanced final frame."
    # Strip any existing leading 'End with' (including accidental repetitions)
    stripped = re.sub(r"^(?:End with\s*)+", "", cleaned, flags=re.IGNORECASE).strip()
    return f"End with {stripped}"


@dataclass
class CharacterAnchor:
    character_id: str
    name: str
    actor_archetype: str  # e.g., "reminiscent of Joaquin Phoenix in Spike Jonze's Her"
    invariant_wardrobe: str  # e.g., "mustard yellow high-collar wool jacket, white cotton crewneck"
    voice_actor_reference: str = ""  # e.g., "Joaquin Phoenix in Her"
    voice_timbre: str = "calm, reflective, grounded vocal timbre"
    notes: str = ""
    speaker_id: str | None = None
    voice_anchor: str | None = None
    r2v_face_label: str | None = None      # e.g., "@image1"
    r2v_wardrobe_label: str | None = None  # e.g., "@image2"

    def likeness_phrase(self) -> str:
        if self.r2v_face_label:
            return f"{self.name} ({self.r2v_face_label})"
        return f"{self.name}, with facial features and physical presence {self.actor_archetype}"

    def full_appearance(self) -> str:
        if self.r2v_face_label:
            wardrobe_ref = (
                f" wearing {self.r2v_wardrobe_label}"
                if self.r2v_wardrobe_label
                else f", wearing {self.invariant_wardrobe}"
            )
            return f"{self.name} ({self.r2v_face_label}){wardrobe_ref}"
        return f"{self.likeness_phrase()}, wearing {self.invariant_wardrobe}"


@dataclass
class AnchorRegistry:
    benchmark_film: str = "Spike Jonze's Her"
    optical_header: str = STANDARD_OPTICAL_HEADER
    characters: dict[str, CharacterAnchor] = field(default_factory=dict)
    scene_context: str = ""
    lighting_spec: str = "directional practical tungsten and soft ambient daylight"
    language: str = "English"
    r2v_location_label: str | None = None  # e.g., "@image3"
    r2v_asset_paths: dict[str, str] = field(default_factory=dict)  # {"@image1": "path/to/sheet.png"}
    global_environment_tokens: tuple[str, ...] = ()

    def register_character(self, anchor: CharacterAnchor) -> None:
        self.characters[anchor.character_id] = anchor

    def get_character(self, identifier: str | None) -> CharacterAnchor | None:
        if not identifier:
            return next(iter(self.characters.values()), None)
        if identifier in self.characters:
            return self.characters[identifier]
        for char in self.characters.values():
            if char.name == identifier:
                return char
        return next(iter(self.characters.values()), None)

    def clean_text(self, text: str) -> str:
        """Strips banned anime/CGI tokens, negative phrasing, snake_case code leaks, redundant punctuation, and whitespace."""
        cleaned = BANNED_STYLE_REGEX.sub("", text)
        cleaned = BANNED_NEGATIVE_REGEX.sub("", cleaned)
        # Strip accidental snake_case identifiers leaking from skills or code,
        # but preserve required MiniMax H3 tags (overall_soundscape, non_diegetic_music)
        def _strip_code_tokens(match: re.Match) -> str:
            token = match.group(0)
            if token in ("overall_soundscape", "non_diegetic_music"):
                return token
            return ""

        cleaned = re.sub(r"\b[a-z]+_[a-z0-9_]+\b", _strip_code_tokens, cleaned)
        # Fix duplicate 'Camera The camera' or 'Camera Camera' phrases
        cleaned = re.sub(r"\bCamera\s+(?:the\s+camera|camera)\b", "Camera", cleaned, flags=re.IGNORECASE)
        # Strip accidental meta-recipe prefixes leaking into prompt
        cleaned = re.sub(r"\bThree-shot\s*(?:micro[- ]?chop)?\s*:?\s*", "", cleaned, flags=re.IGNORECASE)
        # Fix duplicate periods and punctuation glitches (e.g. "..", ".,", ". .")
        cleaned = re.sub(r"\.{2,}", ".", cleaned)
        cleaned = re.sub(r",\s*\.", ".", cleaned)
        cleaned = re.sub(r"\.\s*,", ",", cleaned)
        # Fix accidental duplicate 'End with' phrases
        cleaned = re.sub(r"\b(?:End with\s+)+", "End with ", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
        return cleaned

    def compile_prompt(
        self,
        slot: TemplateSlot,
        character_id: str | None = None,
        action_prose: str = "",
        extra_skills_prose: str = "",
    ) -> str:
        """Compiles final prompt prose obeying all MiniMax-H3 and Zero-Reference rules."""
        char = self.get_character(character_id)
        soundscape = slot.overall_soundscape or "Soft natural room tone, subtle ambient atmospheric drift"

        # Checkpoint 3 Defense-in-Depth: Reconcile sub-shots capacity to duration_ticks
        from .reconcile import reconcile_slot_sub_cuts
        reconcile_slot_sub_cuts(slot)

        # Dynamic R2V workflow resolution
        if self.r2v_asset_paths and slot.workflow == "T2V PIKA H3":
            slot.workflow = "R2V PIKA H3"
            slot.r2v_bindings = dict(self.r2v_asset_paths)

        # -------------------------------------------------------------
        # 1. PACKED MULTI-CUT CHOP (2 or 3 Timed Cuts inside Single Clip >= 3750ms)
        # -------------------------------------------------------------
        if slot.sub_cuts and len(slot.sub_cuts) > 1:
            assert all(0 <= sc.start_ticks < slot.duration_ticks for sc in slot.sub_cuts), (
                f"Sub-cut start_ticks overflow detected: {[sc.start_ticks for sc in slot.sub_cuts]} in {slot.duration_ticks}ms clip"
            )
            assert sum(sc.duration_ticks for sc in slot.sub_cuts) == slot.duration_ticks, (
                f"Sub-cut durations sum {sum(sc.duration_ticks for sc in slot.sub_cuts)} != clip duration {slot.duration_ticks}ms"
            )

            optical_hdr = (
                STILL_LIFE_OPTICAL_HEADER
                if (slot.is_pillow or slot.role == ShotRole.pillow_shot or slot.template_type == MacroTemplateType.PILLOW_BLANK)
                else self.optical_header
            )
            parts: list[str] = [optical_hdr]
            if self.r2v_location_label:
                parts.append(f"Setting: {self.r2v_location_label}.")
            elif self.global_environment_tokens:
                parts.append(", ".join(self.global_environment_tokens) + ".")
            elif self.scene_context:
                parts.append(self.scene_context)

            if char:
                parts.append(char.full_appearance().rstrip(".") + ".")
            if extra_skills_prose:
                parts.append(extra_skills_prose)

            # Build timed internal cuts using single timestamps: At mm:ss.mmm
            cut_blocks: list[str] = []
            for cut in slot.sub_cuts:
                c_action = cut.action_prose or "Subject moves with continuous motivated momentum"
                if char and c_action.strip().startswith(char.name):
                    remainder = c_action.strip()[len(char.name):].lstrip(", ").strip()
                    if remainder:
                        c_action = remainder[0].upper() + remainder[1:]
                c_ending = ensure_ending_state(cut.ending_state or "holding motion in balance")
                c_cam = re.sub(r"^(?:Three-shot\s*(?:micro[- ]?chop)?\s*:?\s*)", "", cut.camera_movement, flags=re.IGNORECASE).strip()
                if cut.cut_index == 1:
                    cut_blocks.append(
                        f"[Shot 1] {cut.timestamp_str}, {cut.scale.value} framing: {c_action}. "
                        f"Camera {c_cam}. {c_ending}"
                    )
                elif cut.is_macro_insert:
                    # Positive-only macro contact framing (CFG 1 clean)
                    cut_blocks.append(
                        f"[Shot {cut.cut_index}] {cut.timestamp_str}, the camera cuts to macro {cut.scale.value}: "
                        f"Tactile contact at prop surface and sleeve cuff, {c_action}. "
                        f"Camera {c_cam}. {c_ending}"
                    )
                else:
                    cut_blocks.append(
                        f"[Shot {cut.cut_index}] {cut.timestamp_str}, the camera cuts to {cut.scale.value}: "
                        f"{c_action}. Camera {c_cam}. {c_ending}"
                    )

            parts.extend(cut_blocks)
            # Fully populated diegetic soundscape + non_diegetic_music: N/A
            parts.append(f"overall_soundscape: {soundscape}. non_diegetic_music: N/A.")
            compiled = " ".join(part.strip() for part in parts if part.strip())
            return self.clean_text(compiled)

        # -------------------------------------------------------------
        # 2. PILLOW_BLANK Shot Handling (Positive-Only Framing, CFG 1 Clean)
        # -------------------------------------------------------------
        if slot.is_pillow or slot.role == ShotRole.pillow_shot or slot.template_type == MacroTemplateType.PILLOW_BLANK:
            parts: list[str] = [STILL_LIFE_OPTICAL_HEADER]
            if self.r2v_location_label:
                parts.append(f"Setting: {self.r2v_location_label}.")
            elif self.global_environment_tokens:
                parts.append(", ".join(self.global_environment_tokens) + ".")
            elif self.scene_context:
                parts.append(self.scene_context)

            # Positive-only composition (strictly no negative words)
            positive_pillow_action = (
                slot.raw_action_prose
                or action_prose
                or "Unoccupied wooden table, curling tea steam against a blurred window, shallow depth of field"
            )
            pillow_ending = ensure_ending_state(slot.ending_state or "light fading gently across the surface")
            parts.append(
                f"Still-life contemplation: {positive_pillow_action}. "
                f"Camera {slot.camera_movement}. {pillow_ending}"
            )
            if extra_skills_prose:
                parts.append(extra_skills_prose)

            pillow_sound = slot.overall_soundscape or "Soft rain tapping on glass, gentle wind rustle, faint room tone"
            parts.append(f"overall_soundscape: {pillow_sound}. non_diegetic_music: N/A.")
            compiled = " ".join(part.strip() for part in parts if part.strip())
            # Ensure no accidental bedroom pillow tokens leak into still-life cutaways
            compiled = re.sub(r"\b(?:soft\s+)?(?:white\s+)?pillows?\b", "workbench surface", compiled, flags=re.IGNORECASE)
            return self.clean_text(compiled)

        # -------------------------------------------------------------
        # 3. CONTACT INSERT / MACRO SHOT (Standalone)
        # -------------------------------------------------------------
        if slot.is_macro_insert or slot.role == ShotRole.contact_insert:
            parts: list[str] = [self.optical_header]
            if self.r2v_location_label:
                parts.append(f"Setting: {self.r2v_location_label}.")
            elif self.global_environment_tokens:
                parts.append(", ".join(self.global_environment_tokens) + ".")
            elif self.scene_context:
                parts.append(self.scene_context)

            if char:
                parts.append(f"Macro framing: hands and prop contact visible at sleeve cuff of {char.invariant_wardrobe}.")

            insert_action = slot.raw_action_prose or action_prose or "Tactile contact compressing prop edge"
            insert_ending = ensure_ending_state(slot.ending_state or "tactile contact held firmly")
            parts.append(
                f"Macro {slot.scale.value}: {insert_action}. "
                f"Camera {slot.camera_movement}. {insert_ending}"
            )
            if extra_skills_prose:
                parts.append(extra_skills_prose)

            contact_sound = slot.overall_soundscape or "Tactile ceramic click against wood, subtle fabric friction, faint room tone"
            parts.append(f"overall_soundscape: {contact_sound}. non_diegetic_music: N/A.")
            compiled = " ".join(part.strip() for part in parts if part.strip())
            return self.clean_text(compiled)

        # -------------------------------------------------------------
        # 4. HERO PACKSHOT (Commercial Final Shot)
        # -------------------------------------------------------------
        if slot.role == ShotRole.hero_packshot:
            parts: list[str] = [self.optical_header]
            if self.r2v_location_label:
                parts.append(f"Setting: {self.r2v_location_label}.")
            elif self.global_environment_tokens:
                parts.append(", ".join(self.global_environment_tokens) + ".")
            elif self.scene_context:
                parts.append(self.scene_context)

            packshot_ending = ensure_ending_state(slot.ending_state or "camera holding on crisp centered product showcase")
            parts.append(
                "Pristine commercial hero packshot showcase. Product centered in pristine focus, "
                "illuminated with directional practical studio rim light and subtle surface reflections. "
                f"Camera {slot.camera_movement}. {packshot_ending}"
            )
            packshot_sound = slot.overall_soundscape or "Pristine studio room tone, subtle glass reflection ambiance"
            parts.append(f"overall_soundscape: {packshot_sound}. non_diegetic_music: N/A.")
            compiled = " ".join(part.strip() for part in parts if part.strip())
            return self.clean_text(compiled)

        # -------------------------------------------------------------
        # 5. STANDARD STORY SHOT (Action, Reaction, Dialogue)
        # -------------------------------------------------------------
        parts: list[str] = [self.optical_header]
        if self.r2v_location_label:
            parts.append(f"Setting: {self.r2v_location_label}.")
        elif self.global_environment_tokens:
            parts.append(", ".join(self.global_environment_tokens) + ".")
        elif self.scene_context:
            parts.append(self.scene_context)

        if char:
            parts.append(char.full_appearance().rstrip(".") + ".")

        # One Action + One Camera Move + One Ending State
        first_cut = slot.sub_cuts[0] if slot.sub_cuts else None
        shot_action = (
            (first_cut.action_prose if first_cut else None)
            or slot.raw_action_prose
            or action_prose
            or "Subject interacts purposefully with the environment"
        )
        if char and shot_action.strip().startswith(char.name):
            remainder = shot_action.strip()[len(char.name):].lstrip(", ").strip()
            if remainder:
                shot_action = remainder[0].upper() + remainder[1:]
        shot_ending = ensure_ending_state(
            (first_cut.ending_state if first_cut else None)
            or slot.ending_state
            or "subject holding motion in balance"
        )
        cam_mov = first_cut.camera_movement if first_cut else slot.camera_movement
        scale_val = first_cut.scale.value if first_cut else slot.scale.value
        lens_val = first_cut.lens_mm if first_cut else slot.lens_mm

        parts.append(
            f"{shot_action}. Camera {cam_mov}, {scale_val} framing with {lens_val}mm lens. "
            f"{shot_ending}"
        )

        if extra_skills_prose:
            parts.append(extra_skills_prose)

        # -------------------------------------------------------------
        # 6. DIALOGUE FORMATTING & ANTI-READING GUARD
        # -------------------------------------------------------------
        if slot.allow_dialogue and slot.dialogue_line.strip():
            voice_actor = char.voice_actor_reference if (char and char.voice_actor_reference) else "Acclaimed Actor"
            speaker_name = char.name if char else (slot.dialogue_speaker or "Subject 1")
            timbre = char.voice_timbre if char else "natural speaking cadence"

            if slot.is_voiceover:
                dialogue_segment = (
                    f"{speaker_name} with vocal timbre and delivery cadence reminiscent of {voice_actor} "
                    f"in {self.benchmark_film} (S1) says in an off-screen voiceover: "
                    f"<d>[{self.language}] {slot.dialogue_line.strip()}</d> while lips remain completely closed."
                )
            else:
                dialogue_segment = (
                    f"{speaker_name} with vocal timbre and delivery cadence reminiscent of {voice_actor} "
                    f"in {self.benchmark_film} (S1) speaks: "
                    f"<d>[{self.language}] {slot.dialogue_line.strip()}</d>."
                )
            parts.append(dialogue_segment)

        # Always fill overall_soundscape
        story_sound = slot.overall_soundscape or "Natural acoustic interior room tone, quiet atmospheric stillness"
        parts.append(f"overall_soundscape: {story_sound}. non_diegetic_music: N/A.")

        compiled = " ".join(part.strip() for part in parts if part.strip())
        return self.clean_text(compiled)

    def compile_clip_fill(self, slot: TemplateSlot, fill: Any) -> Any:
        """Compiles an LLMClipFill into a CompiledClip dataclass."""
        from .schemas import CompiledClip, LLMClipFill
        if not isinstance(fill, LLMClipFill):
            raise TypeError(f"Expected LLMClipFill, got {type(fill)}")

        fill_by_idx = {s.sub_index: s for s in fill.sub_shots}
        if slot.sub_cuts:
            for sc in slot.sub_cuts:
                if sc.cut_index - 1 in fill_by_idx:
                    sub_f = fill_by_idx[sc.cut_index - 1]
                    sc.action_prose = sub_f.subject_action
                    sc.camera_movement = sub_f.camera_move
                    sc.ending_state = ensure_ending_state(sub_f.ending_state)
            slot.ending_state = slot.sub_cuts[-1].ending_state
        elif 0 in fill_by_idx:
            sub_f = fill_by_idx[0]
            slot.raw_action_prose = sub_f.subject_action
            slot.camera_movement = sub_f.camera_move
            slot.ending_state = ensure_ending_state(sub_f.ending_state)
            if sub_f.dialogue_line:
                slot.dialogue_line = sub_f.dialogue_line

        slot.overall_soundscape = fill.overall_soundscape
        prompt = self.compile_prompt(slot)
        slot.final_compiled_prompt = prompt

        timings = tuple(sc.start_ticks for sc in slot.sub_cuts) if slot.sub_cuts else (0,)
        return CompiledClip(
            clip_id=slot.slot_id,
            beat_id=slot.beat_id,
            template_type=slot.template_type,
            duration_ms=slot.duration_ticks,
            workflow=slot.workflow,
            prompt=prompt,
            overall_soundscape=slot.overall_soundscape,
            non_diegetic_music="N/A" if (slot.is_pillow or slot.is_fl2v) else "auto",
            r2v_bindings=dict(slot.r2v_bindings),
            sub_shot_timings_ms=timings,
        )
