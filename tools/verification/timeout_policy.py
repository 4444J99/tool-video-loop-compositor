"""Pytest plugin: explicit long-running test classes and their timeouts.

Loaded by ``addopts = -p tools.verification.timeout_policy`` in pyproject.toml, so no root
``conftest.py`` is needed. A test gets a larger budget only when its module is listed here by path;
nothing is inferred from words in a test name.
"""

from __future__ import annotations

import pytest

LONG_TIMEOUTS = {"benchmark": 1200, "browser": 600, "render": 600}

# Modules that drive a real browser through Playwright or run the full Studio end to end.
BROWSER_MODULES = frozenset(
    {
        "src/simvltanea/browser/test_silent_browser.py",
        "src/simvltanea/browser/test_browser_clocking.py",
        "src/simvltanea/browser/test_browser_studio_sound.py",
        "src/simvltanea/browser/test_browser_studio_touch.py",
        "src/simvltanea/browser/test_browser_lab_visuals.py",
        "src/simvltanea/browser/test_shared_engine_runtime.py",
        "src/simvltanea/browser/test_browser_filter_controls.py",
        "src/simvltanea/browser/test_browser_runtime.py",
        "src/simvltanea/browser/test_browser_raster.py",
        "src/simvltanea/browser/test_browser_mix.py",
        "src/simvltanea/browser/test_browser_export_safety.py",
        "src/simvltanea/browser/test_browser_live.py",
        "src/simvltanea/browser/test_browser_play.py",
        "src/simvltanea/browser/test_browser_lab_audio.py",
        "src/simvltanea/browser/test_browser_progress.py",
        "src/simvltanea/browser/test_browser_lab_engine.py",
        "src/simvltanea/browser/test_browser_studio.py",
        "src/simvltanea/browser/test_browser_lab_shell.py",
        "src/simvltanea/browser/test_browser_live_audio.py",
        "src/simvltanea/browser/test_browser_export_parity.py",
        "src/simvltanea/browser/test_browser_export.py",
        "src/simvltanea/lab/test_lab_e2e.py",
        "tests/test_studio_e2e.py",
        "tests/test_studio_offline.py",
        "tests/test_cross_platform_playback.py",
        "tests/test_quick_start.py",
    }
)

# Modules that run the ffmpeg-backed renderers.
RENDER_MODULES = frozenset(
    {
        "src/simvltanea/rendering/test_composition_render.py",
        "src/simvltanea/rendering/test_audio_render.py",
        "src/simvltanea/rendering/test_rate_frames.py",
    }
)

BENCHMARK_MODULES = frozenset(
    {
        "tools/media/test_studio_benchmark.py",
        "tools/media/test_play_benchmark.py",
    }
)


def duration_class(nodeid: str) -> str | None:
    """Return the long-running class of a test, from the module path in its node id."""
    module = nodeid.split("::", 1)[0].replace("\\", "/")
    if module in BENCHMARK_MODULES:
        return "benchmark"
    if module in BROWSER_MODULES:
        return "browser"
    if module in RENDER_MODULES:
        return "render"
    return None


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Attach the visible category mark and its larger timeout to long tests."""
    for item in items:
        category = duration_class(item.nodeid)
        if category is not None:
            item.add_marker(category)
            item.add_marker(pytest.mark.timeout(LONG_TIMEOUTS[category]))
