# Dreamrunner Timeline Volume Control Integration Test
import sys
from pathlib import Path

# Add project root
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend import production as model
from backend import assemble


def run_tests():
    print("=" * 70)
    print("  [+] STARTING TIMELINE VOLUME CONTROL INTEGRATION TESTS")
    print("=" * 70)

    # 1. Test edit_key sensitivity to volume changes
    print("\n[Step 1/3] Testing edit_key cache invalidation on volume adjustment...")
    sample_doc = {
        "revision": 1,
        "brief": {"aspect": "16:9", "song": None},
        "shots": [
            {
                "id": "s1",
                "takes": [{"id": "t1", "path": "media/takes/t1.mp4", "kind": "video", "duration_s": 4.0}],
                "chosen_take": "t1",
                "included": True,
            }
        ],
        "edit": {
            "audio_mode": "mix",
            "song_start_s": 0.0,
            "audio_tracks": [{"path": "media/soundtracks/bgm.mp3", "gain_db": 0.0, "start_s": 0.0}],
            "subtitles": [],
            "fps": 24,
            "shots_volume": 1.0,
            "sound_volume": 1.0
        }
    }

    k1 = model.edit_key(sample_doc)

    # Change shots_volume
    sample_doc["edit"]["shots_volume"] = 0.5
    k2 = model.edit_key(sample_doc)
    assert k1 != k2, "edit_key must change when shots_volume changes!"

    # Change sound_volume
    sample_doc["edit"]["sound_volume"] = 1.25
    k3 = model.edit_key(sample_doc)
    assert k2 != k3, "edit_key must change when sound_volume changes!"
    print(f"  [✓] Verified: edit_key updates dynamically (k1={k1}, k2={k2}, k3={k3}).")

    # 2. Test apply_ops updating shots_volume and sound_volume
    print("\n[Step 2/3] Testing document operation apply for shots_volume and sound_volume...")
    base_doc = {
        "revision": 1,
        "updated": 1000.0,
        "brief": {"aspect": "16:9"},
        "shots": [],
        "edit": {"audio_mode": "mix"}
    }
    ops = [
        {"op": "edit", "fields": {"shots_volume": 0.75, "sound_volume": 0.40}}
    ]
    updated = model.apply_ops(base_doc, ops)
    assert base_doc["edit"].get("shots_volume") == 0.75, "shots_volume failed to persist in doc"
    assert base_doc["edit"].get("sound_volume") == 0.40, "sound_volume failed to persist in doc"
    print("  [✓] Verified: op 'edit' sets shots_volume and sound_volume correctly.")

    # 3. Test assemble._audio_chain filtergraph weights scaling
    print("\n[Step 3/3] Testing assemble audio filtergraph weights with volume scaling...")

    class MockResolve:
        def __call__(self, p):
            return Path("C:/dummy_not_exists.mp4")

    # Mock clips
    clips = [
        {
            "kind": "video",
            "has_audio": True,
            "sound": True,
            "speed": 1.0,
            "start": 0.0,
            "end": 4.0,
            "sung": False
        }
    ]

    # Test normal volume (1.0 shots, 1.0 sound)
    doc_normal = {
        "brief": {"song": None},
        "edit": {
            "audio_mode": "clips",
            "shots_volume": 1.0,
            "sound_volume": 1.0,
            "audio_tracks": []
        }
    }
    filters_normal = []
    assemble._audio_chain(doc_normal, clips, MockResolve(), [], filters_normal, [0.0], 4.0, None)
    assert any("volume=1.000" in f for f in filters_normal), f"Expected volume=1.000, got: {filters_normal}"

    # Test adjusted volume (0.60 shots)
    doc_scaled = {
        "brief": {"song": None},
        "edit": {
            "audio_mode": "clips",
            "shots_volume": 0.60,
            "sound_volume": 1.0,
            "audio_tracks": []
        }
    }
    filters_scaled = []
    assemble._audio_chain(doc_scaled, clips, MockResolve(), [], filters_scaled, [0.0], 4.0, None)
    assert any("volume=0.600" in f for f in filters_scaled), f"Expected volume=0.600, got: {filters_scaled}"

    # Test muted shots volume (0.0 shots)
    doc_muted = {
        "brief": {"song": None},
        "edit": {
            "audio_mode": "clips",
            "shots_volume": 0.0,
            "sound_volume": 1.0,
            "audio_tracks": []
        }
    }
    filters_muted = []
    res_muted = assemble._audio_chain(doc_muted, clips, MockResolve(), [], filters_muted, [0.0], 4.0, None)
    assert res_muted is None or len(filters_muted) == 0, f"Expected empty filter chain on 0 volume, got: {filters_muted}"

    print("  [✓] Verified: assemble._audio_chain scales volume parameters accurately.")

    print("\n" + "=" * 70)
    print("  [✓] ALL TIMELINE VOLUME CONTROL TESTS PASSED!")
    print("=" * 70)


if __name__ == "__main__":
    run_tests()
