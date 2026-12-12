"""Checks for the Gambit94 automatic lossless download mode."""
import os
import re
import subprocess

from mutagen import File
from mutagen.flac import FLAC
from antra.utils.runtime import get_ffmpeg_exe


def verified_depth(path, expected_ms=None, target=None, samples=None):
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
    args = [exe, "-nostdin", "-v", "error", "-xerror", "-nostats",
            "-i", os.path.abspath(path), "-map", "0:a:0", "-c:a", "pcm_s16le", "-f", "framecrc", "pipe:2"]
    if samples is not None:
        # Collect a bounded mono excerpt during the same full verification decode.
        start = max(0, length / 2 - 90)
        args += ["-map", "0:a:0", "-af", f"atrim=start={start}:duration=180",
                 "-ac", "1", "-ar", "11025", "-f", "f32le", "pipe:1"]
    proc = subprocess.run(
        args,
        capture_output=True, timeout=max(120, length * 2),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    # FFmpeg 6 reports the start of the last packet as progress. Count
    # decoded PCM samples instead, independent of the final packet size.
    frames = re.findall(rb"^0,\s*-?\d+,\s*-?\d+,\s*(\d+),", proc.stderr, re.M)
    decoded = sum(map(int, frames)) / info.sample_rate
    if proc.returncode or not frames or decoded < length - 0.05:
        raise ValueError("Incomplete or corrupt audio stream")
    if samples is not None:
        samples.append(proc.stdout)
    return depth
