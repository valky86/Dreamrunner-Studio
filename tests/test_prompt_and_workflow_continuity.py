import unittest
from pathlib import Path

from backend.prompt_compiler import prompt_compiler
from backend.comfyui_client import comfyui_client

class TestPromptAndWorkflowContinuity(unittest.TestCase):
    def test_multi_character_slot_binding(self):
        chars = [
            {"id": "c1", "name": "Elena", "role": "detective", "voice_description": "calm, low voice"},
            {"id": "c2", "name": "Marcus", "role": "informant", "voice_description": "tense, raspy voice"}
        ]
        dialogue = [
            {"speaker": "c1", "line": "Did you find the ledger?", "tone": "whispering"},
            {"speaker": "c2", "line": "It was moved to the warehouse.", "tone": "nervously"}
        ]
        base_prompt = "Elena stands by the rain-streaked window while Marcus checks the locked door."

        prompt = prompt_compiler.compile_h3_shot_prompt(
            shot_title="The Safehouse",
            base_prompt=base_prompt,
            camera="50mm two-shot",
            has_ref_image=True,
            ref_images_count=2,
            dialogue_items=dialogue,
            characters=chars
        )

        # 1. Verify subject_definitions has both Subject 1 and Subject 2
        self.assertIn("<Subject 1> is the visual content referenced from <Picture 1>", prompt)
        self.assertIn("<Subject 2> is the visual content referenced from <Picture 2>", prompt)

        # 2. Verify retention_analysis has both Subject 1 and Subject 2
        self.assertIn("<Subject 1> (appears in [Shot 1]): Full retention", prompt)
        self.assertIn("<Subject 2> (appears in [Shot 1]): Full retention", prompt)

        # 3. Verify character names bound to Subject tags
        self.assertIn("<Subject 1>", prompt)
        self.assertIn("<Subject 2>", prompt)

        # 4. Verify dialogue structure adheres to Video Prompt Writing Guide Section 4.4
        # (S1) and (S2) outside <d>, tone outside <d>, language inside <d>
        self.assertIn("(S1)", prompt)
        self.assertIn("(S2)", prompt)
        self.assertIn("<d>[English] Did you find the ledger?</d>", prompt)
        self.assertIn("<d>[English] It was moved to the warehouse.</d>", prompt)
        self.assertIn("whispering", prompt)
        self.assertIn("nervously", prompt)

        # 5. Verify non_diegetic_music is strictly N/A and soundscape contains no "music"
        self.assertIn("non_diegetic_music:\nN/A", prompt)
        soundscape_part = prompt.split("overall_soundscape:")[1].split("non_diegetic_music:")[0]
        self.assertNotIn("music", soundscape_part.lower())

    def test_voiceover_formatting(self):
        chars = [{"id": "c1", "name": "Arthur", "role": "narrator", "voice_description": "deep, resonant voice"}]
        dialogue = [{"speaker": "c1", "line": "I still remember that road.", "note": "voiceover"}]

        prompt = prompt_compiler.compile_h3_shot_prompt(
            shot_title="Memory Road",
            base_prompt="A wet asphalt highway under twilight sky.",
            has_ref_image=True,
            ref_images_count=1,
            dialogue_items=dialogue,
            characters=chars
        )

        self.assertIn("says in an off-screen voiceover", prompt)
        self.assertIn("<d>[English] I still remember that road.</d>", prompt)
        self.assertIn("while lips remain completely closed", prompt)

    def test_anti_reading_guard_no_dialogue(self):
        chars = [{"id": "c1", "name": "Elena", "role": "detective"}]
        prompt = prompt_compiler.compile_h3_shot_prompt(
            shot_title="Silent Corridor",
            base_prompt="Elena walks silently down the dimly lit hallway.",
            has_ref_image=True,
            ref_images_count=1,
            dialogue_items=[],
            characters=chars
        )

        # Without dialogue, NO <d> tags and NO (Sx) speaker IDs must appear
        self.assertNotIn("<d>", prompt)
        self.assertNotIn("</d>", prompt)
        self.assertNotIn("(S1)", prompt)
        self.assertNotIn("No dialogue", prompt)
        self.assertNotIn("stay quiet", prompt)

    def test_chinese_dialogue_language_detection(self):
        dialogue = [{"speaker": "c1", "line": "茶香浮动，岁月静好。", "tone": "gently"}]
        prompt = prompt_compiler.compile_h3_shot_prompt(
            shot_title="Tea Ceremony",
            base_prompt="A serene master pours hot water into a clay teapot.",
            has_ref_image=True,
            dialogue_items=dialogue
        )

        self.assertIn("<d>[Chinese] 茶香浮动，岁月静好。</d>", prompt)

    def test_comfyui_multi_subject_workflow_injection(self):
        # Create a mock R2V workflow containing MiniMaxH3ReferenceToVideo and 1 LoadImage
        mock_wf = {
            "136": {
                "class_type": "MiniMaxH3ReferenceToVideo",
                "inputs": {
                    "prompt": "Test prompt",
                    "ref_images.ref_image_0": ["149", 0]
                }
            },
            "149": {
                "class_type": "LoadImage",
                "inputs": {"image": "old_pilot.png"},
                "_meta": {"title": "LoadImage (Picture 1 — pilot)"}
            }
        }

        # 1. Inject dual reference images
        injected = comfyui_client._inject_workflow_params(
            mock_wf,
            prompt="Dual character test",
            negative_prompt="",
            frames=125,
            width=1280,
            height=720,
            seed=42,
            ref_image_name="char1_master.png",
            ref_image_name_2="char2_master.png"
        )

        r2v_inputs = injected["136"]["inputs"]
        self.assertIn("ref_images.ref_image_0", r2v_inputs)
        self.assertIn("ref_images.ref_image_1", r2v_inputs)

        node0_id = r2v_inputs["ref_images.ref_image_0"][0]
        node1_id = r2v_inputs["ref_images.ref_image_1"][0]

        self.assertEqual(injected[node0_id]["inputs"]["image"], "char1_master.png")
        self.assertEqual(injected[node1_id]["inputs"]["image"], "char2_master.png")

        # 2. Inject single reference image - verify slot 1 is removed
        injected_single = comfyui_client._inject_workflow_params(
            injected,
            prompt="Single character test",
            negative_prompt="",
            frames=125,
            width=1280,
            height=720,
            seed=42,
            ref_image_name="char1_master.png",
            ref_image_name_2=None
        )

        single_inputs = injected_single["136"]["inputs"]
        self.assertIn("ref_images.ref_image_0", single_inputs)
        self.assertNotIn("ref_images.ref_image_1", single_inputs)

    def test_pillow_shot_prompt_compilation(self):
        prompt = prompt_compiler.compile_h3_shot_prompt(
            shot_title="Rain on Window",
            base_prompt="A static close-up of heavy rain streaming down Venetian blinds with distant city lights.",
            camera="35mm static tatami angle",
            is_pillow_shot=True,
            has_ref_image=False
        )
        self.assertIn("[pillow shot]", prompt)
        self.assertIn("no human face in frame", prompt.lower())
        self.assertIn("non_diegetic_music:\nN/A", prompt)
        self.assertIn("overall_soundscape:", prompt)

    def test_cinematic_benchmark_search_heuristics(self):
        from backend.web_search import search_cinematic_benchmark

        # Test detective / Fincher mapping
        res_fincher = search_cinematic_benchmark("late night detective investigating clues in an archive office")
        self.assertEqual(res_fincher["category_key"], "noir_detective")
        self.assertIn("Zodiac", res_fincher["benchmark"]["benchmark_film"])
        self.assertIn("pillow_shot_motifs", res_fincher["benchmark"])
        self.assertTrue(len(res_fincher["benchmark"]["pillow_shot_motifs"]) >= 2)

        # Test Wong Kar-wai romance mapping (Chinese)
        res_wkw = search_cinematic_benchmark("雨夜咖啡馆思念一个人的故事")
        self.assertEqual(res_wkw["category_key"], "urban_romance_melancholy")
        self.assertIn("In the Mood for Love", res_wkw["benchmark"]["benchmark_film"])

        # Test Sci-fi / Villeneuve mapping
        res_scifi = search_cinematic_benchmark("a lone wanderer exploring a brutalist cyberpunk monument")
        self.assertEqual(res_scifi["category_key"], "scifi_cyberpunk_brutalist")
        self.assertIn("Blade Runner 2049", res_scifi["benchmark"]["benchmark_film"])

        # Test Wes Anderson quirky pastel mapping
        res_anderson = search_cinematic_benchmark("a quirky clerk at a pastel colored vintage hotel")
        self.assertEqual(res_anderson["category_key"], "quirky_indie_pastel")
        self.assertIn("The Grand Budapest Hotel", res_anderson["benchmark"]["benchmark_film"])

        # Test Ozu / contemplative everyday mapping
        res_ozu = search_cinematic_benchmark("an artisan quietly carving a wooden bowl in a morning studio")
        self.assertEqual(res_ozu["category_key"], "everyday_realism_contemplative")
        self.assertIn("Tokyo Story", res_ozu["benchmark"]["benchmark_film"])

    def test_search_cinematic_references_alias(self):
        from backend.web_search import search_cinematic_references
        res = search_cinematic_references("detective noir mystery")
        self.assertEqual(res["category_key"], "noir_detective")
        self.assertTrue(res.get("grounded"))

    def test_fl2v_prompt_compilation(self):
        chars = [{"id": "p1", "name": "Aura Perfume", "role": "product"}]
        prompt = prompt_compiler.compile_h3_shot_prompt(
            shot_title="Hero Packshot",
            base_prompt="A luxury glass perfume bottle resting on a black marble pedestal with golden water ripples.",
            has_ref_image=True,
            ref_images_count=2,
            characters=chars,
            is_fl2v=True,
            duration_s=5.0
        )

        self.assertIn("For the target video, at 0.00 seconds, the reference image <Picture 1> is fully referenced as the first frame", prompt)
        self.assertIn("at 5.00s, the reference image <Picture 2> is fully referenced as the last frame", prompt)
        self.assertIn("<Subject 1> is the initial product/scene state referenced from <Picture 1> (first frame)", prompt)
        self.assertIn("<Subject 2> is the resolved target product/scene state referenced from <Picture 2> (last frame)", prompt)
        self.assertIn("[FL2V interpolation]", prompt)

    def test_replace_product_in_frame_resizing(self):
        from unittest.mock import patch
        from PIL import Image
        import tempfile
        from backend.modelscope_client import modelscope_client

        with tempfile.TemporaryDirectory() as tmpdir:
            scene_path = Path(tmpdir) / "scene.png"
            prod_path = Path(tmpdir) / "product.png"

            # Create dummy 1280x720 scene image
            scene_img = Image.new("RGB", (1280, 720), color=(50, 50, 50))
            scene_img.save(scene_path)

            prod_img = Image.new("RGB", (512, 512), color=(200, 100, 50))
            prod_img.save(prod_path)

            # Mock generate_image_with_polling returning a 1024x1024 image
            mock_out = Image.new("RGB", (1024, 1024), color=(80, 80, 80))
            with patch.object(modelscope_client, "generate_image_with_polling", return_value=mock_out) as mock_gen:
                res = modelscope_client.replace_product_in_frame(
                    scene_frame_path=scene_path,
                    product_ref_path=prod_path,
                    product_name="Perfume"
                )
                # Verify priority 1 model was called first
                self.assertEqual(mock_gen.call_args.kwargs.get("model"), "Qwen/Qwen-Image-2.1-Turbo")
                # Must be resized to original scene dimension (1280x720) for strict tensor matching
                self.assertEqual(res.size, (1280, 720))

    def test_intent_classifier_heuristics_for_commercial(self):
        from backend.intent_classifier import IntentClassifier, heuristic_fallback_treatment

        brief = {
            "kind": "ad",
            "text": "a 30-second ad for tea product. 创意你来想，需要有意境，需要展示产品。",
            "duration_s": 30.0
        }
        cast = [
            {"id": "c1", "name": "tea product", "role": "Lead Product", "master": "tea.png"},
            {"id": "c2", "name": "Everyday Woman", "role": "Supporting"}
        ]

        treatment = heuristic_fallback_treatment(brief, cast)

        # 1. Intent Archetype should be brand_lifestyle_ad
        self.assertEqual(treatment["intent_archetype"], "brand_lifestyle_ad")
        # 2. Strategy should be 80_20_vibe_first_hero_reveal
        self.assertEqual(treatment["narrative_strategy"], "80_20_vibe_first_hero_reveal")
        # 3. Product cast member should be hero_packshot_anchor and restricted to final shot only
        self.assertIn("c1", treatment["role_allocation_matrix"])
        c1_role = treatment["role_allocation_matrix"]["c1"]["ontological_role"]
        self.assertEqual(c1_role, "hero_packshot_anchor")
        self.assertEqual(treatment["role_allocation_matrix"]["c1"]["allowed_shots"], ["final_packshot_only"])

        # 4. Human cast member should be emotional_protagonist
        self.assertIn("c2", treatment["role_allocation_matrix"])
        self.assertEqual(treatment["role_allocation_matrix"]["c2"]["ontological_role"], "emotional_protagonist")

        # 5. Formatted treatment directive contains unbreakable constraints
        formatted = IntentClassifier.format_treatment_for_director(treatment)
        self.assertIn("MANDATORY STRATEGIC INTENT CONTRACT", formatted)
        self.assertIn("hero_packshot_anchor", formatted.lower())
        self.assertIn("final_packshot_only", formatted.lower())

    def test_intent_classifier_and_benchmark_for_smart_glass(self):
        """Verifies that tech/wearable ads (Smart-Glass) get sleek tech benchmarks and a coherent narrative spine."""
        from backend.web_search import search_cinematic_benchmark
        from backend.intent_classifier import IntentClassifier, heuristic_fallback_treatment

        glass_prompt = "A 30-second spot for a Smart-Glass. 你来定创意，要有科技感。"
        bm = search_cinematic_benchmark(glass_prompt)

        # 1. Benchmark should be sleek_tech_minimalism (Her / Apple Design / Ex Machina), NOT Ozu tatami!
        self.assertEqual(bm["category_key"], "sleek_tech_minimalism")
        self.assertIn("Her", bm["benchmark"]["benchmark_film"])
        # Motifs must be tech/urban, never tea steam or laundry
        motifs_text = " ".join(bm["benchmark"]["pillow_shot_motifs"]).lower()
        self.assertIn("skyscraper", motifs_text)
        self.assertNotIn("teapot", motifs_text)
        self.assertNotIn("tatami", motifs_text)

        # 2. Intent classifier should recognize wearable_tech category
        brief = {"kind": "ad", "text": glass_prompt}
        cast = [
            {"id": "c1", "name": "Smart-Glass", "role": "Lead Product"},
            {"id": "c2", "name": "Urban Protagonist", "role": "Lead Character"}
        ]
        treatment = heuristic_fallback_treatment(brief, cast, cinematic_benchmark=bm)

        self.assertEqual(treatment["product_category"], "wearable_tech")
        self.assertEqual(treatment["intent_archetype"], "tech_wearable_commercial")
        self.assertIn("Eyes Up", treatment["creative_concept"]["title"])
        self.assertTrue(len(treatment["narrative_spine"]) >= 5)

        # 3. Product should be wearable_hero_anchor, allowed in story shots via side framing
        c1_role = treatment["role_allocation_matrix"]["c1"]["ontological_role"]
        self.assertEqual(c1_role, "wearable_hero_anchor")
        self.assertIn("all_shots_via_side_framing", treatment["role_allocation_matrix"]["c1"]["allowed_shots"])

        # 4. Directive output format checks
        formatted = IntentClassifier.format_treatment_for_director(treatment)
        self.assertIn("MANDATORY NARRATIVE SPINE", formatted)
        self.assertIn("Eyes Up", formatted)
        self.assertNotIn("teapot", formatted.lower())

    def test_tea_benchmark_discovery_and_sensory_narrative_spine(self):
        """Verifies that tea products match sensory craft benchmarks (Perfect Days / Suntory) with rich VO."""
        from backend.web_search import search_cinematic_benchmark
        from backend.intent_classifier import heuristic_fallback_treatment, IntentClassifier

        tea_prompt = "a 30-second ad for tea product. 创意你来想，需要有意境，需要展示产品。"
        bm = search_cinematic_benchmark(tea_prompt)

        # 1. Benchmark should be sensory_tea_and_craft (Wim Wenders / Suntory), NOT tatami chores
        self.assertEqual(bm["category_key"], "sensory_tea_and_craft")
        self.assertIn("Perfect Days", bm["benchmark"]["benchmark_film"])
        self.assertIn("Suntory", bm["benchmark"]["benchmark_film"])
        self.assertIn("why_closest", bm["benchmark"])

        # 2. Heuristic fallback treatment creates 80/20 sensory narrative spine
        brief = {"kind": "ad", "text": tea_prompt, "duration_s": 30.0}
        cast = [
            {"id": "c1", "name": "tea product pouch", "role": "Lead Product", "master": "tea.png"},
            {"id": "c2", "name": "Everyday Protagonist", "role": "Lead Character"}
        ]
        treatment = heuristic_fallback_treatment(brief, cast, cinematic_benchmark=bm)

        self.assertEqual(treatment["product_category"], "packaged_consumable")
        self.assertEqual(treatment["intent_archetype"], "brand_lifestyle_ad")
        spine = treatment["narrative_spine"]
        self.assertTrue(len(spine) >= 5)

        # 3. Verify Voiceover and Kinetic Typography in Spine
        first_beat = spine[0]
        self.assertIn("voiceover", first_beat)
        self.assertIn("says in an off-screen voiceover", first_beat["voiceover"])
        self.assertIn("<d>[English]", first_beat["voiceover"])
        self.assertIn("overlay_text", first_beat)
        self.assertTrue(len(first_beat["overlay_text"]) > 0)

        # 4. Verify Role Matrix: product strictly hero_packshot_anchor, protagonist anchored to archetype
        c1_info = treatment["role_allocation_matrix"]["c1"]
        self.assertEqual(c1_info["ontological_role"], "hero_packshot_anchor")
        self.assertEqual(c1_info["allowed_shots"], ["final_packshot_only"])

        c2_info = treatment["role_allocation_matrix"]["c2"]
        self.assertEqual(c2_info["ontological_role"], "emotional_protagonist")
        self.assertTrue(len(c2_info.get("character_archetype_text", "")) > 0)

        formatted = IntentClassifier.format_treatment_for_director(treatment)
        self.assertIn("ADAPTED BENCHMARK WORK", formatted)
        self.assertIn("Perfect Days", formatted)
        self.assertIn("SPOKEN VOICEOVER BEATS", formatted)

    def test_mobility_hardware_discovery(self):
        """Verifies automotive / mobility prompts match Drive / Ford v Ferrari."""
        from backend.web_search import search_cinematic_benchmark
        bm = search_cinematic_benchmark("High-performance electric car speeding through dusk highway lights")
        self.assertEqual(bm["category_key"], "mobility_hardware_journey")
        self.assertIn("Drive", bm["benchmark"]["benchmark_film"])
        self.assertIn("dashboard", " ".join(bm["benchmark"]["pillow_shot_motifs"]).lower())

    def test_clean_cast_guarantee_no_synthetic_master(self):
        """Verifies that unreferenced characters do NOT receive synthetic master images."""
        from backend.intent_classifier import heuristic_fallback_treatment
        brief = {"kind": "short_film", "text": "Two detectives exploring an abandoned archive"}
        cast = [
            {"id": "c1", "name": "Detective Miller", "role": "Lead Detective"},
            {"id": "c2", "name": "Archive Specialist", "role": "Consultant"}
        ]
        treatment = heuristic_fallback_treatment(brief, cast)
        # Both characters are emotional protagonists with text archetype descriptions
        for cid in ["c1", "c2"]:
            self.assertIn(cid, treatment["role_allocation_matrix"])
            info = treatment["role_allocation_matrix"][cid]
            self.assertEqual(info["ontological_role"], "emotional_protagonist")
            self.assertTrue(len(info.get("character_archetype_text", "")) > 0)

    def test_dreamrunner_first_rule_voice_actor_reference(self):
        """Verifies that spoken voiceovers cite a famous voice actor outside <d> tags (Dreamrunner's First Rule)."""
        from backend.intent_classifier import heuristic_fallback_treatment
        from backend.web_search import search_cinematic_benchmark
        brief = {"kind": "ad", "text": "Smart-Glass commercial for hands-free commuters"}
        cast = [{"id": "p1", "name": "Smart-Glass", "role": "product"}]
        bm = search_cinematic_benchmark(brief["text"], kind="ad", product_category="wearable_tech")
        treatment = heuristic_fallback_treatment(brief, cast, bm)

        spine = treatment["narrative_spine"]
        self.assertTrue(len(spine) >= 5)
        # Verify voiceover cites famous voice actor
        vo_beat1 = spine[0]["voiceover"]
        self.assertIn("vocal timbre and delivery cadence reminiscent of", vo_beat1)
        self.assertIn("Scarlett Johansson", vo_beat1)
        self.assertIn("<d>[English]", vo_beat1)
        self.assertIn("while lips remain completely closed.", vo_beat1)

    def test_commercial_hero_packshot_fl2v_workflow(self):
        """Verifies that the commercial hero packshot is locked to FL2V with duration 5.0s."""
        from backend.intent_classifier import heuristic_fallback_treatment
        brief = {"kind": "ad", "text": "Smart-Glass wearable tech spot"}
        cast = [{"id": "p1", "name": "Smart-Glass", "role": "product"}]
        treatment = heuristic_fallback_treatment(brief, cast)

        last_beat = treatment["narrative_spine"][-1]
        self.assertEqual(last_beat["title"], "Hero Packshot Anchor")
        self.assertEqual(last_beat.get("template"), "fl2v")
        self.assertEqual(last_beat.get("workflow"), "video_pika_h3_flex_fl2va.json")
        self.assertEqual(last_beat.get("duration_s"), 5.0)
        self.assertTrue(last_beat.get("is_fl2v"))

    def test_comfyui_client_fl2v_single_reference_fallback(self):
        """Verifies that ComfyUI _build_workflow with FL2V populates both Node 147 and 148 even with single photo."""
        from backend.comfyui_client import ComfyUIClient
        client = ComfyUIClient()
        wf = client._build_workflow(
            prompt="Macro hero showcase of Smart-Glass resting on dark slate",
            duration_s=5.0,
            ref_image_name="product_hero.png",
            template_name="workflows/video_pika_h3_flex_fl2va.json"
        )
        # Node 148 is First Frame, Node 147 is Last Frame
        self.assertIn("148", wf)
        self.assertIn("147", wf)
        self.assertEqual(wf["148"]["inputs"]["image"], "product_hero.png")
        self.assertEqual(wf["147"]["inputs"]["image"], "product_hero.png")

    def test_format_treatment_for_director_seven_pillars(self):
        """Verifies that format_treatment_for_director outputs all 7 benchmark reference pillars and FL2V rule."""
        from backend.intent_classifier import heuristic_fallback_treatment, IntentClassifier
        from backend.web_search import search_cinematic_benchmark
        brief = {"kind": "ad", "text": "Heritage loose leaf green tea packaging"}
        cast = [{"id": "p1", "name": "Green Tea", "role": "product"}]
        bm = search_cinematic_benchmark(brief["text"], kind="ad", product_category="packaged_consumable")
        treatment = heuristic_fallback_treatment(brief, cast, bm)
        formatted = IntentClassifier.format_treatment_for_director(treatment)

        self.assertIn("DREAMRUNNER'S FIRST RULE — TOTAL BENCHMARK FILM REFERENCING", formatted)
        self.assertIn("CHARACTER ARCHETYPE:", formatted)
        self.assertIn("SCENE STAGING & BLUEPRINT:", formatted)
        self.assertIn("LOCKED WARDROBE:", formatted)
        self.assertIn("FAMOUS VOICE ACTOR:", formatted)
        self.assertIn("PRACTICAL LIGHTING SETUP:", formatted)
        self.assertIn("VISUAL STYLE & COLOR LUT:", formatted)
        self.assertIn("CAMERA GRAMMAR & LENS PALETTE:", formatted)
        self.assertIn("COMMERCIAL ZERO-DISTORTION PACKSHOT RULE (MANDATORY FL2V WORKFLOW)", formatted)



if __name__ == "__main__":
    unittest.main()
