"""Checks for the Gambit94 automatic lossless download mode."""
import os
import re
import subprocess

from mutagen import File
from mutagen.flac import FLAC
from antra.utils.runtime import get_ffmpeg_exe


def verified_depth(path, expected_ms=None, target=None):
    """Decode the entire audio stream. A truncated FLAC can retain a perfect header."""
    try:
        audio = File(path)
        info = audio.info
        depth = info.bits_per_sample
        length = info.length
    except OSError:
        raise
    except Exception as exc:
        raise ValueError("Missing or unreadable audio header") from exc
    if not isinstance(audio, FLAC) and getattr(info, "codec", "") != "alac":
        raise ValueError("Expected FLAC or ALAC")
    if target:
        ext = ".m4a" if target == "alac" else ".flac"
        if not path.lower().endswith(ext) or isinstance(audio, FLAC) != (ext == ".flac"):
            raise ValueError(f"Incorrect output codec or extension, expected {ext}")
    if depth not in (16, 24) or length <= 0:
        raise ValueError("Unknown duration or unsupported bit depth")
    if expected_ms and length < expected_ms / 1000 - max(2, expected_ms * 0.00003):
        raise ValueError("File is shorter than the requested recording")
    exe = get_ffmpeg_exe()
    if not exe:
        raise RuntimeError("FFmpeg is required for lossless verification")
    proc = subprocess.run(
        [exe, "-nostdin", "-v", "error", "-xerror", "-progress", "pipe:1",
         "-i", os.path.abspath(path), "-map", "0:a:0", "-f", "null", "-"],
        capture_output=True, timeout=max(120, length * 2),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    times = re.findall(rb"^out_time_us=(\d+)", proc.stdout, re.M)
    if proc.returncode or not times or int(times[-1]) / 1e6 < length - 0.05:
        raise ValueError("Incomplete or corrupt audio stream")
    return depth
