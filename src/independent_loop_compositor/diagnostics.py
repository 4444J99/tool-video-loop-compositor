"""Public diagnostic registry shared by command-line tools and documentation checks."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    tools: tuple[str, ...]


# Messages are stable, one-line patterns.  Braced fields describe the variable part printed by a tool.
DIAGNOSTICS: tuple[Diagnostic, ...] = (
    Diagnostic("doctor-python", "FAIL  python >= 3.12  {version}", ("doctor",)),
    Diagnostic("doctor-ffmpeg", "FAIL  ffmpeg  not found on PATH", ("doctor",)),
    Diagnostic("doctor-ffprobe", "FAIL  ffprobe  not found on PATH", ("doctor",)),
    Diagnostic("doctor-x264", "FAIL  libx264 encoder  not listed by ffmpeg -encoders", ("doctor",)),
    Diagnostic("doctor-aac", "FAIL  aac encoder  not listed by ffmpeg -encoders", ("doctor",)),
    Diagnostic("doctor-workspace", "FAIL  workspace writable  {detail}", ("doctor",)),
    Diagnostic("doctor-shared", "info  shared engine (optional)  not available: {detail}", ("doctor",)),
    Diagnostic("doctor-ok", "all required checks passed", ("doctor",)),
    Diagnostic("proxy-input", "input not found: {name}", ("proxy",)),
    Diagnostic("proxy-empty", "no video files found in the given inputs (looked for {suffixes})", ("proxy",)),
    Diagnostic("proxy-ffmpeg", "ffmpeg not found on PATH. Run `independent-loop-compositor doctor` to check prerequisites.", ("proxy",)),
    Diagnostic("proxy-ffprobe", "ffprobe not found on PATH. Run `independent-loop-compositor doctor` to check prerequisites.", ("proxy",)),
    Diagnostic("proxy-encoder", "ffmpeg failed for {name}: {detail}", ("proxy",)),
    Diagnostic("proxy-clip", "{name}: {detail}", ("proxy",)),
    Diagnostic("manifest-refused", "refused: {detail}", ("manifest builder",)),
    Diagnostic("manifest-verify", "VERIFICATION FAILED: {detail}", ("manifest builder",)),
    Diagnostic("manifest-io", "local file error ({error}).", ("manifest builder",)),
    Diagnostic("import-source", "Source folder not found: {path}", ("import_folder",)),
    Diagnostic("import-empty", "No supported videos found. Supported: {suffixes}", ("import_folder",)),
    Diagnostic("import-limit", "--limit must be positive when provided.", ("import_folder",)),
    Diagnostic("export-platform", "Photos export needs macOS (it drives Photos.app through osascript); on Windows, copy the clips from your phone or from an iCloud Photos web download into a folder and point the proxy, import_folder and render tools at that folder instead (see docs/authoring/WINDOWS_AND_MAC.md).", ("export",)),
    Diagnostic("export-empty", "album returned no ids (check the exact album name and Photos automation permission)", ("export",)),
    Diagnostic("export-live-photo", "round {round}: ok={ok} skipped={skipped} failed={failed} of {total} | {rate}/min | ETA {eta} h", ("export",)),
    Diagnostic("export-io", "local file error ({error}); check permissions and free space under --root.", ("export",)),
    Diagnostic("play-root", "--root is required (or use --list-modes / --describe).", ("play_state",)),
    Diagnostic("play-exists", "output already exists; pass --force to replace it.", ("play_state",)),
    Diagnostic("play-error", "play: {detail}", ("play_state",)),
    Diagnostic("play-unrenderable", "WARNING: NOT RENDERABLE OFFLINE: this state needs {count} render segments and the offline renderer allows {limit} ({over} over); {fix}", ("play_state",)),
)

BY_CODE = {item.code: item for item in DIAGNOSTICS}
if len(BY_CODE) != len(DIAGNOSTICS):  # pragma: no cover - import-time author error
    raise RuntimeError("duplicate diagnostic code")


def message(code: str, **values: object) -> str:
    """Format a registered message; missing values remain visible for documentation tooling."""
    return BY_CODE[code].message.format(**values)
