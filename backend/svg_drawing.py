# Copyright (c) 2026 DeepBeepMeep - WanGP Community License 2.0 (see LICENSE.txt)
"""SVG drawings and rasterization for Dreamrunner cards and titles."""
from __future__ import annotations

import base64
import io
import re
from pathlib import Path
import xml.etree.ElementTree as ET

from PIL import Image, ImageOps

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
HREFS = ("href", f"{{{XLINK_NS}}}href")
EMBEDDED_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
_EMBEDDED = re.compile(r"data:image/(png|jpeg|gif|webp);base64,", re.IGNORECASE)


def data_uri(path: str | Path) -> str:
    """Read an image file and return it as a base64 Data URI."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Image not found: {path}")

    mime = EMBEDDED_TYPES.get(path.suffix.lower(), "image/png")
    with Image.open(path) as img:
        # Orient image according to EXIF
        try:
            oriented = ImageOps.exif_transpose(img)
        except Exception:
            oriented = img

        buffer = io.BytesIO()
        if oriented.mode not in ("RGB", "RGBA"):
            oriented = oriented.convert("RGBA")
        oriented.save(buffer, format="PNG")
        data = buffer.getvalue()
        mime = "image/png"

    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"


def references(svg_text: str) -> list[str]:
    """Return external href references in the SVG that are not internal #id or embedded base64."""
    found = []
    try:
        root = ET.fromstring(svg_text)
        for elem in root.iter():
            for name in HREFS:
                val = (elem.get(name) or "").strip()
                if val and not val.startswith("#") and not _EMBEDDED.match(val) and val not in found:
                    found.append(val)
    except Exception:
        pass
    return found


def rasterize(svg_text: str, width: int | None = None, height: int | None = None, background: str | None = None) -> Image.Image:
    """Rasterize an SVG string to a PIL Image using resvg-py (or cairosvg as fallback)."""
    try:
        import resvg_py
        png_bytes = resvg_py.svg_to_bytes(
            svg_string=svg_text,
            width=width,
            height=height,
            background=background
        )
        img = Image.open(io.BytesIO(bytes(png_bytes)))
        img.load()
        return img.convert("RGBA")
    except ImportError:
        pass

    try:
        import cairosvg
        png_bytes = cairosvg.svg2png(
            bytestring=svg_text.encode("utf-8"),
            output_width=width,
            output_height=height,
            background_color=background
        )
        img = Image.open(io.BytesIO(png_bytes))
        img.load()
        return img.convert("RGBA")
    except ImportError:
        raise ImportError(
            "Neither 'resvg-py' nor 'cairosvg' is installed. "
            "Please install resvg-py: pip install resvg-py"
        )
