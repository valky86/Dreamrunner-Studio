# Dreamrunner Intent Interpretation & Adaptive Strategic Classification Engine
# Formulates a high-level Creative Treatment & Narrative Spine
# adaptively transformed from the closest benchmark film/script discovered via online search.
from __future__ import annotations

import json
import logging
import re
from typing import Any

from .config import config

logger = logging.getLogger("intent_classifier")

INTENT_ARCHETYPES = {
    "tech_wearable_commercial": {
        "name": "High-Precision Tech & Wearables Commercial (Sleek / Flow / Human Presence)",
        "narrative_strategy": "screen_overload_to_handsfree_flow",
        "rule": (
            "Screen Overload to Hands-Free Flow Arc: In our screen-fixated world, the product (e.g. Smart-Glass, smartwatch, audio) "
            "liberates human vision and movement. In story shots, the protagonist WEARS and INTERACTS with the sleek device "
            "(adjusting frame, tapping temple, eyes looking up, hands free in pockets, moving with fluid confidence through the city). "
            "Pillow shots must be modern and technological (glass facades, city reflections, metro motion, dusk light trails). "
            "The final shot is the pristine macro Hero Packshot on clean modern materials."
        )
    },
    "brand_lifestyle_ad": {
        "name": "Brand Lifestyle Commercial (Atmospheric Journey / Human Emotion)",
        "narrative_strategy": "80_20_vibe_first_hero_reveal",
        "rule": (
            "Atmospheric Journey to Brand Payoff: Sells human emotion, lifestyle sanctuary, or personal freedom first, "
            "connecting the human transformation to the brand in the final hero reveal."
        )
    },
    "packaged_consumable_ad": {
        "name": "Packaged Food / Beverage / Fragrance Commercial (Sensory Craft)",
        "narrative_strategy": "sensory_ritual_to_hero_packshot",
        "rule": (
            "Sensory Ritual to Hero Packshot: Story shots focus on raw ingredients, aroma, liquid clarity, tactile pouring, "
            "and human savoring (steam, leaves, droplets, mindful sip). Printed brand packaging with intricate typography is "
            "reserved for the final clamped Hero Packshot to guarantee zero diffusion distortion."
        )
    },
    "feature_demo_ad": {
        "name": "Feature / Practical Product Demonstration",
        "narrative_strategy": "problem_solution_arc",
        "rule": (
            "Problem-Agitation-Solution Arc: Establish a relatable daily dilemma or task friction, followed by "
            "an isolated, macro physical contact demonstration, resolving into the transformative lifestyle outcome."
        )
    },
    "narrative_fiction": {
        "name": "Narrative Dramatic Short Film",
        "narrative_strategy": "character_conflict_journey",
        "rule": (
            "Character-driven storytelling governed by clear motivation, dramatic stakes, 180° axis continuity, "
            "and subtle micro-expressions, using 90° pure side profiles and faux-candid voyeuristic framing."
        )
    },
    "poetic_music_video": {
        "name": "Poetic Music Video (MV) / Lyrical Odyssey",
        "narrative_strategy": "lyric_thematic_journey",
        "rule": (
            "Consecutive Verse Continuity: Group consecutive lyric lines into unified scenes and metaphorical arcs. "
            "Avoid literal word-for-word karaoke jumps; align cuts dynamically to musical bars and downbeats."
        )
    },
    "artisanal_documentary": {
        "name": "Artisanal Craft & Nature Documentary",
        "narrative_strategy": "contemplative_everyday_journey",
        "rule": (
            "Observational Realism: Procedural workflows, authentic tools, raw materials, natural daylight, "
            "and Yasujirō Ozu-style low-angle tatami pillow shots conveying stillness and passage of time."
        )
    },
    "cinematic_trailer": {
        "name": "Cinematic Teaser Trailer",
        "narrative_strategy": "tension_release_arc",
        "rule": (
            "Atmospheric hook, accelerating montage, high-contrast juxtaposition between quiet mystery and dynamic movement."
        )
    }
}


def detect_product_category(text: str, cast: list[dict[str, Any]]) -> str:
    """Detects whether the product is a wearable tech item, consumable packaging, mobility, or general."""
    t_lower = text.lower()
    for c in cast:
        t_lower += " " + str(c.get("name", "")).lower() + " " + str(c.get("role", "")).lower()

    # Consumables check
    consumable_words = [
        "tea", "coffee", "wine", "drink", "beverage", "pouch", "bottle", "perfume", "fragrance", "skin", "cream",
        "food", "snack", "organic", "craft", "茶", "咖啡", "酒", "饮料", "香水", "护肤", "食品", "茶叶", "陶艺"
    ]
    if any(re.search(r"\b" + re.escape(w) + r"\b", t_lower) if w.isascii() else w in t_lower for w in consumable_words):
        return "packaged_consumable"

    # Wearable tech check (using regex word boundaries to avoid substrings like 'ar' in 'character')
    wearable_words = [
        "smart-glass", "smart glass", "smartglass", "smart-watch", "smart watch", "smartwatch",
        "wearable", "glasses", "headphone", "headphones", "earphone", "earphones", "smartwatch",
        "gadget", "device", "hud", "眼镜", "智能", "穿戴", "手表", "耳机", "数码", "科技"
    ]
    if any(re.search(r"\b" + re.escape(w) + r"\b", t_lower) if w.isascii() else w in t_lower for w in wearable_words) or re.search(r"\b(smart|glasses|tech|technology|hud|wearable|gadget|ar|vr)\b", t_lower):
        return "wearable_tech"

    mobility_words = [
        "car", "auto", "vehicle", "bike", "motorcycle", "drive", "camera", "drone", "tool", "车", "汽车", "单车", "相机", "无人机", "驾驶"
    ]
    if any(re.search(r"\b" + re.escape(w) + r"\b", t_lower) if w.isascii() else w in t_lower for w in mobility_words):
        return "mobility_hardware"

    return "general_lifestyle"


def heuristic_fallback_treatment(
    brief: dict[str, Any],
    cast: list[dict[str, Any]],
    cinematic_benchmark: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Generates a reliable heuristic treatment adaptively tailored from the benchmark when LLM is offline."""
    kind = str(brief.get("kind", "")).lower()
    text = str(brief.get("text", "")).lower()
    prod_cat = detect_product_category(text, cast)

    bm_data = (cinematic_benchmark or {}).get("benchmark", {})
    bm_film = bm_data.get("benchmark_film", "Cinematic Reference Film")
    bm_actor = bm_data.get("famous_actor_reference", "Iconic cinematic lead")
    bm_voice = bm_data.get("voice_actor_reference", "Scarlett Johansson in Her (warm, intimate, breathy conversational vocal fry with gentle presence)")
    bm_scene = bm_data.get("scene_staging_reference", "Modern minimalist architectural environment")
    bm_wardrobe = bm_data.get("locked_wardrobe", "Tailored minimalist cinematic attire")
    bm_lighting = bm_data.get("lighting", "High-key natural daylight with directional rim accents")
    bm_palette = bm_data.get("palette_and_lut", "Kodak 2383 cinematic LUT")
    bm_grammar = bm_data.get("directorial_grammar", "90° pure side profile close-ups, slow creep-in push")
    bm_archetype = bm_data.get("character_archetype", "Natural, contemplative protagonist")
    bm_motifs = bm_data.get("pillow_shot_motifs", [])

    is_ad = (
        "ad" in kind
        or "commercial" in kind
        or (
            kind not in ("trailer", "story", "music_video")
            and (
                bool(re.search(r"\b(?:ad|ads|commercial|spot|brand\s+film|product\s+film)\b", text))
                or any(kw in text for kw in ["广告", "品牌片", "产品片"])
            )
        )
    )

    if prod_cat == "wearable_tech":
        archetype_key = "tech_wearable_commercial"
        concept_title = "Eyes Up: Hands-Free Presence"
        core_theme = "Look up. Live ahead."
        narrative_spine = [
            {
                "beat": 1,
                "title": "World Setup & Inciting Overload",
                "description": "Dusk in the bustling city. Pedestrians look down at glowing phone screens, distracted. Our protagonist stands at the transit threshold, eyes weary, phone glowing harshly in palm.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] We spend our days staring down at five-inch screens...</d> while lips remain completely closed.",
                "overlay_text": "LOOK DOWN.",
                "soundscape": "Cacophony of city traffic, sirens, overlapping smartphone notification pings and vibration buzzes."
            },
            {
                "beat": 2,
                "title": "The Catalyst & Tactile Activation",
                "description": "90-degree pure side profile close-up. She pockets the phone into her trench coat, lifts the sleek Smart-Glass, and gently taps the titanium temple frame. Immediate posture lift.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] ...and we forget to look at the world right in front of us.</d> while lips remain completely closed.",
                "overlay_text": "TAP TO CONNECT.",
                "soundscape": "A crisp, tactile mechanical click, followed by a resonant whoosh as street clamor dissolves into spatial clarity."
            },
            {
                "beat": 3,
                "title": "The Kinetic Flow",
                "description": "Smooth lateral tracking follow shot through the illuminated crosswalk. Hands resting comfortably in coat pockets; upright posture, effortless stride past distracted crowds.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] Hands free. Sight clear. Navigation ambient.</d> while lips remain completely closed.",
                "overlay_text": "HANDS FREE.",
                "soundscape": "Expansive, warm ambient strings rise, accompanied by crisp rhythmic footsteps on clean pavement."
            },
            {
                "beat": 4,
                "title": "Thematic Atmospheric Breathing (Pillow Shot)",
                "description": "Diegetic modern cutaway: geometric glass skyscraper facade reflecting dusk twilight, an elevated metro train streaking across the frame with streams of light. Zero human face.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] What if you could just... look up?</d> while lips remain completely closed.",
                "overlay_text": "LOOK UP.",
                "soundscape": "Gentle evening wind breeze, distant train glide, serene city resonance."
            },
            {
                "beat": 5,
                "title": "Emotional Transformation & Human Payoff",
                "description": "Reaching an open rooftop terrace overlooking the twilight skyline. Genuine peaceful smile as she gazes across the city lights, completely present in the moment.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] It's time to live in the moment.</d> while lips remain completely closed.",
                "overlay_text": "LIVE IN THE NOW.",
                "soundscape": "Warm, resonant prepared piano chord resolves with quiet triumph."
            },
            {
                "beat": 6,
                "title": "Hero Packshot Anchor",
                "description": "Pristine macro hero showcase of the Smart-Glass resting on dark architectural slate, titanium hinges catching crisp rim light, clean brand statement anchored.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] Smart-Glass. Live ahead.</d> while lips remain completely closed.",
                "overlay_text": "SMART-GLASS. LIVE AHEAD.",
                "soundscape": "Pristine acoustic chime, deep sub-bass anchor, clean silence.",
                "template": "fl2v",
                "workflow": "video_pika_h3_flex_fl2va.json",
                "duration_s": 5.0,
                "is_fl2v": True
            }
        ]
        motifs = bm_motifs or [
            "Geometric glass skyscraper facade reflecting drifting dusk clouds and ambient city glow",
            "Raindrops sliding across an elevated metro train window with blurred city light streaks",
            "Overhead perspective of clean crosswalk lines and wet asphalt reflecting twilight neon"
        ]
    elif prod_cat == "packaged_consumable":
        archetype_key = "brand_lifestyle_ad"
        concept_title = "Sanctuary in a Cup (静水流深)"
        core_theme = "In the heart of everyday noise, an unhurried sensory tea ritual restores inner stillness."
        narrative_spine = [
            {
                "beat": 1,
                "title": "Threshold Stillness & Domestic Arrival",
                "description": "Late afternoon sunlit wooden tea room. The protagonist returns home, unburdens their shoulders, kicks off shoes, and takes a slow restorative breath away from digital noise.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] The world outside never slows down.</d> while lips remain completely closed.",
                "overlay_text": "PAUSE.",
                "soundscape": "Muffled street noise outside, soft click of wooden door sliding shut, gentle exhalation."
            },
            {
                "beat": 2,
                "title": "The Sensory Water & Leaves Preparation",
                "description": "Tactile sensory ritual (0% packaging on screen): boiling mountain spring water poured into a handcrafted gaiwan; dark tea leaves slowly unfurling in amber liquid.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] But here, time waits for you.</d> while lips remain completely closed.",
                "overlay_text": "THE RITUAL.",
                "soundscape": "Gentle bubbling water boil, bamboo scoop rustle, rich tea leaves sizzling in hot ceramic gaiwan."
            },
            {
                "beat": 3,
                "title": "Thematic Atmospheric Cutaway (Pillow Shot)",
                "description": "Yasujirō Ozu-style pillow shot: curling white steam rising against sunlit rice paper screen; garden leaves trembling under gentle afternoon rain. No human face, no packaging.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] Listen to the silence.</d> while lips remain completely closed.",
                "overlay_text": "STILLNESS.",
                "soundscape": "Soft steam hiss, single water drop landing in stone garden basin outside, room resonance."
            },
            {
                "beat": 4,
                "title": "The Savoring Sip & Emotional Release",
                "description": "90-degree pure side profile close-up. Both hands cradling the warm ceramic cup. Brings it to lips; brow unknots, jaw softens, and a private relaxed smile emerges upon sipping.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] One breath. True clarity.</d> while lips remain completely closed.",
                "overlay_text": "SIP THE CALM.",
                "soundscape": "Soft porcelain cup resting on wood, gentle inhalation, warm ambient room tone."
            },
            {
                "beat": 5,
                "title": "Hero Brand Packshot Anchor",
                "description": "The authentic tea product pouch appears for the first and only time on a dark walnut pedestal beside the steaming cup, gold calligraphy catching directional window light.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] Crafted for stillness. Distilled for you.</d> while lips remain completely closed.",
                "overlay_text": "HERITAGE TEA. PURE CALM.",
                "soundscape": "Warm resonant low chord, lingering silence.",
                "template": "fl2v",
                "workflow": "video_pika_h3_flex_fl2va.json",
                "duration_s": 5.0,
                "is_fl2v": True
            }
        ]
        motifs = bm_motifs or [
            "Ceramic teapot on low wooden table with gentle rising steam against paper screen",
            "Raindrops falling on dark green tea garden leaves",
            "Sunlight moving across wooden floorboards"
        ]
    else:
        archetype_key = (
            "brand_lifestyle_ad" if is_ad
            else ("cinematic_trailer" if kind == "trailer"
            else ("poetic_music_video" if kind == "music_video"
            else "narrative_fiction"))
        )
        concept_title = "Moments of Presence"
        core_theme = "Moving from daily friction into effortless clarity and connection."
        narrative_spine = [
            {
                "beat": 1,
                "title": "World Setup & Inciting Overload",
                "description": "Protagonist immersed in everyday routine and noise, yearning for space and clarity.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] Every day begins in the rush...</d> while lips remain completely closed.",
                "overlay_text": "THE NOISE.",
                "soundscape": "Ambient urban noise, muffled voices, footsteps."
            },
            {
                "beat": 2,
                "title": "Catalyst & Motivated Interaction",
                "description": "A deliberate pause; stepping into motion with renewed focus and purpose.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] ...until you choose where to look.</d> while lips remain completely closed.",
                "overlay_text": "THE CHOICE.",
                "soundscape": "Tactile interaction foley, breath, room resonance."
            },
            {
                "beat": 3,
                "title": "The Kinetic Flow",
                "description": "Moving through space with fluid confidence and harmony with the environment.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] Moving forward without distraction.</d> while lips remain completely closed.",
                "overlay_text": "THE FLOW.",
                "soundscape": "Rhythmic strides, wind breeze, warm musical swell."
            },
            {
                "beat": 4,
                "title": "Thematic Atmospheric Cutaway (Pillow Shot)",
                "description": "Atmospheric environmental cutaway giving visual breathing room. Zero faces in frame.",
                "voiceover": "",
                "overlay_text": "BREATHE.",
                "soundscape": "Pure environmental room tone, wind, light shifts."
            },
            {
                "beat": 5,
                "title": "Emotional Climax & Human Payoff",
                "description": "Full human connection, genuine relief, smile and open horizon.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] Live the moment.</d> while lips remain completely closed.",
                "overlay_text": "LIVE AHEAD.",
                "soundscape": "Warm musical resolution, silence."
            }
        ]
        if is_ad:
            narrative_spine.append({
                "beat": 6,
                "title": "Hero Packshot Anchor",
                "description": "Pristine macro showcase of the product settling on textured slate under directional rim light.",
                "voiceover": f"<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] Designed for life.</d> while lips remain completely closed.",
                "overlay_text": "DESIGNED FOR LIFE.",
                "soundscape": "Deep sub-bass chime, quiet clean room tone.",
                "template": "fl2v",
                "workflow": "video_pika_h3_flex_fl2va.json",
                "duration_s": 5.0,
                "is_fl2v": True
            })
        motifs = bm_motifs or ["Atmospheric light shifting across modern surfaces"]

    archetype_info = INTENT_ARCHETYPES.get(archetype_key, INTENT_ARCHETYPES["brand_lifestyle_ad"])
    role_matrix: dict[str, Any] = {}

    for c in cast:
        cid = c.get("id") or c.get("name") or "cast_item"
        crole = str(c.get("role", "")).lower()
        cname = str(c.get("name", "")).lower()

        if any(term in crole or term in cname for term in ["product", "item", "demo", "pack", "pouch", "bottle", "box", "glass", "glasses", "device", "watch"]):
            if prod_cat == "wearable_tech":
                role_matrix[cid] = {
                    "name": c.get("name", "Product"),
                    "ontological_role": "wearable_hero_anchor",
                    "allowed_shots": ["all_shots_via_side_framing", "final_packshot_only"],
                    "forbidden_shots": ["frontal_extreme_closeups_with_tiny_hud_text"],
                    "directive": (
                        f"{c.get('name')} is a sleek wearable tech product. In story shots, the protagonist WEARS it with pride "
                        "(framed in 90° pure side profile or over-the-shoulder to preserve facial geometry). "
                        "The final shot is an isolated macro Hero Packshot showcasing its premium build."
                    )
                }
            else:
                role_matrix[cid] = {
                    "name": c.get("name", "Product"),
                    "ontological_role": "hero_packshot_anchor",
                    "allowed_shots": ["final_packshot_only"],
                    "forbidden_shots": ["story_shots_1_through_n_minus_1"],
                    "directive": (
                        f"Printed packaging item. Story shots focus on raw sensory ingredients; "
                        "the physical packaging is reserved for the final closing Hero Packshot."
                    )
                }
        else:
            role_matrix[cid] = {
                "name": c.get("name", "Character"),
                "ontological_role": "emotional_protagonist",
                "allowed_shots": ["all_story_shots"],
                "forbidden_shots": ["final_packshot_only"] if is_ad else [],
                "directive": "Human protagonist driving the emotional and physical story arc.",
                "character_archetype_text": bm_archetype,
                "famous_actor_reference": bm_actor,
                "voice_actor_reference": bm_voice,
                "scene_staging_reference": bm_scene,
                "locked_wardrobe": bm_wardrobe
            }

    return {
        "intent_archetype": archetype_key,
        "archetype_name": archetype_info["name"],
        "narrative_strategy": archetype_info["narrative_strategy"],
        "product_category": prod_cat,
        "creative_concept": {
            "title": concept_title,
            "core_theme": core_theme,
            "logline": f"A cohesive 30-second production: {core_theme}",
            "adapted_from_benchmark": bm_film
        },
        "narrative_spine": narrative_spine,
        "core_rule": archetype_info["rule"],
        "role_allocation_matrix": role_matrix,
        "benchmark_pillars": {
            "benchmark_film": bm_film,
            "famous_actor_reference": bm_actor,
            "voice_actor_reference": bm_voice,
            "scene_staging_reference": bm_scene,
            "locked_wardrobe": bm_wardrobe,
            "lighting": bm_lighting,
            "palette_and_lut": bm_palette,
            "directorial_grammar": bm_grammar
        },
        "sensory_visual_motifs": motifs,
        "diffusion_risk_mitigation": [
            "Use 90° pure side profile and over-the-shoulder framing for wearable items to avoid facial/hand distortion",
            "Quarantine complex micro-typography, HUD graphics, and packaging logos strictly to the final clamped Hero Packshot",
            "Anchor unreferenced characters in prompt text to the benchmark character archetype (do not generate synthetic Cast photos)",
            "Ensure every cut directly advances the 5-to-6 beat Narrative Spine"
        ]
    }


class IntentClassifier:
    """Interprets raw user intentions and performs Adaptive Directorial Transformation."""

    @classmethod
    def classify_and_treat(
        cls,
        brief: dict[str, Any],
        cast: list[dict[str, Any]],
        modelscope_client: Any,
        music_info: dict[str, Any] | None = None,
        real_world_context: dict[str, Any] | None = None,
        cinematic_benchmark: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Runs Pass 1 cognitive ideation: adaptively builds Concept, Narrative Spine, VO, and Role Matrix."""
        from .prompt_compiler import prompt_compiler

        user_text = (brief.get("text") or "").strip()
        script_text = (brief.get("script") or "").strip()
        combined_text = user_text or script_text
        kind = brief.get("kind", "short_film")
        style_tags = [str(t).strip() for t in (brief.get("style_tags") or []) if str(t).strip()]
        raw_style = str(brief.get("style") or "").strip()
        style_profile = prompt_compiler.resolve_brief_style(brief)
        dur_cfg = prompt_compiler.resolve_duration_settings(brief, music_info=music_info)
        is_commercial = kind in ("ad", "commercial") or (
            kind not in ("trailer", "story", "music_video")
            and bool(re.search(r"\b(?:ad|ads|commercial|spot|brand\s+film|product\s+film)\b", combined_text.lower()))
        )
        prod_cat = detect_product_category(combined_text, cast) if is_commercial else "none"

        # If benchmark was not pre-fetched, discover it online now
        if not cinematic_benchmark or not cinematic_benchmark.get("grounded"):
            try:
                from .web_search import search_cinematic_benchmark
                cinematic_benchmark = search_cinematic_benchmark(
                    idea_text=combined_text,
                    kind=kind,
                    product_category=prod_cat,
                    modelscope_client=modelscope_client,
                    style_tags=style_tags,
                    style=raw_style,
                )
            except Exception as bm_err:
                logger.warning(f"Benchmark search failed in classifier: {bm_err}")

        fallback = heuristic_fallback_treatment(brief, cast, cinematic_benchmark)

        if not modelscope_client or not modelscope_client.is_configured():
            logger.info("ModelScope client unconfigured; using adaptive heuristic intent classification.")
            return fallback

        cast_summary = [
            {
                "id": c.get("id"),
                "name": c.get("name"),
                "role": c.get("role"),
                "has_image": bool(c.get("master") or c.get("images"))
            }
            for c in cast
        ]

        bm_data = (cinematic_benchmark or {}).get("benchmark", {})
        bm_film = bm_data.get("benchmark_film", "Cinematic Reference Film")
        bm_voice = bm_data.get("voice_actor_reference", "Acclaimed voice actor")
        style_lut_line = (
            f"   - Visual Medium & Style: Strictly lock ALL beats to ONE unified {style_profile['canonical_style']} aesthetic (NO live-action Kodak film stock, NO photorealism, NO cross-anime studio drift).\n"
            if style_profile["is_animation"]
            else "   - Lighting & LUT: Practical lights, color temperature, and Kodak 2383/5247 grading from the benchmark.\n"
        )
        non_ad_rule = (
            ""
            if is_commercial
            else (
                "   - NON-COMMERCIAL NARRATIVE PROJECT (`kind` is short_film/animation/music_video): "
                "NEVER classify as `brand_lifestyle_ad`, `tech_wearable_commercial`, `packaged_consumable_ad`, or `mobility_hardware`, "
                "and NEVER invent FL2V Hero Packshot commercials! Choose `narrative_fiction` (or `poetic_music_video` for MVs) and `product_category`: `none`.\n"
            )
        )

        system_prompt = (
            "You are the Executive Creative Director of Dreamrunner, an award-winning cinematic AI studio.\n"
            "Your mission in Pass 1 is to deeply understand the user's intent and perform ADAPTIVE DIRECTORIAL TRANSFORMATION:\n"
            f"You have been provided with the closest benchmark work discovered via online search ({bm_film}).\n"
            "You must adaptively transform its narrative rhythm, visual style, character archetype, and emotional cadence "
            "to the user's specific concept, product, and duration.\n\n"
            "CRITICAL DIRECTING COMMANDMENTS:\n"
            "0. DREAMRUNNER'S FIRST RULE — TOTAL BENCHMARK REFERENCING:\n"
            "   All content, including characters, scenes, outfits, voices, lighting, style, camera shots... "
            "   everything needs to reference famous films/works matching the declared medium to improve consistency and final quality.\n"
            "   - Characters: Anchor to consistent character archetypes matching the declared visual medium.\n"
            "   - Scenes: Anchor spatial architecture and props to the benchmark work's staging.\n"
            "   - Outfits: Anchor wardrobe to the benchmark's locked wardrobe.\n"
            "   - Voices: Spoken voiceovers MUST reference a famous voice actor/actress outside <d> tags:\n"
            f"     '<Subject 1> with vocal timbre and delivery cadence reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[English] ...</d> while lips remain completely closed.'\n"
            f"{style_lut_line}"
            f"{non_ad_rule}"
            "   - Hero Packshot: ONLY for commercial productions (`kind: ad`), the final hero packshot strictly uses ComfyUI FL2V workflow (duration: 5.0s, boundary value clamping).\n"
            "1. COHESIVE NARRATIVE SPINE & ENERGY DIRECTOR PLUS PACING (DYNAMIC 4.0s-10.0s DOMAIN):\n"
            "   A video must NEVER be a random assortment of pretty clips, nor should all segments have a fixed, identical duration (NEVER output 5.0s for every beat)!\n"
            "   It MUST have a single, unified narrative thread and clear theme, with segment durations strictly following the rule of Energy Director Plus:\n"
            "   - Duration refers directly to dramatic energy (between 4.0s and 10.0s):\n"
            "     * Low-energy opening atmosphere, setup, and contemplative release: 6.0s to 8.5s (longer holds, wide cinematic framing).\n"
            "     * Medium-energy transitions, catalysts, and narrative turns: 5.0s to 6.5s.\n"
            "     * High-energy climax, peak sprint, pursuit, or dramatic breakthrough: 4.0s to 5.0s (rapid kinetic cutting).\n"
            "     * For commercial productions (`kind: ad`), the final Hero Packshot is locked to 5.0s (FL2V workflow).\n"
            "   - Every beat's 'duration_s' must be an arbitrary float between 4.0s and 10.0s, and their sum must equal the target duration ({target_dur_s:.1f}s).\n"
            "   - Beat Count Bounds:\n"
            "     * 15s - 30s productions: EXACTLY 4 to 6 narrative beats (e.g. for 30s: 6.2s, 5.5s, 4.7s, 4.1s, 4.0s, 5.5s).\n"
            "     * 45s productions: 6 to 8 narrative beats.\n"
            "     * 60s productions: 8 to 10 narrative beats.\n"
            "2. ELIMINATE THE 'SILENT PANTOMIME TRAP' WITH SPOKEN VOICEOVER & TYPOGRAPHY:\n"
            "   - Visuals alone without semantic anchors leave viewers confused about purpose.\n"
            "   - For each story beat, write a punchy, poetic spoken line in native MiniMax H3 voiceover format citing the famous voice actor outside <d>.\n"
            "   - For each story beat, define a 2-3 word on-screen kinetic subtitle tagline (e.g. 'LOOK DOWN.', 'LOOK UP.', 'LIVE AHEAD.').\n"
            "3. CATEGORY ADAPTATION:\n"
            "   - WEARABLE TECH (Smart-Glass, smartwatch, audio):\n"
            "     * Theme: Hands-free flow, elevated perception, eyes looking up from screens.\n"
            "     * The protagonist WEARS and INTERACTS with the device (framed via 90° pure side profile, temple tap, hands free in pockets).\n"
            "     * Atmospheric Pillow Shots MUST be sleek modern urban (glass skyscraper reflections, metro light streaks).\n"
            "     * Final shot is an isolated macro Hero Packshot on clean modern materials using FL2V workflow (duration: 5.0s).\n"
            "   - PACKAGED CONSUMABLES (Tea, coffee, wine, perfume):\n"
            "     * Theme: Sensory craft, aroma, liquid clarity, pouring ritual, domestic sanctuary.\n"
            "     * 80/20 Rule: Shots 1 to N-1 focus 100% on sensory liquid/steam/savoring (0% printed packaging).\n"
            "     * Packaging is strictly quarantined to the final clamped Hero Packshot using FL2V workflow (duration: 5.0s).\n"
            "4. CLEAN CAST GUARANTEE (NO SYNTHETIC PHOTOS IN CAST):\n"
            "   - For characters without user photos, anchor their appearance in text prompts to the benchmark character archetype "
            "     (e.g. 'aesthetic archetype reminiscent of Theodore in Her with soft introspective eyes...').\n"
            "   - NEVER generate or inject synthetic AI photos into Cast.\n\n"
            "Your response MUST be valid JSON with this exact schema:\n"
            "{\n"
            "  \"intent_archetype\": \"tech_wearable_commercial | brand_lifestyle_ad | packaged_consumable_ad | narrative_fiction | poetic_music_video\",\n"
            "  \"product_category\": \"wearable_tech | packaged_consumable | mobility_hardware | general_lifestyle\",\n"
            "  \"creative_concept\": {\n"
            "    \"title\": \"Memorable Title\",\n"
            "    \"core_theme\": \"Single powerful central message or slogan\",\n"
            "    \"logline\": \"One vivid sentence summarizing the human journey\",\n"
            "    \"adapted_from_benchmark\": \"Benchmark Film and why it was adapted\"\n"
            "  },\n"
            "  \"narrative_spine\": [\n"
            "    {\n"
            "      \"beat\": 1,\n"
            "      \"title\": \"World Context & Inciting Friction\",\n"
            "      \"description\": \"Detailed description of character and setup\",\n"
            "      \"voiceover\": \"<Subject 1> with vocal timbre and delivery cadence reminiscent of [Famous Voice Actor] (S1) says in an off-screen voiceover: <d>[English] Spoken line...</d> while lips remain completely closed.\",\n"
            "      \"overlay_text\": \"KINETIC TAGLINE\",\n"
            "      \"soundscape\": \"Concrete physical foley and room tone with acoustic contrast\",\n"
            "      \"workflow\": \"FL2V PIKA H3.json (for final hero packshot)\",\n"
            "      \"duration_s\": 6.5,\n"
            "      \"energy_level\": \"low | medium | high (duration between 4.0 and 10.0 reflecting energy)\",\n"
            "      \"is_fl2v\": true\n"
            "    }\n"
            "  ],\n"
            "  \"core_rule\": \"Directorial rules for pacing and camera grammar\",\n"
            "  \"role_allocation_matrix\": {\n"
            "    \"<cast_id>\": {\n"
            "      \"name\": \"Name\",\n"
            "      \"ontological_role\": \"wearable_hero_anchor | hero_packshot_anchor | emotional_protagonist\",\n"
            "      \"allowed_shots\": [\"all_story_shots_via_side_framing\" or \"final_packshot_only\"],\n"
            "      \"forbidden_shots\": [\"frontal_extreme_closeups_with_tiny_hud_text\"],\n"
            "      \"directive\": \"Specific framing rules\",\n"
            "      \"character_archetype_text\": \"Anchor appearance to benchmark archetype\"\n"
            "    }\n"
            "  },\n"
            "  \"sensory_visual_motifs\": [\"Genre-matched pillow shot motif 1\", \"Motif 2\"],\n"
            "  \"diffusion_risk_mitigation\": [\"Rules to prevent diffusion defects\"]\n"
            "}"
        )

        target_dur_s = dur_cfg["target_duration_s"]
        ref_summary = str((real_world_context or {}).get("references_visual_brief") or "")
        user_prompt = (
            f"Execute Pass 1 Adaptive Directorial Transformation for this project:\n"
            f"- Declared Format: {kind}\n"
            f"- Visual Medium & Style: {style_profile['canonical_style']}\n"
            f"- Style Tags: {', '.join(style_tags) or 'None'}\n"
            f"- Pacing Preference: {dur_cfg['pacing_label']} (target avg shot {dur_cfg['avg_shot_s']:.1f}s; shot window {dur_cfg['shot_min_s']:.1f}s-{dur_cfg['shot_max_s']:.1f}s)\n"
            f"- Target Total Duration: {target_dur_s:.1f} seconds\n"
            f"- User Brief / Text: {user_text}\n"
            + (f"- Script / Lyrics (preserve exact spoken lines): {script_text[:2000]}\n" if script_text else "")
            + f"- Product Category: {prod_cat}\n"
            + f"- Cast Members: {json.dumps(cast_summary, ensure_ascii=False)}\n"
            + (f"- Visual References Mood & Look: {ref_summary}\n" if ref_summary else "")
            + f"- Closest Benchmark Discovered Online: {json.dumps(bm_data, ensure_ascii=False)}\n"
            + f"- Real-World Grounded Facts: {json.dumps((real_world_context or {}).get('context_summary', ''), ensure_ascii=False)}\n"
        )

        try:
            client, key = modelscope_client.pool.acquire_client()
            vision_model = config.get("modelscope_model", "Qwen/Qwen3.8-Flash-Next")
            resp = client.chat.completions.create(
                model=vision_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.35,
                # story_synopsis（700-1000 词）+ 完整 treatment JSON 需要 4-6k tokens；
                # 2200 的旧上限会让 LLM 静默省略 synopsis（实测踩过）
                max_tokens=6000
            )
            raw_text = resp.choices[0].message.content or ""
            m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw_text)
            clean_json = m.group(1) if m else raw_text.strip()
            data = json.loads(clean_json)

            if data.get("intent_archetype") and data.get("narrative_spine"):
                logger.info(f"Successfully generated Adaptive Strategic Treatment: archetype={data.get('intent_archetype')}")
                # 长 JSON 输出实测两次都省略了 story_synopsis/end_state——这两个字段
                # 一律由专用小调用生成（26 秒出 934 词，稳定），不指望主 JSON 带。
                cls._attach_synopsis_and_states(data, brief, modelscope_client)
                return data

            logger.warning("Adaptive Strategic Treatment JSON lacked essential keys; using heuristic.")
            cls._attach_synopsis_and_states(fallback, brief, modelscope_client)
            return fallback
        except Exception as e:
            logger.warning(f"Pass 1 Intent Classification encountered error ({e}); using adaptive heuristic fallback.")
            cls._attach_synopsis_and_states(fallback, brief, modelscope_client)
            return fallback

    @classmethod
    def _attach_synopsis_and_states(
        cls,
        treatment: dict[str, Any],
        brief: dict[str, Any],
        modelscope_client: Any,
    ) -> None:
        """给 treatment 补齐 story_synopsis（700-1000 词）与每拍 end_state（就地修改）。

        为什么不在主 JSON 里要求：Pass 1 主调用输出 2-6k tokens 的完整 treatment，
        实测两次（2200/6000 两种 max_tokens）LLM 都静默省略新增的长字段；
        专用小调用 26 秒稳定产出 934 词，所以拆出来单独生成。
        """
        beats = treatment.get("narrative_spine") or []
        have_synopsis = bool(str(treatment.get("story_synopsis") or "").strip())
        have_states = bool(beats) and all(b.get("end_state") for b in beats)
        if have_synopsis and have_states:
            return

        beats_text = "\n".join(
            f"Beat {b.get('beat')} [{b.get('title')}]: {b.get('description')}" for b in beats)
        prompt = (
            "You are writing the story bible for a short film. Produce ONE JSON object with two keys.\n\n"
            f"USER BRIEF:\n{brief.get('text') or brief.get('script') or ''}\n\n"
            f"NARRATIVE BEATS:\n{beats_text or '(none given — invent beats that fit the brief)'}\n\n"
            'JSON SHAPE: {"story_synopsis": "<700-1000 word complete narrative in English>", '
            '"beats_end_states": [{"beat": 1, "location": "<exact place>", "time_of_day": "<e.g. night 23:40>", '
            '"character_position": "<where each present character physically is>", '
            '"props_in_hand": "<what each character holds, or none>", "emotion": "<dominant state>"}, ...]}\n\n'
            "SYNOPSIS MANDATORY DETAIL RULES:\n"
            "1. Every scene change states WHERE it takes place and the TIME OF DAY, and how the character physically travels from the previous location.\n"
            "2. Every character-prop interaction states the SPATIAL RELATION: which hand holds it, where the prop was before (table / bag / clipped to belt), where it goes afterwards.\n"
            "3. Props are tracked CONTINUOUSLY: every later scene mentions where each prop is, or explicitly that it was put down.\n"
            "4. Each scene states the character's emotional state at the start and end, and what caused the change.\n"
            "5. Spatial arrangements are explicit: who stands left/right/behind whom.\n"
            "END STATES: one entry per beat, describing the state AT THE END of that beat — these are the "
            "hand-off states each segment prompt will be verified against before rendering.\n"
            "Output ONLY the JSON object, no markdown."
        )
        try:
            answer, _reasoning = modelscope_client.chat_with_polling(
                [{"role": "user", "content": prompt}], thinking=False)
            text = answer.strip()
            if text.startswith("```"):
                lines = text.splitlines()
                lines = lines[1:] if lines and lines[0].startswith("```") else lines
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                text = "\n".join(lines).strip()
            data = json.loads(text)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"synopsis/end-state generation failed: {exc}")
            return

        synopsis = str(data.get("story_synopsis") or "").strip()
        states = data.get("beats_end_states") or []
        if len(synopsis.split()) < 400:
            logger.warning(f"synopsis fallback too short ({len(synopsis.split())} words); not attached")
            return
        treatment["story_synopsis"] = synopsis

        by_num = {}
        for b in beats:
            try:
                by_num[int(b.get("beat"))] = b
            except (TypeError, ValueError):
                continue
        for st in states:
            try:
                target = by_num.get(int(st.get("beat")))
            except (TypeError, ValueError):
                continue
            if target is None:
                continue
            end_state = {k: st.get(k) for k in ("location", "time_of_day",
                                               "character_position", "props_in_hand",
                                               "emotion") if st.get(k)}
            if end_state:
                target["end_state"] = end_state
        logger.info("story synopsis + per-beat end states attached via dedicated call")

    @classmethod
    def format_treatment_for_director(cls, treatment: dict[str, Any]) -> str:
        """Formats the Strategic Treatment into an unbreakable system directive for Pass 2 (plan_production)."""
        if not treatment:
            return ""

        archetype = treatment.get("intent_archetype", "brand_lifestyle_ad")
        concept = treatment.get("creative_concept", {})
        title = concept.get("title", "Cinematic Film")
        theme = concept.get("core_theme", "")
        logline = concept.get("logline", "")
        adapted_bm = concept.get("adapted_from_benchmark", "")
        spine = treatment.get("narrative_spine", [])
        role_matrix = treatment.get("role_allocation_matrix", {})
        sensory_motifs = treatment.get("sensory_visual_motifs", [])
        core_rule = treatment.get("core_rule", "")
        pillars = treatment.get("benchmark_pillars", {})

        bm_actor = pillars.get("famous_actor_reference") or "Iconic benchmark actor archetype"
        bm_voice = pillars.get("voice_actor_reference") or "Acclaimed voice actor reference"
        bm_scene = pillars.get("scene_staging_reference") or "Iconic scene staging and spatial layout"
        bm_wardrobe = pillars.get("locked_wardrobe") or "Tailored cinematic wardrobe"
        bm_lighting = pillars.get("lighting") or "Motivated cinematic lighting and directional shadow falloff"
        bm_palette = pillars.get("palette_and_lut") or "Kodak 2383 cinematic LUT"
        bm_grammar = pillars.get("directorial_grammar") or "90° pure side profile close-up, slow creep-in push"

        spine_lines = []
        for beat in spine:
            b_num = beat.get("beat", "")
            b_title = beat.get("title", "")
            b_desc = beat.get("description", "")
            b_vo = beat.get("voiceover", "")
            b_tag = beat.get("overlay_text", "")
            b_wf = beat.get("workflow", "")
            end_state = beat.get("end_state") or {}
            vo_str = f"\n    * Spoken VO (outside <d> timbre): {b_vo}" if b_vo else ""
            tag_str = f"\n    * Subtitle Tagline: \"{b_tag}\"" if b_tag else ""
            wf_str = f"\n    * Workflow Override: {b_wf} (duration: 5.0s, boundary clamped)" if b_wf else ""
            if end_state:
                es_parts = [f"{kk}: {vv}" for kk, vv in end_state.items() if vv]
                es_str = "\n    * END STATE (segments of this beat MUST end exactly here): " + "; ".join(es_parts)
            else:
                es_str = ""
            spine_lines.append(f"  * Beat {b_num} [{b_title}]: {b_desc}{vo_str}{tag_str}{wf_str}{es_str}")

        matrix_lines = []
        for cid, info in role_matrix.items():
            name = info.get("name", cid)
            role_type = info.get("ontological_role", "actor")
            allowed = ", ".join(info.get("allowed_shots", []))
            forbidden = ", ".join(info.get("forbidden_shots", []))
            directive = info.get("directive", "")
            arch_desc = info.get("character_archetype_text", "")
            actor_ref = info.get("famous_actor_reference", "")
            voice_ref = info.get("voice_actor_reference", "")
            scene_ref = info.get("scene_staging_reference", "")
            wardrobe_ref = info.get("locked_wardrobe", "")
            arch_str = f"\n    - CHARACTER ARCHETYPE: {arch_desc}" if arch_desc else ""
            actor_str = f"\n    - FAMOUS ACTOR REFERENCE: {actor_ref}" if actor_ref else ""
            voice_str = f"\n    - FAMOUS VOICE ACTOR REFERENCE: {voice_ref}" if voice_ref else ""
            scene_str = f"\n    - SCENE STAGING REFERENCE: {scene_ref}" if scene_ref else ""
            wardrobe_str = f"\n    - LOCKED WARDROBE: {wardrobe_ref}" if wardrobe_ref else ""
            matrix_lines.append(
                f"  * '{name}' (ID: '{cid}', Role: [{role_type.upper()}]):\n"
                f"    - ALLOWED FRAMING: {allowed}\n"
                f"    - FORBIDDEN: {forbidden or 'None'}\n"
                f"    - DIRECTIVE: {directive}{arch_str}{actor_str}{voice_str}{scene_str}{wardrobe_str}"
            )

        motifs_str = "\n".join(f"  - {m}" for m in sensory_motifs)

        return (
            f"================================================================================\n"
            f"MANDATORY STRATEGIC INTENT CONTRACT & ADAPTIVE NARRATIVE SPINE (PASS 1 DIRECTIVE)\n"
            f"You MUST rigorously obey this Strategic Treatment! It overrides generic defaults:\n"
            f"================================================================================\n"
            f"• PROJECT TITLE: {title}\n"
            f"• CORE THEME & SLOGAN: {theme}\n"
            f"• NARRATIVE LOGLINE: {logline}\n"
            f"• ADAPTED BENCHMARK WORK: {adapted_bm}\n"
            f"• INTENT ARCHETYPE: {archetype.upper()}\n\n"
            f"• DREAMRUNNER'S FIRST RULE — TOTAL BENCHMARK FILM REFERENCING (MANDATORY):\n"
            f"All content (characters, scenes, outfits, voices, lighting, style, camera shots)\n"
            f"MUST borrow directly from the benchmark film ({adapted_bm}) to maximize consistency and quality:\n"
            f"  1. CHARACTER ARCHETYPE: {bm_actor}\n"
            f"  2. SCENE STAGING & BLUEPRINT: {bm_scene}\n"
            f"  3. LOCKED WARDROBE: {bm_wardrobe}\n"
            f"  4. FAMOUS VOICE ACTOR: {bm_voice}\n"
            f"     * Voiceover prompts MUST declare timbre outside <d>: '<Subject 1> with vocal timbre reminiscent of {bm_voice} (S1) says in an off-screen voiceover: <d>[Language] ...</d> while lips remain completely closed.'\n"
            f"  5. PRACTICAL LIGHTING SETUP: {bm_lighting}\n"
            f"  6. VISUAL STYLE & COLOR LUT: {bm_palette}\n"
            f"  7. CAMERA GRAMMAR & LENS PALETTE: {bm_grammar}\n\n"
            f"• COMMERCIAL ZERO-DISTORTION PACKSHOT RULE (MANDATORY FL2V WORKFLOW):\n"
            f"For commercial productions, the final hero packshot (Beat 6 or Shot N) MUST strictly use\n"
            f"workflows/FL2V PIKA H3.json with duration 5.0 seconds (Two-Point Boundary Value Clamping).\n\n"
            f"• MANDATORY NARRATIVE SPINE & SPOKEN VOICEOVER BEATS (EXECUTE SHOT-BY-SHOT):\n"
            f"Every single shot MUST causally link to this main thread. Do NOT create random clips!\n"
            f"Integrate the spoken voiceover inside prompts using native MiniMax H3 <d> syntax.\n"
            f"{chr(10).join(spine_lines) if spine_lines else '  - Sequential dramatic progression.'}\n\n"
            f"• COMPLETE STORY SYNOPSIS (THE SINGLE SOURCE OF TRUTH — 700-1000 words):\n"
            f"{treatment.get('story_synopsis') or '(not provided)'}\n"
            f"  RULE: Every segment prompt MUST depict exactly the scene described in the synopsis for\n"
            f"  that part of the story. Locations, time of day, which hand holds which prop, where props\n"
            f"  were before and go afterwards, who stands left/right/behind whom, and each character's\n"
            f"  emotional state MUST match the synopsis. A segment may NOT invent a location or prop\n"
            f"  interaction that the synopsis does not contain.\n\n"
            f"• CAST & PRODUCT ROLE ALLOCATION (NO SYNTHETIC PHOTOS IN CAST):\n"
            f"For unreferenced cast members, describe their appearance in prompt text using the character archetype.\n"
            f"{chr(10).join(matrix_lines) if matrix_lines else '  - Follow natural cast distribution.'}\n\n"
            f"• DIEGETIC ATMOSPHERIC PILLOW SHOTS (GENRE-SPECIFIC CUTAWAYS):\n"
            f"{motifs_str if motifs_str else '  - Atmospheric environmental poetry matching this world.'}\n\n"
            f"• DIRECTORIAL PACING & GRAMMAR RULE:\n"
            f"  {core_rule}\n"
            f"================================================================================\n"
        )
