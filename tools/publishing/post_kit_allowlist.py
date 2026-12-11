"""Checked-in allowlist of library clip identifiers cleared for the post kit.

A clip enters this list only after it has been reviewed across its whole duration -
stills at several times per clip, not only the first frame - and judged scenery
only. Post-kit capture scripts choose library clips by identifier and must refuse
any identifier that is not on the list.

The allowlist file is a JSON object mapping each 12-hex clip id (as listed in a
``simvltanea.public-demo/1`` manifest) to a few words describing what the clip
shows::

    {
      "0154c0986802": "medium shot, calm, intimate - black, brown, orange",
      "0168d25af9b6": "wide shot, calm, eerie - black, gold, gray"
    }

This module is deliberately independent of FFmpeg and the browser so the check
runs before any capture work.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ALLOWLIST_ID = re.compile(r'^[0-9a-f]{12}$')
DEFAULT = Path(__file__).resolve().parents[2] / 'config' / 'post-kit-allowlist.json'


class AllowlistError(RuntimeError):
    """A clip the post kit wants to use is not on the checked-in allowlist."""


def load_allowlist(path: Path = DEFAULT) -> dict[str, str]:
    """Read ``path`` and return {clip id: what the clip shows}.

    Refuses a file that is not JSON, is not an object of id to description, holds a
    non-12-hex id, a missing or duplicate description, or a duplicate id.
    """
    path = Path(path)
    def no_duplicates(pairs):
        keys = [key for key, _ in pairs]
        for key in keys:
            if keys.count(key) > 1:
                raise AllowlistError(f'{path}: {key} is listed twice')
        return dict(pairs)

    try:
        document = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=no_duplicates)
    except OSError as error:
        raise AllowlistError(f'{path}: cannot read allowlist ({error.strerror or error.__class__.__name__})') from None
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AllowlistError(f'{path}: allowlist is not JSON ({error.__class__.__name__})') from None
    if not isinstance(document, dict):
        raise AllowlistError(f'{path}: allowlist must be an object mapping each clip id to what it shows')
    allowlisted: dict[str, str] = {}
    for clip_id, what in document.items():
        if not isinstance(clip_id, str) or not ALLOWLIST_ID.fullmatch(clip_id):
            raise AllowlistError(f'{path}: {clip_id!r} is not a 12-hex library clip id')
        if not isinstance(what, str) or not what.strip():
            raise AllowlistError(f'{path}: {clip_id} needs a few words describing what it shows')
        if clip_id in allowlisted:
            raise AllowlistError(f'{path}: {clip_id} is listed twice')
        allowlisted[clip_id] = what.strip()
    return allowlisted


def allowlisted(allowlist: dict[str, str], identifier: str) -> str:
    """Return the description of ``identifier`` when it is on the allowlist.

    Raises ``AllowlistError`` naming the identifier otherwise, so post-kit capture
    never touches footage that has not been reviewed.
    """
    if identifier not in allowlist:
        raise AllowlistError(
            f'clip {identifier} is not on the post-kit allowlist; '
            'review it across its whole duration first')
    return allowlist[identifier]
