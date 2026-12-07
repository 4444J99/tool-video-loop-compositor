"""One drawn timeline of the whole story, from TripTicks (2017) to the newest version.

The graphic is computed, never hand-kept: its events come from ``config/process-timeline.json`` (through the
generated ``PROCESS_TIMELINE``) and its marks from the playable records of ``ENGINEERED_ITERATIONS``. Events are
numbered ticks above a time axis, each linking to its entry on the Process page; playable versions are marks below
the axis, stacked by date, each linking to its catalog card. The axis is drawn to true scale from the first
event of the engineered period to the newest record; the 2017 to 2026 gap is not drawn to scale and is shown as a
visible break. A numbered legend repeats every event as text.

The output is plain inline SVG: no script, no external font, no image, no ``style`` attribute (presentation
attributes only), and the same bytes for the same data. ``layout`` is the geometry alone, so the PNG preview
(``render_png``, below) draws exactly what the SVG draws.
"""
from __future__ import annotations

from datetime import date
from html import escape
import struct
import zlib

from .bitmap_font import GLYPH_ROWS, drawable
from .browser_iterations import ENGINEERED_ITERATIONS
from .browser_process_generated import PROCESS_TIMELINE

WIDTH = 960
BACKGROUND = '#0a0a0b'
INK = '#f0f0ec'
MUTED = '#a5a8b1'
EVENT = '#b3e2be'
VERSION = '#de7c2e'
LEFT = 70                # x of the lone pre-gap event
GAP_FROM, GAP_TO = 112, 176   # the broken stretch of the axis
SCALE_FROM, SCALE_TO = 200, 920  # the true-scale stretch
EVENT_RADIUS = 9
VERSION_RADIUS = 4.5
LANE = 24                # vertical room of one event lane
VERSION_TOP = 36          # distance from the axis to the first row of version marks
STACK = 11               # vertical room of one stacked version mark
LEGEND_ROW = 20
TITLE_HEIGHT = 56
BREAK_YEARS = ('2017', '2026')
KEY = 'Numbered marks are events, oldest first. Orange dots are playable versions, stacked by date.'
TITLE = 'From TripTicks to today: the SIMVLTANEA timeline'
BREAK_NOTE = 'not to scale'
PROCESS_PAGE = 'process.html'
CATALOG_PAGE = 'iterations.html'
PNG_PATH = 'process-timeline.png'
PNG_WIDTH = 1200
FACTOR = PNG_WIDTH / WIDTH
_PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


def _day(stamp: str) -> int:
    return date.fromisoformat(stamp).toordinal()


def _number(value: float) -> str:
    text = f'{value:.1f}'
    return text[:-2] if text.endswith('.0') else text


def _lanes(items: list[dict], gap: float) -> int:
    """Give each item (in order) the lowest lane whose previous occupant is at least ``gap`` to its left."""
    last: list[float] = []
    for item in items:
        for lane, edge in enumerate(last):
            if item['x'] - edge >= gap:
                last[lane] = item['x']
                item['lane'] = lane
                break
        else:
            item['lane'] = len(last)
            last.append(item['x'])
    return len(last)


def layout(entries: list[dict], catalog: list[dict]) -> dict:
    """The geometry of the graphic: events, versions, month ticks, legend rows and the overall height."""
    playable = [item for item in catalog if item.get('url')]
    dated = sorted(({'date': e['date'], 'order': i} for i, e in enumerate(entries)), key=lambda e: (e['date'], e['order']))
    engineered = [e for e in entries if e['date'] >= '2026-01-01']
    broken = bool(engineered) and len(engineered) < len(entries)
    engineered = engineered or entries
    start = min(_day(e['date']) for e in engineered)
    end = max([_day(e['date']) for e in engineered] + [_day(item['date']) for item in playable])
    end = max(end, start + 1)
    # The scale gives one day an equal width everywhere from the first engineered event to the newest record.
    per_day = (SCALE_TO - SCALE_FROM - 12) / (end - start)

    def place(stamp: str) -> float:
        if broken and stamp < '2026-01-01':
            return LEFT
        return round(SCALE_FROM + 6 + (_day(stamp) - start) * per_day, 1)

    events = [{'index': i, 'number': i + 1, 'slug': e['slug'], 'date': e['date'], 'title': e['title'],
               'x': place(e['date'])} for i, e in enumerate(entries)]
    event_lanes = max(1, _lanes(events, 2 * EVENT_RADIUS + 3))
    versions, stacks = [], {}
    for item in sorted(playable, key=lambda v: (v['date'], playable.index(v))):
        row = stacks.get(item['date'], 0)
        stacks[item['date']] = row + 1
        versions.append({'slug': item['slug'], 'date': item['date'], 'title': item['title'],
                         'x': place(item['date']), 'lane': row})
    version_lanes = max([row + 1 for row in stacks.values()] or [1])
    axis = TITLE_HEIGHT + 30 + event_lanes * LANE
    months = []
    cursor = date.fromordinal(start).replace(day=1)
    while cursor.toordinal() <= end:
        if cursor.toordinal() >= start:
            months.append({'x': place(cursor.isoformat()), 'label': cursor.strftime('%b %Y')})
        cursor = cursor.replace(year=cursor.year + (cursor.month == 12), month=cursor.month % 12 + 1)
    axis_bottom = axis + VERSION_TOP + version_lanes * STACK
    legend_top = axis_bottom + 30
    height = legend_top + len(events) * LEGEND_ROW + 24
    return {'events': events, 'versions': versions, 'axis': axis, 'event_lanes': event_lanes,
            'months': months, 'legend_top': legend_top, 'height': height,
            'start': date.fromordinal(start).isoformat(), 'end': date.fromordinal(end).isoformat(),
            'broken': broken}


def _alt(geometry: dict) -> str:
    events, versions = geometry['events'], geometry['versions']
    return (f'A timeline of {len(events)} dated events and {len(versions)} playable versions. It begins with '
            f'{events[0]["title"]}, {events[0]["date"]}. A break in the axis stands for the years between '
            f'that event and {geometry["start"]}; from there the axis is drawn to scale up to {geometry["end"]}. '
            'Events are numbered marks above the axis; playable versions are small marks below it, '
            'stacked by date; every mark is a link. A list under the axis repeats the events.')


def render_svg(entries: list[dict], catalog: list[dict], *, ids: str = 'process-graphic') -> str:
    """The graphic as one inline ``<svg>`` element, with a title, a description and a text alternative per mark."""
    g = layout(entries, catalog)
    axis = g['axis']
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {g["height"]}" width="100%" '
           f'role="group" aria-labelledby="{ids}-title {ids}-desc" font-family="system-ui,sans-serif">',
           f'<title id="{ids}-title">{escape(TITLE)}</title>',
           f'<desc id="{ids}-desc">{escape(_alt(g))}</desc>',
           f'<rect width="{WIDTH}" height="{g["height"]}" fill="{BACKGROUND}"/>',
           f'<text x="24" y="34" font-size="20" font-weight="600" fill="{INK}">{escape(TITLE)}</text>']
    pieces = [(LEFT - 40, GAP_FROM - 10), (GAP_TO + 10, SCALE_TO)] if g['broken'] else [(24, SCALE_TO)]
    for left, right in pieces:
        out.append(f'<line x1="{left}" y1="{axis}" x2="{right}" y2="{axis}" stroke="{MUTED}" stroke-width="2"/>')
    if g['broken']:
        mid = (GAP_FROM + GAP_TO) / 2
        for offset in (-6, 6):
            x = mid + offset
            out.append(f'<line x1="{_number(x - 5)}" y1="{axis + 12}" x2="{_number(x + 5)}" y2="{axis - 12}" '
                       f'stroke="{INK}" stroke-width="2"/>')
        out.append(f'<text x="{_number(mid)}" y="{axis - 34}" font-size="11" text-anchor="middle" fill="{MUTED}">'
                   f'{BREAK_YEARS[0]} to {BREAK_YEARS[1]}</text>')
        out.append(f'<text x="{_number(mid)}" y="{axis - 22}" font-size="10" text-anchor="middle" fill="{MUTED}">'
                   f'{escape(BREAK_NOTE)}</text>')
    for month in g['months']:
        out.append(f'<line x1="{_number(month["x"])}" y1="{axis}" x2="{_number(month["x"])}" y2="{axis + 8}" '
                   f'stroke="{MUTED}"/><text x="{_number(month["x"])}" y="{axis + 20}" font-size="11" '
                   f'text-anchor="middle" fill="{MUTED}">{month["label"]}</text>')
    # Stems go first and ignore the pointer, so a later event's stem never covers an earlier event's marker.
    stems = ''.join(f'M{_number(event["x"])} {axis}V{_number(axis - 20 - event["lane"] * LANE)}' for event in g['events'])
    out.append(f'<path d="{stems}" fill="none" stroke="{EVENT}" stroke-width="1.5" pointer-events="none"/>')
    for event in g['events']:
        cy = axis - 20 - event['lane'] * LANE - EVENT_RADIUS
        label = f'Event {event["number"]}, {event["date"]}: {event["title"]}'
        out.append(f'<a id="tl-e-{escape(event["slug"], quote=True)}" href="#{escape(event["slug"], quote=True)}" '
                   f'stroke="{EVENT}" stroke-width="1.5">'
                   f'<title>{escape(label)}</title>'
                   f'<circle cx="{_number(event["x"])}" cy="{_number(cy)}" r="{EVENT_RADIUS}" fill="{BACKGROUND}"/>'
                   f'<text x="{_number(event["x"])}" y="{_number(cy + 3.5)}" font-size="10" text-anchor="middle" '
                   f'fill="{EVENT}" stroke="none">{event["number"]}</text></a>')
    for version in g['versions']:
        cy = axis + VERSION_TOP + version['lane'] * STACK
        label = f'Version, {version["date"]}: {version["title"]}'
        out.append(f'<a id="tl-v-{escape(version["slug"], quote=True)}" '
                   f'href="{CATALOG_PAGE}#v-{escape(version["slug"], quote=True)}">'
                   f'<title>{escape(label)}</title>'
                   f'<circle cx="{_number(version["x"])}" cy="{_number(cy)}" r="{VERSION_RADIUS}" fill="{VERSION}"/></a>')
    out.append(f'<text x="24" y="{g["legend_top"] - 12}" font-size="12" fill="{MUTED}">{escape(KEY)}</text>')
    for event in g['events']:
        y = g['legend_top'] + (event['number'] - 1) * LEGEND_ROW + 6
        out.append(f'<text x="24" y="{y}" font-size="13" fill="{EVENT}">{event["number"]}.</text>'
                   f'<text x="54" y="{y}" font-size="13" fill="{INK}">{event["date"]}  {escape(event["title"])}</text>')
    out.append('</svg>')
    return ''.join(out)


# ---- the PNG preview: the same geometry painted with the bitmap font ----------------------------------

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

        return (_PNG_SIGNATURE + chunk(b'IHDR', struct.pack('>IIBBBBB', self.width, self.height, 8, 2, 0, 0, 0))
                + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def render_png(entries: list[dict] | None = None, catalog: list[dict] | None = None) -> bytes:
    entries = PROCESS_TIMELINE if entries is None else entries
    catalog = ENGINEERED_ITERATIONS if catalog is None else catalog
    g = layout(entries, catalog)
    f = FACTOR
    canvas = Canvas(PNG_WIDTH, round(g['height'] * f), BACKGROUND)
    axis = g['axis'] * f
    canvas.text(TITLE, 24 * f, 22 * f, 3, INK)
    pieces = [(LEFT - 40, GAP_FROM - 10), (GAP_TO + 10, SCALE_TO)] if g['broken'] else [(24, SCALE_TO)]
    for left, right in pieces:
        canvas.line(left * f, axis, right * f, axis, MUTED)
    if g['broken']:
        mid = (GAP_FROM + GAP_TO) / 2
        for offset in (-6, 6):
            canvas.line((mid + offset - 5) * f, axis + 12 * f, (mid + offset + 5) * f, axis - 12 * f, INK)
        canvas.text(f'{BREAK_YEARS[0]}-{BREAK_YEARS[1]}', mid * f, axis - 40 * f, 2, MUTED, centre=True)
        canvas.text(BREAK_NOTE, mid * f, axis + 14 * f, 2, MUTED, centre=True)
    for month in g['months']:
        canvas.line(month['x'] * f, axis, month['x'] * f, axis + 8 * f, MUTED, 1)
        canvas.text(month['label'], month['x'] * f, axis + 14 * f, 2, MUTED, centre=True)
    for event in g['events']:
        cy = (g['axis'] - 20 - event['lane'] * LANE - EVENT_RADIUS) * f
        canvas.line(event['x'] * f, axis, event['x'] * f, cy, EVENT, 2)
        canvas.circle(event['x'] * f, cy, EVENT_RADIUS * f, BACKGROUND, EVENT)
        canvas.text(str(event['number']), event['x'] * f, cy - 3, 1, EVENT, centre=True)
    for version in g['versions']:
        canvas.circle(version['x'] * f, (g['axis'] + VERSION_TOP + version['lane'] * STACK) * f,
                      VERSION_RADIUS * f, VERSION, None)
    canvas.text(KEY, 24 * f, (g['legend_top'] - 22) * f, 2, MUTED)
    for event in g['events']:
        y = (g['legend_top'] + (event['number'] - 1) * LEGEND_ROW) * f
        canvas.text(f'{event["number"]}.', 24 * f, y - 4, 2, EVENT)
        canvas.text(f'{event["date"]}  {event["title"]}', 54 * f, y - 4, 2, INK)
    return canvas.png()
