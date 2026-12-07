"""The timeline graphic as a standalone PNG preview, drawn from the same geometry as the inline SVG (#604).

``simvltanea.browser.process_graphic.layout`` computes where every event, version and tick sits; this module paints
exactly that into a 1200-pixel-wide PNG with the built-in bitmap font of the page title cards. The PNG holds only IHDR,
IDAT and IEND and no clock, so the same data always gives the same bytes. Standard library only.
"""
from __future__ import annotations

import struct
import zlib

from simvltanea.browser import ENGINEERED_ITERATIONS
from simvltanea.browser import process_graphic as svg
from tools.publishing.page_previews import GLYPH_ROWS, PNG_SIGNATURE, drawable
from tools.publishing.process_timeline import load_timeline

PNG_PATH = 'process-timeline.png'
PNG_WIDTH = 1200
FACTOR = PNG_WIDTH / svg.WIDTH


def _rgb(colour: str) -> bytes:
    return bytes(int(colour[index:index + 2], 16) for index in (1, 3, 5))


class Canvas:
    def __init__(self, width: int, height: int, background: str) -> None:
        self.width, self.height = width, height
        self.rows = [bytearray(_rgb(background) * width) for _ in range(height)]

    def rect(self, x: float, y: float, w: float, h: float, colour: str) -> None:
        left, right = max(0, round(x)), min(self.width, round(x + w))
        paint = _rgb(colour) * max(0, right - left)
        for row in range(max(0, round(y)), min(self.height, round(y + h))):
            self.rows[row][left * 3:right * 3] = paint

    def line(self, x1: float, y1: float, x2: float, y2: float, colour: str, width: float = 2) -> None:
        steps = max(1, round(max(abs(x2 - x1), abs(y2 - y1))))
        for step in range(steps + 1):
            x, y = x1 + (x2 - x1) * step / steps, y1 + (y2 - y1) * step / steps
            self.rect(x - width / 2, y - width / 2, width, width, colour)

    def circle(self, cx: float, cy: float, radius: float, fill: str | None, stroke: str | None) -> None:
        for row in range(max(0, int(cy - radius - 2)), min(self.height, int(cy + radius + 3))):
            for column in range(max(0, int(cx - radius - 2)), min(self.width, int(cx + radius + 3))):
                distance = ((column + .5 - cx) ** 2 + (row + .5 - cy) ** 2) ** .5
                colour = stroke if stroke and radius - 1.5 <= distance <= radius else (fill if distance < radius - 1.5 or (stroke is None and distance <= radius) else None)
                if colour:
                    self.rows[row][column * 3:column * 3 + 3] = _rgb(colour)

    def text(self, string: str, x: float, y: float, scale: int, colour: str, *, centre: bool = False) -> None:
        string = drawable(string)
        left = x - (len(string) * 6 - 1) * scale / 2 if centre else x
        for index, char in enumerate(string):
            for row, cells in enumerate(GLYPH_ROWS[char]):
                for column, cell in enumerate(cells):
                    if cell:
                        self.rect(left + (index * 6 + column) * scale, y + row * scale, scale, scale, colour)

    def png(self) -> bytes:
        raw = b''.join(b'\x00' + bytes(row) for row in self.rows)

        def chunk(kind: bytes, data: bytes) -> bytes:
            return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)

        return (PNG_SIGNATURE + chunk(b'IHDR', struct.pack('>IIBBBBB', self.width, self.height, 8, 2, 0, 0, 0))
                + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def render_png(entries: list[dict] | None = None, catalog: list[dict] | None = None) -> bytes:
    entries = load_timeline() if entries is None else entries
    catalog = ENGINEERED_ITERATIONS if catalog is None else catalog
    g = svg.layout(entries, catalog)
    f = FACTOR
    canvas = Canvas(PNG_WIDTH, round(g['height'] * f), svg.BACKGROUND)
    axis = g['axis'] * f
    canvas.text(svg.TITLE, 24 * f, 22 * f, 3, svg.INK)
    pieces = [(svg.LEFT - 40, svg.GAP_FROM - 10), (svg.GAP_TO + 10, svg.SCALE_TO)] if g['broken'] else [(24, svg.SCALE_TO)]
    for left, right in pieces:
        canvas.line(left * f, axis, right * f, axis, svg.MUTED)
    if g['broken']:
        mid = (svg.GAP_FROM + svg.GAP_TO) / 2
        for offset in (-6, 6):
            canvas.line((mid + offset - 5) * f, axis + 12 * f, (mid + offset + 5) * f, axis - 12 * f, svg.INK)
        canvas.text(f'{svg.BREAK_YEARS[0]}-{svg.BREAK_YEARS[1]}', mid * f, axis - 40 * f, 2, svg.MUTED, centre=True)
        canvas.text(svg.BREAK_NOTE, mid * f, axis + 14 * f, 2, svg.MUTED, centre=True)
    for month in g['months']:
        canvas.line(month['x'] * f, axis, month['x'] * f, axis + 8 * f, svg.MUTED, 1)
        canvas.text(month['label'], month['x'] * f, axis + 14 * f, 2, svg.MUTED, centre=True)
    for event in g['events']:
        cy = (g['axis'] - 20 - event['lane'] * svg.LANE - svg.EVENT_RADIUS) * f
        canvas.line(event['x'] * f, axis, event['x'] * f, cy, svg.EVENT, 2)
        canvas.circle(event['x'] * f, cy, svg.EVENT_RADIUS * f, svg.BACKGROUND, svg.EVENT)
        canvas.text(str(event['number']), event['x'] * f, cy - 3, 1, svg.EVENT, centre=True)
    for version in g['versions']:
        canvas.circle(version['x'] * f, (g['axis'] + svg.VERSION_TOP + version['lane'] * svg.STACK) * f,
                      svg.VERSION_RADIUS * f, svg.VERSION, None)
    canvas.text(svg.KEY, 24 * f, (g['legend_top'] - 22) * f, 2, svg.MUTED)
    for event in g['events']:
        y = (g['legend_top'] + (event['number'] - 1) * svg.LEGEND_ROW) * f
        canvas.text(f'{event["number"]}.', 24 * f, y - 4, 2, svg.EVENT)
        canvas.text(f'{event["date"]}  {event["title"]}', 54 * f, y - 4, 2, svg.INK)
    return canvas.png()


def main() -> None:
    import sys
    sys.stdout.buffer.write(render_png())


if __name__ == '__main__':
    main()
