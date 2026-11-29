"""Metadata policy for stripped MP4 outputs."""

import mmap
from pathlib import Path


STRIP_METADATA_ARGS = ("-map_metadata", "-1", "-map_chapters", "-1",
                      "-map_metadata:s:v", "-1", "-map_metadata:s:a", "-1")
BITEXACT_ARGS = ("-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact")

# What the mp4 muxer writes by itself under bitexact. Any other tag (creation_time, location, encoder, make, ...) fails.
ALLOWED_FORMAT_TAGS = frozenset({"major_brand", "minor_version", "compatible_brands"})
ALLOWED_STREAM_TAGS = {"handler_name": frozenset({"VideoHandler", "SoundHandler"}),
                       "language": frozenset({"und"}),
                       "vendor_id": frozenset({"[0][0][0][0]"}),
                       "encoder": frozenset({"Lavc libx264", "Lavc aac"})}  # bitexact form: names no version or host
FORBIDDEN_BYTES = (b"\xa9xyz", b"mdta", b"com.apple", b"creation", b"location")  # long markers only: short ones occur by chance in video data


def metadata_problem(path: Path, data: dict) -> str | None:
    """Check ffprobe tags and file bytes without copying the entire video into memory."""
    for stream in data.get("streams") or []:
        for key, value in (stream.get("tags") or {}).items():
            if value not in ALLOWED_STREAM_TAGS.get(key, ()):
                return "unexpected stream tag"
    for key in (data.get("format") or {}).get("tags") or {}:
        if key not in ALLOWED_FORMAT_TAGS:
            return "unexpected container tag"
    try:
        with path.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as blob:
            if any(blob.find(marker) >= 0 for marker in FORBIDDEN_BYTES):
                return "metadata marker in file bytes"
            # The muxer may write an empty eight-byte ilst box.
            offset = blob.find(b"ilst")
            while offset >= 0:
                if offset < 4 or blob[offset - 4:offset] != b"\x00\x00\x00\x08":
                    return "non-empty metadata item list"
                offset = blob.find(b"ilst", offset + 4)
    except (OSError, ValueError):
        return "cannot scan output metadata"
    return None
