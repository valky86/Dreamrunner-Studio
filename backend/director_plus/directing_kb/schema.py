"""Pydantic schema validation for the 3-Tier Directing Knowledge Base."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, field_validator


CategoryType = Literal[
    "scene_pattern",
    "camera_grammar",
    "lighting_optics",
    "edit_rhythm",
    "h3_translation",
]

ShotSizeCode = Literal["ELS_LS", "FS", "MS", "MCU", "CU", "ECU", "ANY"]
AngleCode = Literal["eye_level", "low_angle", "high_angle", "overhead", "dutch_angle", "ANY"]
MoveCode = Literal[
    "static",
    "push_in",
    "pull_out",
    "pan_tilt",
    "tracking",
    "crane",
    "whip_pan",
    "orbit",
    "dolly_zoom",
    "handheld",
    "long_take",
    "ANY",
]


class ShotSizeLadderItem(BaseModel):
    index: int = Field(ge=0, le=5)
    code: str
    name: str
    purpose: str
    face_allowed: bool = False


class CoreLaw(BaseModel):
    version: str
    role: str
    shot_size_ladder: list[ShotSizeLadderItem]
    universal_rules: dict[str, str]
    minimax_h3_abilities: dict[str, str]
    prompt_hygiene: list[str]


class ManifestCardEntry(BaseModel):
    id: str
    category: CategoryType
    when_to_use: str
    triggers: list[str] = Field(default_factory=list)
    conflicts_with: list[str] = Field(default_factory=list)


class Manifest(BaseModel):
    version: str
    selection_budget: dict[str, str | int]
    cards: list[ManifestCardEntry]


class GrammarBeatSpec(BaseModel):
    phase: str
    shot_size: ShotSizeCode = "ANY"
    angle: AngleCode = "ANY"
    movement: MoveCode = "ANY"
    duration_hint_s: tuple[float, float] = (4.5, 6.5)
    framing: str

    @field_validator("duration_hint_s")
    @classmethod
    def _validate_duration_hint(cls, v: tuple[float, float]) -> tuple[float, float]:
        lo, hi = float(v[0]), float(v[1])
        if lo < 4.0 or hi > 10.0 or lo > hi:
            raise ValueError(f"duration_hint_s must be within [4.0, 10.0] with min <= max, got {v}")
        return (lo, hi)


class HardConstraints(BaseModel):
    lock_180_axis: bool = False
    min_azimuth_shift_deg: int = Field(default=30, ge=0, le=180)
    max_ecu_in_scene: int = Field(default=2, ge=0, le=4)
    max_dutch_in_scene: int = Field(default=0, ge=0, le=2)
    enforce_fl2v_final_shot: bool = False
    max_simultaneous_vectors: int = Field(default=1, ge=0, le=2)
    face_only_in_cu_ecu: bool = True


class H3VisualTranslation(BaseModel):
    prefer: list[str] = Field(default_factory=list)
    avoid: list[str] = Field(default_factory=list)
    diegetic_sound_hooks: list[str] = Field(default_factory=list)


class SkillCard(BaseModel):
    id: str
    category: CategoryType
    title: str
    intent: str
    grammar_arc: list[GrammarBeatSpec] = Field(min_length=1)
    adaptation_rules: list[str] = Field(default_factory=list)
    hard_constraints: HardConstraints = Field(default_factory=HardConstraints)
    h3_visual_translation: H3VisualTranslation = Field(default_factory=H3VisualTranslation)
