"""Deterministic, media-free diagrams for public edition configurations."""
from __future__ import annotations

from html import escape

PUBLIC_DIAGRAM_PREFIX = "edition-configuration-"
DIAGRAM_WIDTH = 480
DIAGRAM_HEIGHT = 270
MAX_DIAGRAM_BYTES = 12_000
LAYOUT_LABELS = {
    "portrait_rows": "PORTRAIT / ROWS",
    "landscape_columns": "LANDSCAPE / COLUMNS",
    "portrait_authored": "PORTRAIT / AUTHORED",
    "landscape_authored": "LANDSCAPE / AUTHORED",
    "triptych": "TRIPTYCH",
}


def validate_configuration(value: object) -> dict:
    """Return the small public schema after rejecting unknown or ambiguous fields."""
    if not isinstance(value, dict) or set(value) != {"panel_counts", "layouts"}:
        raise ValueError("configuration must contain only panel_counts and layouts")
    counts, layouts = value["panel_counts"], value["layouts"]
    if (not isinstance(counts, list) or not counts or any(type(n) is not int or not 1 <= n <= 12 for n in counts)
            or counts != sorted(set(counts))):
        raise ValueError("panel_counts must be unique ascending integers from 1 through 12")
    if (not isinstance(layouts, list) or not layouts or any(name not in LAYOUT_LABELS for name in layouts)
            or len(layouts) != len(set(layouts))):
        raise ValueError("layouts must be unique registered layout labels")
    return {"panel_counts": list(counts), "layouts": list(layouts)}


def diagram_alt(configuration: object) -> str:
    """Factual alt text containing only the validated configuration vocabulary."""
    config = validate_configuration(configuration)
    counts = config["panel_counts"]
    panel_text = f"{counts[0]} panels" if len(counts) == 1 else f"{counts[0]}–{counts[-1]} panels"
    layouts = ", ".join(LAYOUT_LABELS[name].lower().replace(" / ", " ") for name in config["layouts"])
    return f"Configuration, not replay: {panel_text}; layouts: {layouts}."


def _cells(layout: str, count: int, x: int, y: int, width: int, height: int) -> str:
    cells = []
    if layout in ("portrait_rows", "portrait_authored"):
        cell_h = height / count
        boxes = [(x, y + i * cell_h, width, cell_h) for i in range(count)]
    else:
        cell_w = width / count
        boxes = [(x + i * cell_w, y, cell_w, height) for i in range(count)]
    for index, (left, top, cell_w, cell_h) in enumerate(boxes, 1):
        cells.append(f'<rect x="{left:.2f}" y="{top:.2f}" width="{cell_w:.2f}" height="{cell_h:.2f}"/>'
                     f'<text x="{left + cell_w / 2:.2f}" y="{top + cell_h / 2 + 4:.2f}" text-anchor="middle">{index}</text>')
    return "".join(cells)


def configuration_svg(configuration: object) -> bytes:
    """Draw a bounded schematic without raster images, scripts, fonts, URLs, or metadata."""
    config = validate_configuration(configuration)
    count = max(config["panel_counts"])
    panels = (str(count) if len(config["panel_counts"]) == 1
              else f'{config["panel_counts"][0]}–{count}') + " PANELS"
    layouts = config["layouts"]
    slot_width = 190 if len(layouts) == 2 else 260
    start = (DIAGRAM_WIDTH - (len(layouts) * slot_width + (len(layouts) - 1) * 24)) / 2
    drawings = []
    for index, layout in enumerate(layouts):
        x = int(start + index * (slot_width + 24))
        drawings.append(f'<text class="label" x="{x + slot_width / 2:.2f}" y="96" text-anchor="middle">'
                        f'{escape(LAYOUT_LABELS[layout])}</text>')
        drawings.append(f'<g class="cells">{_cells(layout, count, x, 110, slot_width, 104)}</g>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{DIAGRAM_WIDTH}" height="{DIAGRAM_HEIGHT}" '
           f'viewBox="0 0 {DIAGRAM_WIDTH} {DIAGRAM_HEIGHT}" role="img" aria-labelledby="title desc">'
           '<title id="title">CONFIGURATION, NOT REPLAY</title>'
           f'<desc id="desc">{escape(diagram_alt(config))}</desc>'
           '<rect width="480" height="270" fill="#101114"/>'
           '<style>text{font-family:system-ui,sans-serif;fill:#eee;font-size:11px}.notice{font-size:18px;font-weight:700;fill:#d6f7dc}'
           '.label{fill:#b9bcc5}.cells rect{fill:#202c25;stroke:#b3e2be;stroke-width:2}</style>'
           '<text class="notice" x="240" y="34" text-anchor="middle">CONFIGURATION, NOT REPLAY</text>'
           f'<text x="240" y="62" text-anchor="middle">{panels}</text>{"".join(drawings)}</svg>')
    data = svg.encode("utf-8")
    if len(data) > MAX_DIAGRAM_BYTES:
        raise ValueError("configuration diagram exceeds its size budget")
    return data


def diagram_path(slug: str) -> str:
    if not slug.startswith("edition-") or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in slug):
        raise ValueError("unsafe public edition slug")
    return f"{PUBLIC_DIAGRAM_PREFIX}{slug.removeprefix('edition-')}.svg"
