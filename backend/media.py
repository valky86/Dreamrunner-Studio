# Self-contained Media facts for Dreamrunner UI
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus"}
ANALYSIS_VERSION = 3


def kind_of(path: str | Path) -> str | None:
    suffix = Path(path).suffix.lower()
    return "image" if suffix in IMAGE_EXTENSIONS else "video" if suffix in VIDEO_EXTENSIONS else "audio" if suffix in AUDIO_EXTENSIONS else None


def _run(arguments: list[str], **kwargs) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(arguments, capture_output=True, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **kwargs)
    except subprocess.CalledProcessError as error:
        stderr = error.stderr.decode("utf-8", "replace") if isinstance(error.stderr, bytes) else str(error.stderr or "")
        lines = [line for line in stderr.splitlines() if line.strip()]
        raise RuntimeError(f"{Path(arguments[0]).stem} failed: {' | '.join(lines[:3]) or f'exit status {error.returncode}'}") from None


@lru_cache(maxsize=1)
def ffmpeg() -> str:
    env = os.environ.get("FFMPEG_BINARY") or os.environ.get("FFMPEG_PATH")
    if env and os.path.isfile(env):
        return env

    project_root = Path(__file__).resolve().parents[1]
    # Check local bin/ or ffmpeg_bins/ directory inside project root
    for candidate in [
        project_root / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"),
        project_root / "ffmpeg_bins" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"),
    ]:
        if candidate.is_file():
            return str(candidate)

    # Check system PATH
    found = shutil.which("ffmpeg.exe" if os.name == "nt" else "ffmpeg") or shutil.which("ffmpeg")
    if found:
        return found

    # Check imageio-ffmpeg if installed
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.isfile(exe):
            return exe
    except Exception:
        pass

    # Sibling fallback if running next to Wan2GP
    for sibling in [
        project_root.parent / "Wan2GP" / "wan2gp" / "ffmpeg_bins" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"),
        project_root.parent / "wan2gp" / "ffmpeg_bins" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"),
        Path(__file__).resolve().parents[2] / "wan2gp" / "ffmpeg_bins" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"),
    ]:
        if sibling.is_file():
            return str(sibling)

    return "ffmpeg"


@lru_cache(maxsize=1)
def ffprobe() -> str:
    env = os.environ.get("FFPROBE_BINARY") or os.environ.get("FFPROBE_PATH")
    if env and os.path.isfile(env):
        return env

    project_root = Path(__file__).resolve().parents[1]
    for candidate in [
        project_root / "bin" / ("ffprobe.exe" if os.name == "nt" else "ffprobe"),
        project_root / "ffmpeg_bins" / ("ffprobe.exe" if os.name == "nt" else "ffprobe"),
    ]:
        if candidate.is_file():
            return str(candidate)

    found = shutil.which("ffprobe.exe" if os.name == "nt" else "ffprobe") or shutil.which("ffprobe")
    if found:
        return found

    for sibling in [
        project_root.parent / "Wan2GP" / "wan2gp" / "ffmpeg_bins" / ("ffprobe.exe" if os.name == "nt" else "ffprobe"),
        project_root.parent / "wan2gp" / "ffmpeg_bins" / ("ffprobe.exe" if os.name == "nt" else "ffprobe"),
        Path(__file__).resolve().parents[2] / "wan2gp" / "ffmpeg_bins" / ("ffprobe.exe" if os.name == "nt" else "ffprobe"),
    ]:
        if sibling.is_file():
            return str(sibling)

    return "ffprobe"


def upright(image: Image.Image) -> Image.Image:
    try:
        return ImageOps.exif_transpose(image)
    except Exception:
        return image


def upright_size(image: Image.Image) -> tuple[int, int]:
    img = upright(image)
    return img.width, img.height


def probe(path: str | Path) -> dict[str, Any]:
    """Duration, size, frame rate and audio presence of a media file (images: size only)."""
    path = Path(path)
    kind = kind_of(path)
    if kind == "image":
        with Image.open(path) as image:
            width, height = upright_size(image)
            return {"kind": "image", "width": width, "height": height, "duration_s": None, "has_audio": False}
    output = _run([ffprobe(), "-v", "error", "-show_entries", "format=duration:stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,duration", "-of", "json", str(path)]).stdout
    data = json.loads(output or b"{}")
    streams = data.get("streams", [])
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    length = (video or {}).get("duration") or data.get("format", {}).get("duration")
    info = {"kind": kind or ("video" if video else "audio"), "duration_s": round(float(length or 0.0), 3) or None,
            "has_audio": any(stream.get("codec_type") == "audio" for stream in streams)}
    if video:
        rate = video.get("avg_frame_rate") or video.get("r_frame_rate") or "0/1"
        numerator, _, denominator = rate.partition("/")
        info.update(width=video.get("width"), height=video.get("height"), codec=video.get("codec_name"), fps=round(float(numerator) / float(denominator or 1), 3) if float(denominator or 1) else None)
    return info


def generation_time(path: str | Path) -> float | None:
    return None


def poster(path: str | Path, out: str | Path, *, at_s: float | None = None, width: int = 640) -> Path:
    """A JPEG frame of a video or a resized copy of an image."""
    path, out = Path(path), Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if kind_of(path) == "image":
        with Image.open(path) as image:
            image = upright(image).convert("RGB")
            image.thumbnail((width, width * 4))
            image.save(out, quality=88)
        return out
    if at_s is None:
        duration = probe(path).get("duration_s") or 0.0
        at_s = duration / 3
    _run([ffmpeg(), "-y", "-v", "error", "-ss", f"{max(0.0, at_s):.3f}", "-i", str(path), "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "3", str(out)])
    return out


def extract_boundary_frames(
    path: str | Path,
    out_first: str | Path,
    out_last: str | Path,
    target_width: int | None = None,
    target_height: int | None = None
) -> tuple[Path, Path]:
    """Extract exact first frame (t=0.0s) and last frame (t=end) of a video at native or specified resolution."""
    path = Path(path)
    out_first = Path(out_first)
    out_last = Path(out_last)
    out_first.parent.mkdir(parents=True, exist_ok=True)
    out_last.parent.mkdir(parents=True, exist_ok=True)

    info = probe(path)
    duration = float(info.get("duration_s") or 1.0)
    end_t = max(0.0, duration - 0.08)

    vf_args = []
    if target_width and target_height:
        vf_args = ["-vf", f"scale={target_width}:{target_height}"]

    _run([ffmpeg(), "-y", "-v", "error", "-ss", "0.0", "-i", str(path), "-frames:v", "1", *vf_args, "-q:v", "2", str(out_first)])
    _run([ffmpeg(), "-y", "-v", "error", "-ss", f"{end_t:.3f}", "-i", str(path), "-frames:v", "1", *vf_args, "-q:v", "2", str(out_last)])

    return out_first, out_last



def filmstrip(path: str | Path, out: str | Path, *, frames: int = 8, height: int = 90) -> Path:
    """One image holding `frames` evenly spaced frames of a video side by side (timeline thumbnails)."""
    path, out = Path(path), Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    duration = probe(path).get("duration_s") or 1.0
    _run([ffmpeg(), "-y", "-v", "error", "-i", str(path), "-vf", f"fps={frames / max(duration, 0.1):.5f},scale=-2:{height},tile={frames}x1", "-frames:v", "1", "-q:v", "4", str(out)])
    return out


def subtitles_vtt(path: str | Path) -> str:
    tracks = _run([ffprobe(), "-v", "error", "-select_streams", "s", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)]).stdout.split()
    return _run([ffmpeg(), "-v", "error", "-i", str(path), "-map", "0:s:0", "-f", "webvtt", "-"]).stdout.decode("utf-8", "replace") if tracks else ""


def subtitle_cues(path: str | Path) -> list[tuple[float, float, str]]:
    seconds = lambda stamp: sum(float(part) * 60 ** index for index, part in enumerate(reversed(stamp.split(":"))))
    cues = []
    for block in subtitles_vtt(path).replace("\r", "").split("\n\n"):
        lines = block.strip().split("\n")
        timing = next((index for index, line in enumerate(lines) if " --> " in line), None)
        if timing is not None:
            start, end = lines[timing].split(" --> ")
            cues.append((seconds(start.strip()), seconds(end.split()[0]), " ".join(lines[timing + 1:]).strip()))
    return cues


def calc_h3_duration(duration_s: float, fps: int = 24) -> float:
    """Calculate the exact snapped frame duration generated by MiniMax H3 (17k + 5 frames at 24 fps)."""
    raw_frames = max(5, round(float(duration_s) * fps))
    frames = raw_frames + (5 - (raw_frames % 17)) % 17
    return frames / float(fps)


def audio_slice(path: str | Path, start_s: float, end_s: float, out_folder: str | Path) -> Path:
    out = Path(out_folder) / f"{Path(path).stem}-{start_s:.3f}-{end_s:.3f}.wav"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        dur = max(0.01, end_s - start_s)
        _run([ffmpeg(), "-y", "-v", "error", "-ss", f"{start_s:.3f}", "-i", str(path), "-vn", "-af", f"apad=whole_dur={dur:.3f}", "-t", f"{dur:.3f}", "-c:a", "pcm_s16le", str(out)])
    return out


def take_sound(path: str | Path, speed: float, out_folder: str | Path, tempo: str = "") -> Path:
    out = Path(out_folder) / f"{Path(path).stem}-sound{'' if speed == 1.0 else f'-{speed:g}x'}.wav"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        _run([ffmpeg(), "-y", "-v", "error", "-i", str(path), "-vn", *(["-af", tempo] if tempo else []), "-c:a", "pcm_s16le", str(out)])
    return out


def padded_audio(path: str | Path, duration_s: float, out_folder: str | Path) -> Path:
    out = Path(out_folder) / f"{Path(path).stem}-to-{duration_s:.3f}.wav"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        _run([ffmpeg(), "-y", "-v", "error", "-i", str(path), "-vn", "-af", f"apad=whole_dur={duration_s:.3f}", "-c:a", "pcm_s16le", str(out)])
    return out


def joined_audio(paths: list[str | Path], out_folder: str | Path, gap_s: float = 0.3) -> Path:
    key = hashlib.sha1(json.dumps([[str(path), Path(path).stat().st_mtime_ns] for path in paths] + [gap_s]).encode("utf-8")).hexdigest()[:12]
    out = Path(out_folder) / f"lines-{key}.wav"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        inputs = [arg for path in paths for arg in ("-i", str(path))]
        chains = [f"[{index}:a]aresample=48000,aformat=channel_layouts=mono" + (f",apad=pad_dur={gap_s:.3f}" if index < len(paths) - 1 else "") + f"[l{index}]" for index in range(len(paths))]
        graph = ";".join(chains) + ";" + "".join(f"[l{index}]" for index in range(len(paths))) + f"concat=n={len(paths)}:v=0:a=1[out]"
        _run([ffmpeg(), "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[out]", "-c:a", "pcm_s16le", str(out)])
    return out


def _decode_mono(path: str | Path, rate: int) -> np.ndarray:
    raw = _run([ffmpeg(), "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]).stdout
    return np.frombuffer(raw, dtype=np.float32)


def peaks(path: str | Path, buckets: int = 1600) -> dict[str, Any]:
    rate = 8000
    try:
        samples = _decode_mono(path, rate)
    except Exception:
        return {"duration_s": 0.0, "peak": [], "rms": []}
    if samples.size == 0:
        return {"duration_s": 0.0, "peak": [], "rms": []}
    buckets = max(1, min(buckets, samples.size))
    edges = np.linspace(0, samples.size, buckets + 1).astype(np.int64)
    peak = np.maximum.reduceat(np.abs(samples), edges[:-1])
    rms = np.sqrt(np.add.reduceat(samples * samples, edges[:-1]) / np.maximum(np.diff(edges), 1))
    scale = float(peak.max()) or 1.0
    return {"duration_s": round(samples.size / rate, 3), "peak": np.round(peak / scale, 4).tolist(), "rms": np.round(rms / scale, 4).tolist()}


def analyze_song(path: str | Path) -> dict[str, Any]:
    try:
        import librosa
    except ImportError:
        # Fallback if librosa is not installed
        dur = probe(path).get("duration_s") or 0.0
        return {"duration_s": round(dur, 3), "bpm": 120.0, "beats": [], "bars": [], "energy": [], "sections": []}

    rate = 22050
    try:
        samples = _decode_mono(path, rate)
    except Exception:
        return {"duration_s": 0.0, "bpm": None, "beats": [], "bars": [], "energy": [], "sections": []}
    duration = samples.size / rate
    if duration < 1.0:
        return {"duration_s": round(duration, 3), "bpm": None, "beats": [], "bars": [], "energy": [], "sections": []}
    hop = 512
    onset = librosa.onset.onset_strength(y=samples, sr=rate, hop_length=hop)
    tempo, beat_frames = librosa.beat.beat_track(onset_envelope=onset, sr=rate, hop_length=hop, units="frames")
    beats = librosa.frames_to_time(beat_frames, sr=rate, hop_length=hop)
    phase = int(np.argmax([onset[beat_frames[offset::4]].mean() if len(beat_frames[offset::4]) else 0 for offset in range(4)])) if len(beat_frames) >= 8 else 0
    bars = beats[phase::4]
    rms = librosa.feature.rms(y=samples, hop_length=hop)[0]
    points = 400
    energy_edges = np.linspace(0, rms.size, points + 1).astype(np.int64)
    energy = np.add.reduceat(rms, energy_edges[:-1]) / np.maximum(np.diff(energy_edges), 1)
    energy = energy / (energy.max() or 1.0)

    sections = []
    if len(bars) >= 4 and len(energy) > 0:
        time_points = np.linspace(0, duration, len(energy))
        bar_energies = []
        for i in range(len(bars)):
            t_start = bars[i]
            t_end = bars[i+1] if i+1 < len(bars) else duration
            idx = (time_points >= t_start) & (time_points < t_end)
            e = float(energy[idx].mean()) if np.any(idx) else 0.5
            bar_energies.append(e)
        bar_energies = np.array(bar_energies)
        smooth = np.convolve(bar_energies, np.ones(3)/3.0, mode='same')
        threshold_low = float(np.percentile(smooth, 33))
        threshold_high = float(np.percentile(smooth, 66))

        current_type = None
        start_time = 0.0
        start_bar = 0

        for i, (b_time, e) in enumerate(zip(bars, smooth)):
            if e < threshold_low:
                sec_type = "low"
            elif e > threshold_high:
                sec_type = "high"
            else:
                sec_type = "medium"

            if current_type is None:
                current_type = sec_type
                start_time = 0.0
                start_bar = 0
            elif sec_type != current_type and (i - start_bar) >= 4:
                sections.append({
                    "start_s": round(start_time, 2),
                    "end_s": round(float(b_time), 2),
                    "duration_s": round(float(b_time) - start_time, 2),
                    "energy": current_type,
                    "bars": i - start_bar,
                    "pace": "slow_contemplative" if current_type == "low" else ("fast_rhythmic" if current_type == "high" else "moderate")
                })
                current_type = sec_type
                start_time = float(b_time)
                start_bar = i

        sections.append({
            "start_s": round(start_time, 2),
            "end_s": round(duration, 2),
            "duration_s": round(duration - start_time, 2),
            "energy": current_type or "medium",
            "bars": len(bars) - start_bar,
            "pace": "slow_contemplative" if current_type == "low" else ("fast_rhythmic" if current_type == "high" else "moderate")
        })

    return {"duration_s": round(duration, 3), "bpm": round(float(np.atleast_1d(tempo)[0]), 1), "beats": np.round(beats, 3).tolist(), "bars": np.round(bars, 3).tolist(),
            "energy": np.round(energy, 4).tolist(), "sections": sections}


def time_to_seconds(t_str: str) -> float:
    """Convert MM:SS.mmm, HH:MM:SS.mmm, or SS.mmm to seconds float."""
    t_str = t_str.strip().replace(",", ".")
    if t_str.endswith("s"):
        t_str = t_str[:-1].strip()
    parts = t_str.split(":")
    if len(parts) == 3:
        return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
    elif len(parts) == 2:
        return float(parts[0]) * 60 + float(parts[1])
    else:
        return float(parts[0])


def parse_lyric_timeline(text: str, total_duration: float | None = None) -> list[dict[str, Any]]:
    """Parse timestamped lyrics (LRC, SRT, or range formats like [00:12.50 - 00:18.00] Line).
    Returns list of {'start_s': float, 'end_s': float, 'duration_s': float, 'text': str, 'raw': str}.
    """
    if not text or not text.strip():
        return []

    lines = text.strip().splitlines()
    entries: list[dict[str, Any]] = []

    # Pattern 1: Range format e.g. [00:12.500 - 00:18.000] Line, 00:12.500 --> 00:18.000 Line, 00:12 - 00:18 Line
    range_pat = re.compile(
        r"^\[?\s*(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?|\d+(?:\.\d+)?s?)\s*(?:[-~–—]|-->|\bto\b)\s*(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?|\d+(?:\.\d+)?s?)\s*\]?\s*[:：]?\s*(.*)$",
        re.IGNORECASE
    )

    # Pattern 2: Single timestamp e.g. [00:12.50] Lyric or [12.5s] Lyric
    single_pat = re.compile(
        r"^\[\s*(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?|\d+(?:\.\d+)?s?)\s*\]\s*(.*)$"
    )

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue

        # Check range pattern
        m_range = range_pat.match(line)
        if m_range:
            try:
                s_time = time_to_seconds(m_range.group(1))
                e_time = time_to_seconds(m_range.group(2))
                lyric = m_range.group(3).strip()
                if e_time > s_time:
                    entries.append({
                        "start_s": round(s_time, 2),
                        "end_s": round(e_time, 2),
                        "duration_s": round(e_time - s_time, 2),
                        "text": lyric,
                        "raw": line
                    })
                    continue
            except Exception:
                pass

        # Check single timestamp pattern (LRC)
        m_single = single_pat.match(line)
        if m_single:
            try:
                s_time = time_to_seconds(m_single.group(1))
                lyric = m_single.group(2).strip()
                entries.append({
                    "start_s": round(s_time, 2),
                    "end_s": None,
                    "duration_s": None,
                    "text": lyric,
                    "raw": line
                })
                continue
            except Exception:
                pass

    if not entries:
        return []

    # Sort entries by start_s
    entries.sort(key=lambda x: x["start_s"])

    # Fill end_s and duration_s for single timestamp entries (LRC chaining)
    for i in range(len(entries)):
        if entries[i]["end_s"] is None:
            if i + 1 < len(entries):
                next_start = entries[i + 1]["start_s"]
                entries[i]["end_s"] = next_start
                entries[i]["duration_s"] = round(next_start - entries[i]["start_s"], 2)
            elif total_duration and total_duration > entries[i]["start_s"]:
                entries[i]["end_s"] = round(total_duration, 2)
                entries[i]["duration_s"] = round(total_duration - entries[i]["start_s"], 2)
            else:
                entries[i]["end_s"] = round(entries[i]["start_s"] + 5.0, 2)
                entries[i]["duration_s"] = 5.0

    return entries


def import_file(source: str | Path, media_folder: str | Path, *, move: bool = False, name: str | None = None) -> Path:
    source, media_folder = Path(source), Path(media_folder)
    media_folder.mkdir(parents=True, exist_ok=True)
    original = Path(name or source.name)
    stem = "".join(char if char.isalnum() or char in "-_" else "_" for char in original.stem)[:48] or "media"
    target = media_folder / f"{stem}-{uuid.uuid4().hex[:6]}{original.suffix.lower()}"
    (shutil.move if move else shutil.copy2)(str(source), str(target))
    return target


def cache_key(path: str | Path, *parts: Any) -> str:
    path = Path(path)
    stat = path.stat()
    return hashlib.sha1(f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{parts}".encode()).hexdigest()[:20]
