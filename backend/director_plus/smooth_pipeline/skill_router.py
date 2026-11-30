"""Metadata-indexed skill retriever for smooth_pipeline.

Ensures skills act as Micro-Decorators ONLY:
- Skills never override slot scale, role, duration, or transition vectors.
- Skills only enrich lighting, lens feel, prop texture, and motion phrasing.
- Injects at most 1-2 skills per beat based on metadata matching.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from .schemas import MacroTemplateType


@dataclass(frozen=True)
class SkillRecord:
    name: str
    compatible_templates: tuple[MacroTemplateType, ...]
    energy_band: str  # "low" | "mid" | "high" | "any"
    guidance: str


@dataclass(frozen=True)
class SkillDefinition:
    skill_id: str
    name: str
    compatible_templates: tuple[str, ...]
    energy_bands: tuple[str, ...]
    decorator_text: str
    max_tokens: int = 150
    priority: int = 10  # Lower number = higher priority


#: Static registry of micro-decorator skills extracted from directing_skill.md, FILMSKILL.md, and SKILL.txt
SKILL_REGISTRY: tuple[SkillDefinition, ...] = (
    SkillDefinition(
        skill_id="light_motivation",
        name="Practical Motivated Lighting",
        compatible_templates=("ALL",),
        energy_bands=("low", "mid", "high"),
        decorator_text=(
            "Motivated practical lighting: natural light source directional and authentic with rich shadow "
            "rolloff; no uniform flat illumination."
        ),
        priority=1,
    ),
    SkillDefinition(
        skill_id="three_shot_chop_micro",
        name="Micro-Action Prop Contact",
        compatible_templates=(MacroTemplateType.CHARACTER_OBJECT.value,),
        energy_bands=("mid", "high"),
        decorator_text=(
            "Micro-action physics: physical evidence of contact at sleeve cuffs, wrist angle, tabletop compression, "
            "and subtle object shadow displacement."
        ),
        priority=2,
    ),
    SkillDefinition(
        skill_id="distance_face_guard",
        name="Distance-Aware Facial Protection",
        compatible_templates=(
            MacroTemplateType.CHARACTER_OBJECT.value,
            MacroTemplateType.DIALOGUE.value,
        ),
        energy_bands=("low", "mid"),
        decorator_text=(
            "Distance-aware facial guard: subtle soft facial features in wide and medium angles; "
            "high-fidelity skin pores reserved strictly for 85mm+ close-ups."
        ),
        priority=3,
    ),
    SkillDefinition(
        skill_id="continuity_axis",
        name="180 Degree Spatial Axis Continuity",
        compatible_templates=(
            MacroTemplateType.CHARACTER_OBJECT.value,
            MacroTemplateType.DIALOGUE.value,
        ),
        energy_bands=("mid", "high"),
        decorator_text=(
            "Spatial continuity: camera strictly stays on the motivated side of the 180-degree axis, "
            "preserving eyeline trajectory and directional momentum."
        ),
        priority=4,
    ),
    SkillDefinition(
        skill_id="pillow_atmosphere",
        name="Yasujiro Ozu Atmospheric Still-Life Motifs",
        compatible_templates=(MacroTemplateType.PILLOW_BLANK.value,),
        energy_bands=("low",),
        decorator_text=(
            "Atmospheric contemplation: environmental texture with gentle ambient drift, curling vapor, "
            "or light reflections on wet glass; unoccupied still-life space."
        ),
        priority=1,
    ),
    SkillDefinition(
        skill_id="color_five_layer",
        name="Five-Layer Color & Print LUT",
        compatible_templates=("ALL",),
        energy_bands=("low", "mid", "high"),
        decorator_text=(
            "Cinematic print texture: Kodak 2383 LUT grading, natural organic highlights, "
            "creamy circular bokeh, and fine film grain."
        ),
        priority=5,
    ),
)


class SkillRouter:
    """Retrieves metadata-filtered micro-decorator skills for a slot."""

    def __init__(self, custom_skills: Sequence[SkillDefinition] | None = None) -> None:
        self.skills = tuple(custom_skills) if custom_skills is not None else SKILL_REGISTRY

    @classmethod
    def from_directory(cls, directory: str | Path) -> "SkillRouter":
        """Loads and indexes .json skill definitions from an external directory."""
        root = Path(directory)
        loaded: list[SkillDefinition] = list(SKILL_REGISTRY)
        if not root.exists():
            return cls(loaded)

        for path in sorted(root.rglob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                templates = tuple(str(t) for t in data.get("compatible_templates", []))
                if not templates:
                    continue
                loaded.append(
                    SkillDefinition(
                        skill_id=path.stem,
                        name=data.get("name", path.stem),
                        compatible_templates=templates,
                        energy_bands=tuple(data.get("energy_bands", ["mid"])),
                        decorator_text=str(data.get("guidance", data.get("decorator_text", ""))).strip(),
                        priority=int(data.get("priority", 10)),
                    )
                )
            except Exception:
                continue
        return cls(loaded)

    def select_for_clip(
        self,
        *,
        template_type: MacroTemplateType,
        tension: float,
        information: float,
        max_skills: int = 2,
    ) -> list[SkillDefinition]:
        """Convenience method matching the user's select_for_clip signature."""
        score = (tension + information) / 2.0
        band = "low" if score < 0.30 else ("mid" if score < 0.65 else "high")
        return self.route_skills(template_type, energy_band=band, max_skills=max_skills)

    def route_skills(
        self,
        template_type: MacroTemplateType,
        energy_band: str = "mid",
        max_skills: int = 2,
    ) -> list[SkillDefinition]:
        """Returns at most `max_skills` matching the template and energy band."""
        t_val = template_type.value if isinstance(template_type, MacroTemplateType) else str(template_type)
        e_val = energy_band.lower()

        matched: list[SkillDefinition] = []
        for skill in self.skills:
            template_match = ("ALL" in skill.compatible_templates) or (t_val in skill.compatible_templates)
            energy_match = ("all" in skill.energy_bands) or (e_val in skill.energy_bands) or ("any" in skill.energy_bands)
            if template_match and energy_match:
                matched.append(skill)

        # Sort by priority ascending (lower number = higher priority)
        matched.sort(key=lambda s: s.priority)
        return matched[:max_skills]


#: Default global router instance
default_skill_router = SkillRouter()
