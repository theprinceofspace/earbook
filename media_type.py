"""Work out what an audio file really is from its contents, not its name.

A file named .mp3 can actually be an MP4/M4B. Apple's player refuses a file
whose declared type doesn't match its contents, so feeds and downloads use
the type found here.
"""

import os
import struct
from functools import lru_cache
from typing import Optional, Tuple

EXT_FOR = {
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4b",
    "audio/ogg": ".ogg",
    "audio/flac": ".flac",
    "audio/wav": ".wav",
    "audio/aac": ".aac",
}

_BY_EXT = {
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".m4b": "audio/mp4", ".mp4": "audio/mp4",
    ".aac": "audio/aac", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".flac": "audio/flac", ".wav": "audio/wav",
}


def _sniff(head: bytes) -> Optional[str]:
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return "audio/mp4"
    if head.startswith(b"ID3"):
        return "audio/mpeg"
    if head.startswith(b"OggS"):
        return "audio/ogg"
    if head.startswith(b"fLaC"):
        return "audio/flac"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "audio/wav"
    if len(head) >= 2 and head[0] == 0xFF:
        if head[1] & 0xF6 == 0xF0:  # ADTS AAC
            return "audio/aac"
        if head[1] & 0xE0 == 0xE0:  # MPEG audio frame
            return "audio/mpeg"
    return None


def _moov_first(path: str) -> Optional[bool]:
    """For MP4 files: True if the index (moov) comes before the audio (mdat)."""
    try:
        with open(path, "rb") as f:
            size_total = os.fstat(f.fileno()).st_size
            pos = 0
            for _ in range(64):
                if pos + 8 > size_total:
                    return None
                f.seek(pos)
                hdr = f.read(8)
                size, kind = struct.unpack(">I4s", hdr)
                if size == 1:
                    size = struct.unpack(">Q", f.read(8))[0]
                elif size == 0:
                    size = size_total - pos
                if kind == b"moov":
                    return True
                if kind == b"mdat":
                    return False
                if size < 8:
                    return None
                pos += size
    except OSError:
        return None
    return None


@lru_cache(maxsize=4096)
def _probe(path: str, mtime: float, size: int) -> Tuple[str, bool, Optional[bool]]:
    ext = os.path.splitext(path)[1].lower()
    by_name = _BY_EXT.get(ext, "audio/mpeg")
    try:
        with open(path, "rb") as f:
            head = f.read(12)
    except OSError:
        return by_name, False, None
    real = _sniff(head) or by_name
    moov = _moov_first(path) if real == "audio/mp4" else None
    return real, real != by_name, moov


def probe(path: str) -> Tuple[str, bool, Optional[bool]]:
    """Return (mime_type, name_mismatch, moov_first). Cached until the file changes."""
    try:
        st = os.stat(path)
    except OSError:
        return _BY_EXT.get(os.path.splitext(path)[1].lower(), "audio/mpeg"), False, None
    return _probe(path, st.st_mtime, st.st_size)


def mime_type(path: str) -> str:
    return probe(path)[0]


def proper_filename(path: str) -> str:
    """The file's name with an extension that matches its contents."""
    stem, ext = os.path.splitext(os.path.basename(path))
    real = mime_type(path)
    if _BY_EXT.get(ext.lower()) == real:
        return stem + ext
    return stem + EXT_FOR.get(real, ext)
