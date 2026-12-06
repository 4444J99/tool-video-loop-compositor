"""Suite-wide timeout policy for tests whose work is intentionally long."""

from __future__ import annotations

import pytest


LONG_TIMEOUTS = {
    "benchmark": 1200,
    "browser": 600,
    "render": 600,
}


def duration_class(nodeid: str) -> str | None:
    """Return the honest long-running class encoded in a test's node id."""
    lowered = nodeid.lower()
    if "benchmark" in lowered or "capacity" in lowered:
        return "benchmark"
    if any(word in lowered for word in ("browser", "studio_e2e", "playback", "playwright")):
        return "browser"
    if any(word in lowered for word in ("render", "ffmpeg", "media_")):
        return "render"
    return None


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Attach visible category and larger timeout marks to long tests."""
    for item in items:
        category = duration_class(item.nodeid)
        if category is not None:
            item.add_marker(category)
            item.add_marker(pytest.mark.timeout(LONG_TIMEOUTS[category]))
