# Dreamrunner Pure Diegetic Prompt Compiler
# Implements the NanFeng V15 prompt architecture for MiniMax-H3 / PIKA H3
# Special thanks to https://github.com/ggwwbb0310/nanfeng-prompt-nodes-v15
# Ensures 100% clean video generation with real, diegetic sound effects (foley, room tone, dialogue)
# and strictly suppresses non-diegetic background music generation.
from __future__ import annotations

import re
from typing import Any


class PromptCompiler:
    """Compiles and sanitizes video generation prompts for pure diegetic foley."""

    # Keywords and phrases indicating non-diegetic musical elements to strip
    BGM_PATTERNS = [
        r"(?i)\b(?:background\s+music|bgm|soundtrack|orchestral\s+score|epic\s+music|melody|song\s+playing|instrumental\s+track|ambient\s+synth\s+music)\b",
        r"(?i)<Audio\s+\d+>\s+is\s+referenced\s+as\s+the\s+musical\s+vocal\s+and\s+song\s+track\.",
        r"(?i)non_diegetic_music:\s*<Audio\s+\d+>[^\n]*"
    ]

    @classmethod
    def sanitize_micro_action_props(cls, prompt: str) -> str:
        """Sanitizes hand and prop handling descriptions to prevent diffusion hand melting.
        
        Substitutes complex finger anatomy with physical contact points, shadows, and environmental reactions.
        """
        clean = prompt
        # Detect prop interactions (cup, phone, pen, paper, key, tool, bottle, glass, bag)
        has_prop_action = bool(re.search(
            r"(?i)\b(?:cup|mug|tea|coffee|phone|pen|book|paper|tool|key|glass|bottle|bag|notebook|card)\b",
            clean
        )) and bool(re.search(r"(?i)\b(?:hold|holds|grip|grips|grasp|grasps|lift|lifts|touch|touches|press|presses|type|types|grab|grabs)\b", clean))

        if has_prop_action:
            # Replace hazardous finger anatomy with grounded contact evidence
            clean = re.sub(
                r"(?i)\b(?:holds?|grips?|grasps?)\s+(?:a\s+|the\s+)?([a-z0-9\s_-]+?)\s+(?:with|using)\s+(?:his|her|their)?\s*(?:fingers?|index\s+finger\s+and\s+thumb|thumb\s+and\s+forefinger)\b",
                r"touches and handles \1 with natural physical contact point",
                clean
            )
            clean = re.sub(
                r"(?i)\bfingers?\s+(?:curled|tightly\s+wrapped|meticulously\s+positioned)\s+around\s+([a-z0-9\s_-]+?)\b",
                r"resting naturally against \1",
                clean
            )
            clean = re.sub(
                r"(?i)\bfingers?\s+(?:curled|tightly\s+wrapped|meticulously\s+positioned)\s+around\b",
                r"resting naturally with soft contact point against",
                clean
            )

            # Ensure micro-action contact rule is declared if not already present
            if "contact point" not in clean.lower() and "physical contact" not in clean.lower():
                clean += " Physical contact point and surface shadow clearly visible, avoiding hand deformation."

        return clean

    @classmethod
    def inject_canonical_spatial_blueprint(
        cls,
        prompt: str,
        blueprint: dict[str, str] | None = None,
        camera_delta: str = ""
    ) -> str:
        """Injects canonical coordinate table and explicit angular camera transitions."""
        prefix_parts = []
        if blueprint:
            left = blueprint.get("left", "").strip()
            right = blueprint.get("right", "").strip()
            back = blueprint.get("back", "").strip()
            axis = blueprint.get("axis", "Camera strictly south of axis line").strip()
            bp_str = f"Spatial Blueprint: Screen-Left={left}; Center-Rear={back}; Screen-Right={right}; 180-Axis={axis}."
            prefix_parts.append(bp_str)

        if camera_delta:
            prefix_parts.append(f"Camera Transition: {camera_delta.strip()}")

        if prefix_parts:
            header = " | ".join(prefix_parts)
            return f"{header}\n\n{prompt}"
        return prompt

    @classmethod
    def sanitize_diegetic_soundscape(
        cls,
        prompt: str,
        shot_intent: str = "",
        camera: str = "",
        environment: str = "cinematic scene"
    ) -> str:
        """Sanitizes prompt so video generation only produces natural room tone, ambient foley, and physical interactions.
        
        Strictly sets non_diegetic_music to N/A.
        """
        # 1. Clean out explicit non-diegetic BGM mentions from detailed description
        clean_prompt = prompt
        for pattern in cls.BGM_PATTERNS:
            clean_prompt = re.sub(pattern, "", clean_prompt)

        # 2. Determine motivated diegetic foley based on shot intent and description
        # Exclude Style lock guard and match whole words so tokens like "cartoon" never trigger "car".
        context_clean = re.sub(r"(?i)Style lock:[^\n]*", "", shot_intent + " " + clean_prompt).lower()
        foley_cues = []

        if re.search(r"\b(?:rain|storm|wet|puddle|umbrella)\b", context_clean):
            foley_cues.append("Raindrops pattering on surfaces, distant thunder rumble, wet footstep splashes")
        elif re.search(r"\b(?:wind|outdoor|forest|tree|leaves|mountain)\b", context_clean):
            foley_cues.append("Gentle wind breeze rustling foliage, ambient outdoor air, natural distant birds")
        elif re.search(r"\b(?:city|street|traffic|car|urban)\b", context_clean):
            foley_cues.append("Distant city traffic murmur, vehicle engine hum, muffled street atmosphere")
        elif re.search(r"\b(?:office|desk|computer|type|keyboard|indoor)\b", context_clean):
            foley_cues.append("Interior room tone, subtle AC ventilation hum, soft keyboard typing clicks, chair creaks")
        elif re.search(r"\b(?:tea|cup|drink|pour|table|book|paper)\b", context_clean):
            foley_cues.append("Ceramic cup clinking on wooden table, liquid pouring, paper page turning, room tone")
        elif re.search(r"\b(?:walk|run|stride|footstep)\b", context_clean):
            foley_cues.append("Clear crisp rhythmic footsteps matching character stride, fabric rustle, room resonance")
        else:
            foley_cues.append("Natural continuous room tone, organic movement foley, ambient atmospheric presence")

        foley_desc = ", ".join(foley_cues) + ". Synchronized physical foley and natural ambient room tone."

        # 3. Ensure overall_soundscape reflects diegetic foley (preserve valid existing foley, replace only if missing/empty/musical)
        sound_match = re.search(r"overall_soundscape:\s*([^\n]*(?:\n(?![a-z_]+:)[^\n]*)*)", clean_prompt, re.I)
        if sound_match:
            existing_sound = sound_match.group(1).strip()
            had_music = bool(re.search(r"(?i)\b(?:music|bgm|soundtrack|score|melody|song)\b", existing_sound))
            if not existing_sound or had_music:
                clean_prompt = re.sub(
                    r"overall_soundscape:[^\n]*(?:\n(?![a-z_]+:)[^\n]*)*",
                    f"overall_soundscape:\n{foley_desc}",
                    clean_prompt,
                    flags=re.I
                )
        else:
            clean_prompt = clean_prompt.strip() + f"\n\noverall_soundscape:\n{foley_desc}"

        # 4. Strictly enforce non_diegetic_music: N/A
        if "non_diegetic_music:" in clean_prompt:
            clean_prompt = re.sub(
                r"non_diegetic_music:[^\n]*(\n[^\n]+)*?(?=\n\n|\Z)",
                "non_diegetic_music:\nN/A",
                clean_prompt,
                flags=re.DOTALL
            )
        else:
            clean_prompt = clean_prompt.strip() + "\n\nnon_diegetic_music:\nN/A"

        # 5. Clean up duplicate newlines
        clean_prompt = re.sub(r"\n{3,}", "\n\n", clean_prompt).strip()
        return clean_prompt

    @classmethod
    def detect_text_language(cls, text: str) -> str:
        """Detects spoken script language from text characters."""
        s = (text or "").strip()
        if any("\u3040" <= ch <= "\u30ff" for ch in s):
            return "Japanese"
        if any("\uac00" <= ch <= "\ud7af" for ch in s):
            return "Korean"
        if any("\u4e00" <= ch <= "\u9fff" for ch in s):
            return "Chinese"
        if any("\u0400" <= ch <= "\u04ff" for ch in s):
            return "Russian"
        if any(ch in "éèêëàâäôöûüç" for ch in s.lower()):
            return "French"
        if any(ch in "áéíóúñ¿¡" for ch in s.lower()):
            return "Spanish"
        return "English"

    @classmethod
    def resolve_dialogue_language(
        cls,
        brief: dict[str, Any] | None = None,
        shots: list[dict[str, Any]] | None = None,
    ) -> str:
        """Resolves ONE canonical spoken dialogue language across the project to stop language switching."""
        b = brief if isinstance(brief, dict) else {}
        counts: dict[str, int] = {}
        for sh in (shots or []):
            for item in (sh.get("dialogue") or []):
                line = str(item.get("line") or "").strip() if isinstance(item, dict) else str(item or "").strip()
                if line:
                    lang = cls.detect_text_language(line)
                    counts[lang] = counts.get(lang, 0) + 1
        if counts:
            # Prefer unambiguous non-English scripted lines if any Japanese/Chinese/Korean lines exist consistently, else majority
            return max(counts.items(), key=lambda kv: kv[1])[0]

        script_txt = str(b.get("script") or "").strip()
        text_txt = str(b.get("text") or "").strip()
        for src in (script_txt, text_txt):
            # Look inside dialogue quotes first so stage-direction headers don't override quoted speech
            quoted = re.findall(r"[「『\"]([^」』\"\n]{2,120})[」』\"]", src)
            for q in quoted:
                ql = cls.detect_text_language(q)
                if ql != "English":
                    return ql
        if script_txt:
            sl = cls.detect_text_language(script_txt)
            if sl != "English":
                return sl
        lang_code = str(b.get("language") or "").strip().lower()
        code_map = {"ja": "Japanese", "jp": "Japanese", "zh": "Chinese", "cn": "Chinese", "ko": "Korean", "fr": "French", "es": "Spanish", "ru": "Russian", "en": "English"}
        return code_map.get(lang_code, "English")

    @classmethod
    def format_dialogue_prose(
        cls,
        dialogue_items: list[dict[str, Any]] | list[str] | None,
        characters: list[dict[str, Any]] | None = None,
        ref_images_count: int = 1,
        forced_language: str | None = None,
    ) -> str:
        """Formats spoken dialogue according to the official Video Prompt Writing Guide (Section 4.4).
        
        Rules:
        - Speaker ID (S1), (S2), character description, tone of voice, timbre, and delivery action MUST be OUTSIDE <d>.
        - Language tag and verbatim spoken content MUST be inside <d>[Language] text</d>.
        - If off-screen voiceover, states 'says in an off-screen voiceover' and 'while lips remain completely closed'.
        - If NO dialogue, returns empty string (no <d> tags and no (Sx) IDs, honoring the official anti-reading guard).
        """
        if not dialogue_items:
            return ""

        chars = characters or []
        dialogue_phrases = []

        for idx, item in enumerate(dialogue_items):
            if isinstance(item, str):
                line_text = item.strip()
                speaker_name = ""
                tone = ""
                voice_desc = ""
                voiceover = False
            elif isinstance(item, dict):
                line_text = (item.get("line") or "").strip()
                speaker_name = str(item.get("speaker") or "").strip()
                tone = str(item.get("tone") or item.get("note") or "").strip()
                voice_desc = ""
                voiceover = bool(item.get("voiceover") or "voiceover" in tone.lower() or "off-screen" in tone.lower())
            else:
                continue

            if not line_text:
                continue

            # Identify matching character in characters list
            char_match = None
            char_idx = 0
            if speaker_name:
                for c_i, c in enumerate(chars):
                    c_id = str(c.get("id") or "").lower()
                    c_name = str(c.get("name") or "").lower()
                    if speaker_name.lower() in (c_id, c_name):
                        char_match = c
                        char_idx = c_i
                        break

            if char_match:
                voice_desc = char_match.get("voice_description", "").strip()

            # Determine Subject slot and speaker ID
            if ref_images_count >= 2:
                subj_tag = f"<Subject {char_idx + 1}>" if char_idx < 2 else (char_match.get("name") if char_match else f"<Subject {char_idx + 1}>")
                spk_id = f"(S{char_idx + 1})"
            else:
                subj_tag = (char_match.get("name") if (char_match and not (char_match.get("master") or char_match.get("images"))) else "<Subject 1>")
                spk_id = f"(S{idx + 1})"

            # Detect language (with optional project-wide language lock)
            detected_lang = cls.detect_text_language(line_text)
            lang = forced_language if (forced_language and detected_lang == "Chinese" and forced_language == "Japanese") else detected_lang

            # Tone & voice delivery phrasing outside <d>
            vocal_adjective = ""
            if not voice_desc and chars:
                for c in chars:
                    v_d = c.get("voice_description", "").strip()
                    if v_d and v_d.lower() != "none":
                        voice_desc = v_d
                        break

            if voice_desc and voice_desc.lower() != "none":
                clean_vdesc = re.sub(r"(?i)^voice:\s*", "", voice_desc).strip().rstrip(".")
                if "reminiscent of" in clean_vdesc.lower() or "cadence of" in clean_vdesc.lower():
                    vocal_adjective = f" {clean_vdesc}" if clean_vdesc.lower().startswith("with") else f" with {clean_vdesc}"
                elif clean_vdesc:
                    vocal_adjective = f" with a {clean_vdesc[0].lower()}{clean_vdesc[1:]} voice" if len(clean_vdesc) > 1 else f" with {clean_vdesc} voice"

            tone_phrase = f" {tone}" if tone and tone.lower() not in ("voiceover", "off-screen") else ""
            if not tone_phrase and not vocal_adjective:
                tone_phrase = " in a measured, clear tone"

            if voiceover:
                phrase = f"{subj_tag}{vocal_adjective} {spk_id} says in an off-screen voiceover{tone_phrase}: <d>[{lang}] {line_text}</d> while lips remain completely closed."
            else:
                phrase = f"{subj_tag}{vocal_adjective} {spk_id} says{tone_phrase}: <d>[{lang}] {line_text}</d>"

            dialogue_phrases.append(phrase)

        return " ".join(dialogue_phrases)

    @classmethod
    def compile_h3_shot_prompt(
        cls,
        shot_title: str,
        base_prompt: str,
        camera: str = "Medium shot",
        style: str = "Cinematic, 4k, photorealistic",
        has_ref_image: bool = False,
        ref_images_count: int = 1,
        has_ref_audio: bool = False,
        dialogue_lines: list[str] | None = None,
        dialogue_items: list[dict[str, Any]] | list[str] | None = None,
        characters: list[dict[str, Any]] | None = None,
        is_fl2v: bool = False,
        is_pillow_shot: bool = False,
        duration_s: float = 5.0,
        positive_only_pillow: bool = False,
        soundscape: str = "",
        camera_move: str = "",
        allow_locomotion: bool | None = None,
        forced_dialogue_language: str | None = None,
    ) -> str:
        """Assembles a full MiniMax-H3 / NanFeng standard prompt conditioned strictly for diegetic sound and spatial continuity."""
        dlg = dialogue_items if dialogue_items is not None else dialogue_lines
        dialogue_prose = cls.format_dialogue_prose(
            dlg,
            characters=characters,
            ref_images_count=ref_images_count,
            forced_language=forced_dialogue_language,
        )

        subj_def = ""
        ret_subj = ""
        if is_fl2v:
            subj_def = (
                "<Subject 1> is the initial product/scene state referenced from <Picture 1> (first frame).\n"
                "<Subject 2> is the resolved target product/scene state referenced from <Picture 2> (last frame).\n"
            )
            ret_subj = (
                "<Subject 1>: First frame composition, initial posture, and lighting anchor.\n"
                "<Subject 2>: Last frame composition, packaging/label details, and settling state.\n"
            )
        elif has_ref_image:
            if ref_images_count >= 2:
                subj_def = (
                    "<Subject 1> is the visual content referenced from <Picture 1>\n"
                    "<Subject 2> is the visual content referenced from <Picture 2>\n"
                )
                ret_subj = (
                    "<Subject 1> (appears in [Shot 1]): Full retention — appearance, clothing, accessories, and hairstyle unchanged.\n"
                    "<Subject 2> (appears in [Shot 1]): Full retention — appearance, clothing, accessories, and hairstyle unchanged.\n"
                )
            else:
                subj_def = "<Subject 1> is the visual content referenced from <Picture 1>\n"
                ret_subj = "<Subject 1> (appears in [Shot 1]): Full retention — appearance, clothing, accessories, and hairstyle unchanged.\n"

        audio_def = ""
        ret_audio = ""
        vocal_action = ""

        if has_ref_audio:
            audio_def = "<Audio 1> is the reference guide for mouth timing and acoustic sync for this shot.\n"
            ret_audio = "<Audio 1>: reference - acoustic audio drives visible natural lip movements and sync.\n"
            if dialogue_prose:
                vocal_action = f"{dialogue_prose} Mouth and lip movements are visibly synchronized with <Audio 1>."
            else:
                vocal_action = "<Subject 1> performs with natural mouth movements synchronized with <Audio 1>."
        elif dialogue_prose:
            vocal_action = dialogue_prose

        # Separate any embedded overall_soundscape before inserting vocal_action into detailed_description!
        raw_base = (base_prompt or shot_title or "Cinematic scene").strip()
        extracted_sound = (soundscape or "").strip()
        if "overall_soundscape:" in raw_base:
            parts = re.split(r"\n*\s*overall_soundscape:\s*", raw_base, maxsplit=1, flags=re.I)
            raw_base = parts[0].strip()
            if not extracted_sound and len(parts) > 1:
                extracted_sound = re.split(r"\n*\s*non_diegetic_music:\s*", parts[1], maxsplit=1, flags=re.I)[0].strip()
        clean_desc = raw_base or (shot_title or "Cinematic scene").strip()

        # Multi-Subject / Character Name Binding to <Subject 1> and <Subject 2>
        if characters and has_ref_image and not is_fl2v:
            if ref_images_count >= 2 and len(characters) >= 2:
                c1_name = characters[0].get("name", "").strip()
                c2_name = characters[1].get("name", "").strip()
                if c1_name:
                    clean_desc = re.sub(rf"\b{re.escape(c1_name)}\b", "<Subject 1>", clean_desc, flags=re.I)
                if c2_name:
                    clean_desc = re.sub(rf"\b{re.escape(c2_name)}\b", "<Subject 2>", clean_desc, flags=re.I)
            elif len(characters) >= 1:
                c1_name = characters[0].get("name", "").strip()
                if c1_name:
                    clean_desc = re.sub(rf"\b{re.escape(c1_name)}\b", "<Subject 1>", clean_desc, flags=re.I)

        # Fallback generic bindings
        if has_ref_image and not is_fl2v and "<Subject 1>" not in clean_desc:
            clean_desc = re.sub(r"\b(?:a\s+)?young woman\b", "<Subject 1>", clean_desc, flags=re.I)
            clean_desc = re.sub(r"\b(?:a\s+)?female lead\b", "<Subject 1>", clean_desc, flags=re.I)
            clean_desc = re.sub(r"\b(?:a\s+)?protagonist\b", "<Subject 1>", clean_desc, flags=re.I)

        # Sanitize physical prop micro-actions first, then attach dialogue cleanly inside detailed_description
        clean_desc = cls.sanitize_micro_action_props(clean_desc)
        if vocal_action and vocal_action not in clean_desc:
            clean_desc = f"{clean_desc} {vocal_action}".strip()

        # Ensure pillow shot / empty atmospheric cutaway framing
        is_pillow = is_pillow_shot or any(term in (shot_title + " " + raw_base).lower() for term in ["pillow shot", "empty shot", "atmospheric cutaway", "atmospheric insert", "枕词空镜", "空镜"])
        if is_pillow and not has_ref_image:
            if positive_only_pillow:
                if "pure atmospheric" not in clean_desc.lower():
                    clean_desc = f"{clean_desc} Pure atmospheric environmental composition, crisp physical surfaces and natural light."
            elif "no human face in frame" not in clean_desc.lower() and "no face" not in clean_desc.lower():
                clean_desc = f"{clean_desc} No human face in frame, pure atmospheric cinematic composition."

        summary_type = "[FL2V interpolation]" if is_fl2v else ("[pillow shot]" if is_pillow else ("[reference generation]" if has_ref_image else "[standard generation]"))

        cam = (camera or "").strip() or "Medium shot"
        sty = (style or "").strip() or "Cinematic, 4k, photorealistic"
        is_anim = cls.is_animation_style(sty)
        medium_tag = "" if is_anim else "Live-action, "

        fl2v_header = ""
        if is_fl2v:
            fl2v_header = f"For the target video, at 0.00 seconds, the reference image <Picture 1> is fully referenced as the first frame; at {duration_s:.2f}s, the reference image <Picture 2> is fully referenced as the last frame; the video interpolates continuously from <Picture 1> to <Picture 2>.\n\n"

        sound_block = f"\n\noverall_soundscape:\n{extracted_sound}\n\n" if extracted_sound else "\n\n"
        raw = (
            f"{fl2v_header}"
            f"subject_definitions:\n{subj_def}{audio_def}\n"
            f"summary:\n{summary_type} {shot_title}\n\n"
            f"retention_analysis:\n{ret_subj}{ret_audio}\n"
            f"detailed_description:\n[Shot 1] 00:00.000, {medium_tag}{sty}, {cam}. {clean_desc}"
            f"{sound_block}"
        )

        sanitized = cls.sanitize_diegetic_soundscape(raw, shot_intent=shot_title, camera=camera)
        return cls.enforce_unified_style(
            sanitized,
            brief_style=sty,
            kind="animation" if is_anim else "short_film",
            is_empty_shot=positive_only_pillow,
            camera_move=camera_move,
            allow_locomotion=allow_locomotion,
        )

    _ANIMATION_STYLE_RE = re.compile(
        r"(?i)\b(?:"
        r"anime|anime\s+short|anime\s+film|anime\s+style|"
        r"2d\s+anime|2d\s+animation|hand[- ]?drawn\s+anime|hand[- ]?drawn\s+animation|"
        r"cel[- ]?shad(?:ed|ing)|sakuga|manga|comic\s+book|"
        r"cartoon|animated(?:\s+short|\s+film|\s+series)?|animation|"
        r"pixar|claymation|stop[- ]?motion|3d\s+animation|2d\s+illustration|"
        r"ghibli|shinkai|watercolor(?:\s+animation)?|storybook\s+animation"
        r")\b"
    )

    _NON_NEGATED_TEXT_ANIMATION_RE = re.compile(
        r"(?i)(?<!\bno\s)(?<!\bnot\s)(?<!\bavoid\s)(?:"
        r"format\s*:[^\n]{0,60}\b(?:anime|animated|animation|2d|cartoon|claymation|stop[- ]?motion|pixar|watercolor)\b|"
        r"\b(?:anime\s+(?:short|film|series|style)|2d\s+anime|cel[- ]?shad(?:ed|ing)|"
        r"stop[- ]?motion|claymation|hand[- ]?drawn\s+(?:anime|animation)|"
        r"pixar[- ]?style|animated\s+(?:short|film|feature)|watercolor\s+(?:animation|short|film))\b"
        r")"
    )

    STYLE_TAG_DESCRIPTORS = {
        "cinematic": "anamorphic widescreen lensing, rich dynamic range, motivated three-point lighting",
        "anime": "2D Japanese hand-drawn anime cinematography, uniform crisp dark ink lineart, cohesive two-tone cel shading",
        "documentary": "observational naturalism, handheld available light, candid spatial framing",
        "noir": "high-contrast chiaroscuro shadows, venetian blind key light streaks, silver-halide blacks",
        "neon": "saturated cyan and magenta neon reflections, wet obsidian street highlights, night haze",
        "pastel": "soft matte pastel palette, diffused even illumination, balanced architectural symmetry",
        "claymation": "tactile stop-motion clay animation, handcrafted miniature set textures, subtle sculpting marks, soft key light",
        "watercolor": "hand-painted watercolor animation, delicate ink-wash linework, translucent pigment washes, textured cold-press paper grain",
        "vintage film": "warm 1970s 16mm/35mm vintage film grain, halation highlights, softened amber skin tones",
        "vhs": "analog late-1980s camcorder magnetic tape aesthetic, subtle chroma bleed, warm scanline halation",
        "epic": "monumental scale, sweeping atmospheric depth, dramatic golden-hour rim illumination",
        "minimal": "stripped-back geometric composition, generous negative space, restrained neutral palette",
        "dreamy": "ethereal pro-mist halation glow, floating dust motes, languid soft focus transitions",
        "gritty": "coarse silver film grain, sodium-vapor overcast shadows, raw weathered surfaces",
        "surreal": "uncanny dreamlike juxtaposition, crisp geometric impossible perspective, eerie stillness",
        "cyberpunk": "rain-slicked vertical megastructure neon, volumetric steam plumes, cold slate shadows with tungsten accents",
    }

    DEFAULT_ANIME_STYLE = (
        "High-fidelity 2D Japanese anime cinematography, uniform crisp dark ink lineart, "
        "cohesive two-tone cel shading, rich painterly atmospheric backgrounds, controlled rim lighting"
    )

    @classmethod
    def resolve_duration_settings(
        cls,
        brief: dict[str, Any] | None,
        music_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Resolves target total duration, pacing target average shot duration, and [min, max] shot bounds."""
        b = brief if isinstance(brief, dict) else {}
        explicit_dur = b.get("duration_s")
        if explicit_dur is not None and float(explicit_dur) > 0:
            target_dur = float(explicit_dur)
        else:
            target_dur = float((music_info or {}).get("duration_s") or 30.0)

        try:
            pacing = max(-2, min(2, int(b.get("pacing") or 0)))
        except (TypeError, ValueError):
            pacing = 0

        # -2 (Very calm) -> ~8.0s/shot, 0 (Balanced) -> ~5.5s/shot, +2 (Frenetic) -> ~4.2s/shot
        avg_map = {-2: 8.0, -1: 6.8, 0: 5.5, 1: 4.8, 2: 4.2}
        avg_shot_s = avg_map[pacing]

        raw_min = b.get("shot_min_s")
        raw_max = b.get("shot_max_s")
        user_min = float(raw_min) if raw_min not in (None, "", 0) else None
        user_max = float(raw_max) if raw_max not in (None, "", 0) else None
        if user_min is not None and user_max is not None and user_min > user_max:
            user_min, user_max = user_max, user_min

        # Clamp within MiniMax-H3 physical stability envelope [4.0s, 10.0s]
        eff_min = max(4.0, min(10.0, user_min)) if user_min is not None else 4.0
        eff_max = max(eff_min, min(10.0, user_max)) if user_max is not None else 10.0
        eff_avg = max(eff_min, min(eff_max, avg_shot_s))

        return {
            "target_duration_s": round(max(4.0, target_dur), 2),
            "pacing": pacing,
            "pacing_label": {-2: "Very calm", -1: "Calm", 0: "Balanced", 1: "Energetic", 2: "Frenetic"}[pacing],
            "avg_shot_s": round(eff_avg, 2),
            "shot_min_s": round(eff_min, 2),
            "shot_max_s": round(eff_max, 2),
            "user_min_s": user_min,
            "user_max_s": user_max,
        }

    @classmethod
    def is_animation_style(cls, style_text: str = "", *, prompt_text: str = "") -> bool:
        """Detects whether a style descriptor or pre-locked prompt specifies animation/anime."""
        st = (style_text or "").strip()
        if st:
            positive_st = re.sub(r"(?i)(?:strictly\s+avoid|avoid|no)\s+[^;\n.]+", "", st)
            if cls._ANIMATION_STYLE_RE.search(positive_st):
                return True
        if prompt_text:
            # Strip negative avoidance clauses before checking if prompt itself carries an animation lock
            clean_p = re.sub(r"(?i)(?:strictly\s+avoid|avoid|never)\s+[^;\n.]+", "", prompt_text)
            lock_m = re.search(r"(?im)^[ \t]*Style lock:\s*([^\n]+)$", clean_p)
            if lock_m and cls._ANIMATION_STYLE_RE.search(lock_m.group(1)):
                return True
            head_m = re.search(
                r"(?is)(?:integrated_multimodal_description|detailed_description):\s*(?:\[Shot\s+\d+\][^\n]{0,220})",
                clean_p,
            )
            if head_m and cls._ANIMATION_STYLE_RE.search(head_m.group(0)):
                return True
        return False

    @classmethod
    def resolve_brief_style(
        cls,
        brief: dict[str, Any] | None,
        *,
        fallback_style: str = "",
        cinematic_benchmark: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Resolves unified visual medium & canonical style string from brief.style, brief.style_tags, and brief.text."""
        b = brief if isinstance(brief, dict) else {}
        raw_style = str(b.get("style") or "").strip()
        raw_tags = [str(t).strip() for t in (b.get("style_tags") or []) if str(t).strip()]
        kind = str(b.get("kind") or "short_film").strip().lower()
        text = str(b.get("text") or b.get("script") or "").strip()

        tag_str = ", ".join(raw_tags)
        explicit_parts: list[str] = []
        if raw_style:
            explicit_parts.append(raw_style)
        for t in raw_tags:
            if t.lower() not in raw_style.lower():
                explicit_parts.append(t)
        explicit_style = ", ".join(explicit_parts).strip()

        is_anim = (
            kind == "animation"
            or cls.is_animation_style(f"{raw_style} {tag_str}")
            or bool(cls._NON_NEGATED_TEXT_ANIMATION_RE.search(text))
        )

        if not is_anim and not explicit_style and fallback_style:
            is_anim = cls.is_animation_style(fallback_style)

        # Pull optional aesthetic palette from benchmark only if compatible with medium
        bm_palette = ""
        if isinstance(cinematic_benchmark, dict):
            bm_d = cinematic_benchmark.get("benchmark") or {}
            bm_palette = str(bm_d.get("palette_and_lut") or "").strip()

        tag_descriptors = [
            cls.STYLE_TAG_DESCRIPTORS.get(t.lower(), t)
            for t in raw_tags
        ]
        if is_anim:
            if explicit_style and explicit_style.lower() in {"anime", "2d anime", "animation", "cartoon", "manga"}:
                canonical = cls.DEFAULT_ANIME_STYLE
            elif explicit_style and explicit_style.lower() in cls.STYLE_TAG_DESCRIPTORS:
                expanded = [cls.STYLE_TAG_DESCRIPTORS.get(t.lower(), t) for t in raw_tags] or [cls.STYLE_TAG_DESCRIPTORS[explicit_style.lower()]]
                canonical = ", ".join(expanded)
            elif explicit_style:
                cleaned_explicit = cls._strip_live_action_tokens(explicit_style)
                extra_tags = ", ".join(d for d in tag_descriptors if d.lower() not in cleaned_explicit.lower())
                merged_explicit = f"{cleaned_explicit}, {extra_tags}".strip(" ,") if extra_tags else cleaned_explicit
                if any(k in merged_explicit.lower() for k in ("anime", "animation", "claymation", "pixar", "watercolor")):
                    canonical = f"{merged_explicit}, uniform crisp line weight, consistent shading and color harmony"
                else:
                    canonical = f"High-fidelity 2D anime adaptation of {merged_explicit}, uniform crisp lineart and cel shading"
            elif fallback_style and cls.is_animation_style(fallback_style):
                canonical = cls._strip_live_action_tokens(fallback_style)
            else:
                canonical = cls.DEFAULT_ANIME_STYLE
            medium = "anime" if re.search(r"(?i)\b(?:anime|sakuga|manga|ghibli|shinkai|cel)\b", f"{explicit_style} {text} {fallback_style}") else "animation"
            brief_style_str = explicit_style or ("Anime" if medium == "anime" else "Stylized animation")
        else:
            medium = "live_action"
            if raw_style and tag_descriptors:
                extra = ", ".join(d for d in tag_descriptors if d.lower() not in raw_style.lower())
                canonical = f"{raw_style}, {extra}".strip(" ,") if extra else raw_style
            elif tag_descriptors:
                canonical = ", ".join(tag_descriptors)
            elif raw_style:
                canonical = raw_style
            elif fallback_style and not cls.is_animation_style(fallback_style):
                canonical = fallback_style
            elif bm_palette:
                canonical = f"Cinematic naturalism, {bm_palette}"
            else:
                canonical = "Cinematic naturalism, Kodak 2383 35mm film print LUT"
            brief_style_str = explicit_style

        return {
            "is_animation": is_anim,
            "medium": medium,
            "style_tags": raw_tags,
            "explicit_style": brief_style_str,
            "canonical_style": canonical.strip(" ,."),
        }

    @classmethod
    def _strip_live_action_tokens(cls, text: str) -> str:
        """Neutralizes live-action photographic stock/capture tokens inside stylized/anime descriptions."""
        s = re.sub(r"(?i)\bLive-action,?\s*", "", text)
        s = re.sub(r"(?i)\bphotorealistic(?:\s+35mm\s+film\s+(?:cinematography|capture))?,?\s*", "", s)
        s = re.sub(
            r"(?i)\b(?:Kodak\s+(?:2383|5247)(?:\s+35mm)?(?:\s+film)?(?:\s+print)?(?:\s+LUT)?|"
            r"35mm\s+film(?:\s+(?:print\s+LUT|cinematography|capture|stock|grain|look))?|"
            r"organic\s+35mm\s+film\s+grain|physical\s+film\s+capture|real[- ]world\s+camera\s+capture)\b",
            "unified anime color grading",
            s,
        )
        s = re.sub(r"(?i)\bauthentic\s+human\s+skin\s+texture\b", "clean cel-shaded anime character linework", s)
        s = re.sub(r"(?i)\bnatural\s+physical\s+textures\b", "painterly anime background textures", s)
        s = re.sub(r"(?i)\blive[- ]action\b", "2D anime", s)
        s = re.sub(r",\s*,+", ", ", s)
        return re.sub(r"[ \t]{2,}", " ", s).strip(" ,")

    @classmethod
    def enforce_unified_style(
        cls,
        prompt: str,
        brief_style: str = "",
        kind: str = "short_film",
        benchmark_style: str = "",
        is_empty_shot: bool = False,
        camera_move: str = "",
        allow_locomotion: bool | None = None,
    ) -> str:
        """Enforces 100% unified visual style and physical medium across all shots in a project.

        Eliminates style drift (flipping between live-action and animatic/cartoon, or drifting between
        incompatible anime sub-styles) by:
        1. Neutralizing conflicting medium tokens (no anime/cartoon leaks in live-action; no live-action/35mm/Kodak leaks in anime).
        2. Stripping duplicate/conflicting 'Style lock:' clauses before stamping ONE canonical lock.
        3. Anchoring every shot header identically to the project's resolved physical medium & visual bible.
        """
        if not prompt or not prompt.strip():
            return prompt

        style_context = f"{brief_style} {benchmark_style}".strip()
        is_animation = (
            str(kind or "").strip().lower() == "animation"
            or cls.is_animation_style(style_context, prompt_text="" if style_context else prompt)
        )

        if is_animation:
            clean = prompt
            # 0. Strip any pre-existing Style lock clauses (at line start or inline) so duplicates/contradictions never accumulate
            clean = re.sub(r"(?i)[ \t]*Style lock:\s*[^\n.]*\.?[ \t]*\n*", "", clean)

            # 1. Strip photorealistic / live-action / film-stock leakage
            clean = cls._strip_live_action_tokens(clean)
            # Clean empty leftover punctuation after removing 'Live-action, ' after '[Shot N] 00:00.000, '
            clean = re.sub(r"(\[Shot\s+\d+\]\s*(?:(?:At\s+)?[\d:\.]+)?),[\s,]+", r"\1, ", clean)

            # 2. Build ONE canonical animation style anchor
            cleaned_brief = cls._strip_live_action_tokens(brief_style or "")
            if cleaned_brief and cleaned_brief.lower() not in {"anime", "2d anime", "animation", "cartoon", "manga", "cel shaded", "cel shading"}:
                if cls._ANIMATION_STYLE_RE.search(cleaned_brief):
                    anim_anchor = cleaned_brief
                else:
                    anim_anchor = f"High-fidelity 2D Japanese anime cinematography, {cleaned_brief}"
            else:
                anim_anchor = cls.DEFAULT_ANIME_STYLE
            anim_anchor = anim_anchor.strip(" ,.")

            # 3. Anchor shot header cleanly if not already anchored
            header_check = re.search(
                r"(?is)(?:integrated_multimodal_description|detailed_description):\s*(?:\[Shot\s+\d+\][^\n]{0,220})",
                clean,
            )
            header_text = header_check.group(0).lower() if header_check else clean[:220].lower()
            anchor_head_key = anim_anchor[:32].lower()
            if anchor_head_key not in header_text:
                if "integrated_multimodal_description:" in clean:
                    clean = re.sub(
                        r"(integrated_multimodal_description:\s*(?:\[Shot\s+\d+\]\s*(?:(?:At\s+)?[\d:\.]+,?)?\s*)?)",
                        r"\1" + anim_anchor + ". ",
                        clean,
                        count=1,
                    )
                elif "detailed_description:" in clean:
                    clean = re.sub(
                        r"(detailed_description:\s*(?:\[Shot\s+\d+\]\s*(?:(?:At\s+)?[\d:\.]+,?)?\s*)?)",
                        r"\1" + anim_anchor + ". ",
                        clean,
                        count=1,
                    )
                else:
                    clean = f"{anim_anchor}. {clean}"

            # 4. Single positive-only unified animation Style lock (zero negative live-action/photoreal nouns)
            medium_label = "purely stylized 3D animated world" if re.search(r"(?i)\b(?:3d\s+animation|pixar|claymation|stop[- ]?motion)\b", anim_anchor) else "purely 2D hand-drawn animated illustration world"
            guard = (
                f"Style lock: strictly unified {anim_anchor}; maintain 100% consistent line weight, "
                f"shading style, character proportions, and unified color palette across all shots in a {medium_label}."
            )
            if "overall_soundscape:" in clean:
                clean = clean.replace("overall_soundscape:", f"{guard}\n\noverall_soundscape:")
            elif "non_diegetic_music:" in clean:
                clean = clean.replace("non_diegetic_music:", f"{guard}\n\nnon_diegetic_music:")
            else:
                clean = f"{clean.strip()}\n\n{guard}"

            clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
            clean = cls.enforce_motion_vector_continuity(
                clean,
                camera_move=camera_move,
                allow_locomotion=False if is_empty_shot else allow_locomotion,
            )
            return clean

        # Standard & Default: 100% Photorealistic Live-Action Film Cinematography
        clean = prompt

        # 0. Strip existing Style lock first so it doesn't get mutated or duplicated
        clean = re.sub(r"(?i)[ \t]*Style lock:\s*[^\n.]*\.?[ \t]*\n*", "", clean)
        clean = re.sub(r"\n{3,}", "\n\n", clean)

        # 1. Neutralize hazardous animatic/cartoon words that cause diffusion prior collapse
        clean = re.sub(r"(?i)\bstylized\b", "cinematic", clean)
        clean = re.sub(r"(?i)\b(?:animatic|3d\s+animation|pixar(?:\s+style)?|cartoon(?:\s+rendering)?)\b", "photorealistic live-action", clean)
        clean = re.sub(r"(?i)\b(?:storybook\s+texture|storybook\s+illustration|illustrated\s+story)\b", "cinematic 35mm texture", clean)

        # 1.1 Anti-Anime Live-Action Sanitization: neutralize anime titles and character priors that cause 2D cartoon collapse
        clean = re.sub(r"(?i)Mone Kamishiraishi as Mitsuha Miyamizu in Your Name", "Nana Komatsu in After the Rain (2018)", clean)
        clean = re.sub(r"(?i)Rumi Hiiragi as Chihiro in Spirited Away", "Suzu Hirose in Our Little Sister (2015)", clean)
        clean = re.sub(r"(?i)\bSuzume\s*\((?:2022)?\)", "After the Rain (2018)", clean)
        clean = re.sub(r"(?i)\bYour Name\b", "Love Letter (1995)", clean)
        clean = re.sub(r"(?i)\bSpirited Away\b", "Our Little Sister (2015)", clean)
        clean = re.sub(r"(?i)\bStudio Ghibli\b", "Japanese live-action cinema", clean)
        clean = re.sub(r"(?i)\bMakoto Shinkai\b", "Hirokazu Kore-eda", clean)
        clean = re.sub(r"(?i)\bcel-green\b", "35mm forest green", clean)
        clean = re.sub(r"(?i)\bcel\s+green\b", "35mm forest green", clean)
        clean = re.sub(r"(?i)\bcel\s+shad(?:ed|ing)\b", "organic 35mm film grain", clean)
        clean = re.sub(r"(?i)\bcel\b", "35mm film", clean)
        clean = re.sub(
            r"(?i)anchored to the Spirited Away opening torii tunnel threshold",
            "anchored to the authentic stone shrine approach and Kyoto torii pathway in Our Little Sister (2015) and After the Rain (2018)",
            clean
        )

        # 2. Determine canonical visual style and LUT
        lut = "Kodak 2383 35mm film print LUT" if "kodak" not in style_context.lower() else ""
        parts = [p.strip() for p in [brief_style, benchmark_style, lut] if p.strip()]
        style_desc = ", ".join(parts) if parts else "Kodak 2383 35mm film print LUT, practical cinematic lighting"
        if is_empty_shot:
            anchor_prefix = f"Live-action, photorealistic 35mm film cinematography, natural physical textures, {style_desc}."
        else:
            anchor_prefix = f"Live-action, photorealistic 35mm film cinematography, authentic human skin texture, {style_desc}."

        # 3. Inject visual anchor if missing from the shot description
        if "Live-action" not in clean and "live-action" not in clean.lower():
            if "integrated_multimodal_description:" in clean:
                clean = re.sub(
                    r"(integrated_multimodal_description:\s*(?:\[Shot\s+\d+\]\s*(?:(?:At\s+)?[\d:\.]+,?)?\s*)?)",
                    r"\1" + anchor_prefix + " ",
                    clean,
                    count=1
                )
            elif "detailed_description:" in clean:
                clean = re.sub(
                    r"(detailed_description:\s*(?:\[Shot\s+\d+\]\s*(?:(?:At\s+)?[\d:\.]+,?)?\s*)?)",
                    r"\1" + anchor_prefix + " ",
                    clean,
                    count=1
                )
            else:
                clean = f"{anchor_prefix} {clean}"

        # 4. Anti-Animatic Diffusion Guard
        guard = "Style lock: strictly photorealistic live-action physical film capture; strictly avoid animatic, 2D cartoon, 3D CGI, plastic skin, or stylized rendering."
        if "overall_soundscape:" in clean:
            clean = clean.replace("overall_soundscape:", f"{guard}\n\noverall_soundscape:")
        elif "non_diegetic_music:" in clean:
            clean = clean.replace("non_diegetic_music:", f"{guard}\n\nnon_diegetic_music:")
        else:
            clean = f"{clean.strip()}\n\n{guard}"

        # 5. Enforce Motion Vector & 180° Action Axis Continuity
        clean = cls.enforce_motion_vector_continuity(
            clean,
            camera_move=camera_move,
            allow_locomotion=False if is_empty_shot else allow_locomotion,
        )
        return clean

    @classmethod
    def enforce_motion_vector_continuity(
        cls,
        prompt: str,
        shot_index: int = 1,
        total_shots: int = 1,
        camera_move: str = "",
        allow_locomotion: bool | None = None,
    ) -> str:
        """Enforces directional continuity ONLY on genuine travel/tracking shots.

        Never injects running/parallax locks onto static shots, orbital reveals,
        push-ins, pillow cutaways, close-up portraits, or halted stances (fixing the
        zombie treadmill bug where stationary characters randomly started running/walking).
        """
        if not prompt or not prompt.strip():
            return prompt

        clean = prompt

        # 0. Strip any stale directional lock clauses first so static/fixed shots never keep accidental treadmill locks
        clean = re.sub(
            r"(?i)(?:Kinetic Vector Lock|Settling Stance & Axis Lock):\s*[^\n]*?Reverse angles and 180-degree line jumps are strictly prohibited\.?\s*(?:Background scenery scrolls screen-left in natural parallax\.?)?\s*",
            "",
            clean,
        )
        clean = re.sub(
            r"(?i)Settling Stance & Axis Lock:\s*[^\n]*?(?:180-degree mirror flips\.?|motion axis line\.?)\s*",
            "",
            clean,
        )

        # 1. Fix inverted background optical flows: when moving Screen-Right, background MUST scroll Screen-Left
        clean = re.sub(
            r"(?i)\b(pillars?|trees?|scenery|lanterns?|gates?|structures?)\s+(?:strobe|pass|scroll|move)\s+past\s+screen-right\b",
            r"\1 strobe past screen-left in natural optical parallax",
            clean
        )
        clean = re.sub(
            r"(?i)\bgate\s+frame\s+passing\s+screen-right\b",
            "gate frame passing screen-left in natural optical parallax",
            clean
        )

        cmove = (camera_move or "").strip().lower()
        non_travel_moves = {"static", "push_in", "pull_out", "orbit", "crane", "handheld", "pan_tilt", "whip_pan"}
        if allow_locomotion is False or (cmove and cmove in non_travel_moves):
            return re.sub(r"[ \t]{2,}", " ", clean).strip()

        # Extract visual action body only (exclude soundscape, Style lock, and camera/lens prefix boilerplate)
        body_probe = re.split(r"(?i)\n*\s*(?:overall_soundscape|non_diegetic_music|Style lock):", clean, maxsplit=1)[0]
        body_low = body_probe.lower()

        # Respect explicit stationary framing / postures
        stationary_markers = (
            "completely stationary", "stationary tripod", "orbital rotation", "orbit arc",
            "slow crane", "crane rise", "crane down", "stands still", "standing still",
            "remains halted", "already halted", "kneels", "kneeling", "crouches", "crouching",
            "seated", "tight close-up framing", "extreme macro close-up", "medium close-up",
            "pillow shot", "atmospheric cutaway",
        )
        is_explicit_tracking = cmove in ("tracking", "long_take")
        if any(m in body_low for m in stationary_markers) and not is_explicit_tracking:
            return re.sub(r"[ \t]{2,}", " ", clean).strip()

        # Trigger only on genuine active locomotion verbs in visual action body (whole words; ignore soundscape/camera adjectives)
        action_only = re.sub(r"\[Shot\s+\d+\][^\n.]{0,180}\.", "", body_low)
        has_active_travel = bool(re.search(
            r"\b(?:sprints?|sprinting|runs?|running|dashes|dashing|chases?|chasing|gallops?|galloping|hurries|hurrying|strides|striding)\b",
            action_only,
        ))
        if not (is_explicit_tracking or has_active_travel):
            return re.sub(r"[ \t]{2,}", " ", clean).strip()

        is_settling = any(s in action_only for s in (
            "settling into serene completion", "comes to a stop", "halts on",
            "skidding to a stop", "abrupt halt", "afterglow",
        ))

        if is_settling:
            settle_clause = (
                "Settling Stance & Axis Lock: <Subject 1> settles to a halt on screen-left, body and profile "
                "oriented facing screen-right while background motion comes smoothly to rest."
            )
            if "Settling Stance & Axis Lock:" not in clean:
                if "detailed_description:" in clean:
                    clean = re.sub(r"(detailed_description:\s*)", r"\1" + settle_clause + " ", clean, count=1)
                else:
                    clean = f"{settle_clause} {clean}"
        else:
            vector_clause = (
                "Kinetic Vector Lock: <Subject 1> maintains consistent forward heading from screen-left to screen-right "
                "on the south side of the motion axis, while background scenery glides smoothly screen-left in natural parallax."
            )
            if "Kinetic Vector Lock:" not in clean and "screen direction" not in clean.lower():
                if "detailed_description:" in clean:
                    clean = re.sub(r"(detailed_description:\s*)", r"\1" + vector_clause + " ", clean, count=1)
                elif "integrated_multimodal_description:" in clean:
                    clean = re.sub(r"(integrated_multimodal_description:\s*)", r"\1" + vector_clause + " ", clean, count=1)
                else:
                    clean = f"{vector_clause} {clean}"

        return re.sub(r"[ \t]{2,}", " ", clean).strip()


prompt_compiler = PromptCompiler()
