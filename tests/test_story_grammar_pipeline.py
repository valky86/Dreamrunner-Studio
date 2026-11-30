"""Verification suite for the Story-Grammar + Hybrid Directing KB pipeline & MiniMax-H3 rules."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.comfyui_client import comfyui_client
from backend.director import Director
from backend.director_plus.directing_kb import get_kb, resolve_scene_cards
from backend.director_plus.story_grammar import (
    CameraAngle,
    CameraMove,
    SceneType,
    ShotDirective,
    ShotSize,
    StoryBeat,
    StoryScene,
    enforce_director_rules,
    expand_scene_to_directives,
    restyle_scene,
    run_story_grammar_plan,
    sanitize_visual_prompt,
)
from backend.store import ProductionStore


class _MockModelScopeClient:
    """Deterministic mock ModelScope client exercising Stage 1 and Stage 3 JSON contracts."""

    def is_configured(self) -> bool:
        return True

    def chat_with_polling(self, messages, **kwargs):
        system_txt = messages[0]["content"]
        if "Stage 1" in system_txt:
            return (
                json.dumps(
                    {
                        "title": "Rainy Cafe Farewell",
                        "logline": "Two old friends part ways over tea in a quiet rainy cafe.",
                        "visual_style": "Kodak 2383 naturalism, warm tungsten interior vs cool rain outside",
                        "spatial_blueprint": {
                            "left": "Rain-streaked cafe window",
                            "back": "Wooden espresso counter",
                            "right": "Dark oak doorframe",
                            "axis": "Camera remains south of the cafe table",
                        },
                        "scenes": [
                            {
                                "scene_id": "scene_1",
                                "title": "Cafe Dialogue",
                                "location": "Quiet corner booth by a rain-streaked window",
                                "lighting_mood": "Warm brass table lamp against cool blue twilight",
                                "scene_type": "dialogue",
                                "selected_cards": [
                                    "sp_dialogue_tension_break",
                                    "lo_practical_contrast",
                                    "cg_emotional_push_pull",
                                ],
                                "beats": [
                                    {
                                        "beat_id": "b1",
                                        "summary": "Maya and Leo sit silently across the wooden booth.",
                                        "subjects": ["c1", "c2"],
                                        "focus_subject": "c1",
                                        "emotion_level": 2,
                                        "suggested_duration_s": 5.0,
                                    },
                                    {
                                        "beat_id": "b2",
                                        "summary": "Maya asks quietly why he missed the train.",
                                        "subjects": ["c1", "c2"],
                                        "focus_subject": "c1",
                                        "emotion_level": 3,
                                        "dialogue_line": "Why did you miss the train?",
                                        "dialogue_speaker": "Maya",
                                        "needs_face_shot": True,
                                        "suggested_duration_s": 5.0,
                                    },
                                    {
                                        "beat_id": "b3",
                                        "summary": "Leo looks down and admits he stayed behind on purpose.",
                                        "subjects": ["c2"],
                                        "focus_subject": "c2",
                                        "emotion_level": 4,
                                        "tension_break": True,
                                        "dialogue_line": "I didn't miss it.",
                                        "dialogue_speaker": "Leo",
                                        "needs_face_shot": True,
                                        "suggested_duration_s": 5.5,
                                    },
                                    {
                                        "beat_id": "b4",
                                        "summary": "Maya places the brass key gently beside the porcelain saucer.",
                                        "subjects": ["c1"],
                                        "focus_subject": "c1",
                                        "emotion_level": 5,
                                        "is_hero_detail": True,
                                        "suggested_duration_s": 4.5,
                                    },
                                ],
                            },
                            {
                                "scene_id": "scene_2",
                                "title": "Rainy Window Cutaway",
                                "location": "Cafe window glass",
                                "lighting_mood": "Cool twilight rain",
                                "scene_type": "cutaway_transition",
                                "selected_cards": [
                                    "sp_cutaway_bridge",
                                    "lo_soft_natural_daylight",
                                ],
                                "beats": [
                                    {
                                        "beat_id": "b5",
                                        "summary": "Raindrops slide slowly down the neon-lit glass pane.",
                                        "subjects": [],
                                        "emotion_level": 2,
                                        "suggested_duration_s": 5.0,
                                    }
                                ],
                            },
                        ],
                    }
                ),
                "",
            )
        # Stage 3 mock: intentionally inject a leaked skill ID & negative noun to test firewall
        user_txt = messages[1]["content"]
        return (
            json.dumps(
                {
                    "shots": [
                        {
                            "shot_index": 0,
                            "title": "Booth Establishing",
                            "visual_description": "Maya and Leo sit across the booth in sp_dialogue_tension_break OTS framing, facial expression calm, no vehicle.",
                            "overall_soundscape": "Soft rain pattering on glass, quiet cafe room tone.",
                        },
                        {
                            "shot_index": 1,
                            "title": "Maya Speaks",
                            "visual_description": "Maya on left third looking toward Leo past a soft-focus dark coat shoulder.",
                            "overall_soundscape": "Quiet porcelain clink, rain murmur.",
                        },
                        {
                            "shot_index": 2,
                            "title": "Leo Confesses",
                            "visual_description": "Leo isolated cleanly in warm brass lamp light, quiet sorrow in his eyes.",
                            "overall_soundscape": "Heavy quiet room tone, distant rain.",
                        },
                        {
                            "shot_index": 3,
                            "title": "Brass Key Detail",
                            "visual_description": "Cuff sleeve lowers a brass key cleanly onto the wooden surface beside the saucer.",
                            "overall_soundscape": "Crisp metallic tap on wood.",
                        },
                        {
                            "shot_index": 4,
                            "title": "Rainy Glass",
                            "visual_description": "Raindrops trace vertical paths down the warm-lit glass; no human face in frame.",
                            "overall_soundscape": "Steady rainfall against windowpane.",
                        },
                    ]
                }
            ),
            "",
        )


def test_kb_and_conflict_resolution():
    kb = get_kb()
    assert len(kb.cards) == 25, f"Expected 25 cards, got {len(kb.cards)}"
    # Conflict test: sp_vlog_travel conflicts with cg_static_observational (Scene Pattern must win)
    sel = resolve_scene_cards(
        kb,
        ["sp_vlog_travel", "cg_static_observational", "lo_soft_natural_daylight"],
        has_hands_or_detail=True,
    )
    assert sel.scene_pattern == "sp_vlog_travel"
    assert sel.camera_grammar is None, "Conflicting camera_grammar should be dropped"
    assert "h3_single_vector_motion" in sel.h3_translation
    assert "h3_contact_safe_microaction" in sel.h3_translation
    print("[PASS] KB loading & conflict resolution (25 cards)")


def test_minimax_h3_rules_and_face_restriction():
    kb = get_kb()
    # Build directives violating: face on FS/MS, shot size jump FS -> ECU, <4s & >10s durations, same azimuth
    s_fs = ShotDirective(
        shot_index=0,
        scene_id="s1",
        scene_type=SceneType.CHARACTER_INTRO,
        beat=StoryBeat(beat_id="b1", summary="Walks in", subjects=["c1"], focus_subject="c1", suggested_duration_s=4.0),
        shot_size=ShotSize.FS,
        camera_azimuth_deg=0,
        duration_s=4.0,
    )
    s_ms_talk = ShotDirective(
        shot_index=1,
        scene_id="s1",
        scene_type=SceneType.CHARACTER_INTRO,
        beat=StoryBeat(
            beat_id="b2",
            summary="Speaks line",
            subjects=["c1"],
            focus_subject="c1",
            dialogue_line="Hello there.",
            needs_face_shot=True,
            suggested_duration_s=10.0,
        ),
        shot_size=ShotSize.MS,
        camera_azimuth_deg=5,
        duration_s=10.0,
    )
    s_ecu_excess_1 = ShotDirective(
        shot_index=2,
        scene_id="s1",
        scene_type=SceneType.CHARACTER_INTRO,
        beat=StoryBeat(beat_id="b3", summary="Detail", subjects=["c1"], focus_subject="c1", emotion_level=2),
        shot_size=ShotSize.ECU,
        camera_azimuth_deg=5,
        duration_s=5.0,
    )

    enforced = enforce_director_rules(
        [s_fs, s_ms_talk, s_ecu_excess_1],
        kb=kb,
        cast_has_image={"c1": True},
    )

    # Rule 1: Face shots ONLY in CU or ECU
    assert enforced[0].allow_face_shot is False and enforced[0].shot_size == ShotSize.FS
    assert enforced[1].shot_size in (ShotSize.CU, ShotSize.ECU), "Dialogue/face beat must upgrade to CU/ECU"
    assert enforced[1].allow_face_shot is True

    # Rule 2: Excess/low-emotion ECU downgraded to CU
    assert enforced[2].shot_size == ShotSize.CU

    # Rule 3: 30-degree azimuth shift enforced
    diff = abs(enforced[1].camera_azimuth_deg - enforced[0].camera_azimuth_deg) % 360
    assert min(diff, 360 - diff) >= 30

    # Rule 4: Duration bounds [4.0, 10.0] and R2V routing for ref character
    for d in enforced:
        assert 4.0 <= d.duration_s <= 10.0
        assert d.workflow == "R2V"

    # Rule 5: Prompt Leak Firewall & Micro-Expression Protection
    scrubbed = sanitize_visual_prompt(
        "sp_dialogue_civil OTS facial expression she smirks mouth corners turning up no human face in frame.",
        allow_face_shot=False,
    )
    assert "sp_dialogue_civil" not in scrubbed
    assert "OTS" not in scrubbed
    assert "no human face" not in scrubbed.lower()
    assert "facial expression" not in scrubbed.lower()
    assert "smirk" not in scrubbed.lower()
    assert "mouth corners" not in scrubbed.lower()

    # Rule 6: Tier 0 Core Law contains MiniMax-H3 Micro-Expression Optimization rules
    law_txt = kb.core_law_text()
    assert all(tok in law_txt for tok in ("baseline", "trigger", "reaction", "settle"))
    assert "body part x action x direction x magnitude x speed x timing" in law_txt
    assert "mouth corners and lips + gaze and eyebrows + facial state" in law_txt
    print("[PASS] MiniMax-H3 face restriction (CU/ECU only), 4s-10s bounds, 30-deg rule, and Leak Firewall")


def test_comfyui_duration_parameter_workflows():
    # Verify duration_s (seconds, NOT frames) is injected into PrimitiveFloat across all workflow slots
    for tpl, ref1, ref2, end1, dur in [
        ("workflows/video_pika_h3_flex_t2v.json", None, None, None, 6.2),
        ("workflows/video_pika_h3_flex_ref2va.json", "c1.png", "c2.png", None, 7.5),
        ("workflows/video_pika_h3_flex_fl2va.json", "c1.png", None, None, 5.4),
        ("workflows/video_pika_h3_flex_fl2va.json", "p1.png", None, "p2.png", 5.0),
    ]:
        wf = comfyui_client._build_workflow(
            prompt="Cinematic shot",
            duration_s=dur,
            ref_image_name=ref1,
            ref_image_name_2=ref2,
            end_image_name=end1,
            template_name=tpl,
        )
        floats = [n["inputs"]["value"] for n in wf.values() if n.get("class_type") == "PrimitiveFloat"]
        assert floats, f"Expected PrimitiveFloat duration node in {tpl}"
        assert all(abs(v - max(4.0, min(10.0, dur))) < 1e-6 for v in floats), f"Wrong duration in {tpl}: {floats}"
        # Confirm MiniMaxH3 length input remains linked to math expression (list), not overwritten with raw frames int
        for n in wf.values():
            if n.get("class_type") in ("MiniMaxH3ImageToVideo", "MiniMaxH3ReferenceToVideo"):
                assert isinstance(n["inputs"]["length"], list), f"length in {tpl} must stay linked to duration expression"

    # Verify I2V without end_image detached stale Node 147 last_frame
    wf_i2v = comfyui_client._build_workflow(
        prompt="Test I2V", duration_s=5.0, ref_image_name="start.png", template_name="i2v"
    )
    assert "147" not in wf_i2v, "Stale last_frame Node 147 should be detached when end_image_name is None"
    print("[PASS] ComfyUI workflows use duration_s (PrimitiveFloat, not raw frames) across T2V/R2V/I2V/FL2V")


def test_end_to_end_pipeline_and_store():
    cast = [
        {"id": "c1", "name": "Maya", "role": "lead", "master": "media/maya.png"},
        {"id": "c2", "name": "Leo", "role": "supporting", "master": "media/leo.png"},
    ]
    brief = {
        "kind": "short_film",
        "title": "Rainy Cafe Farewell",
        "text": "Maya and Leo say goodbye in a rainy cafe.",
        "duration_s": 25.0,
        "style": "Kodak 2383 naturalism",
    }

    plan = run_story_grammar_plan(
        brief=brief,
        cast=cast,
        modelscope_client=_MockModelScopeClient(),
    )
    shots = plan["shots"]
    assert len(shots) == 5
    total = sum(s["duration_s"] for s in shots)
    assert abs(total - 25.0) <= 0.25, f"Total duration mismatch: {total}"

    for s in shots:
        assert 4.0 <= s["duration_s"] <= 10.0
        prompt = s["generation"]["settings"]["prompt"]
        assert "non_diegetic_music:\nN/A" in prompt
        assert "overall_soundscape:" in prompt
        assert "sp_dialogue_tension_break" not in prompt
        assert "no human face" not in prompt.lower()
        assert "no vehicle" not in prompt.lower()
        meta = s["grammar_meta"]
        if meta["shot_size"] in ("ELS_LS", "FS", "MS", "MCU"):
            assert meta["allow_face_shot"] is False
        else:
            if s["cast"]:
                assert meta["allow_face_shot"] is True

    # Shot 4 is cutaway_transition -> T2V with empty cast, positive-only, no human skin leak
    assert shots[4]["generation"]["template"] == "t2v"
    assert shots[4]["cast"] == []
    cutaway_prompt = shots[4]["generation"]["settings"]["prompt"]
    assert "no human face" not in cutaway_prompt.lower()
    assert "authentic human skin texture" not in cutaway_prompt.lower()

    # Verify ProductionStore persistence & schema compatibility
    with tempfile.TemporaryDirectory() as tmp:
        store = ProductionStore(Path(tmp))
        prod = store.create("Rainy Cafe Farewell", kind="short_film", plan_strategy="story_grammar")
        prod.apply([{"op": "replace_plan", "shots": shots}, {"op": "outline", "outline": plan["outline"]}], by="director")
        snap = prod.snapshot()
        assert len(snap["shots"]) == 5
        assert snap["brief"]["plan_strategy"] == "story_grammar"

    # Also verify commercial ad offline fallback produces 5.0s FL2V closing packshot
    ad_plan = run_story_grammar_plan(
        brief={"kind": "ad", "title": "Tea Spot", "text": "Artisan tea commercial", "duration_s": 20.0},
        cast=[{"id": "p1", "name": "Artisan Tea Box", "role": "product", "master": "media/tea.png"}],
        modelscope_client=None,
    )
    assert ad_plan["shots"][-1]["generation"]["template"] == "fl2v"
    assert ad_plan["shots"][-1]["duration_s"] == 5.0
    print("[PASS] End-to-end Story-Grammar pipeline + ProductionStore + Commercial FL2V packshot")


def test_edge_cases_audit_fixes():
    kb = get_kb()

    # 1. Negated noun preposition cleanup & framing_note sync on ECU downgrade
    cleaned = sanitize_visual_prompt(
        "An empty window with no people outside, and a watch with no dials.",
        allow_face_shot=False,
    )
    assert "with outside" not in cleaned.lower()
    assert "with ." not in cleaned.lower()
    assert "no people" not in cleaned.lower()
    assert "no dials" not in cleaned.lower()

    d_ecu = ShotDirective(
        shot_index=0,
        scene_id="s1",
        scene_type=SceneType.CHARACTER_INTRO,
        beat=StoryBeat(beat_id="b1", summary="Quiet glance", subjects=["c1"], emotion_level=2),
        shot_size=ShotSize.ECU,
        framing_note="Extreme macro close-up on eyes.",
        duration_s=5.0,
    )
    res_ecu = enforce_director_rules([d_ecu], kb=kb, cast_has_image={"c1": True})
    assert res_ecu[0].shot_size == ShotSize.CU
    assert "Extreme macro" not in res_ecu[0].framing_note

    # 2. Conditional 05_h3_translation attachment
    sel_cutaway = resolve_scene_cards(
        kb, ["sp_cutaway_bridge", "lo_soft_natural_daylight"], scene_type="cutaway_transition"
    )
    assert sel_cutaway.h3_translation == ["h3_single_vector_motion"]

    sel_prop = resolve_scene_cards(
        kb, ["sp_character_intro", "lo_soft_natural_daylight"],
        scene_type="character_intro", has_refs=True, beat_texts="Maya lifts a ceramic cup slowly"
    )
    assert "h3_workflow_routing_packshot" in sel_prop.h3_translation
    assert "h3_contact_safe_microaction" in sel_prop.h3_translation

    # 3. Multi-pass residual duration distribution & beat-count rebalancing (45s with 2 beats)
    rebal_plan = run_story_grammar_plan(
        brief={"kind": "short_film", "title": "Long Horizon", "text": "Solitary walk", "duration_s": 45.0},
        cast=[],
        modelscope_client=None,
    )
    rebal_total = sum(s["duration_s"] for s in rebal_plan["shots"])
    assert abs(rebal_total - 45.0) <= 0.1, f"Expected ~45.0s after rebalancing, got {rebal_total}"
    assert all(4.0 <= s["duration_s"] <= 10.0 for s in rebal_plan["shots"])

    # Fractional residual sum accuracy check (23.7s across 4 flex shots)
    flex4 = [
        ShotDirective(
            shot_index=i, scene_id="s1", scene_type=SceneType.CHARACTER_INTRO,
            beat=StoryBeat(beat_id=f"b{i}", summary="Walk", subjects=[], suggested_duration_s=5.0 + i * 0.5),
            shot_size=ShotSize.MS, duration_s=5.0 + i * 0.5,
        )
        for i in range(4)
    ]
    enforce_director_rules(flex4, kb=kb, target_duration_s=23.7)
    assert abs(sum(d.duration_s for d in flex4) - 23.7) <= 0.02

    # 4. restyle_scene non-final product_ad + adjacent scene boundary preservation
    prev_d = ShotDirective(
        shot_index=0, scene_id="scene_1", scene_type=SceneType.DIALOGUE,
        beat=StoryBeat(beat_id="p0", summary="Seated talk", subjects=["c1", "c2"], focus_subject="c1"),
        shot_size=ShotSize.CU, axis_side="scene_1_A_side", camera_azimuth_deg=30, duration_s=5.0,
    )
    mid_scene = StoryScene(
        scene_id="scene_2",
        title="Mid Product Scene",
        scene_type=SceneType.PRODUCT_AD,
        selected_cards=["sp_product_hero_ad", "lo_rim_backlight_hero"],
        beats=[
            StoryBeat(beat_id="m1", summary="Pour tea into cup", subjects=["c1"], focus_subject="c1", suggested_duration_s=5.0),
            StoryBeat(beat_id="m2", summary="Close on liquid", subjects=["c1"], focus_subject="c1", is_hero_detail=True, suggested_duration_s=5.0),
        ],
    )
    restyled = restyle_scene(
        mid_scene, ["sp_product_hero_ad", "lo_practical_contrast"],
        brief={"kind": "ad", "style": "Kodak 2383"},
        cast=[{"id": "c1", "name": "Maya", "role": "lead", "master": "media/maya.png"}],
        is_last_scene=False,
        prev_directive=prev_d,
    )
    assert len(restyled) == 2
    assert restyled[-1]["generation"]["template"] != "fl2v", "Non-final scene must not be forced into FL2V"

    # 5. _task_shoot T2V cutaway isolation when doc['cast'] contains a product photo
    from backend import media as _media
    from unittest.mock import patch

    with tempfile.TemporaryDirectory() as tmp:
        store = ProductionStore(Path(tmp))
        prod = store.create("Ad Cutaway Test", kind="ad", plan_strategy="story_grammar")
        img_file = prod.folder / "media" / "tea.png"
        img_file.parent.mkdir(parents=True, exist_ok=True)
        img_file.write_bytes(b"\x89PNG\r\n\x1a\n")
        fake_vid = prod.folder / "media" / "takes" / "fake.mp4"
        fake_vid.parent.mkdir(parents=True, exist_ok=True)
        fake_vid.write_bytes(b"mp4")

        prod.apply(
            [
                {"op": "add_cast", "fields": {"name": "Tea Pack", "role": "product", "master": "media/tea.png"}},
                {
                    "op": "replace_plan",
                    "shots": [
                        {
                            "title": "Rainy Rooftop Cutaway",
                            "section": "Scene 1",
                            "intent": "Ambient rain on tiles",
                            "camera": "medium framing",
                            "cast": [],
                            "duration_s": 6.4,
                            "grammar_meta": {"scene_type": "cutaway_transition", "workflow": "T2V"},
                            "generation": {
                                "template": "t2v",
                                "settings": {"prompt": "integrated_multimodal_description: Rain on ceramic roof tiles.\n\noverall_soundscape:\nRain patter.\n\nnon_diegetic_music:\nN/A"},
                            },
                        },
                        {
                            "title": "Hero Tea Packshot",
                            "section": "Scene 2",
                            "intent": "Closing hero reveal",
                            "camera": "close-up framing",
                            "cast": [],
                            "duration_s": 5.0,
                            "is_fl2v": True,
                            "grammar_meta": {"scene_type": "product_ad", "workflow": "FL2V"},
                            "generation": {
                                "template": "fl2v",
                                "settings": {"prompt": "integrated_multimodal_description: Tea pouch on stone plinth.\n\noverall_soundscape:\nStudio room tone.\n\nnon_diegetic_music:\nN/A"},
                            },
                        },
                    ],
                },
            ],
            by="director",
        )

        calls = []

        def _fake_render_shot(**kwargs):
            calls.append(kwargs)
            return {"path": str(fake_vid)}

        director = Director(store)
        with (
            patch.object(director, "_task_score", return_value=None),
            patch.object(comfyui_client, "render_shot", side_effect=_fake_render_shot),
            patch.object(_media, "probe", return_value={"duration_s": 6.4, "width": 1280, "height": 720, "fps": 24, "codec": "h264", "has_audio": True}),
            patch.object(_media, "poster", return_value=prod.folder / "cache" / "p.jpg"),
            patch.object(_media, "filmstrip", return_value=prod.folder / "cache" / "s.jpg"),
        ):
            director._task_shoot(prod.id, [])

        assert len(calls) == 2
        assert calls[0]["template_name"] == "workflows/video_pika_h3_flex_t2v.json"
        assert calls[0]["ref_image_path"] is None
        assert calls[0]["end_image_path"] is None
        assert abs(calls[0]["duration_s"] - 6.4) < 1e-6
        assert calls[1]["template_name"] == "workflows/video_pika_h3_flex_fl2va.json"
        assert calls[1]["ref_image_path"] is not None
        assert calls[1]["duration_s"] == 5.0

    print("[PASS] All 8 audit edge cases verified (T2V isolation, firewall, durations, restyle_scene)")


def test_anime_style_consistency_and_cast_extraction():
    from backend.intent_classifier import heuristic_fallback_treatment
    from backend.web_search import search_cinematic_benchmark

    anime_brief = {
        "kind": "short_film",
        "title": "Through the Ash",
        "style": "",
        "style_tags": ["Anime"],
        "duration_s": 25.0,
        "text": (
            "Format: 120-second anime short. In an ash-choked wasteland, REN (late 20s, ragged black mantle, scarred forearm) "
            "and SERA (early 20s, torn blue hood, ember satchel) cross ruined stone arches away from shadow hounds."
        ),
    }

    # 1. Word-boundary ad detection must not misfire on 'shadow' / 'head'
    fb = heuristic_fallback_treatment(anime_brief, cast=[])
    assert fb["intent_archetype"] == "narrative_fiction", f"Expected narrative_fiction, got {fb['intent_archetype']}"

    # 2. Benchmark search without LLM picks anime benchmark when style_tags=['Anime']
    bm = search_cinematic_benchmark(
        idea_text=anime_brief["text"],
        kind="short_film",
        modelscope_client=None,
        style_tags=["Anime"],
    )
    assert "anime" in (bm.get("category_key") or "").lower()
    assert "kodak" not in (bm["benchmark"].get("palette_and_lut") or "").lower()

    # 3. Story-Grammar Stage 1 -> Stage 3 with deliberate live-action leak tokens inside mock LLM output
    class _LeakyAnimeMockLLM:
        def is_configured(self):
            return True

        def chat_with_polling(self, messages, on_thinking=None):
            sys_p = messages[0]["content"]
            if "Stage 1" in sys_p:
                return json.dumps({
                    "title": "Through the Ash",
                    "logline": "Ren and Sera carry the last ember through ruined stone arches.",
                    "visual_style": "Dark fantasy 2D anime, Kodak 2383 35mm film grain",
                    "style_bible": {
                        "look": "Dark fantasy 2D Japanese anime cel shading",
                        "palette": "Charcoal ash grey with warm amber ember highlights",
                        "lighting": "Overcast slate light with crisp warm ember rim light",
                        "camera": "Adjacent shot-size cuts anchored on south axis",
                    },
                    "cast": [
                        {
                            "id": "c1",
                            "name": "Ren",
                            "role": "protagonist",
                            "description": "Lean 2D anime swordsman, short tousled black hair, ragged charcoal mantle, scarred right forearm",
                            "voice_description": "Low steady anime baritone",
                        },
                        {
                            "id": "c2",
                            "name": "Sera",
                            "role": "companion",
                            "description": "2D anime young woman, silver braid, worn indigo cloak, leather ember satchel",
                            "voice_description": "Clear restrained anime soprano",
                        },
                    ],
                    "spatial_blueprint": {
                        "left": "Cracked stone arch",
                        "back": "Ashen horizon",
                        "right": "Fallen basalt pillar",
                        "axis": "Camera stays on south side",
                    },
                    "scenes": [
                        {
                            "scene_id": "scene_1",
                            "title": "Ash Crossing",
                            "location": "Ashen stone viaduct",
                            "lighting_mood": "Muted overcast slate",
                            "scene_type": "character_intro",
                            "selected_cards": ["sp_character_intro", "lo_soft_natural_daylight"],
                            "beats": [
                                {"beat_id": "b1", "summary": "Ren walks beside Sera across cracked viaduct flagstones.", "subjects": ["c1", "c2"], "focus_subject": "c1", "emotion_level": 2, "suggested_duration_s": 7.0},
                                {"beat_id": "b2", "summary": "Sera shields the glowing ember satchel against grey wind.", "subjects": ["c2"], "focus_subject": "c2", "emotion_level": 3, "suggested_duration_s": 6.0},
                            ],
                        },
                        {
                            "scene_id": "scene_2",
                            "title": "Ember Stillness",
                            "location": "Ashen stone viaduct",
                            "lighting_mood": "Warm ember glow",
                            "scene_type": "cutaway_transition",
                            "selected_cards": ["sp_cutaway_bridge", "lo_practical_contrast"],
                            "beats": [
                                {"beat_id": "b3", "summary": "Drifting grey ash settles onto damp carved stone.", "subjects": [], "emotion_level": 2, "suggested_duration_s": 5.0},
                            ],
                        },
                        {
                            "scene_id": "scene_3",
                            "title": "Vow at the Arch",
                            "location": "Ruined stone arch",
                            "lighting_mood": "Ember rim light",
                            "scene_type": "dialogue",
                            "selected_cards": ["sp_dialogue_tension_break", "lo_practical_contrast"],
                            "beats": [
                                {"beat_id": "b4", "summary": "Ren nods silently toward the eastern horizon.", "subjects": ["c1"], "focus_subject": "c1", "emotion_level": 4, "needs_face_shot": True, "suggested_duration_s": 7.0},
                            ],
                        },
                    ],
                }), ""
            return json.dumps({
                "shots": [
                    {
                        "shot_index": 0,
                        "title": "Viaduct Crossing",
                        "visual_description": "Live-action, photorealistic 35mm film capture as Ren in ragged charcoal mantle walks beside Sera in worn indigo cloak across viaduct flagstones.",
                        "overall_soundscape": "Heavy wind gust over cracked stone and muffled boots.",
                    },
                    {
                        "shot_index": 1,
                        "title": "Shielding the Ember",
                        "visual_description": "Kodak 2383 capture of Sera steadying her leather ember satchel.",
                        "overall_soundscape": "Dry cloth rustle and faint crackling ember.",
                    },
                    {
                        "shot_index": 2,
                        "title": "Ash Pillow Shot",
                        "visual_description": "Drifting grey ash settles onto carved stone ledges under pale wind.",
                        "overall_soundscape": "Soft wind whistle across empty ruins.",
                    },
                    {
                        "shot_index": 3,
                        "title": "Silent Vow",
                        "visual_description": "Style lock: strictly photorealistic live-action physical film capture. Ren's gaze holds steady then settles calmly.",
                        "overall_soundscape": "Low wind resonance and slow exhaled breath.",
                    },
                ]
            }), ""

    plan = run_story_grammar_plan(
        brief=anime_brief,
        cast=[],
        cinematic_benchmark=bm,
        modelscope_client=_LeakyAnimeMockLLM(),
    )
    assert len(plan["cast"]) == 2
    assert {c["name"] for c in plan["cast"]} == {"Ren", "Sera"}
    assert all(not c.get("master") for c in plan["cast"])
    assert "anime" in (plan["style"]["look"] or "").lower()
    assert "kodak" not in (plan["style"]["look"] or "").lower()

    from backend.prompt_compiler import prompt_compiler
    for idx, s in enumerate(plan["shots"]):
        p = s["generation"]["settings"]["prompt"]
        low = p.lower()
        assert "live-action" not in low, f"Shot {idx} leaked live-action: {p}"
        assert "photorealistic" not in low, f"Shot {idx} leaked photorealism: {p}"
        assert "kodak" not in low, f"Shot {idx} leaked Kodak stock: {p}"
        assert p.count("Style lock:") == 1, f"Shot {idx} has duplicate Style lock: {p}"
        assert "anime" in low, f"Shot {idx} missing anime anchor: {p}"
        assert s["generation"]["template"] == "t2v"
        # Standalone enforce_unified_style(p) (as called inside comfyui_client fallback) must preserve anime lock
        re_locked = prompt_compiler.enforce_unified_style(p)
        assert "live-action" not in re_locked.lower()
        assert re_locked.count("Style lock:") == 1
        assert "anime" in re_locked.lower()

    assert plan["shots"][0]["cast"] == ["c1", "c2"]
    assert plan["shots"][2]["cast"] == []  # cutaway_transition keeps cast=[]
    print("[PASS] Anime style lock, cast extraction, and anti-leak checks verified")


def test_all_brief_sections_end_to_end():
    """Verifies all 7 Brief panels (Format, Idea/Script, Soundtrack, References, Cast, Look & Format, Directing)."""
    from unittest.mock import patch
    from PIL import Image
    from backend import media as _media
    from backend.config import DEFAULT_CONFIG, config
    from backend.director import Director
    from backend.intent_classifier import heuristic_fallback_treatment
    from backend.modelscope_client import modelscope_client
    from backend.prompt_compiler import prompt_compiler
    from backend.production import RESOLUTIONS
    from backend.comfyui_client import comfyui_client

    # 1. Format (trailer/story) & 6. Watercolor style tag + pacing + shot_min_s/shot_max_s + soundtrack match
    assert heuristic_fallback_treatment({"kind": "trailer", "text": "Heist teaser"}, [])["intent_archetype"] == "cinematic_trailer"
    assert heuristic_fallback_treatment({"kind": "story", "text": "A shy fox"}, [])["intent_archetype"] == "narrative_fiction"

    wc_style = prompt_compiler.resolve_brief_style({"kind": "story", "style_tags": ["Watercolor"], "style": ""})
    assert wc_style["is_animation"] is True
    assert "watercolor" in wc_style["canonical_style"].lower()

    # Match the song when duration_s is None; override when explicit duration_s is set
    d_match = prompt_compiler.resolve_duration_settings({"duration_s": None, "pacing": 0}, music_info={"duration_s": 42.0})
    assert d_match["target_duration_s"] == 42.0
    d_explicit = prompt_compiler.resolve_duration_settings({"duration_s": 20.0, "pacing": 0}, music_info={"duration_s": 42.0})
    assert d_explicit["target_duration_s"] == 20.0

    # Pacing & shot_min_s/shot_max_s control offline story_grammar beat count & shot bounds
    calm_plan = run_story_grammar_plan(
        brief={"kind": "short_film", "text": "Walk through dusk ruins", "duration_s": 24.0, "pacing": -2, "shot_min_s": 6.0, "shot_max_s": 8.0},
        cast=[],
        modelscope_client=None,
    )
    fast_plan = run_story_grammar_plan(
        brief={"kind": "short_film", "text": "Sprint through dusk ruins", "duration_s": 24.0, "pacing": 2, "shot_min_s": 4.0, "shot_max_s": 5.0},
        cast=[],
        modelscope_client=None,
    )
    assert len(calm_plan["shots"]) < len(fast_plan["shots"])
    assert all(6.0 <= s["duration_s"] <= 8.0 for s in calm_plan["shots"])
    assert all(4.0 <= s["duration_s"] <= 5.0 for s in fast_plan["shots"])

    # Aspect 2.39:1 / 9:16 + 1080p resolution map consistently
    assert RESOLUTIONS["9:16"]["1080p"] == "1088x1920"
    assert RESOLUTIONS["2.39:1"]["1080p"] == "1920x832"

    # 4, 5, 7: References analysis, Cast (place photo + looks override + lora trigger), read_other_productions, budget, plan_first/review_before_edit
    with tempfile.TemporaryDirectory() as tmp:
        store = ProductionStore(Path(tmp))
        other_prod = store.create("Lanterns Archive", kind="short_film")
        other_prod.apply([{"op": "brief", "fields": {"text": "Old lantern story"}}, {"op": "add_cast", "fields": {"name": "Kai", "role": "lead", "description": "Red scarf"}}], by="user")

        prod = store.create("Brief Full Audit", kind="short_film", plan_strategy="story_grammar")
        ref_img = prod.folder / "media" / "uploads" / "mood_ref.png"
        place_img = prod.folder / "media" / "uploads" / "hall.png"
        base_coat = prod.folder / "media" / "uploads" / "base.png"
        scene_coat = prod.folder / "media" / "uploads" / "winter_coat.png"
        fake_vid = prod.folder / "media" / "takes" / "take.mp4"
        for p in (ref_img, place_img, base_coat, scene_coat):
            p.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (32, 32), color=(40, 50, 60)).save(p)
        fake_vid.parent.mkdir(parents=True, exist_ok=True)
        fake_vid.write_bytes(b"mp4")

        prod.apply(
            [
                {
                    "op": "brief",
                    "fields": {
                        "script": "REN: We hold the gate until dawn.",
                        "references": ["media/uploads/mood_ref.png"],
                        "style_tags": ["Anime"],
                        "aspect": "9:16",
                        "resolution": "1080p",
                        "duration_s": 12.0,
                        "read_other_productions": False,
                        "plan_first": False,
                        "review_before_edit": True,
                        "budget_minutes": 0.01,  # 0.6s budget -> stops after first shot takes >= 0.6s (simulated below)
                    },
                },
                {"op": "add_cast", "fields": {"name": "Ren", "role": "lead", "master": "media/uploads/base.png", "looks": [{"name": "Winter", "master": "media/uploads/winter_coat.png", "sections": ["Gate"]}], "lora": {"file": "ren.safetensors", "folder": "h3", "multiplier": 0.8, "trigger": "sks_ren"}}},
                {"op": "add_cast", "fields": {"name": "Ash Gate", "role": "place", "master": "media/uploads/hall.png"}},
                {
                    "op": "replace_plan",
                    "shots": [
                        {
                            "title": "Gate Watch",
                            "section": "Gate",
                            "intent": "Ren stands at Ash Gate",
                            "camera": "medium framing",
                            "cast": ["c1", "c2"],
                            "duration_s": 6.0,
                            "generation": {"template": "r2v", "settings": {"prompt": "integrated_multimodal_description: [Shot 1] 00:00.000, <Subject 1> stands before <Subject 2>.\n\noverall_soundscape:\nWind blowing.\n\nnon_diegetic_music:\nN/A"}},
                        },
                        {
                            "title": "Gate Second Beat",
                            "section": "Gate",
                            "intent": "Ren looks east",
                            "camera": "close-up framing",
                            "cast": ["c1"],
                            "duration_s": 6.0,
                            "generation": {"template": "r2v", "settings": {"prompt": "integrated_multimodal_description: [Shot 2] 00:00.000, <Subject 1> watches.\n\noverall_soundscape:\nWind blowing.\n\nnon_diegetic_music:\nN/A"}},
                        },
                    ],
                },
            ],
            by="user",
        )

        director = Director(store)
        doc_cur = prod.snapshot()
        # read_other_productions=False blocks other productions; True exposes them
        assert director._gather_other_productions_context(prod.id, doc_cur) == ""
        prod.apply([{"op": "brief", "fields": {"read_other_productions": True}}], by="user")
        other_ctx = director._gather_other_productions_context(prod.id, prod.snapshot(), query_text="Lanterns")
        assert "Lanterns Archive" in other_ctx and "Kai" in other_ctx

        # References analyzer summarizes Section 4 assets cleanly
        ref_summary = director._analyze_brief_references(prod.id, prod, prod.snapshot())
        assert "mood_ref.png" in ref_summary

        # Test LoRA trigger, look_for costume master, place photo slot, GPU budget halt
        render_calls = []
        tick = {"t": 100.0}

        def _fake_monotonic():
            tick["t"] += 1.0  # each shot consumes >= 1.0s > 0.6s budget -> halts before shot 2
            return tick["t"]

        def _fake_render(**kwargs):
            render_calls.append(kwargs)
            return {"path": str(fake_vid)}

        with (
            patch.object(config, "get", side_effect=lambda k, d=None: "story_grammar" if k == "plan_strategy" else (False if k == "enable_post_shoot_vlm_audit" else DEFAULT_CONFIG.get(k, d))),
            patch.object(modelscope_client, "is_configured", return_value=False),
            patch("backend.director.time.monotonic", side_effect=_fake_monotonic),
            patch.object(comfyui_client, "render_shot", side_effect=_fake_render),
            patch.object(_media, "probe", return_value={"duration_s": 6.0, "width": 1088, "height": 1920, "fps": 24, "codec": "h264", "has_audio": True}),
            patch.object(_media, "poster", return_value=prod.folder / "cache" / "p.jpg"),
            patch.object(_media, "filmstrip", return_value=prod.folder / "cache" / "s.jpg"),
        ):
            director._task_shoot(prod.id, [])

        assert len(render_calls) == 1, f"Expected GPU budget limit to stop after 1 shot, got {len(render_calls)}"
        call0 = render_calls[0]
        assert call0["aspect_ratio"] == "9:16" and call0["resolution"] == "1080p"
        assert call0["width"] == 1088 and call0["height"] == 1920
        assert Path(call0["ref_image_path"]).name == "winter_coat.png"  # look_for override worked!
        assert Path(call0["ref_image_path_2"]).name == "hall.png"       # Cast place photo attached!
        assert "sks_ren" in call0["prompt"]                             # LoRA trigger injected!
        assert prod.snapshot()["budget"]["gpu_seconds"] > 0.0

        # review_before_edit=True prevents _run_task('continue') from assembling unapproved takes
        prod.apply([{"op": "update_shot", "shot": "s2", "fields": {"included": False}}], by="user")
        with patch.object(director, "_task_assemble") as mock_asm, patch.object(director, "_task_score"):
            director._run_task(prod.id, "continue", "", [])
            mock_asm.assert_not_called()

        # plan_first=False + review_before_edit=False auto-chains plan -> shoot -> assemble in _run_task('plan')
        prod2 = store.create("Auto Chain", kind="short_film", plan_strategy="story_grammar")
        prod2.apply([{"op": "brief", "fields": {"text": "Silent dawn", "plan_first": False, "review_before_edit": False}}], by="user")
        with (
            patch.object(director, "_task_plan") as m_plan,
            patch.object(director, "_task_shoot") as m_shoot,
            patch.object(director, "_task_assemble") as m_asm,
        ):
            def _seed_plan(_pid):
                prod2.apply([{"op": "replace_plan", "shots": [{"title": "S1", "duration_s": 5.0}]}], by="director")

            def _seed_shoot(_pid, _shots):
                prod2.apply([{"op": "add_take", "shot": "s1", "take": {"path": "media/takes/t1.mp4", "kind": "video"}}], by="director")

            m_plan.side_effect = _seed_plan
            m_shoot.side_effect = _seed_shoot
            director._run_task(prod2.id, "plan", "", [])
            m_plan.assert_called_once()
            m_shoot.assert_called_once()
            m_asm.assert_called_once()

    print("[PASS] All 7 Brief sections verified end-to-end")


def test_story_grammar_choreography_diversity_empty_shots_and_no_treadmill():
    """Verifies empty/orbit/tracking/crane scheduling, no zombie running on static/CU shots, and dialogue placement/language."""
    from backend.prompt_compiler import prompt_compiler

    class _ChoreographyMockLLM:
        def is_configured(self):
            return True

        def chat_with_polling(self, messages, on_thinking=None):
            sys_p = messages[0]["content"]
            if "Stage 1" in sys_p:
                return json.dumps({
                    "title": "Through the Ash",
                    "logline": "Ren finds Sera across the ruined courtyard.",
                    "visual_style": "Dark fantasy 2D anime",
                    "cast": [
                        {"id": "c1", "name": "Ren", "role": "protagonist", "description": "2D anime swordsman, indigo haori", "voice_description": "Young male voice, rough sincerity"},
                        {"id": "c2", "name": "Sera", "role": "companion", "description": "2D anime mage, silver hair, red scarf", "voice_description": "Low calm female voice"},
                    ],
                    "scenes": [
                        {
                            "scene_id": "s1",
                            "title": "Courtyard Entry",
                            "location": "Devastated stone courtyard",
                            "scene_type": "character_intro",
                            "selected_cards": ["sp_character_intro", "lo_practical_contrast"],
                            "beats": [
                                {"beat_id": "b1", "summary": "Stormy ruins and distant fortress beneath dark sky.", "subjects": ["c1"], "focus_subject": "c1", "camera_hint": "ews crane down", "emotion_level": 2, "suggested_duration_s": 6.0},
                                {"beat_id": "b2", "summary": "Ren stands still near broken stones and cups his hands to call out along the ruined path.", "subjects": ["c1"], "focus_subject": "c1", "dialogue_line": "おい——！どこにいるんだ！？", "dialogue_speaker": "Ren", "needs_face_shot": True, "emotion_level": 4, "suggested_duration_s": 5.0},
                            ],
                        },
                        {
                            "scene_id": "s2",
                            "title": "Ash Pillow",
                            "location": "Collapsed rubble",
                            "scene_type": "cutaway_transition",
                            "selected_cards": ["sp_cutaway_bridge", "lo_soft_natural_daylight"],
                            "beats": [
                                {"beat_id": "b3", "summary": "Crimson scarf thread flutters on jagged wet stone.", "subjects": ["c1"], "emotion_level": 2, "suggested_duration_s": 5.0},
                            ],
                        },
                        {
                            "scene_id": "s3",
                            "title": "Gale-Step Pursuit",
                            "location": "Fog corridor",
                            "scene_type": "action_link",
                            "selected_cards": ["sp_montage_escalation", "lo_practical_contrast", "cg_screen_direction"],
                            "beats": [
                                {"beat_id": "b4", "summary": "Ren sprints dynamically across cracked stones through violet fog.", "subjects": ["c1"], "focus_subject": "c1", "emotion_level": 5, "suggested_duration_s": 5.0},
                                {"beat_id": "b5", "summary": "Ren turns abruptly as golden light pulses from the fountain.", "subjects": ["c1"], "focus_subject": "c1", "camera_hint": "orbit", "emotion_level": 4, "suggested_duration_s": 5.0},
                            ],
                        },
                        {
                            "scene_id": "s4",
                            "title": "Fountain Reunion",
                            "location": "Shattered fountain",
                            "scene_type": "dialogue",
                            "selected_cards": ["sp_dialogue_civil", "lo_soft_natural_daylight"],
                            "beats": [
                                {"beat_id": "b6", "summary": "Sera kneels calmly by the fountain in wet rain.", "subjects": ["c2", "c1"], "focus_subject": "c2", "dialogue_line": "……遅いよ、ばか。", "dialogue_speaker": "Sera", "needs_face_shot": True, "emotion_level": 3, "suggested_duration_s": 6.0},
                            ],
                        },
                    ],
                }), ""
            return json.dumps({
                "shots": [
                    {"shot_index": 0, "title": "Wide Crane Courtyard", "visual_description": "Wide elevated view over ash ruins toward fortress.", "overall_soundscape": "Hollow wind over stone path."},
                    {"shot_index": 1, "title": "Stationary Call", "visual_description": "Ren stands halted beside rubble and cups his hands to shout down the path.", "overall_soundscape": "Wind and heavy footsteps echoing."},
                    {"shot_index": 2, "title": "Crimson Scarf Pillow", "visual_description": "Wind lifts the red scarf ribbon lying on wet stone.", "overall_soundscape": "Cloth flutter and wind."},
                    {"shot_index": 3, "title": "Gale Sprint", "visual_description": "Side tracking view as Ren sprints across stone toward the fog.", "overall_soundscape": "Sharp footsteps and wind snap."},
                    {"shot_index": 4, "title": "Orbital Reveal", "visual_description": "Camera orbits smoothly around Ren as golden glow blooms.", "overall_soundscape": "Low chimes and cloth rustle."},
                    {"shot_index": 5, "title": "Quiet Reunion", "visual_description": "Sera kneels motionless beneath rain on dark flagstones.", "overall_soundscape": "Steady rain on wet stone."},
                ]
            }), ""

    plan = run_story_grammar_plan(
        brief={"kind": "short_film", "title": "Through the Ash", "style_tags": ["Anime"], "duration_s": 32.0, "text": "Format: anime short."},
        cast=[],
        modelscope_client=_ChoreographyMockLLM(),
    )
    shots = plan["shots"]
    moves = {s["grammar_meta"]["movement"] for s in shots}
    sizes = {s["grammar_meta"]["shot_size"] for s in shots}

    # Must contain wide/full, crane, tracking, orbit, AND pure unoccupied empty cutaway (even if Stage 1 mistakenly put c1 in cutaway_transition)
    assert "crane" in moves, f"Expected crane move in {moves}"
    assert "tracking" in moves, f"Expected tracking move in {moves}"
    assert "orbit" in moves, f"Expected orbit rotation in {moves}"
    assert "ELS_LS" in sizes and "FS" in sizes, f"Expected wide/full framing in {sizes}"
    assert shots[2]["grammar_meta"]["scene_type"] == "cutaway_transition"
    assert shots[2]["cast"] == [], "Cutaway/pillow shot must strip leaked cast references"

    # Shot 1 (stationary shout despite 'path'/'footsteps' words) & Shot 5 (kneeling dialogue) must NOT get Kinetic Vector Lock treadmill!
    p_call = shots[1]["generation"]["settings"]["prompt"]
    p_reunion = shots[5]["generation"]["settings"]["prompt"]
    assert "Kinetic Vector Lock" not in p_call, f"Stationary call shot got false KVL treadmill: {p_call}"
    assert "Kinetic Vector Lock" not in p_reunion, f"Kneeling dialogue got false KVL treadmill: {p_reunion}"

    # Dialogue <d>[Japanese] must sit BEFORE overall_soundscape:, strictly inside detailed_description:
    for dshot in (shots[1], shots[5]):
        pr = dshot["generation"]["settings"]["prompt"]
        assert "<d>[Japanese]" in pr
        assert pr.index("<d>[Japanese]") < pr.index("overall_soundscape:"), f"Dialogue leaked into soundscape: {pr}"
        assert "<d>" not in pr.split("overall_soundscape:", 1)[1]

    # Shot 3 (active sprint + tracking move) DOES get Kinetic Vector Lock cleanly
    assert "Kinetic Vector Lock" in shots[3]["generation"]["settings"]["prompt"]
    print("[PASS] Choreography diversity, empty shots, zero false treadmill, and dialogue placement verified")


if __name__ == "__main__":
    test_kb_and_conflict_resolution()
    test_minimax_h3_rules_and_face_restriction()
    test_comfyui_duration_parameter_workflows()
    test_end_to_end_pipeline_and_store()
    test_edge_cases_audit_fixes()
    test_anime_style_consistency_and_cast_extraction()
    test_all_brief_sections_end_to_end()
    test_story_grammar_choreography_diversity_empty_shots_and_no_treadmill()
    print("\nALL STORY-GRAMMAR PIPELINE VERIFICATION TESTS PASSED!")
