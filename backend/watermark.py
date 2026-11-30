# Dreamrunner Watermark Processing Engine
# Applies high-legibility, multilingual (Chinese/English) cinematic watermarks
# to deliverable video exports with customizable branding, custom text, and preset positions.
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any

from . import media

logger = logging.getLogger("watermark")


def get_system_font() -> str:
    """Finds an available system font supporting Chinese and English characters."""
    candidates = [
        Path("C:/Windows/Fonts/msyh.ttc"),      # Microsoft YaHei (Windows)
        Path("C:/Windows/Fonts/msyhl.ttc"),     # Microsoft YaHei Light
        Path("C:/Windows/Fonts/simhei.ttf"),    # SimHei (Windows)
        Path("C:/Windows/Fonts/arial.ttf"),     # Arial (Windows fallback)
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"), # Linux
        Path("/System/Library/Fonts/PingFang.ttc"),                      # macOS
    ]
    for c in candidates:
        if c.is_file():
            return c.as_posix().replace(":", r"\:")
    return ""


PART_A_BRAND_TEXT: str = "Created By DreamRunner"


def apply_watermark(
    input_video: str | Path,
    output_video: str | Path,
    brand_text: str = PART_A_BRAND_TEXT,
    custom_text: str = "",
    position: str = "bottom_right",
    include_brand: bool = True
) -> Path:
    """Applies a crisp, pill-backed watermark to the target video using fast FFmpeg overlay.
    
    Part A: Branding (locked to 'Created By DreamRunner', non-editable)
    Part B: Custom text (e.g. '导演：张三 · @Cinematic')
    Positions:
      - 'bottom_right' (default)
      - 'bottom_left'
      - 'top_right'
      - 'top_left'
      - 'center'
    """
    input_path = Path(input_video).resolve()
    output_path = Path(output_video).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if not input_path.is_file():
        raise FileNotFoundError(f"Input video not found: {input_path}")

    # 1. Assemble watermark text - Part A is strictly immutable ("Created By DreamRunner")
    brand_text = PART_A_BRAND_TEXT
    parts = []
    if include_brand and brand_text.strip():
        parts.append(brand_text.strip())
    if custom_text and custom_text.strip():
        parts.append(custom_text.strip())

    full_text = " | ".join(parts) if parts else PART_A_BRAND_TEXT

    # 2. Escape special FFmpeg drawtext characters (%, :, ', \)
    escaped_text = full_text.replace("\\", r"\\").replace("%", r"\%").replace(":", r"\:").replace("'", r"\'")

    # 3. Probe canvas dimensions
    info = media.probe(input_path)
    width = int(info.get("width") or 1920)
    height = int(info.get("height") or 1080)
    is_vertical = height > width

    # Responsive font size and safe margins
    fontsize = max(16, min(42, int(height * 0.024)))
    margin_x = max(24, int(width * 0.025))
    # 9:16 vertical video needs higher bottom margin to avoid mobile UI obstruction
    margin_y = max(24, int(height * (0.085 if is_vertical and "bottom" in position else 0.035)))
    border_w = max(6, int(fontsize * 0.35))

    # 4. Position calculations
    pos = position.lower()
    if pos == "bottom_left":
        x = f"{margin_x}"
        y = f"h-th-{margin_y}"
        font_color = "white@0.90"
        box_color = "black@0.45"
    elif pos == "top_right":
        x = f"w-tw-{margin_x}"
        y = f"{margin_y}"
        font_color = "white@0.90"
        box_color = "black@0.45"
    elif pos == "top_left":
        x = f"{margin_x}"
        y = f"{margin_y}"
        font_color = "white@0.90"
        box_color = "black@0.45"
    elif pos == "center":
        x = "(w-tw)/2"
        y = "(h-th)/2"
        font_color = "white@0.35"
        box_color = "black@0.20"
    else:  # default bottom_right
        x = f"w-tw-{margin_x}"
        y = f"h-th-{margin_y}"
        font_color = "white@0.90"
        box_color = "black@0.45"

    font_arg = f"fontfile='{get_system_font()}':" if get_system_font() else ""
    vf_filter = (
        f"drawtext={font_arg}text='{escaped_text}':"
        f"fontsize={fontsize}:fontcolor={font_color}:"
        f"x={x}:y={y}:box=1:boxcolor={box_color}:boxborderw={border_w}"
    )

    cmd = [
        media.ffmpeg(), "-y", "-v", "error",
        "-i", str(input_path),
        "-vf", vf_filter,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(output_path)
    ]

    logger.info(f"Applying watermark [{full_text}] to {input_path.name} -> {output_path.name}")
    media._run(cmd)

    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise RuntimeError("FFmpeg watermark processing failed to produce output file.")

    return output_path


def get_watermarked_deliverable(
    prod: Any,
    rel_path: str,
    brand_text: str = PART_A_BRAND_TEXT,
    custom_text: str = "",
    position: str = "bottom_right",
    include_brand: bool = True
) -> tuple[Path, str]:
    """Generates (or returns cached) watermarked video deliverable.
    
    Returns:
      (absolute_file_path, suggested_download_filename)
    """
    # Enforce immutable Part A branding
    brand_text = PART_A_BRAND_TEXT
    source_path = prod.resolve(rel_path)
    if not source_path or not source_path.is_file():
        raise FileNotFoundError(f"Source video deliverable not found: {rel_path}")

    # Build unique hash for caching
    mtime = source_path.stat().st_mtime
    key_str = f"{mtime}_{include_brand}_{brand_text}_{custom_text}_{position}"
    cache_hash = hashlib.md5(key_str.encode("utf-8")).hexdigest()[:10]

    cache_dir = prod.folder / "deliverables" / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    target_filename = f"{source_path.stem}_watermarked_{cache_hash}.mp4"
    output_path = cache_dir / target_filename
    download_filename = f"{source_path.stem}_watermarked.mp4"

    if output_path.is_file() and output_path.stat().st_size > 1024:
        return output_path, download_filename

    apply_watermark(
        input_video=source_path,
        output_video=output_path,
        brand_text=brand_text,
        custom_text=custom_text,
        position=position,
        include_brand=include_brand
    )

    return output_path, download_filename
