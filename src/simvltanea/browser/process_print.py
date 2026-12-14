"""Print layout for the Process page: the drawn timeline and the narrative on the first sheet.

The shared page stylesheet (``browser_shell.STYLE``) hides ``.process-graphic`` in print and knows nothing of the
graphic's dark palette. This module adds a print-only stylesheet to ``process.html`` alone, so no other page pays
for it. It restores the graphic, repaints it for white paper from the same colour constants the graphic is drawn
with (CSS wins over presentation attributes), keeps the heading, introduction and graphic together on page one,
and starts the entry list on the next sheet with each entry kept whole.
"""
from __future__ import annotations

from .process_graphic import BACKGROUND, EVENT, INK, MUTED

PAPER = '#fff'
PRINT_INK = '#000'
PRINT_MUTED = '#444'
PRINT_EVENT = '#1b5e2a'

PROCESS_PRINT_STYLE = (
    '@media print{'
    '@page{margin:14mm}'
    'body #process .process-graphic{display:block!important;margin:8pt 0 0;break-inside:avoid;page-break-inside:avoid}'
    'body #process .process-graphic svg{display:block;width:100%;height:auto;max-height:190mm}'
    'body #process .process-graphic figcaption{display:none}'
    f'#process .process-graphic svg rect{{fill:{PAPER}}}'
    f'#process .process-graphic svg [fill="{INK}"]{{fill:{PRINT_INK}}}'
    f'#process .process-graphic svg [fill="{MUTED}"]{{fill:{PRINT_MUTED}}}'
    f'#process .process-graphic svg [fill="{BACKGROUND}"]{{fill:{PAPER}}}'
    f'#process .process-graphic svg [fill="{EVENT}"]{{fill:{PRINT_EVENT}}}'
    f'#process .process-graphic svg [stroke="{EVENT}"]{{stroke:{PRINT_EVENT}}}'
    f'#process .process-graphic svg [stroke="{INK}"]{{stroke:{PRINT_INK}}}'
    '#process .intro{font-size:10pt;margin:4pt 0}#process h1{font-size:20pt;margin:0 0 4pt}'
    '#process .timeline{break-before:page;page-break-before:always;margin-top:0}'
    '#process .process-event{break-inside:avoid;page-break-inside:avoid}'
    '}'
)


def with_process_print(html: str) -> str:
    """Return ``html`` with the print-only stylesheet added at the end of ``<head>``."""
    marker = '</head>'
    if html.count(marker) != 1 or PROCESS_PRINT_STYLE in html:
        raise ValueError('the page needs exactly one head and no print layout yet')
    return html.replace(marker, f'<style media="print">{PROCESS_PRINT_STYLE}</style>{marker}')
