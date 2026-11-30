"""Verification tests for the Two-Layer Pre-Shoot Audit Gate & post-render VLM opt-out."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend import media as _media
from backend.comfyui_client import comfyui_client
from backend.config import DEFAULT_CONFIG, config
from backend.director import Director
from backend.director_plus import pre_shoot_audit
from backend.modelscope_client import modelscope_client
from backend.store import ProductionStore


def test_post_shoot_vlm_audit_off_by_default():
    assert DEFAULT_CONFIG.get("enable_post_shoot_vlm_audit") is False

    with tempfile.TemporaryDirectory() as tmp:
        store = ProductionStore(Path(tmp))
        prod = store.create("VLM Off Test", kind="short_film")
        fake_vid = prod.folder / "media" / "takes" / "v1.mp4"
        fake_vid.parent.mkdir(parents=True, exist_ok=True)
        fake_vid.write_bytes(b"mp4")

        prod.apply(
            [
                {
                    "op": "replace_plan",
                    "shots": [
                        {
                            "title": "Rainy Window",
                            "section": "Scene 1",
                            "intent": "Rain on glass",
                            "camera": "35mm static",
                            "duration_s": 5.0,
                            "generation": {
                                "template": "t2v",
                                "settings": {
                                    "prompt": (
                                        "integrated_multimodal_description:\n"
                                        "[Shot 1] 00:00.000, Live-action, 35mm film, rain streaming down dark glass.\n\n"
                                        "overall_soundscape:\nRain patter on glass.\n\n"
                                        "non_diegetic_music:\nN/A"
                                    )
                                },
                            },
                        }
                    ],
                }
            ],
            by="director",
        )

        director = Director(store)
        with (
            patch.object(config, "get", side_effect=lambda k, d=None: False if k == "enable_post_shoot_vlm_audit" else DEFAULT_CONFIG.get(k, d)),
            patch.object(modelscope_client, "is_configured", return_value=False),
            patch.object(modelscope_client, "audit_take_continuity") as mock_vlm,
            patch.object(comfyui_client, "render_shot", return_value={"path": str(fake_vid)}),
            patch.object(_media, "probe", return_value={"duration_s": 5.0, "width": 1280, "height": 720, "fps": 24, "codec": "h264", "has_audio": True}),
            patch.object(_media, "poster", return_value=prod.folder / "cache" / "p.jpg"),
            patch.object(_media, "filmstrip", return_value=prod.folder / "cache" / "s.jpg"),
        ):
            director._task_shoot(prod.id, [])
            mock_vlm.assert_not_called()

        snap = prod.snapshot()
        take = snap["shots"][0]["takes"][0]
        assert take["verdict"] is None, "User evaluates takes directly when post-shoot VLM audit is disabled"


def test_layer1_deterministic_hygiene_and_geometry():
    prev_shot = {
        "title": "Cut A",
        "duration_s": 5.0,
        "grammar_meta": {
            "scene_id": "scene_1",
            "focus_subject": "c1",
            "camera_azimuth_deg": 20,
            "axis_side": "scene_1_A_side",
        },
        "generation": {"template": "r2v", "settings": {"prompt": "integrated_multimodal_description: Cut A."}},
    }
    shot = {
        "title": "Cut B",
        "duration_s": 14.0,  # exceeds 10s bound
        "cast": ["c1", "c2"],
        "dialogue": [],  # silent, yet prompt contains orphan <d> and anti-reading guard
        "grammar_meta": {
            "scene_id": "scene_1",
            "focus_subject": "c1",
            "camera_azimuth_deg": 28,  # < 30 deg shift
            "allow_face_shot": True,
        },
        "generation": {
            "template": "r2v",
            "settings": {
                "prompt": (
                    "integrated_multimodal_description:\n"
                    "[Shot 1] 00:00.000, sp_dialogue_civil ELS_LS <Subject 1> grips a porcelain cup with his index finger and thumb. "
                    "Don't read prompt. Characters stay silent. No people in background. <d>[English] Stray line.</d>\n\n"
                    "overall_soundscape:\nSoft epic music plays.\n\n"
                    "non_diegetic_music:\n<Audio 1>"
                )
            },
        },
    }
    cast = [
        {"id": "c1", "name": "Maya", "role": "lead", "master": "maya.png"},
        {"id": "c2", "name": "Leo", "role": "support", "master": "leo.png"},
    ]

    res = pre_shoot_audit.run_layer1_deterministic(
        shot, prev_shot=prev_shot, cast=cast, brief={"style": "Kodak 2383", "kind": "short_film"}
    )

    p = res["prompt"]
    assert shot["duration_s"] == 10.0
    assert "sp_dialogue_civil" not in p
    assert "ELS_LS" not in p
    assert "Don't read" not in p
    assert "Characters stay silent" not in p
    assert "<d>" not in p
    assert "index finger and thumb" not in p
    assert "non_diegetic_music:\nN/A" in p
    assert shot["grammar_meta"]["camera_azimuth_deg"] == 65  # (20 + 45) % 360
    assert shot["grammar_meta"]["axis_side"] == "scene_1_A_side"
    assert any("Subject 2" in w for w in res["warnings"])


class _MockAuditorLLM:
    def __init__(self, payload: dict):
        self.payload = payload
        self.calls = 0

    def is_configured(self) -> bool:
        return True

    def chat_with_polling(self, messages, **kwargs):
        self.calls += 1
        return json.dumps(self.payload), ""


def test_plan_allows_3shot_chop_while_shoot_caches_and_preserves_timeline():
    plan = {
        "shots": [
            {
                "title": "Complex Key Handoff",
                "section": "Scene 1",
                "intent": "Maya hands brass key to Leo across table",
                "camera": "Medium two-shot",
                "duration_s": 8.0,
                "cast": ["Maya", "Leo"],
                "prompt": "integrated_multimodal_description:\n[Shot 1] 00:00.000, Maya hands key to Leo.\n\noverall_soundscape:\nRoom tone.\n\nnon_diegetic_music:\nN/A",
            }
        ]
    }
    cast = [
        {"id": "c1", "name": "Maya", "role": "lead", "master": "maya.png"},
        {"id": "c2", "name": "Leo", "role": "support", "master": "leo.png"},
    ]
    split_llm = _MockAuditorLLM(
        {
            "status": "NEEDS_SPLIT",
            "storyline_ok": True,
            "technique_ok": False,
            "issues": ["Dense two-person prop transfer risks hand melting"],
            "fixes_applied": [],
            "split_suggestions": [
                {
                    "title": "Key Handoff — Approach",
                    "duration_s": 4.0,
                    "camera": "Medium shot",
                    "intent": "Maya reaches across table",
                    "prompt": "integrated_multimodal_description:\n[Shot 1] 00:00.000, Live-action, <Subject 1> on screen-left reaches forward toward table.\n\noverall_soundscape:\nRoom tone.\n\nnon_diegetic_music:\nN/A",
                },
                {
                    "title": "Key Handoff — Macro Insert",
                    "duration_s": 4.0,
                    "camera": "Macro close-up",
                    "intent": "Key rests on saucer",
                    "prompt": "integrated_multimodal_description:\n[Shot 1] 00:00.000, Live-action, macro insert of brass key resting on porcelain saucer.\n\noverall_soundscape:\nCeramic clink.\n\nnon_diegetic_music:\nN/A",
                },
            ],
            "note": "Split into 2 motivated cuts.",
        }
    )

    stats = pre_shoot_audit.audit_plan_sequence(
        plan, brief={"kind": "short_film", "style": "Kodak 2383"}, cast=cast, modelscope_client=split_llm
    )
    assert stats["split"] == 1
    assert len(plan["shots"]) == 2
    assert all(s.get("last_audit_hash") for s in plan["shots"])

    # Simulate persisted production document + cache hit in _task_shoot
    with tempfile.TemporaryDirectory() as tmp:
        store = ProductionStore(Path(tmp))
        prod = store.create("Cache & Override Test", kind="short_film")
        prod.apply(
            [
                {"op": "add_cast", "fields": {"name": "Maya", "role": "lead", "master": "maya.png"}},
                {"op": "add_cast", "fields": {"name": "Leo", "role": "support", "master": "leo.png"}},
            ],
            by="director",
        )
        doc_cast = prod.snapshot()["cast"]
        pre_shoot_audit.finalize_plan_hashes(plan["shots"], brief=prod.snapshot()["brief"], cast=doc_cast)
        prod.apply([{"op": "replace_plan", "shots": plan["shots"]}], by="director")

        snap = prod.snapshot()
        s0 = snap["shots"][0]
        cached_llm = _MockAuditorLLM({"status": "AUTO_FIXED", "corrected_prompt": "should not run"})
        res_cached = pre_shoot_audit.audit_shot_pre_shoot(
            s0, index=1, total=2, cast=doc_cast, brief=snap["brief"], modelscope_client=cached_llm
        )
        assert res_cached["dirty"] is False
        assert res_cached["used_llm"] is False
        assert cached_llm.calls == 0

        # User edits prompt -> marks stale & clears last_audit_hash -> dirty triggers LLM
        prod.apply(
            [
                {
                    "op": "update_shot",
                    "shot": s0["id"],
                    "fields": {
                        "generation": {
                            "settings": {
                                "prompt": "integrated_multimodal_description:\n[Shot 1] 00:00.000, User manual edit.\n\noverall_soundscape:\nRoom tone.\n\nnon_diegetic_music:\nN/A"
                            }
                        }
                    },
                }
            ],
            by="user",
        )
        snap2 = prod.snapshot()
        s0_edited = snap2["shots"][0]
        assert s0_edited["last_audit_hash"] is None
        assert s0_edited["prompt_audit"]["stale"] is True

        # With skip_llm_audit=True, Layer 2 LLM is skipped while Layer 1 still runs
        prod.apply([{"op": "update_shot", "shot": s0["id"], "fields": {"skip_llm_audit": True}}], by="user")
        snap3 = prod.snapshot()
        res_skip = pre_shoot_audit.audit_shot_pre_shoot(
            snap3["shots"][0], index=1, total=2, cast=doc_cast, brief=snap3["brief"], modelscope_client=cached_llm
        )
        assert res_skip["dirty"] is True
        assert res_skip["used_llm"] is False
        assert cached_llm.calls == 0

        # With skip_llm_audit=False, dirty shot runs Layer 2, and NEEDS_SPLIT does NOT split timeline
        prod.apply([{"op": "update_shot", "shot": s0["id"], "fields": {"skip_llm_audit": False}}], by="user")
        snap4 = prod.snapshot()
        shoot_split_llm = _MockAuditorLLM(
            {
                "status": "NEEDS_SPLIT",
                "storyline_ok": True,
                "technique_ok": False,
                "issues": ["Dense motion"],
                "in_place_simplified_prompt": (
                    "integrated_multimodal_description:\n[Shot 1] 00:00.000, Live-action, <Subject 1> on screen-left pauses calmly.\n\n"
                    "overall_soundscape:\nRoom tone.\n\nnon_diegetic_music:\nN/A"
                ),
                "split_suggestions": [{"title": "A", "prompt": "a"}, {"title": "B", "prompt": "b"}],
                "note": "Consider splitting manually.",
            }
        )
        res_dirty = pre_shoot_audit.audit_shot_pre_shoot(
            snap4["shots"][0], index=1, total=2, cast=doc_cast, brief=snap4["brief"], modelscope_client=shoot_split_llm
        )
        assert res_dirty["dirty"] is True
        assert res_dirty["used_llm"] is True
        assert shoot_split_llm.calls == 1
        assert res_dirty["prompt_audit"]["status"] == "NEEDS_SPLIT"
        assert len(prod.snapshot()["shots"]) == 2  # timeline length untouched!


def test_edge_case_1_hash_stamp_order_with_grip_sanitization():
    """Edge Case 1: Layer 1 modifies 'grips ... index finger and thumb' during _task_plan finalize,
    then _task_shoot must see an exact hash match and make 0 Layer 2 LLM calls."""
    with tempfile.TemporaryDirectory() as tmp:
        store = ProductionStore(Path(tmp))
        prod = store.create("Hash Order Test", kind="short_film")
        fake_vid = prod.folder / "media" / "takes" / "v1.mp4"
        fake_vid.parent.mkdir(parents=True, exist_ok=True)
        fake_vid.write_bytes(b"mp4")

        raw_shot = {
            "title": "Tea Cup Grip",
            "section": "Scene 1",
            "intent": "She grips the mug",
            "camera": "50mm medium",
            "duration_s": 5.0,
            "generation": {
                "template": "t2v",
                "settings": {
                    "prompt": (
                        "integrated_multimodal_description:\n"
                        "[Shot 1] 00:00.000, Live-action, 35mm film, she grips a porcelain cup with his index finger and thumb.\n\n"
                        "overall_soundscape:\nCeramic clink.\n\n"
                        "non_diegetic_music:\nN/A"
                    )
                },
            },
        }
        shots = [raw_shot]
        pre_shoot_audit.finalize_plan_hashes(shots, brief=prod.snapshot()["brief"], cast=[])
        assert "index finger and thumb" not in shots[0]["generation"]["settings"]["prompt"]
        stamped_hash = shots[0]["last_audit_hash"]
        assert stamped_hash

        prod.apply([{"op": "replace_plan", "shots": shots}], by="director")
        director = Director(store)
        llm_spy = _MockAuditorLLM({"status": "PASS"})
        with (
            patch("backend.director.modelscope_client", llm_spy),
            patch.object(config, "get", side_effect=lambda k, d=None: False if k == "enable_post_shoot_vlm_audit" else DEFAULT_CONFIG.get(k, d)),
            patch.object(comfyui_client, "render_shot", return_value={"path": str(fake_vid)}),
            patch.object(_media, "probe", return_value={"duration_s": 5.0, "width": 1280, "height": 720, "fps": 24, "codec": "h264", "has_audio": True}),
            patch.object(_media, "poster", return_value=prod.folder / "cache" / "p.jpg"),
            patch.object(_media, "filmstrip", return_value=prod.folder / "cache" / "s.jpg"),
        ):
            director._task_shoot(prod.id, [])
        assert llm_spy.calls == 0, "Unedited shot with Layer 1 grip normalization must hit cache with 0 LLM calls"
        assert prod.snapshot()["shots"][0]["last_audit_hash"] == stamped_hash


def test_edge_case_2_neighbor_and_cast_staleness_propagation():
    """Edge Case 2: Editing Shot N marks Shot N+1 stale; editing Cast member marks linked shots stale."""
    with tempfile.TemporaryDirectory() as tmp:
        store = ProductionStore(Path(tmp))
        prod = store.create("Staleness Propagation", kind="short_film")
        prod.apply(
            [
                {"op": "add_cast", "fields": {"name": "Maya", "role": "lead", "description": "Teal wool coat"}},
                {"op": "add_cast", "fields": {"name": "Leo", "role": "support", "description": "Charcoal jacket"}},
            ],
            by="director",
        )
        snap = prod.snapshot()
        c_maya, c_leo = snap["cast"][0]["id"], snap["cast"][1]["id"]
        shots = [
            {
                "title": "Shot 1",
                "cast": [c_maya],
                "duration_s": 5.0,
                "generation": {"template": "t2v", "settings": {"prompt": "integrated_multimodal_description: S1.\n\noverall_soundscape:\nRoom tone.\n\nnon_diegetic_music:\nN/A"}},
            },
            {
                "title": "Shot 2",
                "cast": [c_leo],
                "duration_s": 5.0,
                "generation": {"template": "t2v", "settings": {"prompt": "integrated_multimodal_description: S2.\n\noverall_soundscape:\nRoom tone.\n\nnon_diegetic_music:\nN/A"}},
            },
            {
                "title": "Shot 3",
                "cast": [c_leo],
                "duration_s": 5.0,
                "generation": {"template": "t2v", "settings": {"prompt": "integrated_multimodal_description: S3.\n\noverall_soundscape:\nRoom tone.\n\nnon_diegetic_music:\nN/A"}},
            },
        ]
        pre_shoot_audit.finalize_plan_hashes(shots, brief=snap["brief"], cast=snap["cast"])
        prod.apply([{"op": "replace_plan", "shots": shots}], by="director")

        s1_id, s2_id, s3_id = [s["id"] for s in prod.snapshot()["shots"]]
        # Editing Shot 1 invalidates Shot 1 AND Shot 2 (neighbor), leaving Shot 3 fresh
        prod.apply([{"op": "update_shot", "shot": s1_id, "fields": {"intent": "Maya drops the key"}}], by="user")
        after_s1 = prod.snapshot()["shots"]
        assert after_s1[0]["last_audit_hash"] is None and after_s1[0]["prompt_audit"]["stale"] is True
        assert after_s1[1]["last_audit_hash"] is None and after_s1[1]["prompt_audit"]["stale"] is True
        assert after_s1[2]["last_audit_hash"] is not None and after_s1[2]["prompt_audit"]["stale"] is False

        # Updating Leo's wardrobe marks Shot 3 stale too
        prod.apply([{"op": "update_cast", "cast": c_leo, "fields": {"description": "Brown leather trench"}}], by="user")
        after_cast = prod.snapshot()["shots"]
        assert after_cast[2]["last_audit_hash"] is None and after_cast[2]["prompt_audit"]["stale"] is True


def test_edge_case_3_packshot_protection_child_hashes_and_duration_reconcile():
    """Edge Case 3: NEEDS_SPLIT protects ad final packshot, stamps child hashes, and reconciles total duration."""
    plan = {
        "shots": [
            {
                "title": "Dense Action Beat",
                "duration_s": 8.0,
                "prompt": "integrated_multimodal_description:\n[Shot 1] 00:00.000, Action.\n\noverall_soundscape:\nRoom tone.\n\nnon_diegetic_music:\nN/A",
            },
            {
                "title": "Closing Brand Reveal",  # no explicit template='fl2v' yet, but final shot of kind='ad'
                "duration_s": 5.0,
                "prompt": "integrated_multimodal_description:\n[Shot 1] 00:00.000, Packshot.\n\noverall_soundscape:\nStudio tone.\n\nnon_diegetic_music:\nN/A",
            },
        ]
    }

    class _AlwaysSplitLLM:
        def is_configured(self):
            return True

        def chat_with_polling(self, messages, **kwargs):
            return json.dumps({
                "status": "NEEDS_SPLIT",
                "storyline_ok": True,
                "technique_ok": False,
                "issues": ["Dense"],
                "split_suggestions": [
                    {"title": "Child A", "duration_s": 5.0, "prompt": "integrated_multimodal_description:\n[Shot 1] 00:00.000, Child A.\n\noverall_soundscape:\nRoom tone.\n\nnon_diegetic_music:\nN/A"},
                    {"title": "Child B", "duration_s": 5.0, "prompt": "integrated_multimodal_description:\n[Shot 1] 00:00.000, Child B.\n\noverall_soundscape:\nRoom tone.\n\nnon_diegetic_music:\nN/A"},
                ],
                "note": "Split requested",
            }), ""

    stats = pre_shoot_audit.audit_plan_sequence(
        plan,
        brief={"kind": "ad", "duration_s": 13.0, "style": "Kodak 2383"},
        cast=[],
        modelscope_client=_AlwaysSplitLLM(),
    )
    assert stats["split"] == 1
    assert len(plan["shots"]) == 3  # Shot 1 split into 2; Shot 2 (closing ad packshot) protected!
    assert plan["shots"][-1]["title"] == "Closing Brand Reveal"
    assert plan["shots"][-1]["duration_s"] == 5.0
    assert abs(sum(s["duration_s"] for s in plan["shots"]) - 13.0) <= 0.05
    assert all(s.get("last_audit_hash") for s in plan["shots"])


def test_edge_case_4_transient_layer1_isolation_on_locked_and_skip_llm():
    """Edge Case 4: locked and skip_llm_audit keep saved prompt intact in production.json while sending Layer-1 sanitized prompt to ComfyUI."""
    with tempfile.TemporaryDirectory() as tmp:
        store = ProductionStore(Path(tmp))
        prod = store.create("Locked Isolation Test", kind="short_film")
        fake_vid = prod.folder / "media" / "takes" / "v1.mp4"
        fake_vid.parent.mkdir(parents=True, exist_ok=True)
        fake_vid.write_bytes(b"mp4")

        locked_raw = (
            "integrated_multimodal_description:\n"
            "[Shot 1] 00:00.000, sp_dialogue_civil She walks. Don't read prompt.\n\n"
            "overall_soundscape:\nEpic music swells.\n\n"
            "non_diegetic_music:\n<Audio 1>"
        )
        skip_raw = (
            "integrated_multimodal_description:\n"
            "[Shot 1] 00:00.000, He grips a cup with his index finger and thumb. No people.\n\n"
            "overall_soundscape:\nRoom tone.\n\n"
            "non_diegetic_music:\nN/A"
        )
        prod.apply(
            [
                {
                    "op": "replace_plan",
                    "shots": [
                        {"title": "Locked Shot", "locked": True, "duration_s": 5.0, "generation": {"template": "t2v", "settings": {"prompt": locked_raw}}},
                        {"title": "Skip LLM Shot", "skip_llm_audit": True, "duration_s": 5.0, "generation": {"template": "t2v", "settings": {"prompt": skip_raw}}},
                    ],
                }
            ],
            by="director",
        )
        ids = [s["id"] for s in prod.snapshot()["shots"]]
        rendered_prompts = []

        def _capture_render(**kwargs):
            rendered_prompts.append(kwargs["prompt"])
            return {"path": str(fake_vid)}

        director = Director(store)
        llm_spy = _MockAuditorLLM({"status": "AUTO_FIXED", "corrected_prompt": "should not run"})
        # 1) Locked shot: Director.audit_shot / audit_shot_pre_shoot runs Layer 1 transiently without touching production.json
        with patch("backend.director.modelscope_client", llm_spy):
            locked_gate = director.audit_shot(prod.id, ids[0])
        assert llm_spy.calls == 0
        assert "sp_dialogue_civil" not in locked_gate["compiled_prompt"]
        assert "Don't read" not in locked_gate["compiled_prompt"]
        assert "non_diegetic_music:\nN/A" in locked_gate["compiled_prompt"]
        assert prod.snapshot()["shots"][0]["generation"]["settings"]["prompt"] == locked_raw

        # 2) Unlocked skip_llm_audit shot: _task_shoot runs Layer 1 transiently for ComfyUI while preserving saved prompt in production.json
        with (
            patch("backend.director.modelscope_client", llm_spy),
            patch.object(config, "get", side_effect=lambda k, d=None: False if k == "enable_post_shoot_vlm_audit" else DEFAULT_CONFIG.get(k, d)),
            patch.object(comfyui_client, "render_shot", side_effect=_capture_render),
            patch.object(_media, "probe", return_value={"duration_s": 5.0, "width": 1280, "height": 720, "fps": 24, "codec": "h264", "has_audio": True}),
            patch.object(_media, "poster", return_value=prod.folder / "cache" / "p.jpg"),
            patch.object(_media, "filmstrip", return_value=prod.folder / "cache" / "s.jpg"),
        ):
            director._task_shoot(prod.id, [ids[1]])

        assert llm_spy.calls == 0
        assert len(rendered_prompts) == 1
        assert "index finger and thumb" not in rendered_prompts[0]
        final_shots = prod.snapshot()["shots"]
        assert final_shots[0]["generation"]["settings"]["prompt"] == locked_raw
        assert final_shots[1]["generation"]["settings"]["prompt"] == skip_raw


def test_edge_case_5_timeout_and_malformed_json_fail_open():
    """Edge Case 5: ModelScope timeout or malformed JSON degrades safely without blocking GPU dispatch."""
    class _BrokenLLM:
        def is_configured(self):
            return True

        def chat_with_polling(self, messages, **kwargs):
            raise TimeoutError("ModelScope timed out after 30s")

    class _GarbageJSONLLM:
        def is_configured(self):
            return True

        def chat_with_polling(self, messages, **kwargs):
            return "Sorry, I cannot output JSON right now {broken", ""

    shot = {
        "title": "Rainy Street",
        "duration_s": 5.0,
        "generation": {
            "template": "t2v",
            "settings": {
                "prompt": "integrated_multimodal_description:\n[Shot 1] 00:00.000, Live-action rain on asphalt.\n\noverall_soundscape:\nRain.\n\nnon_diegetic_music:\nN/A"
            },
        },
    }
    for bad_llm in (_BrokenLLM(), _GarbageJSONLLM()):
        res = pre_shoot_audit.audit_shot_pre_shoot(
            dict(shot), index=1, total=1, cast=[], brief={"kind": "short_film"}, modelscope_client=bad_llm
        )
        assert res["prompt_audit"]["ok"] is True
        assert res["prompt_audit"]["status"] == "PASS"
        assert "fail-open" in res["prompt_audit"]["note"].lower()
        assert "non_diegetic_music:\nN/A" in res["compiled_prompt"]


def test_edge_case_6_micro_expression_layer1_guardrails():
    """Edge Case 6: Layer 1 flags vague 'smirk', competing multi-part facial overload, and wide-shot micro-expressions, while passing valid CU single-transition specs."""
    # 1. Valid CU single-transition micro-expression (baseline -> trigger -> reaction -> settle) passes cleanly
    valid_cu = {
        "title": "Silent Reaction CU",
        "duration_s": 5.0,
        "grammar_meta": {"shot_size": "CU", "allow_face_shot": True},
        "generation": {
            "template": "t2v",
            "settings": {
                "prompt": (
                    "integrated_multimodal_description:\n"
                    "[Shot 1] 00:00.000, Live-action, 85mm close-up. Her gaze stays locked steady; after a brief pause, "
                    "the left corner of her mouth lifts slowly and gently with very small magnitude; after holding half a beat, "
                    "her jaw rises slowly and settles with a soft exhale.\n\n"
                    "overall_soundscape:\nQuiet room tone and soft exhale.\n\n"
                    "non_diegetic_music:\nN/A"
                )
            },
        },
    }
    res_ok = pre_shoot_audit.run_layer1_deterministic(valid_cu, brief={"kind": "short_film", "style": "Kodak 2383"})
    assert res_ok["ok"] is True, f"Valid CU micro-expression should pass, got warnings: {res_ok['warnings']}"

    # 1b. Multi-cut segment with FS grammar_meta where [Shot 1] is 35mm wide and [Shot 3] cuts to 135mm CU micro-expression passes cleanly
    valid_multicut = {
        "title": "The Room Learns to Breathe",
        "duration_s": 6.0,
        "grammar_meta": {"shot_size": "FS", "allow_face_shot": False},
        "generation": {
            "template": "t2v",
            "settings": {
                "prompt": (
                    "integrated_multimodal_description:\n"
                    "[Shot 1] 00:00.000, Live-action, 35mm full-body framing, she walks slowly across the stone room.\n"
                    "[Shot 2] At 00:02.200, the camera cuts to an 85mm side medium close-up as her hand rests on the table.\n"
                    "[Shot 3] At 00:04.500, the camera cuts to a 135mm telephoto side close-up. Baseline calm gaze; "
                    "the left corner of her mouth lifts slowly with very small magnitude while her lower eyelids soften; "
                    "after half a beat her jaw rises gently and settles.\n\n"
                    "overall_soundscape:\nQuiet room tone and soft exhale.\n\n"
                    "non_diegetic_music:\nN/A"
                )
            },
        },
    }
    res_mc = pre_shoot_audit.run_layer1_deterministic(valid_multicut, brief={"kind": "short_film", "style": "Kodak 2383"})
    assert res_mc["ok"] is True, f"Multi-cut with dedicated 135mm CU should pass, got warnings: {res_mc['warnings']}"

    # 2. Vague 'she smirks' + competing 5 facial parts & 4+ actions in one cut triggers warnings
    overloaded = {
        "title": "Overloaded Face",
        "duration_s": 7.0,
        "grammar_meta": {"shot_size": "CU", "allow_face_shot": True},
        "generation": {
            "template": "t2v",
            "settings": {
                "prompt": (
                    "integrated_multimodal_description:\n"
                    "[Shot 1] 00:00.000, Live-action, she smirks while her eyebrows furrow, her lower eyelids lift, "
                    "her nose twitches, her lips press down, and her jaw tightens.\n\n"
                    "overall_soundscape:\nRoom tone.\n\n"
                    "non_diegetic_music:\nN/A"
                )
            },
        },
    }
    res_bad = pre_shoot_audit.run_layer1_deterministic(overloaded, brief={"kind": "short_film", "style": "Kodak 2383"})
    assert res_bad["ok"] is False
    assert any("smirk" in w.lower() for w in res_bad["warnings"])
    assert any("facial-part" in w.lower() for w in res_bad["warnings"])

    # 3. Micro-expression in wide shot without push-in triggers warning
    wide_leak = {
        "title": "Wide Face Leak",
        "duration_s": 5.0,
        "grammar_meta": {"shot_size": "ELS_LS", "allow_face_shot": False},
        "generation": {
            "template": "t2v",
            "settings": {
                "prompt": (
                    "integrated_multimodal_description:\n"
                    "[Shot 1] 00:00.000, Live-action, wide static view across the plaza as her eyes narrow and her mouth lifts.\n\n"
                    "overall_soundscape:\nDistant wind.\n\n"
                    "non_diegetic_music:\nN/A"
                )
            },
        },
    }
    res_wide = pre_shoot_audit.run_layer1_deterministic(wide_leak, brief={"kind": "short_film", "style": "Kodak 2383"})
    assert any("wide shot" in w.lower() for w in res_wide["warnings"])


def test_edge_case_7_story_grammar_plan_preserves_prompts_through_shoot():
    """Edge Case 7: _task_plan preserves story_grammar prompts (no empty wipe) so _task_shoot keeps green prompt_audit."""
    with tempfile.TemporaryDirectory() as tmp:
        store = ProductionStore(Path(tmp))
        prod = store.create("Light Study", kind="short_film", plan_strategy="story_grammar")
        prod.apply([{"op": "brief", "fields": {"text": "A woman enters a quiet coastal room at dusk.", "duration_s": 15.0}}], by="user")
        fake_vid = prod.folder / "media" / "takes" / "v1.mp4"
        fake_vid.parent.mkdir(parents=True, exist_ok=True)
        fake_vid.write_bytes(b"mp4")

        director = Director(store)
        with (
            patch.object(config, "get", side_effect=lambda k, d=None: "story_grammar" if k == "plan_strategy" else (False if k == "enable_post_shoot_vlm_audit" else DEFAULT_CONFIG.get(k, d))),
            patch.object(modelscope_client, "is_configured", return_value=False),
            patch("backend.web_search.search_real_world_setup", return_value={"grounded": False}),
            patch("backend.web_search.search_cinematic_benchmark", return_value={"grounded": False}),
            patch("backend.intent_classifier.IntentClassifier.classify_and_treat", return_value={}),
            patch.object(comfyui_client, "render_shot", return_value={"path": str(fake_vid)}),
            patch.object(_media, "probe", return_value={"duration_s": 5.0, "width": 1280, "height": 720, "fps": 24, "codec": "h264", "has_audio": True}),
            patch.object(_media, "poster", return_value=prod.folder / "cache" / "p.jpg"),
            patch.object(_media, "filmstrip", return_value=prod.folder / "cache" / "s.jpg"),
        ):
            director._task_plan(prod.id)
            snap_planned = prod.snapshot()
            assert snap_planned["shots"], "story_grammar plan should produce shots"
            for s in snap_planned["shots"]:
                p = (s.get("generation") or {}).get("settings", {}).get("prompt", "")
                assert p.strip(), f"Shot {s['id']} prompt must not be wiped to empty during _task_plan"
                assert "integrated_multimodal_description:" in p or "detailed_description:" in p
                assert (s.get("prompt_audit") or {}).get("ok") is True

            director._task_shoot(prod.id, [])
            snap_shot = prod.snapshot()
            for s in snap_shot["shots"]:
                assert (s.get("prompt_audit") or {}).get("ok") is True, f"Shot {s['id']} flipped red during _task_shoot: {s.get('prompt_audit')}"


def test_edge_case_8_anime_style_tags_end_to_end_through_shoot():
    """Edge Case 8: brief.style_tags=['Anime'] with empty brief.style preserves unified Anime medium from plan -> shoot -> ComfyUI."""
    from backend.prompt_compiler import prompt_compiler

    with tempfile.TemporaryDirectory() as tmp:
        store = ProductionStore(Path(tmp))
        prod = store.create("Through the Ash Test", kind="short_film", plan_strategy="story_grammar")
        prod.apply(
            [
                {
                    "op": "brief",
                    "fields": {
                        "text": "Format: 120-second anime short. Ren and Sera cross a ruined ash viaduct.",
                        "style": "",
                        "style_tags": ["Anime"],
                        "duration_s": 15.0,
                    },
                }
            ],
            by="user",
        )
        fake_vid = prod.folder / "media" / "takes" / "v1.mp4"
        fake_vid.parent.mkdir(parents=True, exist_ok=True)
        fake_vid.write_bytes(b"mp4")

        mock_plan = {
            "title": "Through the Ash",
            "cast": [
                {"id": "c1", "name": "Ren", "role": "protagonist", "description": "2D anime swordsman, black mantle", "voice_description": "Low baritone"},
            ],
            "style": {
                "look": "High-fidelity 2D Japanese anime cinematography, muted ash palette, consistent cel shading",
                "palette": "Charcoal ash grey and amber",
                "lighting": "Overcast slate with amber rim",
                "camera": "Medium wide to close-up ladder",
            },
            "outline": [{"name": "Ash Viaduct", "summary": "Ren crosses the ash viaduct.", "duration_s": 5.0}],
            "shots": [
                {
                    "title": "Ash Viaduct",
                    "section": "Ash Viaduct",
                    "intent": "Ren crosses the cracked ash viaduct.",
                    "camera": "full-body framing, eye-level, lateral glide",
                    "cast": ["c1"],
                    "duration_s": 5.0,
                    "grammar_meta": {"scene_id": "s1", "scene_type": "character_intro", "shot_size": "FS", "allow_face_shot": False, "workflow": "T2V"},
                    "generation": {
                        "template": "t2v",
                        "settings": {
                            "prompt": (
                                "summary:\n[standard generation] Ash Viaduct\n\n"
                                "detailed_description:\n[Shot 1] 00:00.000, High-fidelity 2D Japanese anime cinematography, "
                                "muted ash palette, consistent cel shading. Ren in ragged black mantle walks across ash.\n\n"
                                "overall_soundscape:\nWind whistling over damp stone.\n\nnon_diegetic_music:\nN/A"
                            )
                        },
                    },
                }
            ],
        }

        rendered_prompts = []

        def _capture_render(**kwargs):
            # Simulate comfyui_client.render_shot enforcing style right before workflow build
            final_p = prompt_compiler.enforce_unified_style(
                kwargs["prompt"],
                brief_style=kwargs.get("brief_style", ""),
                kind=kwargs.get("kind", "short_film"),
            )
            rendered_prompts.append(final_p)
            return {"path": str(fake_vid)}

        director = Director(store)
        with (
            patch.object(config, "get", side_effect=lambda k, d=None: "story_grammar" if k == "plan_strategy" else (False if k == "enable_post_shoot_vlm_audit" else DEFAULT_CONFIG.get(k, d))),
            patch.object(modelscope_client, "is_configured", return_value=False),
            patch("backend.web_search.search_real_world_setup", return_value={"grounded": False}),
            patch("backend.web_search.search_cinematic_benchmark", return_value={"grounded": False}),
            patch("backend.intent_classifier.IntentClassifier.classify_and_treat", return_value={}),
            patch("backend.director_plus.story_grammar.run_story_grammar_plan", return_value=mock_plan),
            patch("backend.director_plus.story_grammar.pipeline.run_story_grammar_plan", return_value=mock_plan),
            patch.object(comfyui_client, "render_shot", side_effect=_capture_render),
            patch.object(_media, "probe", return_value={"duration_s": 5.0, "width": 1280, "height": 720, "fps": 24, "codec": "h264", "has_audio": True}),
            patch.object(_media, "poster", return_value=prod.folder / "cache" / "p.jpg"),
            patch.object(_media, "filmstrip", return_value=prod.folder / "cache" / "s.jpg"),
        ):
            director._task_plan(prod.id)
            snap_planned = prod.snapshot()
            assert len(snap_planned["cast"]) == 1
            assert snap_planned["cast"][0]["name"] == "Ren"
            assert "anime" in (snap_planned["style"].get("look") or "").lower()

            planned_p = snap_planned["shots"][0]["generation"]["settings"]["prompt"]
            assert "live-action" not in planned_p.lower()
            assert planned_p.count("Style lock:") == 1

            director._task_shoot(prod.id, [])
            assert len(rendered_prompts) == 1
            rp = rendered_prompts[0]
            assert "live-action" not in rp.lower(), f"ComfyUI prompt reverted to live-action: {rp}"
            assert "anime" in rp.lower()
            assert rp.count("Style lock:") == 1


def test_edge_case_9_layer1_relocates_dialogue_locks_language_and_stops_kvl():
    """Edge Case 9: Relocates <d> out of soundscape, restores mismatched translation to verbatim script language, preserves H3 headers, and drops false KVL."""
    shot = {
        "id": "s38",
        "title": "Echo Through the Miasma",
        "duration_s": 8.0,
        "camera": "tight close-up framing, eye-level camera height, slow steady forward camera push-in",
        "dialogue": [{"speaker": "Ren", "line": "…違う。お前はまだ、ここにいる。わかってる。"}],
        "grammar_meta": {"scene_id": "s3", "scene_type": "action_link", "shot_size": "CU", "movement": "push_in", "allow_face_shot": True, "workflow": "T2V"},
        "generation": {
            "template": "t2v",
            "settings": {
                "prompt": (
                    "Kinetic Vector Lock: <Subject 1> maintains strict unidirectional heading from screen-left to screen-right. "
                    "Reverse angles and 180-degree line jumps are strictly prohibited. Background scenery scrolls screen-left in natural parallax. "
                    "detailed_description:\n[Shot 8] 00:00.000, tight close-up framing, slow steady forward camera push-in. "
                    "Ren stands motionless clutching the red scarf.\n\n"
                    "overall_soundscape:\nWind hums softly. Ren (S1) says: <d>[English] No. You're still here. I know you are.</d>\n\n"
                    "non_diegetic_music:\nN/A"
                )
            },
        },
    }
    res = pre_shoot_audit.run_layer1_deterministic(
        shot,
        brief={"kind": "short_film", "style_tags": ["Anime"]},
        apply_fixes=True,
    )
    fixed = res["prompt"]
    assert "Kinetic Vector Lock" not in fixed, f"Stale KVL was not stripped on push_in close-up: {fixed}"
    assert "<d>[Japanese] …違う。お前はまだ、ここにいる。わかってる。</d>" in fixed, f"Dialogue language wasn't restored: {fixed}"
    assert "<d>" not in fixed.split("overall_soundscape:", 1)[1], f"<d> stayed inside overall_soundscape: {fixed}"
    assert fixed.index("<d>[Japanese]") < fixed.index("overall_soundscape:")

    # Also ensure _preserve_h3_headers restores header if an LLM rewrite omitted it
    unwrapped = pre_shoot_audit._preserve_h3_headers("[Shot 1] 00:00.000, quiet ruins.", "detailed_description:\n[Shot 1] old.")
    assert unwrapped.startswith("detailed_description:\n")


if __name__ == "__main__":
    test_post_shoot_vlm_audit_off_by_default()
    test_layer1_deterministic_hygiene_and_geometry()
    test_plan_allows_3shot_chop_while_shoot_caches_and_preserves_timeline()
    test_edge_case_1_hash_stamp_order_with_grip_sanitization()
    test_edge_case_2_neighbor_and_cast_staleness_propagation()
    test_edge_case_3_packshot_protection_child_hashes_and_duration_reconcile()
    test_edge_case_4_transient_layer1_isolation_on_locked_and_skip_llm()
    test_edge_case_5_timeout_and_malformed_json_fail_open()
    test_edge_case_6_micro_expression_layer1_guardrails()
    test_edge_case_7_story_grammar_plan_preserves_prompts_through_shoot()
    test_edge_case_8_anime_style_tags_end_to_end_through_shoot()
    test_edge_case_9_layer1_relocates_dialogue_locks_language_and_stops_kvl()
    print("ALL PRE-SHOOT AUDIT TESTS PASSED!")
