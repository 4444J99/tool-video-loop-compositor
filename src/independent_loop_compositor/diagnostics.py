"""Public diagnostic registry shared by command-line tools and the troubleshooting guide.

Every message a user can meet in the doctor, proxy, library-manifest, import, Photos-export and play_state
tools is registered here.  The tools print it through ``message()``; ``docs/authoring/TROUBLESHOOTING.md`` is
rendered from this table by ``render_guide()`` and ``tools/verification/verify_troubleshooting.py`` fails when
the guide differs, or when a tool prints a registered text without going through the registry.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Diagnostic:
    code: str
    tool: str
    message: str
    meaning: str
    mac: str
    windows: str
    where: str = ""


_FFMPEG_MAC = "Run `brew install ffmpeg`, open a new Terminal window, and run `independent-loop-compositor doctor` again."
_FFMPEG_WIN = "Run `winget install Gyan.FFmpeg`, open a new PowerShell window, and run `independent-loop-compositor doctor` again."
_QUOTE_MAC = "Put the path in double quotes, for example `\"/Users/me/My Clips\"`, and check it with `ls`."
_QUOTE_WIN = "Put the path in double quotes, for example `\"C:\\Users\\me\\My Clips\"`, and check it with `dir`."
_SPACE_MAC = "Free space or make the folder writable (`df -h .`, `ls -ld <folder>`), then run the same command again."
_SPACE_WIN = "Free space or pick a folder you own (for example under `C:\\Users\\<you>`), then run the same command again."

DIAGNOSTICS: tuple[Diagnostic, ...] = (
    Diagnostic("doctor-python", "doctor", "{version}",
               "The Python running the tool is older than the required version.",
               "Install Python 3.12 or newer (`brew install python@3.12`), recreate `.venv` with `python3.12 -m venv .venv`, and activate it.",
               "Install Python 3.12 or newer from python.org, run `py -3.12 -m venv .venv`, and activate it.",
               "FAIL line `python >= 3.12`; the detail is the version found"),
    Diagnostic("doctor-tool-missing", "doctor", "not found on PATH",
               "FFmpeg or its probe program is not installed, or its folder is not on `PATH`.",
               _FFMPEG_MAC, _FFMPEG_WIN, "FAIL line `ffmpeg` or `ffprobe`"),
    Diagnostic("doctor-tool-unrunnable", "doctor", "{path} is not runnable: {error}",
               "The program was found but the operating system could not start it (permissions or a damaged install).",
               "Run `brew reinstall ffmpeg`; if `{path}` is a hand-copied binary, run `chmod +x` on it.",
               "Run `winget install --force Gyan.FFmpeg`; if the file is blocked, right-click it, choose Properties and tick Unblock.",
               "FAIL line `ffmpeg` or `ffprobe`"),
    Diagnostic("doctor-tool-status", "doctor", "{path} -version exited with status {status}",
               "The program started but failed when asked for its version, so it is broken or not FFmpeg.",
               "Run `brew reinstall ffmpeg` and check `which ffmpeg` points at it.",
               "Run `winget install --force Gyan.FFmpeg` and check `where ffmpeg` lists the new copy first.",
               "FAIL line `ffmpeg` or `ffprobe`"),
    Diagnostic("doctor-encoder-missing", "doctor", "not listed by ffmpeg -encoders",
               "This FFmpeg build lacks the libx264 or aac encoder the proxies are written with.",
               "Use Homebrew's build: `brew reinstall ffmpeg`.",
               "Use the full build: `winget install --force Gyan.FFmpeg`; avoid essentials-only or minimal builds.",
               "FAIL line `libx264 encoder` or `aac encoder`"),
    Diagnostic("doctor-encoders-unavailable", "doctor", "ffmpeg is unavailable, so encoders cannot be listed",
               "FFmpeg was not found, so its encoders could not be checked. Fix the `ffmpeg` line first.",
               _FFMPEG_MAC, _FFMPEG_WIN, "FAIL lines `libx264 encoder` and `aac encoder`"),
    Diagnostic("doctor-encoders-error", "doctor", "could not list encoders: {error}",
               "FFmpeg was found but `ffmpeg -encoders` could not be run.",
               "Run `ffmpeg -hide_banner -encoders` yourself; if it fails, `brew reinstall ffmpeg`.",
               "Run `ffmpeg -hide_banner -encoders` yourself; if it fails, `winget install --force Gyan.FFmpeg`.",
               "FAIL lines `libx264 encoder` and `aac encoder`"),
    Diagnostic("doctor-encoders-status", "doctor", "ffmpeg -encoders exited with status {status}",
               "`ffmpeg -encoders` ran and failed.",
               "Run `ffmpeg -hide_banner -encoders` yourself to see why; `brew reinstall ffmpeg` usually fixes it.",
               "Run `ffmpeg -hide_banner -encoders` yourself to see why; `winget install --force Gyan.FFmpeg` usually fixes it.",
               "FAIL lines `libx264 encoder` and `aac encoder`"),
    Diagnostic("doctor-workspace-unresolved", "doctor", "cannot resolve workspace: {error}",
               "The folder where generated files go could not be worked out.",
               "Set `SIMVLTANEA_ROOT` to an existing folder (`export SIMVLTANEA_ROOT=\"$HOME/loops\"`) or run from your project folder.",
               "Set `SIMVLTANEA_ROOT` to an existing folder (`$env:SIMVLTANEA_ROOT = \"$HOME\\loops\"`) or run from your project folder.",
               "FAIL line `workspace writable`"),
    Diagnostic("doctor-workspace-file", "doctor", "{path} exists but is not a directory",
               "A file sits where the `var` output folder should be.",
               "Rename or remove that file (`mv var var.old`) and rerun `doctor`.",
               "Rename or remove that file (`Rename-Item var var.old`) and rerun `doctor`.",
               "FAIL line `workspace writable`"),
    Diagnostic("doctor-workspace-unwritable", "doctor", "{path}: {reason}",
               "The output folder cannot be written (read-only, no permission, or the disk is full).",
               _SPACE_MAC, _SPACE_WIN, "FAIL line `workspace writable`"),
    Diagnostic("doctor-shared-unavailable", "doctor", "not available: {reason}",
               "The optional shared engine checkout was not found. Nothing is wrong; only features that need it are off.",
               "Ignore it, or place the time-moment-brief checkout beside this repository.",
               "Ignore it, or place the time-moment-brief checkout beside this repository.",
               "`info` line `shared engine (optional)`"),
    Diagnostic("doctor-failed", "doctor", "{count} required check(s) failed",
               "Last line of a failed `doctor` run; the command exits with status 1.",
               "Fix each `FAIL` line above it using its entry in this guide, then rerun `doctor`.",
               "Fix each `FAIL` line above it using its entry in this guide, then rerun `doctor`.",
               "last line"),
    Diagnostic("doctor-ok", "doctor", "all required checks passed",
               "Success: this is not an error and needs no fix.",
               "Nothing to do; go on to the quick start.", "Nothing to do; go on to the quick start.", "last line"),
    Diagnostic("proxy-input", "proxy", "input not found: {name}",
               "No file or folder has that name. A path with spaces that was not quoted is split into several names.",
               _QUOTE_MAC, _QUOTE_WIN),
    Diagnostic("proxy-not-file", "proxy", "{name}: not a file or directory",
               "The name exists but is a device, socket or similar, not a clip or a folder of clips.",
               "Point the command at a video file or a folder that holds videos.",
               "Point the command at a video file or a folder that holds videos."),
    Diagnostic("proxy-suffix", "proxy", "{name}: not a supported video file (expected {suffixes})",
               "The file's extension is not one the proxy tool reads.",
               "Rename or convert it to a listed type, or give the folder instead of the file.",
               "Rename or convert it to a listed type, or give the folder instead of the file."),
    Diagnostic("proxy-list", "proxy", "cannot list directory {name}: {reason}",
               "The folder could not be read.",
               "Check permission with `ls -ld` and, for Desktop, Documents or Downloads, allow Terminal under System Settings, Privacy & Security, Files and Folders.",
               "Check you can open the folder in Explorer; if it is on OneDrive, make it available offline."),
    Diagnostic("proxy-empty", "proxy", "no video files found in the given inputs (looked for {suffixes})",
               "The folders you gave hold no video of a supported type; subfolders are not searched.",
               "Check the folder with `ls`; give the folder that directly holds the clips.",
               "Check the folder with `dir`; give the folder that directly holds the clips."),
    Diagnostic("proxy-ffmpeg", "proxy", "ffmpeg not found on PATH. Run `independent-loop-compositor doctor` to check prerequisites.",
               "FFmpeg is not installed or not on `PATH`.", _FFMPEG_MAC, _FFMPEG_WIN),
    Diagnostic("proxy-ffprobe", "proxy", "ffprobe not found on PATH. Run `independent-loop-compositor doctor` to check prerequisites.",
               "FFmpeg's probe program is not installed or not on `PATH`; it ships in the same package as ffmpeg.",
               _FFMPEG_MAC, _FFMPEG_WIN),
    Diagnostic("proxy-out-file", "proxy", "--out {name} exists and is not a directory",
               "The output name is already a file.", "Choose another `--out` name or remove the file.",
               "Choose another `--out` name or remove the file."),
    Diagnostic("proxy-out-inputs", "proxy", "--out {name} contains input clips; choose a separate directory so proxies are never written next to or over an input",
               "The output folder holds your source clips and the tool refuses to write beside them.",
               "Pass an empty or new folder to `--out`.", "Pass an empty or new folder to `--out`."),
    Diagnostic("proxy-out-unwritable", "proxy", "--out {name} is not writable",
               "No permission to write the output folder, or the disk is full.", _SPACE_MAC, _SPACE_WIN),
    Diagnostic("proxy-encoder", "proxy", "ffmpeg failed with exit status {status}",
               "FFmpeg stopped while making one proxy; the text after the colon is its own last message.",
               "Read that message: a damaged file needs a fresh copy; an unsupported codec needs the clip converted first; otherwise `brew reinstall ffmpeg`.",
               "Read that message: a damaged file needs a fresh copy; an unsupported codec needs the clip converted first; otherwise `winget install --force Gyan.FFmpeg`.",
               "printed as `<clip>: ffmpeg failed with exit status N: ...` on stderr"),
    Diagnostic("proxy-unreadable", "proxy", "not a readable video ({detail})",
               "ffprobe could not read the file as video.",
               "Open it in QuickTime Player; if it does not play, copy the original again.",
               "Open it in a media player; if it does not play, copy the original again.",
               "printed as `<clip>: not a readable video (...)` on stderr"),
    Diagnostic("manifest-refused", "manifest builder", "refused: {detail}",
               "The tool refused the arguments or the folders (wrong source, output is not a library). The detail says which.",
               "Follow the detail; the source must be a folder of videos and the output a new or existing library folder.",
               "Follow the detail; the source must be a folder of videos and the output a new or existing library folder.",
               "exit status 2"),
    Diagnostic("manifest-verify", "manifest builder", "VERIFICATION FAILED: {detail}",
               "The finished library did not pass its own check, so it was not accepted.",
               "Delete the output folder and rerun; if it repeats, report the detail line (without private paths).",
               "Delete the output folder and rerun; if it repeats, report the detail line (without private paths).",
               "exit status 3"),
    Diagnostic("manifest-contract", "manifest builder", "VERIFICATION FAILED: the library does not satisfy the Studio's manifest contract.",
               "The library was built but its manifest does not meet what the Studio requires, so it was not accepted; the report above this line lists the failing clips.",
               "Fix or remove the clips the report names (too short, too long, too large, or no audio when audio is required) and rerun.",
               "Fix or remove the clips the report names (too short, too long, too large, or no audio when audio is required) and rerun.",
               "exit status 3"),
    Diagnostic("manifest-io", "manifest builder", "local file error ({error}).",
               "A file could not be read or written; only the error type is printed to keep paths private.",
               _SPACE_MAC, _SPACE_WIN, "exit status 5"),
    Diagnostic("import-source", "import_folder", "Source folder not found: {path}",
               "The source folder does not exist or is a file.", _QUOTE_MAC, _QUOTE_WIN),
    Diagnostic("import-empty", "import_folder", "No supported videos found. Supported: {suffixes}",
               "The source folder holds no supported video; add `--recursive` if the clips are in subfolders.",
               "Check with `ls`; convert unsupported files or add `--recursive`.",
               "Check with `dir`; convert unsupported files or add `--recursive`."),
    Diagnostic("import-limit", "import_folder", "--limit must be positive when provided.",
               "`--limit` was zero or negative.", "Pass a number of 1 or more, or leave `--limit` out.",
               "Pass a number of 1 or more, or leave `--limit` out."),
    Diagnostic("export-platform", "export",
               "Photos export needs macOS (it drives Photos.app through osascript); on Windows, copy the clips from your phone or from an iCloud Photos web download into a folder and point the proxy, import_folder and render tools at that folder instead (see docs/authoring/WINDOWS_AND_MAC.md).",
               "The Photos exporter only works on a Mac.",
               "This should not appear on a Mac. If it does, the tool was started by a non-macOS Python (for example inside a Linux container); run it from Terminal on the Mac that holds the Photos library.",
               "Skip the exporter: copy the clips into a folder and run `proxy` on that folder."),
    Diagnostic("export-empty", "export", "album returned no ids (check the exact album name and Photos automation permission)",
               "Photos gave no items for that album name, usually a misspelt name or missing automation permission.",
               "Copy the album name exactly as Photos shows it; allow Terminal under System Settings, Privacy & Security, Automation, Photos, then rerun.",
               "Not applicable: the exporter runs on a Mac only."),
    Diagnostic("export-ids", "export", "could not read album ids ({detail})",
               "The AppleScript that lists the album failed or timed out.",
               "Open Photos once, wait for it to finish loading, allow the Automation prompt, and rerun.",
               "Not applicable: the exporter runs on a Mac only."),
    Diagnostic("export-no-pair", "export", "no paired video exported ({count} files)",
               "A photo exported without its motion part: a Live Photo whose video is not stored on this Mac, or a still image. It is recorded as a failure in `export-failures.jsonl`.",
               "In Photos choose Download Originals under Settings, iCloud, wait for the download, and rerun; still images stay failed and can be ignored.",
               "Not applicable: the exporter runs on a Mac only.",
               "the `detail` field of `export-failures.jsonl`"),
    Diagnostic("export-progress", "export",
               "round {round}: ok={ok} skipped={skipped} failed={failed} of {total} | {rate}/min | ETA {eta} h",
               "A progress line, printed every 25 items and at each failure. It is normal; failed items are retried in later rounds.",
               "Nothing to do. If `failed` stays above zero at the end, read `export-failures.jsonl` in the export folder.",
               "Not applicable: the exporter runs on a Mac only.", "standard output"),
    Diagnostic("export-io", "export", "local file error ({error}); check permissions and free space under --root.",
               "A file under `--root` could not be written; only the error type is printed to keep paths private.",
               _SPACE_MAC, "Not applicable: the exporter runs on a Mac only.", "exit status 5"),
    Diagnostic("play-root", "play_state", "--root is required (or use --list-modes / --describe).",
               "No library folder was given.", "Add `--root <library folder>`.", "Add `--root <library folder>`."),
    Diagnostic("play-session-root", "play_state", "--root is required with --open-session.",
               "Reopening a session needs the library it was made from.", "Add `--root <library folder>`.",
               "Add `--root <library folder>`."),
    Diagnostic("play-same-file", "play_state", "--save-session must name another file than --out.",
               "The state file and the session file were given the same name.", "Give them different names.",
               "Give them different names."),
    Diagnostic("play-exists", "play_state", "output already exists; pass --force to replace it.",
               "The output file is already there and the tool will not overwrite it silently.",
               "Choose a new name, or add `--force` to replace it.", "Choose a new name, or add `--force` to replace it."),
    Diagnostic("play-error", "play_state", "play: {detail}",
               "The request could not be turned into a state (too few clips, bad option values, unknown ids). The detail says which.",
               "Follow the detail; `--list-modes` shows what is allowed.", "Follow the detail; `--list-modes` shows what is allowed."),
    Diagnostic("play-unrenderable", "play_state",
               "WARNING: NOT RENDERABLE OFFLINE: this state needs {count} render segments and the offline renderer allows {limit} ({over} over); {fix}",
               "The state was written but is too long for the offline renderer; the Studio is not affected.",
               "Shorten `--duration`, or pass `--set limits.refuse_unrenderable=true` to refuse such states.",
               "Shorten `--duration`, or pass `--set limits.refuse_unrenderable=true` to refuse such states.",
               "standard error"),
)

BY_CODE = {item.code: item for item in DIAGNOSTICS}
if len(BY_CODE) != len(DIAGNOSTICS):  # pragma: no cover - import-time author error
    raise RuntimeError("duplicate diagnostic code")


def message(code: str, **values: object) -> str:
    """Format a registered message."""
    return BY_CODE[code].message.format(**values)


GUIDE_HEAD = """# Command-line troubleshooting

Run commands from the repository checkout with the virtual environment active. Messages below are the stable patterns the tools print; text in braces varies by file, version, or count. Do not paste private paths into bug reports.

For every problem, preserve originals and retry on a copy. Paths containing spaces work only when quoted: use `proxy "C:\\Users\\me\\My Clips"` in PowerShell or `proxy "/Users/me/My Clips"` in Terminal. An unquoted path commonly produces `input not found`.

This file is generated from `src/independent_loop_compositor/diagnostics.py`; `python3 -m tools.verification.verify_troubleshooting --write` regenerates it.
"""


def render_guide() -> str:
    parts = [GUIDE_HEAD]
    for item in DIAGNOSTICS:
        where = f"\nPrinted by `{item.tool}`" + (f" ({item.where})" if item.where else "") + ".\n"
        parts.append(f"## `{item.code}`\n\nMessage: {item.message}\n{where}\n"
                     f"**Meaning.** {item.meaning}\n\n"
                     f"**Likely cause and exact fix — macOS.** {item.mac}\n\n"
                     f"**Likely cause and exact fix — Windows.** {item.windows}\n")
    return "\n".join(parts)
