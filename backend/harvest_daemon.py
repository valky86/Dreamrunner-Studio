"""Background harvester that links ComfyUI renders to Dreamrunner shots as they complete."""
import urllib.request
import json
import time
import uuid
from pathlib import Path
from backend.store import ProductionStore
from backend import media

PROD_ID = "20261104-141756-fortunate"

PROMPT_TO_SHOT = {
    "880618a3-5bd3-4d15-a0a3-0a7068ca026d": ("s106", "Segment 12: Home Entry"),
    "9a893da5-e5a1-493c-baab-587c2bbbb9f7": ("s107", "Segment 13: Dance Prep"),
    "174e4190-d785-4350-a4f2-69b373ffa7df": ("s108", "Segment 14: Dance Movement"),
    "b35c8d25-543d-4f4d-94ea-4704ebc49a5c": ("s109", "Segment 15: Dance Breath"),
    "357cecbc-8dea-419a-9ca6-c3994bcfaafe": ("s110", "Segment 16: Desk Sketch"),
    "e2c02c79-44ee-4bcc-978b-529c32273999": ("s111", "Segment 17: Balcony View"),
    "49e1071d-d3c4-4970-9a62-6e10ff4750b8": ("s112", "Segment 18: Final Smile (Part 1/2)"),
    "809d9487-09b0-414e-a4c3-4b9e6eb365e6": ("s113", "Segment 18: Final Smile (Part 2/2)"),
}

def harvest_once():
    store = ProductionStore("productions")
    prod = store.get(PROD_ID)
    take_dir = prod.folder / "media" / "takes"
    cache_dir = prod.folder / "cache"
    take_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    try:
        r = urllib.request.urlopen("http://127.0.0.1:8188/history", timeout=5)
        hist = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        print(f"[{time.strftime('%X')}] Error querying ComfyUI history: {e}")
        return False

    harvested = 0
    doc = prod.snapshot()
    shots_dict = {s["id"]: s for s in doc.get("shots", [])}

    for pid, (sid, stitle) in list(PROMPT_TO_SHOT.items()):
        shot = shots_dict.get(sid)
        if shot and shot.get("status") == "rendered" and shot.get("takes"):
            continue

        if pid in hist:
            entry = hist[pid]
            if not entry.get("status", {}).get("completed"):
                continue

            outputs = entry.get("outputs", {})
            target_file = None
            for nid, nout in outputs.items():
                for k in ("videos", "video", "gifs", "images"):
                    if k in nout and nout[k]:
                        v = nout[k]
                        target_file = v[0] if isinstance(v, list) else v
                        break
                if target_file:
                    break

            if not target_file:
                continue

            fn = target_file.get("filename")
            subfolder = target_file.get("subfolder", "")
            url = f"http://127.0.0.1:8188/view?filename={urllib.parse.quote(fn)}&subfolder={urllib.parse.quote(subfolder)}&type=output"
            save_path = take_dir / f"take_{uuid.uuid4().hex[:8]}_{fn}"

            print(f"[{time.strftime('%X')}] Harvesting completed {fn} for {sid} ({stitle})...")
            try:
                with urllib.request.urlopen(url, timeout=60) as resp, open(save_path, "wb") as f:
                    f.write(resp.read())

                key = media.cache_key(save_path)
                poster_path = media.poster(save_path, cache_dir / f"{key}.jpg")
                strip_path = media.filmstrip(save_path, cache_dir / f"{key}-strip.jpg")

                take_facts = {
                    "path": prod.rel(save_path),
                    "kind": "video",
                    "duration_s": float(shot.get("duration_s", 12.0)),
                    "note": "Rendered with ComfyUI PIKA H3 (MiniMax H3 ref2va)",
                    "poster": prod.rel(poster_path),
                    "strip": prod.rel(strip_path),
                }

                prod.apply([
                    {"op": "add_take", "shot": sid, "take": take_facts},
                    {"op": "update_shot", "shot": sid, "fields": {"status": "rendered"}}
                ], by="director")
                print(f"[{time.strftime('%X')}] Successfully attached {fn} to {sid} ({stitle})!")
                harvested += 1
            except Exception as dl_err:
                print(f"[{time.strftime('%X')}] Error harvesting {fn} for {sid}: {dl_err}")

    return harvested

if __name__ == "__main__":
    print(f"[{time.strftime('%X')}] Harvester starting loop...")
    while True:
        harvest_once()
        # Check if any remain
        store = ProductionStore("productions")
        prod = store.get(PROD_ID)
        doc = prod.snapshot()
        unrendered = [sid for pid, (sid, stitle) in PROMPT_TO_SHOT.items() if not next((s for s in doc.get("shots", []) if s["id"] == sid), {}).get("takes")]
        if not unrendered:
            print(f"[{time.strftime('%X')}] All shots harvested! Exiting.")
            break
        time.sleep(15)
