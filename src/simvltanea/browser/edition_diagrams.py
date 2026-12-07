"""Deterministic, media-free diagrams derived from public edition records."""
from __future__ import annotations
from html import escape
import re
import struct
import zlib

PUBLIC_DIAGRAM_PREFIX = "edition-configuration-"
DIAGRAM_WIDTH, DIAGRAM_HEIGHT = 480, 270
PREVIEW_WIDTH, PREVIEW_HEIGHT = 1200, 630
MAX_DIAGRAM_BYTES = 12_000
CELL_KEYS = {"fracture_cells": "FRACTURE MAP", "score_cells": "RECONFIGURATION SCORE", "signal_cells": "SIGNAL MAP"}


def _box(cell: object) -> list[float]:
    if isinstance(cell, (list, tuple)) and len(cell) == 4:
        values = cell
    elif isinstance(cell, dict):
        values = [cell.get(key) for key in ("x", "y", "width", "height")]
    else:
        raise ValueError("visual-sketch cells must be objects")
    if any(type(value) not in (int, float) for value in values):
        raise ValueError("visual-sketch cells need numeric x, y, width and height")
    x, y, width, height = (float(value) for value in values)
    if x < 0 or y < 0 or width <= 0 or height <= 0 or x + width > 1.01 or y + height > 1.01:
        raise ValueError("visual-sketch cells must fit their normalized canvas")
    return [x, y, width, height]


def derive_configuration(edition: object) -> dict:
    """Derive the public schematic solely from validated, pre-existing registry fields."""
    if not isinstance(edition, dict):
        raise ValueError("edition must be an object")
    sketch = edition.get("visual_sketch")
    if isinstance(sketch, dict):
        present = [key for key in CELL_KEYS if key in sketch]
        if len(present) > 1:
            raise ValueError("visual sketch has more than one cell map")
        if present:
            key = present[0]
            raw = sketch[key]
            if not isinstance(raw, list) or not raw:
                raise ValueError(f"{key} must be a non-empty array")
            cells = [_box(cell) for cell in raw]
            declared = sketch.get("slices")
            if declared is not None and declared != len(cells):
                raise ValueError(f"{key} count differs from visual_sketch.slices")
            return {"unit": "cells", "counts": [len(cells)], "layouts": [{"label": CELL_KEYS[key], "cells": cells}]}
        if sketch.get("style") == "serial" and type(sketch.get("slices")) is int and sketch["slices"] > 0:
            count = sketch["slices"]
            return {"unit": "slices", "counts": [count], "layouts": [{"label": "SERIAL SKETCH", "cells": []}]}

    family = edition.get("family")
    composition = edition.get("composition")
    if family != "simultaneous_field" or not isinstance(composition, dict):
        raise ValueError("public edition has no derivable configuration fields")
    role = composition.get("panel_arrangement_role", "")
    model = composition.get("arrangement_model_role", "")
    folded_role = role.casefold() if isinstance(role, str) else ""
    if not isinstance(model, str):
        raise ValueError("simultaneous field must state its arrangement model")
    structured = composition.get("panel_counts")
    if structured is not None:
        if (not isinstance(structured, list) or not structured
                or any(type(n) is not int for n in structured)):
            raise ValueError("composition.panel_counts must be a non-empty array of integers")
        counts = sorted(set(structured))
    elif "N=" in model:
        match = re.search(r"N=(\d+)\.\.(\d+)", model)
        if not match:
            raise ValueError("edition does not state a derivable panel range")
        start, end = map(int, match.groups())
        counts = list(range(start, end + 1))
    else:
        note = edition.get("note", "")
        counts = sorted({int(value) for value in re.findall(r"\b([1-9]|1[0-2])\b", note)}) if isinstance(note, str) else []
    if not counts or counts[0] < 1 or counts[-1] > 12:
        raise ValueError("derived panel counts must be from 1 through 12; state them as N=a..b in "
                         "composition.arrangement_model_role or as composition.panel_counts, "
                         "or withhold the edition from the public catalog")
    if "portrait" in folded_role and "landscape" in folded_role:
        layouts = [{"label": "PORTRAIT RELATIONAL GRID", "cells": []},
                   {"label": "LANDSCAPE RELATIONAL GRID", "cells": []}]
    elif "authored" in folded_role and "pairs" in folded_role:
        layouts = [{"label": "AUTHORED PAIRS", "cells": []}]
    else:
        raise ValueError("simultaneous field has no derivable arrangement label")
    return {"unit": "panels", "counts": counts, "layouts": layouts}


def validate_configuration(value: object) -> dict:
    if not isinstance(value, dict) or set(value) != {"unit", "counts", "layouts"}:
        raise ValueError("configuration must contain unit, counts and layouts")
    if value["unit"] not in ("panels", "cells", "slices"):
        raise ValueError("configuration has an unknown unit")
    counts = value["counts"]
    if not isinstance(counts, list) or not counts or counts != sorted(set(counts)) or any(type(n) is not int or n < 1 for n in counts):
        raise ValueError("configuration counts must be unique ascending positive integers")
    layouts = value["layouts"]
    if not isinstance(layouts, list) or not layouts:
        raise ValueError("configuration layouts must be non-empty")
    clean = []
    for layout in layouts:
        if not isinstance(layout, dict) or set(layout) != {"label", "cells"} or not isinstance(layout["label"], str) or not isinstance(layout["cells"], list):
            raise ValueError("configuration layout must contain a label and cells")
        clean.append({"label": layout["label"], "cells": [_box(cell) for cell in layout["cells"]]})
    return {"unit": value["unit"], "counts": list(counts), "layouts": clean}


def diagram_alt(configuration: object) -> str:
    config = validate_configuration(configuration)
    counts = config["counts"]
    amount = str(counts[0]) if len(counts) == 1 else f"{counts[0]}–{counts[-1]}"
    labels = ", ".join(layout["label"].lower() for layout in config["layouts"])
    return f"Configuration, not replay: {amount} {config['unit']}; {labels}."


def _amount(config: dict) -> str:
    counts = config["counts"]
    return str(counts[0]) if len(counts) == 1 else f"{counts[0]}–{counts[-1]}"


def _glyph_box(layout: dict) -> list[float]:
    """Abstract orientation outline for a layout whose cell geometry the registry does not record."""
    if "portrait" in layout["label"].casefold():
        return [0.3, 0.0, 0.4, 1.0]
    return [0.0, 0.2, 1.0, 0.6]


# 5x7 bitmap capitals, digits and punctuation so the preview PNG can carry its label without an imaging dependency.
_FONT = {
    "A": "01110 10001 10001 11111 10001 10001 10001", "C": "01110 10001 10000 10000 10000 10001 01110",
    "E": "11111 10000 10000 11110 10000 10000 11111", "F": "11111 10000 10000 11110 10000 10000 10000",
    "G": "01110 10001 10000 10111 10001 10001 01110", "I": "01110 00100 00100 00100 00100 00100 01110",
    "L": "10000 10000 10000 10000 10000 10000 11111", "N": "10001 11001 10101 10011 10001 10001 10001",
    "O": "01110 10001 10001 10001 10001 10001 01110", "P": "11110 10001 10001 11110 10000 10000 10000",
    "R": "11110 10001 10001 11110 10100 10010 10001", "T": "11111 00100 00100 00100 00100 00100 00100",
    "S": "01111 10000 10000 01110 00001 00001 11110", "U": "10001 10001 10001 10001 10001 10001 01110", "Y": "10001 10001 01010 00100 00100 00100 00100",
    ",": "00000 00000 00000 00000 00110 00100 01000", "-": "00000 00000 00000 11111 00000 00000 00000",
    "–": "00000 00000 00000 11111 00000 00000 00000", " ": "00000 00000 00000 00000 00000 00000 00000",
    "0": "01110 10001 10011 10101 11001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
    "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "00110 01000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00010 01100",
}


def configuration_svg(configuration: object) -> bytes:
    config = validate_configuration(configuration)
    count = max(config["counts"])
    amount = f"{_amount(config)} {config['unit'].upper()}"
    layouts = config["layouts"]
    slot_width = 190 if len(layouts) == 2 else 260
    start = (DIAGRAM_WIDTH - (len(layouts) * slot_width + (len(layouts) - 1) * 24)) / 2
    drawings = []
    for index, layout in enumerate(layouts):
        x = int(start + index * (slot_width + 24))
        drawings.append(f'<text class="label" x="{x + slot_width / 2:.2f}" y="96" text-anchor="middle">{escape(layout["label"])}</text>')
        if layout["cells"]:
            for number, (left, top, width, height) in enumerate(layout["cells"], 1):
                px, py, pw, ph = x + left * slot_width, 110 + top * 104, width * slot_width, height * 104
                drawings.append(f'<rect class="cell" x="{px:.2f}" y="{py:.2f}" width="{pw:.2f}" height="{ph:.2f}"/>'
                                f'<text x="{px + pw / 2:.2f}" y="{py + ph / 2 + 4:.2f}" text-anchor="middle">{number}</text>')
        else:
            left, top, width, height = _glyph_box(layout)
            px, py, pw, ph = x + left * slot_width, 110 + top * 104, width * slot_width, height * 104
            drawings.append(f'<rect class="glyph" x="{px:.2f}" y="{py:.2f}" width="{pw:.2f}" height="{ph:.2f}"/>'
                            f'<text x="{px + pw / 2:.2f}" y="{py + ph / 2 + 4:.2f}" text-anchor="middle">{_amount(config)}</text>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="480" height="270" viewBox="0 0 480 270" role="img" aria-labelledby="title desc">'
           '<title id="title">CONFIGURATION, NOT REPLAY</title>' f'<desc id="desc">{escape(diagram_alt(config))}</desc>'
           '<rect width="480" height="270" fill="#101114"/><style>text{font-family:system-ui,sans-serif;fill:#eee;font-size:11px}'
           '.notice{font-size:18px;font-weight:700;fill:#d6f7dc}.label{fill:#b9bcc5}.cell{fill:#202c25;stroke:#b3e2be;stroke-width:2}.glyph{fill:none;stroke:#b3e2be;stroke-width:2;stroke-dasharray:6 4}</style>'
           '<text class="notice" x="240" y="34" text-anchor="middle">CONFIGURATION, NOT REPLAY</text>'
           f'<text x="240" y="62" text-anchor="middle">{amount}</text>{"".join(drawings)}</svg>')
    data = svg.encode()
    if len(data) > MAX_DIAGRAM_BYTES:
        raise ValueError("configuration diagram exceeds its size budget")
    return data


def configuration_png(configuration: object) -> bytes:
    """Draw the same cell geometry as a crawler-compatible 1200x630 PNG."""
    config = validate_configuration(configuration)
    pixels = [bytearray((16, 17, 20) * PREVIEW_WIDTH) for _ in range(PREVIEW_HEIGHT)]
    def rect(x, y, width, height, colour):
        colour = bytes(colour)
        for row in range(max(0, y), min(PREVIEW_HEIGHT, y + height)):
            for col in range(max(0, x), min(PREVIEW_WIDTH, x + width)):
                pixels[row][col * 3:col * 3 + 3] = colour
    def text(message, centre_x, top, scale, colour):
        glyphs = [_FONT[ch].split() for ch in message]
        left = int(centre_x - (len(glyphs) * 6 * scale - scale) / 2)
        for position, glyph in enumerate(glyphs):
            for gy, line in enumerate(glyph):
                for gx, bit in enumerate(line):
                    if bit == "1":
                        rect(left + (position * 6 + gx) * scale, top + gy * scale, scale, scale, colour)
    text("CONFIGURATION, NOT REPLAY", PREVIEW_WIDTH // 2, 40, 7, (214, 247, 220))
    text(f"{_amount(config)} {config['unit'].upper()}", PREVIEW_WIDTH // 2, 112, 4, (238, 238, 238))
    layouts = config["layouts"]
    slot = 460 if len(layouts) == 2 else 700
    start = (PREVIEW_WIDTH - (len(layouts) * slot + (len(layouts) - 1) * 50)) // 2
    for index, layout in enumerate(layouts):
        x = start + index * (slot + 50)
        if layout["cells"]:
            for left, top, width, height in layout["cells"]:
                px, py, pw, ph = int(x + left * slot), int(190 + top * 360), max(2, int(width * slot)), max(2, int(height * 360))
                rect(px, py, pw, ph, (179, 226, 190)); rect(px + 4, py + 4, max(0, pw - 8), max(0, ph - 8), (32, 44, 37))
        else:
            left, top, width, height = _glyph_box(layout)
            px, py, pw, ph = int(x + left * slot), int(190 + top * 360), int(width * slot), int(height * 360)
            for dash in range(0, pw, 24):
                rect(px + dash, py, min(14, pw - dash), 4, (179, 226, 190)); rect(px + dash, py + ph - 4, min(14, pw - dash), 4, (179, 226, 190))
            for dash in range(0, ph, 24):
                rect(px, py + dash, 4, min(14, ph - dash), (179, 226, 190)); rect(px + pw - 4, py + dash, 4, min(14, ph - dash), (179, 226, 190))
            text(_amount(config), px + pw // 2, py + ph // 2 - 14, 4, (238, 238, 238))
    raw = b''.join(b'\0' + bytes(row) for row in pixels)
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', PREVIEW_WIDTH, PREVIEW_HEIGHT, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b'')


def diagram_path(slug: str, suffix: str = "svg") -> str:
    if not slug.startswith("edition-") or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in slug) or suffix not in ("svg", "png"):
        raise ValueError("unsafe public edition diagram path")
    return f"{PUBLIC_DIAGRAM_PREFIX}{slug.removeprefix('edition-')}.{suffix}"
