"""Render the public flash-safety note that every version's sound and motion notice links to.

The numbers come from ``docs/authoring/VIEWER_SAFETY.md``'s own thresholds (no more than three flashes in any second);
the page claims the limiter only for the current Studio and says plainly that preserved versions are kept as they were.
"""
from __future__ import annotations

from html import escape

from tools.publishing.about_page import PUBLIC_ORIGIN, page_shell

SAFETY_PATH = "safety/index.html"
SAFETY_URL = PUBLIC_ORIGIN + "/safety/"
SAFETY_TITLE = "Flash safety"
PARAGRAPHS = (
    "SIMVLTANEA plays several fast video loops at once, and the loops can flash. People who are sensitive to flashing "
    "lights, or who have photosensitive epilepsy, should take care, and anyone may stop at any time.",
    "The current Studio measures what it shows and holds flashing under the general flash and red flash thresholds of "
    "WCAG 2.2: no more than three flashes, and no more than three red flashes, in any one second over a large area. "
    "In Safari and other browsers on Apple WebKit, including every iPhone and iPad browser, it does not measure flashing inside the video clips themselves; there it softens only the cuts between clips, so a clip that flashes on its own can still flash. "
    "It honours the system reduced-motion setting with a calmer default and says so on its first screen.",
    "Older versions are preserved as they were. They were not all built with that limiter, so a preserved version can "
    "flash more than the current Studio allows. Each version page says whether it starts with sound.",
    "Nothing on a version page plays by itself, but some preserved replays start playing as soon as you open them, so read the notice and this note before you follow the link.",
)


def render_safety() -> bytes:
    body = "".join(f"<p>{escape(text)}</p>" for text in PARAGRAPHS)
    body += ('<p>The method and its tests are written up in '
             '<a href="https://github.com/4444J99/tool-video-loop-compositor/blob/main/docs/authoring/VIEWER_SAFETY.md">'
             'Viewer safety</a>.</p><p><a href="/iterations.html">Back to all versions</a></p>')
    return page_shell(SAFETY_TITLE, body, "safety")
