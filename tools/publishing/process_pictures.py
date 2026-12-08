"""Stage a static gallery from reviewed synthetic evidence and the public chronology."""
from __future__ import annotations

from functools import lru_cache
from html import escape
import json
from pathlib import Path
import re
import struct
import zlib

from simvltanea.browser import ENGINEERED_ITERATIONS
from tools.paths import REPO_ROOT
from tools.publishing.about_page import page_shell
from tools.publishing.launch_files import _png_chunk, png_chunk_types
from tools.publishing.page_previews import PNG_SIGNATURE, _rgb_png
from tools.publishing.process_timeline import catalog_links, load_timeline, validate

GALLERY_PATH = "process/pictures/index.html"
SOURCE = REPO_ROOT / "config/process-pictures.json"
EVIDENCE = REPO_ROOT / "evidence/visual-proof"
IMAGE_SUFFIXES = {".avif", ".gif", ".heic", ".jpeg", ".jpg", ".png", ".svg", ".tif", ".tiff", ".webp"}
PICTURE_NAME = re.compile(r"(?:frames|versions)/[a-z0-9]+(?:-[a-z0-9]+)*\.png\Z")
IMAGE_CHUNKS = {"IHDR", "PLTE", "IDAT", "IEND", "pHYs"}
THUMB_EDGE = 160


def _one_line(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value.splitlines()) == 1


def load_pictures(source: Path = SOURCE, evidence: Path = EVIDENCE) -> list[dict]:
    """Resolve dates and Process links from the catalog and timeline, and fail closed on new evidence."""
    data = json.loads(source.read_text(encoding="utf-8"))
    if data.get("schema") != "simvltanea.process-pictures/1":
        raise ValueError("Process Pictures has an unsupported schema")
    pictures, omit = data["pictures"], data["omit"]
    if not isinstance(pictures, dict) or not isinstance(omit, dict) or pictures.keys() & omit.keys():
        raise ValueError("Process Pictures needs disjoint picture and omission maps")
    if not all(_one_line(reason) for reason in omit.values()):
        raise ValueError("every omitted Process Picture needs a reason")
    inventory = {file.relative_to(evidence).as_posix() for file in evidence.rglob("*")
                 if file.suffix.lower() in IMAGE_SUFFIXES and (file.is_file() or file.is_symlink())}
    if difference := inventory ^ (pictures.keys() | omit.keys()):
        raise ValueError("Process Pictures inventory mismatch: " + ", ".join(sorted(difference)))

    timeline = load_timeline()
    validate(timeline, ENGINEERED_ITERATIONS)
    events = {entry["slug"]: entry for entry in timeline}
    version_events = {version["slug"]: (version, entry)
                      for entry, versions in zip(timeline, catalog_links(timeline, ENGINEERED_ITERATIONS))
                      for version in versions}
    records = []
    for name, copy in pictures.items():
        if not PICTURE_NAME.fullmatch(name):
            raise ValueError(f"unsupported Process Picture path: {name}")
        path = evidence / name
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"Process Picture must be a regular evidence file: {name}")
        if not isinstance(copy, dict) or not all(_one_line(copy.get(key)) for key in ("caption", "alt")):
            raise ValueError(f"Process Picture needs a one-line caption and alt text: {name}")
        if copy["alt"].strip().casefold() in {name, path.name, path.stem} or copy["alt"].strip().lower().endswith(".png"):
            raise ValueError(f"Process Picture alt text must describe the image: {name}")
        if name.startswith("versions/"):
            if "event" in copy or path.stem not in version_events:
                raise ValueError(f"version still needs a catalog-derived Process entry: {name}")
            version, event = version_events[path.stem]
            stamp = version["date"]
        else:
            event = events.get(copy.get("event"))
            if event is None:
                raise ValueError(f"evidence frame needs a Process entry: {name}")
            stamp = event["date"]
        records.append({"name": name, "anchor": "picture-" + name[:-4].replace("/", "-"),
                        "date": stamp, "event": event, "bytes": path.read_bytes(),
                        "caption": copy["caption"], "alt": copy["alt"]})
    return sorted(records, key=lambda item: (item["date"], item["name"]))


@lru_cache(maxsize=32)
def _thumbnail(data: bytes) -> tuple[int, int, bytes]:
    """Downsample the complete frame to a small PNG without adding a build dependency."""
    if set(png_chunk_types(data)) - IMAGE_CHUNKS:
        raise ValueError("Process Picture PNG contains unreviewed metadata")
    width, height, source = _rgb_png(data)
    scale = min(1, THUMB_EDGE / max(width, height))
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    # Use the PNG Sub filter, which keeps areas of flat colour inexpensive.
    columns = [(2 * x + 1) * width // (2 * w) for x in range(w)]
    rows = []
    for y in range(h):
        row = source[(2 * y + 1) * height // (2 * h)]
        raw = bytes(channel for x in columns for channel in row[x])
        rows.append(b"\x01" + raw[:3] + bytes((a - b) & 255 for a, b in zip(raw[3:], raw)))
    header = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = (PNG_SIGNATURE + _png_chunk(b"IHDR", header)
           + _png_chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + _png_chunk(b"IEND", b""))
    return w, h, png


def picture_page_files() -> dict[str, bytes]:
    files, figures = {}, []
    for item in load_pictures():
        anchor, stamp, event = item["anchor"], item["date"], item["event"]
        caption, alt = escape(item["caption"]), escape(item["alt"])
        original = "visual-proof/" + item["name"]
        preview = f"process/pictures/previews/{anchor}.png"
        width, height, image = _thumbnail(item["bytes"])
        files[original], files[preview] = item["bytes"], image
        figures.append(
            f'<li><figure id="{anchor}"><img src="/{preview}" alt="{alt}" '
            f'width="{width}" height="{height}" loading="lazy" decoding="async">'
            f'<figcaption><time datetime="{stamp}">{stamp}</time><br>{caption}<br>'
            f'<a href="/process.html#{event["slug"]}">{escape(event["title"])}</a><br>'
            f'<a href="/{original}" aria-label="Full-size PNG: {alt}">Full-size PNG</a> · '
            f'<a href="#{anchor}" aria-label="Share picture: {alt}">Share picture</a>'
            '</figcaption></figure></li>'
        )
    body = ('<p>Stills from the technical proofs, playable versions and Studio launch.</p>'
            '<ol class="process-pictures">' + "\n".join(figures) + '</ol>')
    files[GALLERY_PATH] = page_shell("Process pictures", body, "pictures")
    return files
