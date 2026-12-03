"""Resolve the installed Chromium executable used by browser verification."""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def browser_executable() -> str:
    """Resolve a caller-pinned or preinstalled browser without downloading one."""
    configured = os.environ.get('PORTVS_BROWSER_EXECUTABLE')
    if configured:
        candidate = Path(configured).expanduser()
        if not candidate.is_absolute():
            raise RuntimeError('PORTVS_BROWSER_EXECUTABLE must be an absolute path')
        try:
            resolved = candidate.resolve(strict=True)
        except OSError as exc:
            raise RuntimeError('PORTVS_BROWSER_EXECUTABLE does not exist') from exc
        if not resolved.is_file() or not os.access(resolved, os.X_OK):
            raise RuntimeError('PORTVS_BROWSER_EXECUTABLE must be an executable file')
        return str(resolved)
    for name in ('chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable'):
        executable = shutil.which(name)
        if executable:
            return executable
    for app_path in ('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
                     '/Applications/Chromium.app/Contents/MacOS/Chromium'):
        if Path(app_path).is_file() and os.access(app_path, os.X_OK):
            return app_path
    # Playwright may have installed Chromium even when no system browser is on PATH.
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        try:
            executable = pw.chromium.executable_path
            if executable and Path(executable).is_file() and os.access(executable, os.X_OK):
                return executable
        finally:
            pw.stop()
    except Exception:
        pass
    raise RuntimeError(
        'Installed Chromium/Chrome is required; set PORTVS_BROWSER_EXECUTABLE '
        'to an absolute executable path (no download or skip substituted)')
