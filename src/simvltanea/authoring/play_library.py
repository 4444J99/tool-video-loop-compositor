"""The public clip library as a play pool: what the Studio's ``?mode=`` plays, in Python (#285).

A ``simvltanea.public-demo/1`` manifest (written by ``tools.media.build_public_demo``) lists clips by a 12-digit
content id with their size, orientation, duration and a few public tags. The Studio's play-mode port
(``src/simvltanea/browser/browser.play.js``) turns each clip into a play record the same way this module does,
then runs the very engine ``schedule_play`` runs, so a mode, a seed, a family and a panel count give the same
clips here and in the browser.

The manifest is published already screened (``build_public_demo`` leaves out unsafe and private clips before
anything is public) and it carries no safety section, so library play runs every mode with
``exclusion.require_safety_clear`` off (``LIBRARY_EXCLUSION``); every other exclusion rule still applies. The
manifest carries no full digest either. A record's ``sha256`` is used by the engine only to tell distinct media
apart, so it is the SHA-256 of the clip's content id, and distinct clips stay distinct. Only the tags the manifest
publishes are read (keywords, mood, shot, palette) and the clip's orientation; nothing else exists to read. The
duration is written as decimal text, as an export receipt writes it, so the state Python encodes from the schedule
stays inside its exact rational format.
"""
from __future__ import annotations

import hashlib
from typing import Any, Iterable, Mapping

from .layout_presets import build_strips
from .play_config import PlayError, validate_config
from .play_encode import base_state_for
from .play_engine import schedule_play
from .play_presets import get_preset

LIBRARY_EXCLUSION = {"require_safety_clear": False}
FAMILIES = ("authored", "strips")
STUDIO_FPS = 24                      # browser.studio.js FPS
STUDIO_SECONDS = 120                 # browser.studio.js DEFAULT_SECONDS


def duration_text(seconds: float) -> str:
    """A manifest duration as the decimal text a receipt carries: the shortest spelling of the number, without a
    trailing ``.0`` (JavaScript's ``String(number)`` for every duration a manifest allows, 0.25 s to 10 minutes)."""
    text = repr(float(seconds))
    return text[:-2] if text.endswith(".0") else text


def library_record(clip: Mapping[str, Any]) -> dict[str, Any]:
    """One manifest clip as a play record (``browser.play.js`` ``libraryRecord``)."""
    tags = clip.get("tags") if isinstance(clip.get("tags"), dict) else {}
    analysis: dict[str, Any] = {}
    for key in ("keywords", "mood", "palette"):
        if isinstance(tags.get(key), list):
            analysis[key] = [item for item in tags[key] if isinstance(item, str)]
    if isinstance(tags.get("shot"), str):
        analysis["shot"] = tags["shot"]
    return {"id": clip["id"], "duration": duration_text(clip["duration_seconds"]),
            "sha256": hashlib.sha256(str(clip["id"]).encode("utf-8")).hexdigest(), "analysis": analysis,
            "features": {"orientation": clip["orientation"]}}


def library_pool(clips: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [library_record(clip) for clip in clips]


def library_config(mode: str) -> dict[str, Any]:
    """A preset as library play runs it: the preset with ``LIBRARY_EXCLUSION`` over its exclusion section."""
    return validate_config({"exclusion": LIBRARY_EXCLUSION}, get_preset(mode))


def library_schedule(clips: Iterable[Mapping[str, Any]], mode: str, seed: Any, family: str, n: int,
                     seconds: float = STUDIO_SECONDS, fps: int = STUDIO_FPS) -> dict[str, Any]:
    """``schedule_play`` over the library pool for one Studio field: ``family`` is ``authored`` (N = 2..7) or
    ``strips`` (N = 2..12). Returns its result unchanged."""
    if family not in FAMILIES:
        raise PlayError(f"family must be one of {list(FAMILIES)}")
    preset = "strips" if family == "strips" else None
    return schedule_play(library_pool(clips), n, library_config(mode), seconds, fps, seed, layout_preset=preset)


def family_base_state(family: str, n: int) -> dict[str, Any]:
    """The base state whose layouts a family's field uses (the layouts the Studio's layouts.json carries)."""
    return build_strips(n, "strips") if family == "strips" else base_state_for(n)
