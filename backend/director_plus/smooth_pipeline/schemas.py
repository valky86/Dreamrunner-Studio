"""Data schemas and types for the smooth_pipeline.

Defines the 3 Macro-Templates, Shot Scales, Roles, Transition Vectors,
SubCutSpec for packed single-clip multi-cuts, and TemplateSlot specifications.
All durations are in integer milliseconds (ticks_per_second = 1000).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence


# Hardware render ladder: (17k + 5) frames at 24 fps, stored as integer ms (1000 ticks/s)
LADDER_MS: tuple[int, ...] = (
    1625, 2333, 3042, 3750, 4458, 5167, 5875, 6583, 7292, 8000, 8708, 9417
)


class MacroTemplateType(str, Enum):
    CHARACTER_OBJECT = "CHARACTER_OBJECT"
    DIALOGUE = "DIALOGUE"
    PILLOW_BLANK = "PILLOW_BLANK"
    COMMERCIAL_PACKSHOT = "COMMERCIAL_PACKSHOT"


class ShotScale(str, Enum):
    EWS = "EWS"
    WS = "WS"
    LS = "LS"
    MS = "MS"
    MCU = "MCU"
    CU = "CU"
    ECU = "ECU"
    OTS = "OTS"


class ShotRole(str, Enum):
    establishing = "establishing"
    action = "action"
    contact_insert = "contact_insert"
    reaction = "reaction"
    dialogue_speaker = "dialogue_speaker"
    dialogue_listener = "dialogue_listener"
    pillow_shot = "pillow_shot"
    hero_packshot = "hero_packshot"


class TransitionVector(str, Enum):
    motion_left_to_right = "motion_left_to_right"
    motion_right_to_left = "motion_right_to_left"
    eyeline_match = "eyeline_match"
    dialogue_hook = "dialogue_hook"
    ambient_drift = "ambient_drift"
    push_in = "push_in"
    pull_out = "pull_out"
    static = "static"
    momentum_settle = "momentum_settle"
    eyeline_settle = "eyeline_settle"


@dataclass
class BeatClassification:
    beat_id: str
    tension: float = 0.5
    information: float = 0.5
    has_dialogue: bool = False
    dialogue_text: str | None = None
    speaker_id: str | None = None
    listener_id: str | None = None
    action_summary: str = ""
    entities: tuple[str, ...] = ()
    is_commercial_hero_packshot: bool = False
    role: str = ""

    def __post_init__(self) -> None:
        self.tension = max(0.0, min(1.0, float(self.tension)))
        self.information = max(0.0, min(1.0, float(self.information)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "beat_id": self.beat_id,
            "tension": self.tension,
            "information": self.information,
            "has_dialogue": self.has_dialogue,
            "dialogue_text": self.dialogue_text,
            "speaker_id": self.speaker_id,
            "listener_id": self.listener_id,
            "action_summary": self.action_summary,
            "entities": list(self.entities),
            "is_commercial_hero_packshot": self.is_commercial_hero_packshot,
            "role": self.role,
        }


@dataclass
class PrevClipContext:
    """Sliding-window context from Clip i - 1 passed to Stage 4 fill."""
    slot_id: str = ""
    ending_state: str = ""
    transition_out: str = "ambient_drift"
    scene_context: str = ""
    lighting_cue: str = ""
    last_subject_action: str = ""
    last_scale: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_id": self.slot_id,
            "ending_state": self.ending_state,
            "transition_out": self.transition_out,
            "scene_context": self.scene_context,
            "lighting_cue": self.lighting_cue,
            "last_subject_action": self.last_subject_action,
            "last_scale": self.last_scale,
        }


@dataclass
class SubCutSpec:
    """A timed internal cut packed inside a single generation clip."""
    cut_index: int
    timestamp_str: str  # e.g., "At 00:00.000", "At 00:02.333", "At 00:03.958"
    start_ticks: int
    duration_ticks: int
    scale: ShotScale
    role: ShotRole
    lens_mm: int = 50
    camera_movement: str = "locked"
    action_prose: str = ""
    ending_state: str = ""
    requires_face: bool = True
    is_macro_insert: bool = False
    include_character_anchors: bool = True
    exempt_proximity_penalty: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "cut_index": self.cut_index,
            "timestamp_str": self.timestamp_str,
            "start_ticks": self.start_ticks,
            "duration_ticks": self.duration_ticks,
            "scale": self.scale.value if isinstance(self.scale, Enum) else str(self.scale),
            "role": self.role.value if isinstance(self.role, Enum) else str(self.role),
            "lens_mm": self.lens_mm,
            "camera_movement": self.camera_movement,
            "action_prose": self.action_prose,
            "ending_state": self.ending_state,
            "requires_face": self.requires_face,
            "is_macro_insert": self.is_macro_insert,
            "include_character_anchors": self.include_character_anchors,
            "exempt_proximity_penalty": self.exempt_proximity_penalty,
        }


@dataclass
class TemplateSlot:
    slot_id: str
    beat_id: str
    template_type: MacroTemplateType
    role: ShotRole
    scale: ShotScale
    duration_ticks: int
    entry_vector: str | None = None
    exit_vector: str = "ambient_drift"
    allow_dialogue: bool = False
    is_macro_insert: bool = False
    is_pillow: bool = False
    lens_mm: int = 50
    camera_movement: str = "locked"
    requires_face: bool = True
    assigned_skills: tuple[str, ...] = ()
    raw_action_prose: str = ""
    ending_state: str = ""
    overall_soundscape: str = ""
    dialogue_line: str = ""
    dialogue_speaker: str = ""
    final_compiled_prompt: str = ""
    is_fl2v: bool = False
    workflow: str = "T2V PIKA H3"
    r2v_bindings: dict[str, str] = field(default_factory=dict)
    exempt_proximity_penalty: bool = False
    waive_gen_penalty: bool = False
    is_voiceover: bool = False
    notes: str = ""
    sub_cuts: list[SubCutSpec] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.duration_ticks <= 0:
            raise ValueError(f"duration_ticks must be positive, got {self.duration_ticks}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot_id": self.slot_id,
            "beat_id": self.beat_id,
            "template_type": self.template_type.value if isinstance(self.template_type, Enum) else str(self.template_type),
            "role": self.role.value if isinstance(self.role, Enum) else str(self.role),
            "scale": self.scale.value if isinstance(self.scale, Enum) else str(self.scale),
            "duration_ticks": self.duration_ticks,
            "entry_vector": self.entry_vector,
            "exit_vector": self.exit_vector,
            "allow_dialogue": self.allow_dialogue,
            "is_macro_insert": self.is_macro_insert,
            "is_pillow": self.is_pillow,
            "lens_mm": self.lens_mm,
            "camera_movement": self.camera_movement,
            "requires_face": self.requires_face,
            "assigned_skills": list(self.assigned_skills),
            "raw_action_prose": self.raw_action_prose,
            "ending_state": self.ending_state,
            "overall_soundscape": self.overall_soundscape,
            "dialogue_line": self.dialogue_line,
            "dialogue_speaker": self.dialogue_speaker,
            "final_compiled_prompt": self.final_compiled_prompt,
            "is_fl2v": self.is_fl2v,
            "workflow": self.workflow,
            "r2v_bindings": dict(self.r2v_bindings),
            "exempt_proximity_penalty": self.exempt_proximity_penalty,
            "waive_gen_penalty": self.waive_gen_penalty,
            "is_voiceover": self.is_voiceover,
            "notes": self.notes,
            "sub_cuts": [sc.to_dict() for sc in self.sub_cuts],
        }


# --- Stage 4: Constrained LLM Fill & Compilation Schemas ---

@dataclass
class LLMSubShotFill:
    """Strict per-sub-shot payload filled by the LLM (cannot alter scale/timing)."""
    sub_index: int
    subject_action: str        # One simple physical action
    camera_move: str           # One principal camera move, or "camera is fixed"
    ending_state: str          # Must conform to "End with..."
    dialogue_line: str | None = None


@dataclass
class LLMClipFill:
    """Strict per-clip payload filled by the LLM."""
    clip_id: str
    sub_shots: list[LLMSubShotFill]
    overall_soundscape: str    # Mandatory concrete diegetic ambience


@dataclass(frozen=True)
class CompiledClip:
    """Final MiniMax H3-ready clip payload after compilation."""
    clip_id: str
    beat_id: str
    template_type: MacroTemplateType
    duration_ms: int
    workflow: str
    prompt: str
    overall_soundscape: str
    non_diegetic_music: str
    r2v_bindings: dict[str, str] = field(default_factory=dict)
    sub_shot_timings_ms: tuple[int, ...] = ()


@dataclass(frozen=True)
class SubShotSpec:
    """Internal cut inside a single MiniMax H3 clip (e.g., 3-Shot Chop)."""
    sub_index: int
    start_ms: int
    duration_ms: int
    scale: ShotScale = ShotScale.CU
    role: ShotRole = ShotRole.action
    transition_out: TransitionVector = TransitionVector.ambient_drift
    allow_dialogue: bool = True
    include_character_anchors: bool = True
    exempt_proximity_penalty: bool = False


@dataclass(frozen=True)
class ClipSkeleton:
    """Locked structural unit generated in Stage 2 before LLM prose fill."""
    clip_id: str
    beat_id: str
    template_type: MacroTemplateType
    duration_ms: int
    workflow: str = "T2V PIKA H3"
    sub_shots: tuple[SubShotSpec, ...] = ()
    entities: tuple[str, ...] = ()
    speaker_id: str | None = None
    is_commercial_hero_packshot: bool = False


@dataclass
class SkeletonPlan:
    plan_id: str
    kind: str
    slots: list[TemplateSlot]
    auto_pillow_inserted: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def total_ticks(self) -> int:
        return sum(slot.duration_ticks for slot in self.slots)

    @property
    def total_seconds(self) -> float:
        return round(self.total_ticks / 1000.0, 3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "kind": self.kind,
            "slots": [slot.to_dict() for slot in self.slots],
            "total_ticks": self.total_ticks,
            "total_seconds": self.total_seconds,
            "auto_pillow_inserted": self.auto_pillow_inserted,
            "metadata": self.metadata,
        }
