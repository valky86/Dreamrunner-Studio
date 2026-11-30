"""Loader, manifest builder, conflict resolver, and on-demand card injector for directing_kb."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Iterable

import yaml

from .schema import CoreLaw, HardConstraints, Manifest, SkillCard

logger = logging.getLogger("directing_kb")

KB_DIR = Path(__file__).resolve().parent

CATEGORY_DIRS = {
    "scene_pattern": "01_scene_patterns",
    "camera_grammar": "02_camera_grammar",
    "lighting_optics": "03_lighting_optics",
    "edit_rhythm": "04_edit_rhythm",
    "h3_translation": "05_h3_translation",
}

DEFAULT_SCENE_PATTERN = "sp_character_intro"
DEFAULT_LIGHTING_OPTICS = "lo_soft_natural_daylight"


@dataclass(frozen=True)
class DirectingKB:
    core_law: CoreLaw
    manifest: Manifest
    cards: dict[str, SkillCard]

    def manifest_text(self) -> str:
        """Compact Tier 1 index text for Stage 1 Skill Router."""
        lines = [
            "SKILL SELECTION BUDGET: pick exactly 1 scene_pattern, 1 lighting_optics, "
            "0..1 camera_grammar, 0..1 edit_rhythm per scene (h3_translation cards are auto-attached).",
            "",
        ]
        for entry in self.manifest.cards:
            if entry.category == "h3_translation":
                continue
            trig = ", ".join(entry.triggers[:5])
            conf = f" | conflicts: {', '.join(entry.conflicts_with)}" if entry.conflicts_with else ""
            lines.append(
                f"- [{entry.category}] {entry.id}: {entry.when_to_use} (triggers: {trig}{conf})"
            )
        return "\n".join(lines)

    def core_law_text(self) -> str:
        """Tier 0 always-on universal law text (~260 tokens) for Stage 3."""
        law = self.core_law
        ladder = "\n".join(
            f"  {item.index}. {item.code} ({item.name}): {item.purpose}"
            f" [face_allowed={'YES' if item.face_allowed else 'NO'}]"
            for item in law.shot_size_ladder
        )
        rules = "\n".join(f"  - {k}: {v}" for k, v in law.universal_rules.items())
        h3_rules = "\n".join(f"  - {k}: {v}" for k, v in law.minimax_h3_abilities.items())
        hygiene = "\n".join(f"  - {line}" for line in law.prompt_hygiene)
        return (
            f"=== TIER 0 CORE DIRECTING LAW ===\n"
            f"Shot Size Ladder:\n{ladder}\n\n"
            f"Universal Rules:\n{rules}\n\n"
            f"MiniMax-H3 Generation Rules:\n{h3_rules}\n\n"
            f"Prompt Hygiene:\n{hygiene}"
        )


@dataclass
class SceneSkillSelection:
    scene_pattern: str
    lighting_optics: str
    camera_grammar: str | None = None
    edit_rhythm: str | None = None
    h3_translation: list[str] = field(default_factory=list)
    resolutions: list[str] = field(default_factory=list)

    @property
    def all_card_ids(self) -> list[str]:
        ids = [self.scene_pattern, self.lighting_optics]
        if self.camera_grammar:
            ids.append(self.camera_grammar)
        if self.edit_rhythm:
            ids.append(self.edit_rhythm)
        ids.extend(self.h3_translation)
        return ids


def load_kb(kb_dir: Path | None = None) -> DirectingKB:
    """Load and validate core_law.yaml, manifest.yaml, and all YAML cards."""
    root = kb_dir or KB_DIR
    core_raw = yaml.safe_load((root / "core_law.yaml").read_text(encoding="utf-8"))
    manifest_raw = yaml.safe_load((root / "manifest.yaml").read_text(encoding="utf-8"))

    core_law = CoreLaw.model_validate(core_raw)
    manifest = Manifest.model_validate(manifest_raw)

    cards: dict[str, SkillCard] = {}
    for category, subdir in CATEGORY_DIRS.items():
        folder = root / subdir
        if not folder.is_dir():
            raise FileNotFoundError(f"Missing directing_kb category folder: {folder}")
        for yaml_file in sorted(folder.glob("*.yaml")):
            data = yaml.safe_load(yaml_file.read_text(encoding="utf-8"))
            card = SkillCard.model_validate(data)
            if card.id != yaml_file.stem:
                raise ValueError(f"Card id '{card.id}' does not match filename '{yaml_file.name}'")
            if card.category != category:
                raise ValueError(f"Card '{card.id}' category '{card.category}' != folder '{category}'")
            cards[card.id] = card

    # Verify every manifest card exists on disk
    for entry in manifest.cards:
        if entry.id not in cards:
            raise ValueError(f"Manifest entry '{entry.id}' has no matching YAML card")

    return DirectingKB(core_law=core_law, manifest=manifest, cards=cards)


@lru_cache(maxsize=1)
def get_kb() -> DirectingKB:
    return load_kb()


def resolve_scene_cards(
    kb: DirectingKB,
    selected_ids: Iterable[str],
    *,
    has_hands_or_detail: bool = False,
    scene_type: str = "",
    is_product_scene: bool = False,
    has_refs: bool = False,
    beat_texts: str = "",
) -> SceneSkillSelection:
    """Enforce selection budget, resolve conflicts (Scene Pattern wins), and auto-attach H3 cards."""
    manifest_map = {c.id: c for c in kb.manifest.cards}
    resolutions: list[str] = []

    by_cat: dict[str, list[str]] = {
        "scene_pattern": [],
        "lighting_optics": [],
        "camera_grammar": [],
        "edit_rhythm": [],
    }
    for raw_id in selected_ids:
        cid = str(raw_id or "").strip()
        if not cid or cid not in kb.cards:
            if cid:
                resolutions.append(f"Dropped unknown card '{cid}'.")
            continue
        cat = kb.cards[cid].category
        if cat in by_cat and cid not in by_cat[cat]:
            by_cat[cat].append(cid)

    # Fallback scene_pattern by scene_type when missing
    scene_type_defaults = {
        "character_intro": "sp_character_intro",
        "dialogue": "sp_dialogue_civil",
        "action_link": "sp_action_link",
        "cutaway_transition": "sp_cutaway_bridge",
        "product_ad": "sp_product_hero_ad",
        "vlog_travel": "sp_vlog_travel",
        "scene_transition": "sp_cutaway_bridge",
    }
    sp = (
        by_cat["scene_pattern"][0]
        if by_cat["scene_pattern"]
        else scene_type_defaults.get(scene_type, DEFAULT_SCENE_PATTERN)
    )
    if len(by_cat["scene_pattern"]) > 1:
        resolutions.append(f"Kept '{sp}'; dropped extra scene_pattern {by_cat['scene_pattern'][1:]}.")

    lo = by_cat["lighting_optics"][0] if by_cat["lighting_optics"] else DEFAULT_LIGHTING_OPTICS
    cg = by_cat["camera_grammar"][0] if by_cat["camera_grammar"] else None
    er = by_cat["edit_rhythm"][0] if by_cat["edit_rhythm"] else None

    def conflicts(a: str, b: str) -> bool:
        ea, eb = manifest_map.get(a), manifest_map.get(b)
        return (ea is not None and b in ea.conflicts_with) or (eb is not None and a in eb.conflicts_with)

    # Priority order: scene_pattern > lighting_optics > camera_grammar > edit_rhythm
    if conflicts(sp, lo):
        fallback_lo = next(
            (
                entry.id
                for entry in kb.manifest.cards
                if entry.category == "lighting_optics" and not conflicts(sp, entry.id)
            ),
            DEFAULT_LIGHTING_OPTICS,
        )
        resolutions.append(f"Replaced '{lo}' with '{fallback_lo}' due to conflict with '{sp}'.")
        lo = fallback_lo
    if cg and (conflicts(sp, cg) or conflicts(lo, cg)):
        resolutions.append(f"Dropped camera_grammar '{cg}' due to conflict.")
        cg = None
    if er and (conflicts(sp, er) or conflicts(lo, er) or (cg and conflicts(cg, er))):
        resolutions.append(f"Dropped edit_rhythm '{er}' due to conflict.")
        er = None

    h3_cards = ["h3_single_vector_motion"]
    if is_product_scene or has_refs or scene_type == "product_ad":
        h3_cards.append("h3_workflow_routing_packshot")

    prop_keywords = (
        "hand", "hold", "grab", "cup", "mug", "tea", "coffee", "key", "tool",
        "ring", "watch", "pen", "book", "paper", "glass", "bottle", "door",
        "pour", "touch", "unbox", "tweezer", "saucer", "handle",
    )
    lower_beats = (beat_texts or "").lower()
    has_prop_interaction = any(kw in lower_beats for kw in prop_keywords)
    if has_hands_or_detail or has_prop_interaction or sp in ("sp_action_link", "sp_product_hero_ad"):
        h3_cards.append("h3_contact_safe_microaction")

    return SceneSkillSelection(
        scene_pattern=sp,
        lighting_optics=lo,
        camera_grammar=cg,
        edit_rhythm=er,
        h3_translation=[c for c in h3_cards if c in kb.cards],
        resolutions=resolutions,
    )


def merge_hard_constraints(kb: DirectingKB, card_ids: Iterable[str]) -> HardConstraints:
    """Merge hard constraints across all active cards for a scene."""
    merged = HardConstraints()
    for cid in card_ids:
        card = kb.cards.get(cid)
        if not card:
            continue
        hc = card.hard_constraints
        merged.lock_180_axis = merged.lock_180_axis or hc.lock_180_axis
        merged.min_azimuth_shift_deg = max(merged.min_azimuth_shift_deg, hc.min_azimuth_shift_deg)
        merged.max_ecu_in_scene = min(merged.max_ecu_in_scene, hc.max_ecu_in_scene)
        merged.max_dutch_in_scene = max(merged.max_dutch_in_scene, hc.max_dutch_in_scene)
        merged.enforce_fl2v_final_shot = merged.enforce_fl2v_final_shot or hc.enforce_fl2v_final_shot
        merged.max_simultaneous_vectors = min(merged.max_simultaneous_vectors, hc.max_simultaneous_vectors)
        merged.face_only_in_cu_ecu = merged.face_only_in_cu_ecu and hc.face_only_in_cu_ecu
    return merged


def format_cards_for_prompt(kb: DirectingKB, card_ids: Iterable[str]) -> str:
    """Format selected Tier 2 card bodies for Stage 3 visual realization."""
    blocks = []
    for cid in card_ids:
        card = kb.cards.get(cid)
        if not card:
            continue
        prefer = "; ".join(card.h3_visual_translation.prefer)
        avoid = "; ".join(card.h3_visual_translation.avoid)
        sounds = "; ".join(card.h3_visual_translation.diegetic_sound_hooks)
        blocks.append(
            f"[{card.title}]\n"
            f"  Intent: {card.intent}\n"
            f"  H3 Prefer: {prefer}\n"
            f"  H3 Avoid: {avoid}\n"
            f"  Sound Hooks: {sounds}"
        )
    return "\n\n".join(blocks)
