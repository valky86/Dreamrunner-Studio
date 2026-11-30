"""Locked cinematography vocabulary and Story-Grammar data schemas."""
from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import Literal
from pydantic import BaseModel, Field


class ShotSize(IntEnum):
    """Ordered 0..5 so adjacent-step math is simply abs(a - b) <= 1."""
    ELS_LS = 0   # Extreme long / Long shot
    FS     = 1   # Full shot
    MS     = 2   # Medium shot
    MCU    = 3   # Medium close-up
    CU     = 4   # Close-up (face shots allowed from here up)
    ECU    = 5   # Extreme close-up (face details / macro allowed)


class CameraAngle(StrEnum):
    EYE_LEVEL = "eye_level"
    LOW       = "low_angle"
    HIGH      = "high_angle"
    DUTCH     = "dutch_angle"
    OVERHEAD  = "overhead"


class CameraMove(StrEnum):
    STATIC     = "static"
    PUSH_IN    = "push_in"
    PULL_OUT   = "pull_out"
    PAN_TILT   = "pan_tilt"
    TRACKING   = "tracking"
    CRANE      = "crane"
    WHIP_PAN   = "whip_pan"
    ORBIT      = "orbit"
    DOLLY_ZOOM = "dolly_zoom"
    HANDHELD   = "handheld"
    LONG_TAKE  = "long_take"


class SceneType(StrEnum):
    CHARACTER_INTRO    = "character_intro"
    DIALOGUE           = "dialogue"
    ACTION_LINK        = "action_link"
    CUTAWAY_TRANSITION = "cutaway_transition"
    PRODUCT_AD         = "product_ad"
    VLOG_TRAVEL        = "vlog_travel"
    SCENE_TRANSITION   = "scene_transition"


WorkflowType = Literal["T2V", "I2V", "R2V", "FL2V"]


class StoryBeat(BaseModel):
    """Stage 1 output unit: pure story action with zero camera jargon."""
    beat_id: str
    summary: str
    subjects: list[str] = Field(default_factory=list)
    focus_subject: str | None = None
    emotion_level: int = Field(default=2, ge=1, le=5)
    tension_break: bool = False
    dialogue_line: str | None = None
    dialogue_speaker: str | None = None
    dialogue_voiceover: bool = False
    is_hero_detail: bool = False
    needs_face_shot: bool = False
    camera_hint: str | None = None
    suggested_duration_s: float = Field(default=5.0, ge=4.0, le=10.0)


class StoryScene(BaseModel):
    """Ordered narrative scene tagged with SceneType and selected KB skill IDs."""
    scene_id: str
    title: str
    location: str = ""
    lighting_mood: str = ""
    scene_type: SceneType = SceneType.CHARACTER_INTRO
    selected_cards: list[str] = Field(default_factory=list)
    beats: list[StoryBeat] = Field(default_factory=list)


class CastMemberSpec(BaseModel):
    """Character, location, or item visual & vocal bible entry extracted in Stage 1."""
    id: str = ""
    name: str
    role: str = "character"
    description: str = ""
    voice_description: str = ""


class StoryPlan(BaseModel):
    """Complete Stage 1 output: narrative spine + cast/style bibles + scenes."""
    title: str = "Untitled Story"
    logline: str = ""
    visual_style: str = ""
    style_bible: dict[str, str] = Field(default_factory=dict)
    cast: list[CastMemberSpec] = Field(default_factory=list)
    spatial_blueprint: dict[str, str] = Field(default_factory=dict)
    scenes: list[StoryScene] = Field(default_factory=list)


class ShotDirective(BaseModel):
    """Stage 2 output unit: deterministic cinematography & MiniMax-H3 routing spec."""
    shot_index: int
    scene_id: str
    scene_title: str = ""
    scene_type: SceneType = SceneType.CHARACTER_INTRO
    location: str = ""
    lighting_mood: str = ""
    beat: StoryBeat
    shot_size: ShotSize
    angle: CameraAngle = CameraAngle.EYE_LEVEL
    movement: CameraMove = CameraMove.STATIC
    framing_note: str = ""
    optical_note: str = ""
    face_rule_note: str = ""
    allow_face_shot: bool = False
    camera_azimuth_deg: int = 0
    axis_side: str | None = None
    screen_direction: str | None = None
    transition_out: str = "cut"
    workflow: WorkflowType = "T2V"
    is_fl2v: bool = False
    duration_s: float = Field(default=5.0, ge=4.0, le=10.0)
    selected_cards: list[str] = Field(default_factory=list)
