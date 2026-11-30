# Dreamrunner Kinetic Typography & Caption MCP Server
# Generates styled Advanced SubStation Alpha (.ass) subtitles and typographic overlays
# based on LLM understanding of theme, camera framing, and lyric/dialogue timestamps.
from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger("captions_mcp")

# Typography Style Presets (ASS Script Info & V4+ Styles)
STYLES_PRESETS = {
    "cinematic_gold_serif": {
        "name": "Cinematic Gold",
        "fontname": "Georgia",
        "fontsize": 38,
        "primary_color": "&H00E0E0E0",     # Subtle warm off-white
        "secondary_color": "&H0020D0F5",   # Rich gold highlight
        "outline_color": "&H00000000",     # Deep black shadow
        "back_color": "&H80000000",        # Translucent drop shadow
        "bold": 0,
        "italic": 1,
        "spacing": 2.0,
        "alignment": 2,                    # Bottom-center
        "margin_v": 45,
        "outline": 1.5,
        "shadow": 2.0
    },
    "modern_minimal_sans": {
        "name": "Modern Minimal",
        "fontname": "Segoe UI",
        "fontsize": 34,
        "primary_color": "&H00FFFFFF",     # Pure white
        "secondary_color": "&H00808080",
        "outline_color": "&H00111111",
        "back_color": "&HA0000000",
        "bold": 1,
        "italic": 0,
        "spacing": 1.5,
        "alignment": 2,
        "margin_v": 40,
        "outline": 1.2,
        "shadow": 1.0
    },
    "cyberpunk_mono": {
        "name": "Cyberpunk Mono",
        "fontname": "Consolas",
        "fontsize": 32,
        "primary_color": "&H00FFFF00",     # Electric cyan / yellow
        "secondary_color": "&H0000FFFF",
        "outline_color": "&H00000000",
        "back_color": "&HC0101010",
        "bold": 1,
        "italic": 0,
        "spacing": 1.0,
        "alignment": 1,                    # Bottom-left
        "margin_v": 50,
        "outline": 2.0,
        "shadow": 3.0
    },
    "poetic_italic_center": {
        "name": "Poetic Italic",
        "fontname": "Palatino Linotype",
        "fontsize": 36,
        "primary_color": "&H00F5F5F5",
        "secondary_color": "&H00C0C0C0",
        "outline_color": "&H00000000",
        "back_color": "&H60000000",
        "bold": 0,
        "italic": 1,
        "spacing": 3.0,
        "alignment": 2,
        "margin_v": 55,
        "outline": 1.0,
        "shadow": 2.5
    }
}


class CaptionsMCPServer:
    """Model Context Protocol (MCP) Server & Engine for kinetic typography and captions."""

    def __init__(self):
        pass

    def design_captions(
        self,
        doc: dict[str, Any],
        style_preset: str = "cinematic_gold_serif",
        custom_cues: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        """Designs and generates an Advanced SubStation Alpha (.ass) subtitle file.
        
        Reads lyric/dialogue cues, determines safe-zone positioning (avoiding cast faces),
        and formats typography with letter spacing and subtle animations.
        """
        preset = STYLES_PRESETS.get(style_preset, STYLES_PRESETS["cinematic_gold_serif"])
        shots = doc.get("shots", [])

        # 1. Harvest or build cues from dialogue, lyrics, or shots
        cues = custom_cues or []
        if not cues:
            cum_time = float(doc.get("edit", {}).get("song_start_s") or 0.0)
            for idx, s in enumerate(shots):
                dur = float(s.get("duration_s", 4.0))
                audio_slice = s.get("audio_slice")
                if audio_slice and isinstance(audio_slice, (list, tuple)) and len(audio_slice) == 2:
                    start_s = float(audio_slice[0])
                    end_s = float(audio_slice[1])
                else:
                    start_s = cum_time
                    end_s = cum_time + dur
                    cum_time += dur

                dialogue = s.get("dialogue", [])
                lines = [d.get("line", "").strip() for d in dialogue if d.get("line")]

                # Face-avoidance heuristic: if close-up, push caption further down or up
                cam = str(s.get("camera", "")).lower()
                is_close_up = any(w in cam for w in ["close-up", "portrait", "face", "85mm", "macro"])
                pos_style = "AvoidFace" if is_close_up else "Standard"

                if lines:
                    text = " ".join(lines)
                    cues.append({
                        "start_s": start_s,
                        "end_s": end_s,
                        "text": text,
                        "pos_style": pos_style,
                        "shot_id": s.get("id")
                    })
                elif s.get("intent"):
                    # For narrative shorts without dialogue, generate subtle poetic subtitles if brief has script
                    pass

        # 2. Build ASS Script text
        brief = doc.get("brief", {})
        try:
            from .production import resolution
            res_str = resolution(brief)
            width, height = [int(v) for v in res_str.split("x")]
        except Exception:
            aspect = brief.get("aspect", "16:9")
            if aspect == "9:16":
                width, height = 720, 1280
            elif aspect == "2.39:1":
                width, height = 1280, 536
            else:
                width, height = 1280, 720

        ass_content = self._render_ass_script(preset, cues, width, height)
        return {
            "style_preset": style_preset,
            "cues_count": len(cues),
            "ass_text": ass_content,
            "cues": cues
        }

    def _render_ass_script(
        self,
        preset: dict[str, Any],
        cues: list[dict[str, Any]],
        res_x: int,
        res_y: int
    ) -> str:
        """Formats the full ASS script specification."""
        def to_ass_time(sec: float) -> str:
            hrs = int(sec // 3600)
            mins = int((sec % 3600) // 60)
            secs = int(sec % 60)
            cs = int(round((sec - int(sec)) * 100))
            return f"{hrs:d}:{mins:02d}:{secs:02d}.{cs:02d}"

        # Standard style definition
        style_line = (
            f"Style: Default,{preset['fontname']},{preset['fontsize']},"
            f"{preset['primary_color']},{preset['secondary_color']},"
            f"{preset['outline_color']},{preset['back_color']},"
            f"{preset['bold']},{preset['italic']},0,0,100,100,"
            f"{preset['spacing']:.1f},0,1,{preset['outline']:.1f},{preset['shadow']:.1f},"
            f"{preset['alignment']},30,30,{preset['margin_v']},1"
        )

        # Style with extra vertical clearance to avoid face in closeups
        avoid_margin = preset['margin_v'] + 25
        avoid_style_line = (
            f"Style: AvoidFace,{preset['fontname']},{int(preset['fontsize'] * 0.9)},"
            f"{preset['primary_color']},{preset['secondary_color']},"
            f"{preset['outline_color']},{preset['back_color']},"
            f"{preset['bold']},{preset['italic']},0,0,100,100,"
            f"{preset['spacing']:.1f},0,1,{preset['outline']:.1f},{preset['shadow']:.1f},"
            f"{preset['alignment']},30,30,{avoid_margin},1"
        )

        events = []
        for c in cues:
            start_fmt = to_ass_time(float(c.get("start_s", 0.0)))
            end_fmt = to_ass_time(float(c.get("end_s", 0.0)))
            text = c.get("text", "").replace("\n", "\\N")
            st_name = "AvoidFace" if c.get("pos_style") == "AvoidFace" else "Default"
            # Add subtle fade in/out (200ms in, 200ms out)
            dialogue_entry = f"Dialogue: 0,{start_fmt},{end_fmt},{st_name},,0,0,0,,{{\\fad(200,200)}}{text}"
            events.append(dialogue_entry)

        events_str = "\n".join(events)

        return f"""[Script Info]
Title: Dreamrunner Kinetic Typography
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709
PlayResX: {res_x}
PlayResY: {res_y}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{style_line}
{avoid_style_line}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
{events_str}
"""

    def export_ass_file(self, doc: dict[str, Any], output_path: Path, style_preset: str = "cinematic_gold_serif") -> Path:
        """Renders and saves the ASS file to disk."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        res = self.design_captions(doc, style_preset=style_preset)
        output_path.write_text(res["ass_text"], encoding="utf-8")
        return output_path


captions_mcp = CaptionsMCPServer()
