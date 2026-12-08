"""The sound and motion notice shown above the replay on every playable version page.

The sound statement is read from each record's ``sound`` value (see ``browser_iterations``); nothing here lists versions.
"""
from __future__ import annotations

from html import escape

SAFETY_PATH = '/safety/'
SOUND_STATEMENTS = {
    'silent': 'This version has no sound.',
    'gesture': 'This version starts silent. Sound can start after you interact with the replay or turn it on, so turn your volume down first.',
    'unrecorded': 'This is a preserved external site. Whether it starts with sound is not recorded here, so expect it may.',
}
MOTION_STATEMENT = 'It shows looping, moving and sometimes flashing imagery.'
PAGE_STATEMENT = 'Nothing on this page plays by itself, but opening a replay may start playback at once.'
NOTICE_CSS = ('.playback-notice{margin:22px 0;padding:16px 18px;border:1px solid #b08d4f;border-radius:7px;background:#241f14;'
              'line-height:1.55;overflow-wrap:anywhere}.playback-notice h2{margin:0 0 6px;font-size:18px;color:#f0d9a8}'
              '.playback-notice p{margin:0 0 6px;color:#e6dcc4}.playback-notice p:last-child{margin:0}'
              '@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}*,*::before,*::after{animation:none!important;'
              'transition:none!important}}')


def sound_statement(record: dict) -> str:
    return SOUND_STATEMENTS[record['sound']]


def playback_notice(record: dict, safety_href: str) -> str:
    """The notice for one playable record, linking the flash-safety note at ``safety_href``."""
    return ('<section class="playback-notice" aria-labelledby="notice-title"><h2 id="notice-title">Before you press play</h2>'
            f'<p>{escape(sound_statement(record))}</p>'
            f'<p>{escape(MOTION_STATEMENT)} Read the <a href="{escape(safety_href, quote=True)}">flash-safety note</a> first.</p>'
            f'<p>{escape(PAGE_STATEMENT)}</p></section>')
