"""Strategy-agnostic Two-Layer Pre-Shoot Prompt Audit & Optimization Gate.

Replaces legacy-only Pass 2.5 and post-render VLM hindsight with a pre-flight
quality gate that validates every prompt against:
  1. Storyline & causal continuity (beat alignment, state carryover, cast/wardrobe/voice locks)
  2. Director's technique & renderability (3-shot chop density, angular deltas, axis/blocking,
     micro-action contact framing, positive descriptions, diegetic soundscape, workflow parity)

Two sequential layers:
  - Layer 1 (Deterministic Gate, 0 LLM tokens, < 5ms, always executes):
    PromptCompiler hygiene, leak firewall, reference/workflow parity, duration bounds, geometry metadata.
  - Layer 2 (Unified LLM Auditor & Optimizer, 1 call per dirty shot, SHA-256 hash-cached):
    Evaluates Storyline + Directing craft in one pass.
    * At end of _task_plan: auto-optimizes in-place and allows 3-Shot Chop splitting.
    * At entry of _task_shoot: runs only on dirty shots, respects locked / skip_llm_audit,
      and NEVER mutates timeline length silently (warns / simplifies in-place instead).
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import time
from typing import Any, Callable

from ..prompt_compiler import prompt_compiler
from .story_grammar.rules import sanitize_visual_prompt

logger = logging.getLogger("pre_shoot_audit")

_ANTI_READING_RE = re.compile(
    r"(?i)\b(?:"
    r"don'?t\s+read(?:\s+(?:the\s+)?prompt)?|"
    r"do\s+not\s+read(?:\s+(?:the\s+)?prompt)?|"
    r"characters?\s+stay\s+silent|"
    r"no\s+dialogue(?:\s+at\s+all)?|"
    r"don'?t\s+look\s+at\s+camera"
    r")\b[,.]?\s*"
)
_NEG_PEOPLE_RE = re.compile(
    r"(?i)\b(?:no\s+people|no\s+person\s+visible|without\s+(?:any\s+)?people|nobody\s+in\s+frame)\b[,.]?\s*"
)
_SKILL_OR_JARGON_RE = re.compile(
    r"\b(?:sp|cg|lo|er|h3)_[a-z0-9_]+\b|\b(?:ELS_LS|axis_side|shot_size|180-degree\s+rule|30-degree\s+rule)\b"
)
_D_TAG_RE = re.compile(r"<d>.*?</d>", re.DOTALL | re.I)
_SPK_TAG_RE = re.compile(r"\(S\d+\)\s*")
_VAGUE_SMIRK_RE = re.compile(r"(?i)\b(?:smirks?|smirked|smirking)\b")
_FACIAL_PART_PATTERNS = (
    re.compile(r"(?i)\beyebrows?\b|\bbrows?\b"),
    re.compile(r"(?i)\blower\s+eyelids?\b|\beyelids?\b"),
    re.compile(r"(?i)(?<![-'’])\beyes?\b(?!-(?:level|line|height|view))|\bgaze\b"),
    re.compile(r"(?i)\bnose\b|\bnostrils?\b"),
    re.compile(r"(?i)\bmouth\s+corners?\b|\bcorners?\s+of\s+(?:his|her|their)\s+mouth\b|\bmouth\b"),
    re.compile(r"(?i)\blips?\b"),
    re.compile(r"(?i)\bjaw\b"),
    re.compile(r"(?i)\bcheeks?\b"),
)
_EXPRESSION_ACTION_RE = re.compile(
    r"(?i)\b(?:lifts?|rises?|turns?\s+up|press(?:ing|es)?\s+down|pressed\s+together|"
    r"soften(?:s|ed|ing)?|welling\s+up|dart(?:s|ing)\s+away|furrow(?:s|ed|ing)?|tremor|"
    r"narrow(?:s|ing)?|twitch(?:es|ing)?|tighten(?:s|ed|ing)?|winces?|flares?)\b"
)
_CLOSE_RANGE_FRAMING_RE = re.compile(
    r"(?i)\b(?:close-up|medium\s+close-up|macro|extreme\s+close|85mm|100mm|135mm|push(?:es|ing)?\s+in|zoom(?:s|ing)?\s+in|creep-in)\b"
)
_WIDE_FRAMING_RE = re.compile(
    r"(?i)\b(?:wide\s+(?:shot|view|framing|establishing)|full-body|establishing\s+shot|24mm|35mm|long\s+shot)\b"
)


def _audit_micro_expressions(prompt: str, grammar: dict[str, Any] | None = None) -> list[str]:
    """Deterministic MiniMax-H3 micro-expression guardrails (non-destructive warnings)."""
    body_match = re.search(
        r"(?:integrated_multimodal_description|detailed_description):\s*(.*?)(?=\n\n(?:overall_soundscape|non_diegetic_music|Style lock):|\Z)",
        prompt,
        flags=re.DOTALL | re.I,
    )
    body = body_match.group(1) if body_match else prompt
    warnings: list[str] = []

    if _VAGUE_SMIRK_RE.search(body):
        warnings.append(
            "Vague expression shorthand ('smirk') detected: specify body part x action x direction x magnitude x speed x timing"
        )

    # Check per-cut facial-part overload: a valid single baseline->trigger->reaction->settle beat
    # may reference up to ~4-5 parts (e.g. gaze + mouth corner + eyelids + jaw) across <=3 actions;
    # flag only when a single cut crams >=4 expression actions across >=5 facial parts, or >=6 parts.
    cuts = [c.strip() for c in re.split(r"\[Shot\s+\d+\]", body) if c.strip()]
    for cut_txt in cuts:
        action_hits = len(_EXPRESSION_ACTION_RE.findall(cut_txt))
        if action_hits == 0:
            continue
        matched_parts = sum(1 for pat in _FACIAL_PART_PATTERNS if pat.search(cut_txt))
        if matched_parts >= 6 or (matched_parts >= 5 and action_hits >= 4):
            warnings.append(
                f"Single cut crams {matched_parts} facial-part expression cues ({action_hits} transitions); focus on ONE baseline->trigger->reaction->settle transition (<=2-3 beats) or split across CU/MCU shots"
            )
            break

    # Wide shots with micro-expression details must push in toward the face or split into a close-up cut
    shot_size = str((grammar or {}).get("shot_size") or "").upper()
    multi_cut = len(cuts) >= 2
    for cut_txt in cuts:
        if not _EXPRESSION_ACTION_RE.search(cut_txt):
            continue
        if not any(pat.search(cut_txt) for pat in _FACIAL_PART_PATTERNS):
            continue
        if _CLOSE_RANGE_FRAMING_RE.search(cut_txt):
            continue
        is_wide_cut = bool(_WIDE_FRAMING_RE.search(cut_txt)) or (not multi_cut and shot_size in ("ELS_LS", "FS"))
        if is_wide_cut:
            warnings.append(
                f"Micro-expression cues in wide shot ({shot_size or 'wide'}) without push-in: move to CU/MCU or push in toward the face"
            )
            break

    return warnings


def get_shot_prompt(shot: dict[str, Any]) -> str:
    gen = shot.get("generation") or {}
    settings = gen.get("settings") or {}
    return str(settings.get("prompt") or shot.get("prompt") or "")


def set_shot_prompt(shot: dict[str, Any], text: str) -> None:
    gen = shot.setdefault("generation", {})
    settings = gen.setdefault("settings", {})
    settings["prompt"] = text
    if "prompt" in shot:
        shot["prompt"] = text


def _resolve_cast_members(shot: dict[str, Any], cast: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    cast_list = cast or []
    by_key: dict[str, dict[str, Any]] = {}
    for member in cast_list:
        mid = str(member.get("id") or "").strip()
        mname = str(member.get("name") or "").strip()
        if mid:
            by_key[mid.casefold()] = member
        if mname:
            by_key[mname.casefold()] = member
    resolved: list[dict[str, Any]] = []
    for entry in shot.get("cast") or []:
        m = by_key.get(str(entry).strip().casefold())
        if m:
            resolved.append(m)
    return resolved


def _resolved_workflow(shot: dict[str, Any]) -> str:
    tpl = str(
        (shot.get("generation") or {}).get("template")
        or shot.get("template")
        or "gen_video"
    ).strip().lower()
    if shot.get("is_fl2v") or tpl == "fl2v":
        return "fl2v"
    return tpl or "gen_video"


def _is_protected_packshot(shot: dict[str, Any], *, index: int, total: int, brief: dict[str, Any] | None) -> bool:
    if _resolved_workflow(shot) == "fl2v":
        return True
    kind = str((brief or {}).get("kind") or "").lower()
    is_ad = "ad" in kind or "commercial" in kind
    title = str(shot.get("title") or "").lower()
    return bool((is_ad and index == total - 1) or "packshot" in title)


def compute_audit_hash(
    shot: dict[str, Any],
    *,
    prev_shot: dict[str, Any] | None = None,
    cast: list[dict[str, Any]] | None = None,
    brief: dict[str, Any] | None = None,
) -> str:
    """Compute a deterministic SHA-256 fingerprint of all inputs affecting a shot's audit."""
    prompt = get_shot_prompt(shot).strip()
    prev_prompt = get_shot_prompt(prev_shot).strip() if prev_shot else ""
    prev_hash = hashlib.sha256(prev_prompt.encode("utf-8")).hexdigest()[:16] if prev_shot else "START"

    members = _resolve_cast_members(shot, cast)
    if members:
        cast_anchors = [
            [
                str(m.get("name") or m.get("id") or "").casefold(),
                str(m.get("role") or "").casefold(),
                bool(m.get("master") or m.get("images")),
                str(m.get("description") or "")[:120],
                str(m.get("voice_description") or "")[:80],
            ]
            for m in members
        ]
    else:
        cast_anchors = [str(c).casefold() for c in (shot.get("cast") or [])]

    cast_name_by_id = {
        str(m.get("id") or "").casefold(): str(m.get("name") or m.get("id") or "").casefold()
        for m in (cast or [])
        if m.get("id")
    }
    dialogue_sig = [
        [
            cast_name_by_id.get(str(d.get("speaker") or "").casefold(), str(d.get("speaker") or "").casefold()),
            str(d.get("line") or "").strip(),
            str(d.get("note") or d.get("tone") or "").strip(),
        ]
        for d in (shot.get("dialogue") or [])
        if isinstance(d, dict) and str(d.get("line") or "").strip()
    ]

    resolved_style = prompt_compiler.resolve_brief_style(brief)
    payload = {
        "prompt": prompt,
        "prev_hash": prev_hash,
        "cast_anchors": cast_anchors,
        "duration_s": round(float(shot.get("duration_s") or 5.0), 2),
        "workflow": _resolved_workflow(shot),
        "dialogue": dialogue_sig,
        "camera": str(shot.get("camera") or "").strip(),
        "grammar_meta": shot.get("grammar_meta") or {},
        "style": resolved_style["canonical_style"],
        "style_tags": list((brief or {}).get("style_tags") or []),
        "kind": str((brief or {}).get("kind") or "").strip(),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def is_shot_dirty(
    shot: dict[str, Any],
    *,
    prev_shot: dict[str, Any] | None = None,
    cast: list[dict[str, Any]] | None = None,
    brief: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    current_hash = compute_audit_hash(shot, prev_shot=prev_shot, cast=cast, brief=brief)
    stored_hash = shot.get("last_audit_hash")
    return (current_hash != stored_hash), current_hash


def run_layer1_deterministic(
    shot: dict[str, Any],
    *,
    prev_shot: dict[str, Any] | None = None,
    cast: list[dict[str, Any]] | None = None,
    brief: dict[str, Any] | None = None,
    scene_state: dict[str, dict[str, Any]] | None = None,
    apply_fixes: bool = True,
) -> dict[str, Any]:
    """Layer 1: 0-token deterministic prompt hygiene, reference parity, and geometry check."""
    repairs: list[str] = []
    warnings: list[str] = []
    prompt = get_shot_prompt(shot)
    original_prompt = prompt
    workflow = _resolved_workflow(shot)

    if workflow == "draw_svg":
        return {"ok": True, "repairs": [], "warnings": [], "prompt": prompt}

    # 1. Duration bounds (4.0s-10.0s, strict 5.0s for FL2V packshot)
    dur = float(shot.get("duration_s") or 5.0)
    if workflow == "fl2v":
        if abs(dur - 5.0) > 1e-3:
            repairs.append(f"Clamped FL2V packshot duration {dur:.2f}s -> 5.00s")
            if apply_fixes:
                shot["duration_s"] = 5.0
    else:
        clamped = round(max(4.0, min(10.0, dur)), 2)
        if abs(clamped - dur) > 1e-3:
            repairs.append(f"Clamped duration {dur:.2f}s -> {clamped:.2f}s (4.0-10.0s H3 bound)")
            if apply_fixes:
                shot["duration_s"] = clamped

    if prompt.strip():
        # 2. Leak firewall & anti-reading / negative-people guard (preserving structured H3 blocks)
        if _SKILL_OR_JARGON_RE.search(prompt):
            prompt = _SKILL_OR_JARGON_RE.sub("", prompt)
            repairs.append("Stripped leaked skill IDs / camera jargon tokens")

        if _ANTI_READING_RE.search(prompt):
            prompt = _ANTI_READING_RE.sub("", prompt)
            repairs.append("Removed anti-reading meta-instructions")

        if _NEG_PEOPLE_RE.search(prompt):
            prompt = _NEG_PEOPLE_RE.sub("unoccupied architectural space ", prompt)
            repairs.append("Replaced negative people phrasing with positive scene wording")

        # Apply story_grammar face-distance / negative-noun firewall only if grammar_meta exists
        # and avoid stripping valid pillow-shot phrasing when explicit face restriction applies.
        grammar = shot.get("grammar_meta") or {}
        if grammar:
            allow_face = bool(grammar.get("allow_face_shot", True))
            sanitized = sanitize_visual_prompt(prompt, allow_face_shot=allow_face)
            if sanitized and sanitized != prompt and len(sanitized) >= 0.7 * len(prompt):
                prompt = sanitized

        # 3. Prop micro-action hygiene
        micro = prompt_compiler.sanitize_micro_action_props(prompt)
        if micro != prompt:
            prompt = micro
            repairs.append("Normalized prop-handling wording to physical contact cues")

        # 4. Dialogue <d> tag placement & single-language parity check
        dialogue_lines = [
            d for d in (shot.get("dialogue") or [])
            if isinstance(d, dict) and str(d.get("line") or "").strip()
        ]
        if dialogue_lines:
            # 4a. Relocate any <d> tag that accidentally landed inside overall_soundscape back into detailed_description
            if "overall_soundscape:" in prompt:
                before_snd, after_snd = re.split(r"(\n*\s*overall_soundscape:\s*)", prompt, maxsplit=1)[0], ""
                m_snd = re.search(r"(\n*\s*overall_soundscape:\s*)([\s\S]*)$", prompt, re.I)
                if m_snd and _D_TAG_RE.search(m_snd.group(2)):
                    snd_body = m_snd.group(2)
                    moved_phrases: list[str] = []
                    # Capture complete speaker phrase + <d>...</d> inside soundscape
                    spk_d_pat = re.compile(
                        r"([^.\n]*?(?:<Subject\s+\d+>|\(S\d+\))[^.\n]*?:\s*<d>[\s\S]*?</d>(?:\s*while lips remain completely closed\.?)?)",
                        re.I,
                    )
                    for m_phrase in spk_d_pat.finditer(snd_body):
                        moved_phrases.append(m_phrase.group(1).strip())
                    snd_clean = spk_d_pat.sub("", snd_body)
                    if not moved_phrases:
                        moved_phrases = [m.group(0).strip() for m in _D_TAG_RE.finditer(snd_body)]
                        snd_clean = _D_TAG_RE.sub("", snd_clean)
                    snd_clean = re.sub(r"\s{2,}", " ", snd_clean).strip(" ,;")
                    if moved_phrases:
                        relocated = " ".join(moved_phrases)
                        desc_part = before_snd.rstrip()
                        if "Style lock:" in desc_part:
                            desc_part = re.sub(r"(\n*Style lock:)", f" {relocated}\\1", desc_part, count=1)
                        else:
                            desc_part = f"{desc_part} {relocated}"
                        prompt = f"{desc_part}{m_snd.group(1)}{snd_clean}".strip()
                        repairs.append("Relocated spoken <d> dialogue from overall_soundscape into detailed_description")

            # 4b. Prevent cross-language drift between shot['dialogue'] and <d>[Language] tags
            proj_lang = prompt_compiler.resolve_dialogue_language(brief, shots=[shot])
            for d_item in dialogue_lines:
                raw_line = str(d_item.get("line") or "").strip()
                if not raw_line:
                    continue
                det_lang = prompt_compiler.detect_text_language(raw_line)
                exp_lang = proj_lang if (proj_lang == "Japanese" and det_lang == "Chinese") else det_lang
                expected_tag = f"<d>[{exp_lang}] {raw_line}</d>"
                if expected_tag not in prompt:
                    m_existing = re.search(r"<d>\s*\[([^\]]+)\]\s*([\s\S]*?)\s*</d>", prompt, re.I)
                    if m_existing and m_existing.group(1).strip().lower() != exp_lang.lower():
                        prompt = re.sub(
                            r"<d>\s*\[[^\]]+\]\s*[\s\S]*?\s*</d>",
                            lambda _m, rep=expected_tag: rep,
                            prompt,
                            count=1,
                        )
                        repairs.append(f"Restored verbatim {exp_lang} dialogue line inside <d> tag")
                    elif not m_existing:
                        warnings.append("Shot has dialogue lines but prompt is missing <d>[Language] tags")
        else:
            if _D_TAG_RE.search(prompt):
                prompt = _D_TAG_RE.sub("", prompt)
                prompt = _SPK_TAG_RE.sub("", prompt)
                repairs.append("Stripped orphan <d> dialogue tags on silent shot")

        # 5. Pure diegetic soundscape & unified style (only on structured H3 prompts)
        is_h3 = "integrated_multimodal_description:" in prompt or "detailed_description:" in prompt
        if is_h3:
            sound_cleaned = prompt_compiler.sanitize_diegetic_soundscape(
                prompt,
                shot_intent=str(shot.get("title") or shot.get("intent") or ""),
                camera=str(shot.get("camera") or ""),
            )
            if sound_cleaned != prompt:
                prompt = sound_cleaned
                if "non_diegetic_music:\nN/A" not in original_prompt:
                    repairs.append("Enforced pure diegetic overall_soundscape and non_diegetic_music: N/A")

            style_profile = prompt_compiler.resolve_brief_style(brief)
            proj_kind = "animation" if style_profile["is_animation"] else str((brief or {}).get("kind") or "short_film")
            gm_now = shot.get("grammar_meta") or {}
            is_empty_shot = str(gm_now.get("scene_type") or "") == "cutaway_transition"
            cam_move_hint = str(gm_now.get("movement") or "")
            styled = prompt_compiler.enforce_unified_style(
                prompt,
                brief_style=style_profile["canonical_style"],
                kind=proj_kind,
                is_empty_shot=is_empty_shot,
                camera_move=cam_move_hint,
                allow_locomotion=False if is_empty_shot else None,
            )
            if styled != prompt:
                prompt = styled
                if style_profile["is_animation"]:
                    repairs.append("Locked unified animation/anime visual style across shot")

        # 6. Reference & workflow parity
        members = _resolve_cast_members(shot, cast)
        non_ref_roles = {"place", "location", "set", "object", "prop", "vehicle", "product", "item", "demo"}
        ref_chars = [
            m for m in members
            if (m.get("master") or m.get("images"))
            and str(m.get("role") or "").strip().lower() not in non_ref_roles
        ]
        if workflow == "t2v":
            if "<picture 1>" in prompt.lower() or "<subject 1> is the visual content referenced from" in prompt.lower():
                warnings.append("T2V prompt references <Picture 1> without an image workflow")
        elif workflow in ("r2v", "gen_video") and len(ref_chars) >= 2:
            if "<subject 2>" not in prompt.lower() and "<picture 2>" not in prompt.lower():
                warnings.append("Two referenced cast members assigned but <Subject 2> / <Picture 2> anchor missing")

        # 6b. MiniMax-H3 Micro-Expression Optimization check
        warnings.extend(_audit_micro_expressions(prompt, shot.get("grammar_meta") or {}))

        # Clean whitespace artifacts
        prompt = re.sub(r"[ \t]{2,}", " ", prompt)
        prompt = re.sub(r"\n{3,}", "\n\n", prompt).strip()
        if apply_fixes and prompt != original_prompt:
            set_shot_prompt(shot, prompt)

    # 7. Geometry metadata checks (when grammar_meta is populated)
    grammar = shot.get("grammar_meta") or {}
    prev_grammar = (prev_shot.get("grammar_meta") or {}) if prev_shot else {}
    if grammar:
        scene_id = str(grammar.get("scene_id") or shot.get("section") or "scene_1")
        if scene_state is not None:
            st = scene_state.setdefault(scene_id, {"ecu": 0, "dutch": 0})
            if str(grammar.get("shot_size") or "").upper() == "ECU":
                st["ecu"] += 1
                if st["ecu"] > 2:
                    warnings.append(f"ECU cap exceeded in {scene_id} ({st['ecu']} > 2)")
            if str(grammar.get("angle") or "").lower() == "dutch":
                st["dutch"] += 1
                if st["dutch"] > 1:
                    warnings.append(f"Dutch angle cap exceeded in {scene_id} ({st['dutch']} > 1)")

        if prev_grammar and prev_grammar.get("scene_id") == grammar.get("scene_id"):
            if grammar.get("focus_subject") and grammar.get("focus_subject") == prev_grammar.get("focus_subject"):
                az = grammar.get("camera_azimuth_deg")
                prev_az = prev_grammar.get("camera_azimuth_deg")
                if isinstance(az, (int, float)) and isinstance(prev_az, (int, float)):
                    diff = abs(float(az) - float(prev_az)) % 360.0
                    diff = min(diff, 360.0 - diff)
                    if diff < 30.0:
                        new_az = int((float(prev_az) + 45.0) % 360.0)
                        repairs.append(f"Adjusted camera_azimuth_deg {az}° -> {new_az}° (30° rule)")
                        if apply_fixes:
                            grammar["camera_azimuth_deg"] = new_az
            if prev_grammar.get("axis_side") and not grammar.get("axis_side"):
                repairs.append(f"Inherited 180° axis_side={prev_grammar['axis_side']}")
                if apply_fixes:
                    grammar["axis_side"] = prev_grammar["axis_side"]

    return {
        "ok": len(warnings) == 0,
        "repairs": repairs,
        "warnings": warnings,
        "prompt": prompt,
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
    try:
        parsed = json.loads(text, strict=False)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if m:
        parsed = json.loads(m.group(0), strict=False)
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("LLM audit response did not contain a valid JSON object")


def run_layer2_llm_audit(
    shot: dict[str, Any],
    *,
    index: int,
    total: int,
    prev_shot: dict[str, Any] | None = None,
    next_shot: dict[str, Any] | None = None,
    cast: list[dict[str, Any]] | None = None,
    brief: dict[str, Any] | None = None,
    strategic_treatment: dict[str, Any] | None = None,
    modelscope_client: Any = None,
    mode: str = "plan",
) -> dict[str, Any]:
    """Layer 2: Single-pass Storyline + Directing Technique LLM evaluator & optimizer."""
    current_prompt = get_shot_prompt(shot).strip()
    if not current_prompt or not modelscope_client or not getattr(modelscope_client, "is_configured", lambda: False)():
        return {
            "status": "PASS",
            "storyline_ok": True,
            "technique_ok": True,
            "issues": [],
            "fixes_applied": [],
            "note": "Deterministic checks only (LLM audit skipped).",
        }

    synopsis = str((strategic_treatment or {}).get("story_synopsis") or "").strip()
    beats = (strategic_treatment or {}).get("narrative_spine") or []
    beats_text = "\n".join(
        f"Beat {b.get('beat')} [{b.get('title')}]: {b.get('description')} | END_STATE: {json.dumps(b.get('end_state') or {}, ensure_ascii=False)}"
        for b in beats
    ) if beats else "(no beat breakdown)"

    cast_list = cast or []
    ref_names = [str(c.get("name") or c.get("id") or "") for c in cast_list if c.get("master") or c.get("images")]
    zero_ref_specs = [
        f"{c.get('name') or c.get('id')} ({str(c.get('description') or 'no desc')[:140]})"
        for c in cast_list
        if c.get("name") and not (c.get("master") or c.get("images"))
    ]
    style_profile = prompt_compiler.resolve_brief_style(brief)
    locked_dlg_lang = prompt_compiler.resolve_dialogue_language(brief, shots=[shot])

    prev_summary = ""
    if prev_shot:
        prev_p = get_shot_prompt(prev_shot)
        prev_summary = (
            f"PREVIOUS SHOT ({prev_shot.get('title', 'Prev')} | {prev_shot.get('duration_s', '?')}s):\n"
            f"Intent: {prev_shot.get('intent', '')}\n"
            f"Tail: {prev_p[-650:]}"
        )
    next_summary = ""
    if next_shot:
        next_summary = (
            f"NEXT SHOT ({next_shot.get('title', 'Next')} | {next_shot.get('duration_s', '?')}s):\n"
            f"Intent: {next_shot.get('intent', '')}"
        )

    skills = ", ".join(shot.get("directing_skills") or []) or "standard cinematic coverage"
    brief_text = str((brief or {}).get("text") or (brief or {}).get("script") or "")[:1200]
    workflow = _resolved_workflow(shot)

    split_rule = (
        "Only set status='NEEDS_SPLIT' when a single segment genuinely crams 3+ distinct sequential actions or "
        "complex multi-person prop handoffs that risk hand-melting or identity collapse; do NOT split normal "
        "single-action or calm dialogue beats. When NEEDS_SPLIT truly applies, provide 2-3 motivated sub-shots "
        "in 'split_suggestions' (Approach -> Macro Contact Insert -> Reaction, each 4.0-6.0s). "
        if mode == "plan" and workflow != "fl2v"
        else "Do NOT split into multiple shots; if action density is overloaded, simplify it in-place into one clean physical vector and note if a manual split is recommended. "
    )

    audit_prompt = (
        "You are an elite Film Continuity Supervisor and AI Directing Coach auditing a MiniMax-H3 / PIKA H3 video prompt BEFORE GPU rendering.\n"
        f"STAGE MODE: {mode.upper()} | SHOT {index} OF {total} | WORKFLOW: {workflow.upper()} | DURATION: {shot.get('duration_s', 5.0)}s\n"
        f"LOCKED VISUAL MEDIUM & STYLE BIBLE ({style_profile['medium'].upper()}): {style_profile['canonical_style']}\n"
        f"LOCKED SPOKEN DIALOGUE LANGUAGE: {locked_dlg_lang} (NEVER translate dialogue into another language!)\n\n"
        + (f"STORY SYNOPSIS:\n{synopsis}\n\n" if synopsis else "")
        + (f"NARRATIVE BEATS:\n{beats_text}\n\n" if beats else "")
        + (f"USER BRIEF CONSTRAINTS:\n{brief_text}\n\n" if brief_text else "")
        + "CAST REFERENCE STATUS:\n"
        + f"  - WITH reference image (must use <Subject N> / 'matches reference image'): {', '.join(ref_names) or 'none'}\n"
        + f"  - ZERO-REFERENCE CHARACTER BIBLES (repeat invariant visual/wardrobe tokens consistently): {'; '.join(zero_ref_specs) or 'none'}\n\n"
        + f"ACTIVE DIRECTING SKILLS: {skills}\n\n"
        + (f"{prev_summary}\n\n" if prev_summary else "")
        + (f"{next_summary}\n\n" if next_summary else "")
        + f"CURRENT SHOT ({shot.get('title', f'Shot {index}')}):\n"
        + f"Intent: {shot.get('intent', '')}\n"
        + f"Camera: {shot.get('camera', '')}\n"
        + f"Dialogue: {json.dumps(shot.get('dialogue') or [], ensure_ascii=False)}\n"
        + f"Prompt:\n{current_prompt}\n\n"
        "Audit BOTH dimensions in this single pass:\n"
        "A. STORYLINE & CAUSAL CONTINUITY:\n"
        "  1. Opening state matches previous shot's ending state (location, time/lighting, held props, wet/dry wardrobe, open/closed doors).\n"
        "  2. Executes the assigned story beat accurately and respects explicit brief constraints (NEVER translate scripted dialogue lines into a different language; keep <d>[Language] strictly inside detailed_description, NEVER inside overall_soundscape).\n"
        "  3. Cast face/wardrobe/voiceover/style anchors remain identical across shots matching the LOCKED VISUAL MEDIUM & STYLE BIBLE (for animated/anime projects, strictly strip live-action cameras, 35mm/Kodak film stocks, or mismatched anime studios; for live-action projects, no anime/cartoon drift; no voice-actor swaps).\n"
        "B. DIRECTOR'S TECHNIQUE & RENDERABILITY:\n"
        "  4. Action density: avoid cramming complex multi-step hand/prop actions into one take. Keep stationary/kneeling/close-up shots stationary — NEVER invent random walking/running parallax when the shot is static, orbital, crane, or close-up! " + split_rule + "\n"
        "  5. Camera & spatial blocking: same-location cuts declare explicit angular delta or 180-degree axis side; if 2+ subjects share the frame, <Subject 1> and <Subject 2> have distinct screen-left/screen-right anchors. Preserve intentional orbit, tracking, crane, and empty cutaway framing.\n"
        "  6. Diffusion hygiene: positive descriptions only (describe what IS visible), contact-point cues instead of finger anatomy, pure diegetic overall_soundscape (zero spoken <d> dialogue and zero 'music' tokens) and non_diegetic_music: N/A.\n"
        "  7. Micro-expression craft (when facial emotion is shown): present micro-expressions ONLY in close-up / medium close-up (or wide push-in toward the face); write ONE 4-part beat (baseline -> trigger -> reaction -> settle) using body part x action x direction x magnitude x speed x timing and mouth corners/lips + gaze/eyebrows + facial state; auto-fix vague shorthand ('she smirks') and competing per-part commands across eyebrows/eyes/nose/jaw/lips; if a single shot crams >2-3 expression beats, set NEEDS_SPLIT (in plan mode) or simplify to 1 beat (in shoot mode).\n"
        "  8. Preserve intentional stylistic and atmospheric texture AND ALWAYS preserve the H3 section headers (`integrated_multimodal_description:` or `detailed_description:` + `overall_soundscape:` + `non_diegetic_music:`) in `corrected_prompt`.\n\n"
        "Respond strictly with valid JSON (no markdown):\n"
        "{\n"
        '  "status": "PASS" | "AUTO_FIXED" | "NEEDS_SPLIT" | "WARN",\n'
        '  "storyline_ok": true | false,\n'
        '  "technique_ok": true | false,\n'
        '  "issues": ["concise issue description"],\n'
        '  "fixes_applied": ["concise fix description"],\n'
        '  "corrected_prompt": "<full rewritten prompt preserving H3 structure & [Shot N] timecodes if AUTO_FIXED, else empty string>",\n'
        '  "dialogue_after_fix": null,\n'
        '  "in_place_simplified_prompt": "<optional simplified prompt if NEEDS_SPLIT in shoot mode>",\n'
        '  "split_suggestions": [{"title": "...", "duration_s": 4.5, "camera": "...", "intent": "...", "prompt": "..."}],\n'
        '  "note": "<one concise studio sentence summarizing readiness>"\n'
        "}"
    )

    try:
        answer, _ = modelscope_client.chat_with_polling(
            [{"role": "user", "content": audit_prompt}],
            thinking=False,
        )
        verdict = _extract_json_dict(answer)
    except Exception as exc:
        logger.warning(f"Layer 2 pre-shoot audit failed-open on shot {index}: {exc}")
        return {
            "status": "PASS",
            "storyline_ok": True,
            "technique_ok": True,
            "issues": [],
            "fixes_applied": [],
            "note": f"LLM audit bypassed (fail-open): {str(exc)[:100]}",
        }

    status = str(verdict.get("status") or "PASS").upper()
    if status not in ("PASS", "AUTO_FIXED", "NEEDS_SPLIT", "WARN"):
        status = "PASS"

    return {
        "status": status,
        "storyline_ok": bool(verdict.get("storyline_ok", True)),
        "technique_ok": bool(verdict.get("technique_ok", True)),
        "issues": [str(x) for x in (verdict.get("issues") or []) if str(x).strip()],
        "fixes_applied": [str(x) for x in (verdict.get("fixes_applied") or []) if str(x).strip()],
        "corrected_prompt": str(verdict.get("corrected_prompt") or "").strip(),
        "dialogue_after_fix": verdict.get("dialogue_after_fix"),
        "in_place_simplified_prompt": str(verdict.get("in_place_simplified_prompt") or "").strip(),
        "split_suggestions": verdict.get("split_suggestions") if isinstance(verdict.get("split_suggestions"), list) else [],
        "note": str(verdict.get("note") or "").strip(),
    }


def _build_audit_record(
    *,
    mode: str,
    l1: dict[str, Any],
    l2: dict[str, Any],
    audit_hash: str,
) -> dict[str, Any]:
    status = str(l2.get("status") or "PASS").upper()
    issues = list(l2.get("issues") or []) + list(l1.get("warnings") or [])
    fixes = list(l2.get("fixes_applied") or []) + list(l1.get("repairs") or [])

    if status == "PASS" and l1.get("warnings"):
        status = "WARN"
    elif status == "PASS" and l1.get("repairs"):
        status = "AUTO_FIXED"

    ok = status in ("PASS", "AUTO_FIXED") and bool(l1.get("ok", True))
    note = l2.get("note") or (
        "; ".join(issues[:2]) if issues else
        ("; ".join(fixes[:2]) if fixes else "Storyline and directing checks passed.")
    )

    record: dict[str, Any] = {
        "status": status,
        "ok": ok,
        "mode": mode,
        "storyline_ok": bool(l2.get("storyline_ok", True)),
        "technique_ok": bool(l2.get("technique_ok", True)) and bool(l1.get("ok", True)),
        "issues": issues,
        "fixes_applied": fixes,
        "note": note,
        "audit_hash": audit_hash,
        "stale": False,
        "audited_at": round(time.time(), 3),
    }
    if l2.get("split_suggestions"):
        record["split_suggestions"] = l2["split_suggestions"]
    return record


def _preserve_h3_headers(corrected: str, original: str) -> str:
    """Prevents an LLM rewrite from accidentally dropping H3 section headers (which would trigger legacy raw-format re-expansion)."""
    c = (corrected or "").strip()
    if not c:
        return c
    if "integrated_multimodal_description:" in c or "detailed_description:" in c:
        return c
    if "detailed_description:" in original or "integrated_multimodal_description:" in original:
        return f"detailed_description:\n{c}\n\noverall_soundscape:\nNatural ambient room tone and diegetic foley.\n\nnon_diegetic_music:\nN/A"
    return c


def _summarize_sequence_health(shots: list[dict[str, Any]]) -> dict[str, Any]:
    """Computes sequence-level directing health (shot-size diversity, movement variety, empty cutaways, single dialogue language)."""
    sizes = [str((s.get("grammar_meta") or {}).get("shot_size") or "") for s in shots]
    moves = [str((s.get("grammar_meta") or {}).get("movement") or "") for s in shots]
    empty_count = sum(1 for s in shots if str((s.get("grammar_meta") or {}).get("scene_type") or "") == "cutaway_transition" and not (s.get("cast") or []))
    cu_count = sum(1 for sz in sizes if sz in ("CU", "ECU"))
    cu_ratio = round(cu_count / len(shots), 2) if shots else 0.0
    dlg_langs: set[str] = set()
    for s in shots:
        for d in (s.get("dialogue") or []):
            ln = str(d.get("line") or "").strip() if isinstance(d, dict) else ""
            if ln:
                dlg_langs.add(prompt_compiler.detect_text_language(ln))
    return {
        "has_empty_shot": empty_count > 0,
        "empty_count": empty_count,
        "has_orbit": "orbit" in moves,
        "has_tracking": "tracking" in moves,
        "has_crane_or_wide": ("crane" in moves or "ELS_LS" in sizes or "FS" in sizes),
        "cu_ratio": cu_ratio,
        "dialogue_languages": sorted(dlg_langs),
        "single_dialogue_language": len(dlg_langs) <= 1,
    }


def _apply_plan_split(
    shot: dict[str, Any],
    suggestions: list[dict[str, Any]],
) -> list[dict[str, Any]] | None:
    valid = [s for s in suggestions if isinstance(s, dict) and str(s.get("prompt") or "").strip()]
    if len(valid) < 2 or len(valid) > 3:
        return None
    orig_dur = float(shot.get("duration_s") or 5.0)
    raw_durs = [max(4.0, min(10.0, float(s.get("duration_s") or (orig_dur / len(valid))))) for s in valid]
    out: list[dict[str, Any]] = []
    for idx, sub in enumerate(valid):
        clone = copy.deepcopy(shot)
        clone["title"] = str(sub.get("title") or f"{shot.get('title', 'Shot')} (Cut {idx + 1})")
        if sub.get("intent"):
            clone["intent"] = str(sub["intent"])
        if sub.get("camera"):
            clone["camera"] = str(sub["camera"])
        clone["duration_s"] = round(raw_durs[idx], 2)
        if idx > 0:
            clone["dialogue"] = []
        set_shot_prompt(clone, str(sub["prompt"]).strip())
        out.append(clone)
    return out


def _reconcile_split_durations(
    shots: list[dict[str, Any]],
    *,
    target_duration_s: float,
    brief: dict[str, Any] | None = None,
) -> None:
    """Rebalance non-FL2V, non-audio-locked shot durations after a 3-Shot Chop split to preserve total runtime."""
    if not shots or target_duration_s <= 0:
        return
    has_song = bool((brief or {}).get("song"))
    fixed = 0.0
    flex: list[dict[str, Any]] = []
    for idx, s in enumerate(shots):
        is_fixed = _is_protected_packshot(s, index=idx, total=len(shots), brief=brief) or (
            has_song and bool(s.get("audio_slice"))
        )
        if is_fixed:
            fixed += float(s.get("duration_s") or 5.0)
        else:
            flex.append(s)
    if not flex:
        return
    flex_target = max(4.0 * len(flex), min(10.0 * len(flex), target_duration_s - fixed))
    raw_sum = sum(max(4.0, min(10.0, float(s.get("duration_s") or 5.0))) for s in flex) or (5.0 * len(flex))
    for s in flex:
        scaled = (max(4.0, min(10.0, float(s.get("duration_s") or 5.0))) / raw_sum) * flex_target
        s["duration_s"] = round(max(4.0, min(10.0, scaled)), 2)

    for _ in range(max(4, len(flex) * 2)):
        drift = round(flex_target - sum(float(s["duration_s"]) for s in flex), 2)
        if abs(drift) < 0.01:
            break
        cands = [
            s for s in flex
            if ((10.0 - float(s["duration_s"]) >= 0.01) if drift > 0 else (float(s["duration_s"]) - 4.0 >= 0.01))
        ]
        if not cands:
            break
        share = drift / len(cands)
        progressed = False
        for s in cands:
            cur = float(s["duration_s"])
            room = (10.0 - cur) if drift > 0 else (cur - 4.0)
            step = min(room, abs(share))
            if step < 0.01 and abs(drift) >= 0.01:
                step = min(room, abs(drift))
            adj = round(step * (1 if drift > 0 else -1), 2)
            if abs(adj) >= 0.01:
                s["duration_s"] = round(max(4.0, min(10.0, cur + adj)), 2)
                drift = round(flex_target - sum(float(x["duration_s"]) for x in flex), 2)
                progressed = True
            if abs(drift) < 0.01:
                break
        if not progressed:
            break


def audit_plan_sequence(
    plan: dict[str, Any],
    *,
    brief: dict[str, Any] | None = None,
    cast: list[dict[str, Any]] | None = None,
    strategic_treatment: dict[str, Any] | None = None,
    modelscope_client: Any = None,
    on_status: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Strategy-agnostic end-of-_task_plan Storyline + Directing sequence audit.

    Allowed to auto-optimize prompts in-place AND split overloaded shots (3-Shot Chop)
    before outline/cue-sheet/replace_plan lock in.
    """
    shots = plan.get("shots") or []
    if not shots:
        return {"checked": 0, "auto_fixed": 0, "split": 0, "warnings": 0}

    cast_list = cast if cast is not None else (plan.get("cast") or [])
    effective_brief = dict(brief or {})
    if not str(effective_brief.get("style") or "").strip():
        plan_look = str(((plan.get("style") or {}).get("look") if isinstance(plan.get("style"), dict) else "") or "").strip()
        if plan_look:
            effective_brief["style"] = plan_look
    scene_state: dict[str, dict[str, Any]] = {}
    new_shots: list[dict[str, Any]] = []
    stats = {"checked": len(shots), "auto_fixed": 0, "split": 0, "warnings": 0}
    has_song = bool(effective_brief.get("song"))
    orig_total_dur = sum(float(s.get("duration_s") or 5.0) for s in shots)
    target_dur = float(effective_brief.get("duration_s") or orig_total_dur or 30.0)

    for idx, shot in enumerate(shots):
        prev_shot = new_shots[-1] if new_shots else None
        next_shot = shots[idx + 1] if idx + 1 < len(shots) else None
        if on_status:
            on_status(f"Pre-shoot audit {idx + 1}/{len(shots)}: {shot.get('title', 'Shot')}")

        is_packshot = _is_protected_packshot(shot, index=idx, total=len(shots), brief=effective_brief)

        l2 = run_layer2_llm_audit(
            shot,
            index=idx + 1,
            total=len(shots),
            prev_shot=prev_shot,
            next_shot=next_shot,
            cast=cast_list,
            brief=effective_brief,
            strategic_treatment=strategic_treatment,
            modelscope_client=modelscope_client,
            mode="plan",
        )

        # Allow 3-Shot Chop split at plan time (never on FL2V packshot or MV song-locked slices)
        split_done = False
        if (
            l2.get("status") == "NEEDS_SPLIT"
            and not is_packshot
            and not (has_song and shot.get("audio_slice"))
        ):
            chopped = _apply_plan_split(shot, l2.get("split_suggestions") or [])
            if chopped:
                split_done = True
                stats["split"] += 1
                for sub_shot in chopped:
                    sub_prev = new_shots[-1] if new_shots else None
                    l1_sub = run_layer1_deterministic(
                        sub_shot,
                        prev_shot=sub_prev,
                        cast=cast_list,
                        brief=effective_brief,
                        scene_state=scene_state,
                        apply_fixes=True,
                    )
                    h_sub = compute_audit_hash(sub_shot, prev_shot=sub_prev, cast=cast_list, brief=effective_brief)
                    sub_l2 = {
                        "status": "AUTO_FIXED",
                        "storyline_ok": l2.get("storyline_ok", True),
                        "technique_ok": True,
                        "issues": [],
                        "fixes_applied": ["Split dense action via 3-Shot Chop during planning"],
                        "note": f"Split into {len(chopped)} motivated cuts for safer rendering.",
                    }
                    sub_shot["last_audit_hash"] = h_sub
                    sub_shot["prompt_audit"] = _build_audit_record(
                        mode="plan", l1=l1_sub, l2=sub_l2, audit_hash=h_sub
                    )
                    new_shots.append(sub_shot)

        if split_done:
            continue

        if l2.get("status") == "AUTO_FIXED":
            corrected = _preserve_h3_headers(l2.get("corrected_prompt") or "", get_shot_prompt(shot))
            if corrected and len(corrected) > 80 and corrected != get_shot_prompt(shot):
                set_shot_prompt(shot, corrected)
                if isinstance(l2.get("dialogue_after_fix"), list):
                    shot["dialogue"] = l2["dialogue_after_fix"]
                stats["auto_fixed"] += 1

        l1 = run_layer1_deterministic(
            shot,
            prev_shot=prev_shot,
            cast=cast_list,
            brief=effective_brief,
            scene_state=scene_state,
            apply_fixes=True,
        )
        if not l1["ok"] or l2.get("status") in ("WARN", "NEEDS_SPLIT"):
            stats["warnings"] += 1
        elif l1["repairs"] and l2.get("status") == "PASS":
            stats["auto_fixed"] += 1

        h = compute_audit_hash(shot, prev_shot=prev_shot, cast=cast_list, brief=effective_brief)
        shot["last_audit_hash"] = h
        shot["prompt_audit"] = _build_audit_record(mode="plan", l1=l1, l2=l2, audit_hash=h)
        new_shots.append(shot)

    if stats["split"] > 0:
        _reconcile_split_durations(new_shots, target_duration_s=target_dur, brief=effective_brief)
        finalize_plan_hashes(new_shots, brief=effective_brief, cast=cast_list)

    stats["sequence_health"] = _summarize_sequence_health(new_shots)
    plan["shots"] = new_shots
    plan["pre_shoot_audit_report"] = stats
    return stats


def finalize_plan_hashes(
    shots: list[dict[str, Any]],
    *,
    brief: dict[str, Any] | None = None,
    cast: list[dict[str, Any]] | None = None,
) -> None:
    """Re-run Layer 1 after plan formatting/style-locking and stamp final last_audit_hash."""
    scene_state: dict[str, dict[str, Any]] = {}
    for idx, shot in enumerate(shots):
        prev_shot = shots[idx - 1] if idx > 0 else None
        l1 = run_layer1_deterministic(
            shot,
            prev_shot=prev_shot,
            cast=cast,
            brief=brief,
            scene_state=scene_state,
            apply_fixes=True,
        )
        h = compute_audit_hash(shot, prev_shot=prev_shot, cast=cast, brief=brief)
        shot["last_audit_hash"] = h
        existing = shot.get("prompt_audit")
        if isinstance(existing, dict):
            existing["audit_hash"] = h
            existing["stale"] = False
            if l1["repairs"]:
                existing["fixes_applied"] = list(dict.fromkeys([*(existing.get("fixes_applied") or []), *l1["repairs"]]))
            if l1["warnings"]:
                existing["issues"] = list(dict.fromkeys([*(existing.get("issues") or []), *l1["warnings"]]))
                existing["ok"] = False
                existing["technique_ok"] = False
                if existing.get("status") == "PASS":
                    existing["status"] = "WARN"
        else:
            shot["prompt_audit"] = _build_audit_record(
                mode="plan",
                l1=l1,
                l2={"status": "PASS", "storyline_ok": True, "technique_ok": True, "issues": [], "fixes_applied": []},
                audit_hash=h,
            )


def audit_shot_pre_shoot(
    shot: dict[str, Any],
    *,
    index: int,
    total: int,
    prev_shot: dict[str, Any] | None = None,
    next_shot: dict[str, Any] | None = None,
    cast: list[dict[str, Any]] | None = None,
    brief: dict[str, Any] | None = None,
    strategic_treatment: dict[str, Any] | None = None,
    modelscope_client: Any = None,
) -> dict[str, Any]:
    """Entry-of-_task_shoot gate: hash-cached Layer 2 + always-on Layer 1.

    Never mutates timeline length (no silent 3-shot split) and respects
    locked / skip_llm_audit user overrides.
    """
    dirty, current_hash = is_shot_dirty(shot, prev_shot=prev_shot, cast=cast, brief=brief)
    respect_override = bool(shot.get("locked") or shot.get("skip_llm_audit"))
    prompt_updated = False
    used_llm = False

    if not dirty:
        l2 = dict(shot.get("prompt_audit") or {
            "status": "PASS",
            "storyline_ok": True,
            "technique_ok": True,
            "issues": [],
            "fixes_applied": [],
            "note": "Prompt unchanged since last audit (cache hit).",
        })
    elif respect_override:
        l2 = {
            "status": "PASS",
            "storyline_ok": True,
            "technique_ok": True,
            "issues": [],
            "fixes_applied": [],
            "note": "LLM rewrite skipped (shot locked or skip_llm_audit enabled); Layer 1 hygiene applied.",
        }
    else:
        used_llm = bool(modelscope_client and getattr(modelscope_client, "is_configured", lambda: False)())
        l2 = run_layer2_llm_audit(
            shot,
            index=index,
            total=total,
            prev_shot=prev_shot,
            next_shot=next_shot,
            cast=cast,
            brief=brief,
            strategic_treatment=strategic_treatment,
            modelscope_client=modelscope_client,
            mode="shoot",
        )
        if l2.get("status") == "AUTO_FIXED":
            corrected = _preserve_h3_headers(l2.get("corrected_prompt") or "", get_shot_prompt(shot))
            if corrected and len(corrected) > 80 and corrected != get_shot_prompt(shot):
                set_shot_prompt(shot, corrected)
                if isinstance(l2.get("dialogue_after_fix"), list):
                    shot["dialogue"] = l2["dialogue_after_fix"]
                prompt_updated = True
        elif l2.get("status") == "NEEDS_SPLIT":
            # Never mutate timeline length silently during _task_shoot; simplify in-place if safe or warn
            simplified = _preserve_h3_headers(l2.get("in_place_simplified_prompt") or "", get_shot_prompt(shot))
            if simplified and len(simplified) > 80 and simplified != get_shot_prompt(shot):
                set_shot_prompt(shot, simplified)
                prompt_updated = True

    # Layer 1 always runs before ComfyUI dispatch (non-destructively on locked or skip_llm_audit shots)
    l1 = run_layer1_deterministic(
        shot,
        prev_shot=prev_shot,
        cast=cast,
        brief=brief,
        apply_fixes=not respect_override,
    )
    if l1["repairs"] and not respect_override:
        prompt_updated = True

    final_hash = compute_audit_hash(shot, prev_shot=prev_shot, cast=cast, brief=brief)
    audit_record = _build_audit_record(mode="shoot", l1=l1, l2=l2, audit_hash=final_hash)

    return {
        "dirty": dirty,
        "used_llm": used_llm,
        "prompt_updated": prompt_updated,
        "compiled_prompt": l1["prompt"],
        "audit_hash": final_hash,
        "prompt_audit": audit_record,
        "layer1": l1,
    }
