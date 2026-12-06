# Command-line troubleshooting

Run commands from the repository checkout with the virtual environment active. Messages below are the stable patterns the tools print; text in braces varies by file, version, or count. Do not paste private paths into bug reports.

For every problem, preserve originals and retry on a copy. Paths containing spaces work only when quoted: use `proxy "C:\Users\me\My Clips"` in PowerShell or `proxy "/Users/me/My Clips"` in Terminal. An unquoted path commonly produces `input not found`.

This file is generated from `src/independent_loop_compositor/diagnostics.py`; `python3 -m tools.verification.verify_troubleshooting --write` regenerates it.

## `doctor-python`

Message: {version}

Printed by `doctor` (FAIL line `python >= 3.12`; the detail is the version found).

**Meaning.** The Python running the tool is older than the required version.

**Likely cause and exact fix — macOS.** Install Python 3.12 or newer (`brew install python@3.12`), recreate `.venv` with `python3.12 -m venv .venv`, and activate it.

**Likely cause and exact fix — Windows.** Install Python 3.12 or newer from python.org, run `py -3.12 -m venv .venv`, and activate it.

## `doctor-tool-missing`

Message: not found on PATH

Printed by `doctor` (FAIL line `ffmpeg` or `ffprobe`).

**Meaning.** FFmpeg or its probe program is not installed, or its folder is not on `PATH`.

**Likely cause and exact fix — macOS.** Run `brew install ffmpeg`, open a new Terminal window, and run `independent-loop-compositor doctor` again.

**Likely cause and exact fix — Windows.** Run `winget install Gyan.FFmpeg`, open a new PowerShell window, and run `independent-loop-compositor doctor` again.

## `doctor-tool-unrunnable`

Message: {path} is not runnable: {error}

Printed by `doctor` (FAIL line `ffmpeg` or `ffprobe`).

**Meaning.** The program was found but the operating system could not start it (permissions or a damaged install).

**Likely cause and exact fix — macOS.** Run `brew reinstall ffmpeg`; if `{path}` is a hand-copied binary, run `chmod +x` on it.

**Likely cause and exact fix — Windows.** Run `winget install --force Gyan.FFmpeg`; if the file is blocked, right-click it, choose Properties and tick Unblock.

## `doctor-tool-status`

Message: {path} -version exited with status {status}

Printed by `doctor` (FAIL line `ffmpeg` or `ffprobe`).

**Meaning.** The program started but failed when asked for its version, so it is broken or not FFmpeg.

**Likely cause and exact fix — macOS.** Run `brew reinstall ffmpeg` and check `which ffmpeg` points at it.

**Likely cause and exact fix — Windows.** Run `winget install --force Gyan.FFmpeg` and check `where ffmpeg` lists the new copy first.

## `doctor-encoder-missing`

Message: not listed by ffmpeg -encoders

Printed by `doctor` (FAIL line `libx264 encoder` or `aac encoder`).

**Meaning.** This FFmpeg build lacks the libx264 or aac encoder the proxies are written with.

**Likely cause and exact fix — macOS.** Use Homebrew's build: `brew reinstall ffmpeg`.

**Likely cause and exact fix — Windows.** Use the full build: `winget install --force Gyan.FFmpeg`; avoid essentials-only or minimal builds.

## `doctor-encoders-unavailable`

Message: ffmpeg is unavailable, so encoders cannot be listed

Printed by `doctor` (FAIL lines `libx264 encoder` and `aac encoder`).

**Meaning.** FFmpeg was not found, so its encoders could not be checked. Fix the `ffmpeg` line first.

**Likely cause and exact fix — macOS.** Run `brew install ffmpeg`, open a new Terminal window, and run `independent-loop-compositor doctor` again.

**Likely cause and exact fix — Windows.** Run `winget install Gyan.FFmpeg`, open a new PowerShell window, and run `independent-loop-compositor doctor` again.

## `doctor-encoders-error`

Message: could not list encoders: {error}

Printed by `doctor` (FAIL lines `libx264 encoder` and `aac encoder`).

**Meaning.** FFmpeg was found but `ffmpeg -encoders` could not be run.

**Likely cause and exact fix — macOS.** Run `ffmpeg -hide_banner -encoders` yourself; if it fails, `brew reinstall ffmpeg`.

**Likely cause and exact fix — Windows.** Run `ffmpeg -hide_banner -encoders` yourself; if it fails, `winget install --force Gyan.FFmpeg`.

## `doctor-encoders-status`

Message: ffmpeg -encoders exited with status {status}

Printed by `doctor` (FAIL lines `libx264 encoder` and `aac encoder`).

**Meaning.** `ffmpeg -encoders` ran and failed.

**Likely cause and exact fix — macOS.** Run `ffmpeg -hide_banner -encoders` yourself to see why; `brew reinstall ffmpeg` usually fixes it.

**Likely cause and exact fix — Windows.** Run `ffmpeg -hide_banner -encoders` yourself to see why; `winget install --force Gyan.FFmpeg` usually fixes it.

## `doctor-workspace-unresolved`

Message: cannot resolve workspace: {error}

Printed by `doctor` (FAIL line `workspace writable`).

**Meaning.** The folder where generated files go could not be worked out.

**Likely cause and exact fix — macOS.** Set `SIMVLTANEA_ROOT` to an existing folder (`export SIMVLTANEA_ROOT="$HOME/loops"`) or run from your project folder.

**Likely cause and exact fix — Windows.** Set `SIMVLTANEA_ROOT` to an existing folder (`$env:SIMVLTANEA_ROOT = "$HOME\loops"`) or run from your project folder.

## `doctor-workspace-file`

Message: {path} exists but is not a directory

Printed by `doctor` (FAIL line `workspace writable`).

**Meaning.** A file sits where the `var` output folder should be.

**Likely cause and exact fix — macOS.** Rename or remove that file (`mv var var.old`) and rerun `doctor`.

**Likely cause and exact fix — Windows.** Rename or remove that file (`Rename-Item var var.old`) and rerun `doctor`.

## `doctor-workspace-unwritable`

Message: {path}: {reason}

Printed by `doctor` (FAIL line `workspace writable`).

**Meaning.** The output folder cannot be written (read-only, no permission, or the disk is full).

**Likely cause and exact fix — macOS.** Free space or make the folder writable (`df -h .`, `ls -ld <folder>`), then run the same command again.

**Likely cause and exact fix — Windows.** Free space or pick a folder you own (for example under `C:\Users\<you>`), then run the same command again.

## `doctor-shared-unavailable`

Message: not available: {reason}

Printed by `doctor` (`info` line `shared engine (optional)`).

**Meaning.** The optional shared engine checkout was not found. Nothing is wrong; only features that need it are off.

**Likely cause and exact fix — macOS.** Ignore it, or place the time-moment-brief checkout beside this repository.

**Likely cause and exact fix — Windows.** Ignore it, or place the time-moment-brief checkout beside this repository.

## `doctor-failed`

Message: {count} required check(s) failed

Printed by `doctor` (last line).

**Meaning.** Last line of a failed `doctor` run; the command exits with status 1.

**Likely cause and exact fix — macOS.** Fix each `FAIL` line above it using its entry in this guide, then rerun `doctor`.

**Likely cause and exact fix — Windows.** Fix each `FAIL` line above it using its entry in this guide, then rerun `doctor`.

## `doctor-ok`

Message: all required checks passed

Printed by `doctor` (last line).

**Meaning.** Success: this is not an error and needs no fix.

**Likely cause and exact fix — macOS.** Nothing to do; go on to the quick start.

**Likely cause and exact fix — Windows.** Nothing to do; go on to the quick start.

## `proxy-input`

Message: input not found: {name}

Printed by `proxy`.

**Meaning.** No file or folder has that name. A path with spaces that was not quoted is split into several names.

**Likely cause and exact fix — macOS.** Put the path in double quotes, for example `"/Users/me/My Clips"`, and check it with `ls`.

**Likely cause and exact fix — Windows.** Put the path in double quotes, for example `"C:\Users\me\My Clips"`, and check it with `dir`.

## `proxy-not-file`

Message: {name}: not a file or directory

Printed by `proxy`.

**Meaning.** The name exists but is a device, socket or similar, not a clip or a folder of clips.

**Likely cause and exact fix — macOS.** Point the command at a video file or a folder that holds videos.

**Likely cause and exact fix — Windows.** Point the command at a video file or a folder that holds videos.

## `proxy-suffix`

Message: {name}: not a supported video file (expected {suffixes})

Printed by `proxy`.

**Meaning.** The file's extension is not one the proxy tool reads.

**Likely cause and exact fix — macOS.** Rename or convert it to a listed type, or give the folder instead of the file.

**Likely cause and exact fix — Windows.** Rename or convert it to a listed type, or give the folder instead of the file.

## `proxy-list`

Message: cannot list directory {name}: {reason}

Printed by `proxy`.

**Meaning.** The folder could not be read.

**Likely cause and exact fix — macOS.** Check permission with `ls -ld` and, for Desktop, Documents or Downloads, allow Terminal under System Settings, Privacy & Security, Files and Folders.

**Likely cause and exact fix — Windows.** Check you can open the folder in Explorer; if it is on OneDrive, make it available offline.

## `proxy-empty`

Message: no video files found in the given inputs (looked for {suffixes})

Printed by `proxy`.

**Meaning.** The folders you gave hold no video of a supported type; subfolders are not searched.

**Likely cause and exact fix — macOS.** Check the folder with `ls`; give the folder that directly holds the clips.

**Likely cause and exact fix — Windows.** Check the folder with `dir`; give the folder that directly holds the clips.

## `proxy-ffmpeg`

Message: ffmpeg not found on PATH. Run `independent-loop-compositor doctor` to check prerequisites.

Printed by `proxy`.

**Meaning.** FFmpeg is not installed or not on `PATH`.

**Likely cause and exact fix — macOS.** Run `brew install ffmpeg`, open a new Terminal window, and run `independent-loop-compositor doctor` again.

**Likely cause and exact fix — Windows.** Run `winget install Gyan.FFmpeg`, open a new PowerShell window, and run `independent-loop-compositor doctor` again.

## `proxy-ffprobe`

Message: ffprobe not found on PATH. Run `independent-loop-compositor doctor` to check prerequisites.

Printed by `proxy`.

**Meaning.** FFmpeg's probe program is not installed or not on `PATH`; it ships in the same package as ffmpeg.

**Likely cause and exact fix — macOS.** Run `brew install ffmpeg`, open a new Terminal window, and run `independent-loop-compositor doctor` again.

**Likely cause and exact fix — Windows.** Run `winget install Gyan.FFmpeg`, open a new PowerShell window, and run `independent-loop-compositor doctor` again.

## `proxy-out-file`

Message: --out {name} exists and is not a directory

Printed by `proxy`.

**Meaning.** The output name is already a file.

**Likely cause and exact fix — macOS.** Choose another `--out` name or remove the file.

**Likely cause and exact fix — Windows.** Choose another `--out` name or remove the file.

## `proxy-out-inputs`

Message: --out {name} contains input clips; choose a separate directory so proxies are never written next to or over an input

Printed by `proxy`.

**Meaning.** The output folder holds your source clips and the tool refuses to write beside them.

**Likely cause and exact fix — macOS.** Pass an empty or new folder to `--out`.

**Likely cause and exact fix — Windows.** Pass an empty or new folder to `--out`.

## `proxy-out-unwritable`

Message: --out {name} is not writable

Printed by `proxy`.

**Meaning.** No permission to write the output folder, or the disk is full.

**Likely cause and exact fix — macOS.** Free space or make the folder writable (`df -h .`, `ls -ld <folder>`), then run the same command again.

**Likely cause and exact fix — Windows.** Free space or pick a folder you own (for example under `C:\Users\<you>`), then run the same command again.

## `proxy-encoder`

Message: ffmpeg failed with exit status {status}

Printed by `proxy` (printed as `<clip>: ffmpeg failed with exit status N: ...` on stderr).

**Meaning.** FFmpeg stopped while making one proxy; the text after the colon is its own last message.

**Likely cause and exact fix — macOS.** Read that message: a damaged file needs a fresh copy; an unsupported codec needs the clip converted first; otherwise `brew reinstall ffmpeg`.

**Likely cause and exact fix — Windows.** Read that message: a damaged file needs a fresh copy; an unsupported codec needs the clip converted first; otherwise `winget install --force Gyan.FFmpeg`.

## `proxy-unreadable`

Message: not a readable video ({detail})

Printed by `proxy` (printed as `<clip>: not a readable video (...)` on stderr).

**Meaning.** ffprobe could not read the file as video.

**Likely cause and exact fix — macOS.** Open it in QuickTime Player; if it does not play, copy the original again.

**Likely cause and exact fix — Windows.** Open it in a media player; if it does not play, copy the original again.

## `manifest-refused`

Message: refused: {detail}

Printed by `manifest builder` (exit status 2).

**Meaning.** The tool refused the arguments or the folders (wrong source, output is not a library). The detail says which.

**Likely cause and exact fix — macOS.** Follow the detail; the source must be a folder of videos and the output a new or existing library folder.

**Likely cause and exact fix — Windows.** Follow the detail; the source must be a folder of videos and the output a new or existing library folder.

## `manifest-verify`

Message: VERIFICATION FAILED: {detail}

Printed by `manifest builder` (exit status 3).

**Meaning.** The finished library did not pass its own check, so it was not accepted.

**Likely cause and exact fix — macOS.** Delete the output folder and rerun; if it repeats, report the detail line (without private paths).

**Likely cause and exact fix — Windows.** Delete the output folder and rerun; if it repeats, report the detail line (without private paths).

## `manifest-contract`

Message: VERIFICATION FAILED: the library does not satisfy the Studio's manifest contract.

Printed by `manifest builder` (exit status 3).

**Meaning.** The library was built but its manifest does not meet what the Studio requires, so it was not accepted; the report above this line lists the failing clips.

**Likely cause and exact fix — macOS.** Fix or remove the clips the report names (too short, too long, too large, or no audio when audio is required) and rerun.

**Likely cause and exact fix — Windows.** Fix or remove the clips the report names (too short, too long, too large, or no audio when audio is required) and rerun.

## `manifest-io`

Message: local file error ({error}).

Printed by `manifest builder` (exit status 5).

**Meaning.** A file could not be read or written; only the error type is printed to keep paths private.

**Likely cause and exact fix — macOS.** Free space or make the folder writable (`df -h .`, `ls -ld <folder>`), then run the same command again.

**Likely cause and exact fix — Windows.** Free space or pick a folder you own (for example under `C:\Users\<you>`), then run the same command again.

## `import-source`

Message: Source folder not found: {path}

Printed by `import_folder`.

**Meaning.** The source folder does not exist or is a file.

**Likely cause and exact fix — macOS.** Put the path in double quotes, for example `"/Users/me/My Clips"`, and check it with `ls`.

**Likely cause and exact fix — Windows.** Put the path in double quotes, for example `"C:\Users\me\My Clips"`, and check it with `dir`.

## `import-empty`

Message: No supported videos found. Supported: {suffixes}

Printed by `import_folder`.

**Meaning.** The source folder holds no supported video; add `--recursive` if the clips are in subfolders.

**Likely cause and exact fix — macOS.** Check with `ls`; convert unsupported files or add `--recursive`.

**Likely cause and exact fix — Windows.** Check with `dir`; convert unsupported files or add `--recursive`.

## `import-limit`

Message: --limit must be positive when provided.

Printed by `import_folder`.

**Meaning.** `--limit` was zero or negative.

**Likely cause and exact fix — macOS.** Pass a number of 1 or more, or leave `--limit` out.

**Likely cause and exact fix — Windows.** Pass a number of 1 or more, or leave `--limit` out.

## `export-platform`

Message: Photos export needs macOS (it drives Photos.app through osascript); on Windows, copy the clips from your phone or from an iCloud Photos web download into a folder and point the proxy, import_folder and render tools at that folder instead (see docs/authoring/WINDOWS_AND_MAC.md).

Printed by `export`.

**Meaning.** The Photos exporter only works on a Mac.

**Likely cause and exact fix — macOS.** This should not appear on a Mac. If it does, the tool was started by a non-macOS Python (for example inside a Linux container); run it from Terminal on the Mac that holds the Photos library.

**Likely cause and exact fix — Windows.** Skip the exporter: copy the clips into a folder and run `proxy` on that folder.

## `export-empty`

Message: album returned no ids (check the exact album name and Photos automation permission)

Printed by `export`.

**Meaning.** Photos gave no items for that album name, usually a misspelt name or missing automation permission.

**Likely cause and exact fix — macOS.** Copy the album name exactly as Photos shows it; allow Terminal under System Settings, Privacy & Security, Automation, Photos, then rerun.

**Likely cause and exact fix — Windows.** Not applicable: the exporter runs on a Mac only.

## `export-ids`

Message: could not read album ids ({detail})

Printed by `export`.

**Meaning.** The AppleScript that lists the album failed or timed out.

**Likely cause and exact fix — macOS.** Open Photos once, wait for it to finish loading, allow the Automation prompt, and rerun.

**Likely cause and exact fix — Windows.** Not applicable: the exporter runs on a Mac only.

## `export-no-pair`

Message: no paired video exported ({count} files)

Printed by `export` (the `detail` field of `export-failures.jsonl`).

**Meaning.** A photo exported without its motion part: a Live Photo whose video is not stored on this Mac, or a still image. It is recorded as a failure in `export-failures.jsonl`.

**Likely cause and exact fix — macOS.** In Photos choose Download Originals under Settings, iCloud, wait for the download, and rerun; still images stay failed and can be ignored.

**Likely cause and exact fix — Windows.** Not applicable: the exporter runs on a Mac only.

## `export-progress`

Message: round {round}: ok={ok} skipped={skipped} failed={failed} of {total} | {rate}/min | ETA {eta} h

Printed by `export` (standard output).

**Meaning.** A progress line, printed every 25 items and at each failure. It is normal; failed items are retried in later rounds.

**Likely cause and exact fix — macOS.** Nothing to do. If `failed` stays above zero at the end, read `export-failures.jsonl` in the export folder.

**Likely cause and exact fix — Windows.** Not applicable: the exporter runs on a Mac only.

## `export-io`

Message: local file error ({error}); check permissions and free space under --root.

Printed by `export` (exit status 5).

**Meaning.** A file under `--root` could not be written; only the error type is printed to keep paths private.

**Likely cause and exact fix — macOS.** Free space or make the folder writable (`df -h .`, `ls -ld <folder>`), then run the same command again.

**Likely cause and exact fix — Windows.** Not applicable: the exporter runs on a Mac only.

## `play-root`

Message: --root is required (or use --list-modes / --describe).

Printed by `play_state`.

**Meaning.** No library folder was given.

**Likely cause and exact fix — macOS.** Add `--root <library folder>`.

**Likely cause and exact fix — Windows.** Add `--root <library folder>`.

## `play-session-root`

Message: --root is required with --open-session.

Printed by `play_state`.

**Meaning.** Reopening a session needs the library it was made from.

**Likely cause and exact fix — macOS.** Add `--root <library folder>`.

**Likely cause and exact fix — Windows.** Add `--root <library folder>`.

## `play-same-file`

Message: --save-session must name another file than --out.

Printed by `play_state`.

**Meaning.** The state file and the session file were given the same name.

**Likely cause and exact fix — macOS.** Give them different names.

**Likely cause and exact fix — Windows.** Give them different names.

## `play-exists`

Message: output already exists; pass --force to replace it.

Printed by `play_state`.

**Meaning.** The output file is already there and the tool will not overwrite it silently.

**Likely cause and exact fix — macOS.** Choose a new name, or add `--force` to replace it.

**Likely cause and exact fix — Windows.** Choose a new name, or add `--force` to replace it.

## `play-error`

Message: play: {detail}

Printed by `play_state`.

**Meaning.** The request could not be turned into a state (too few clips, bad option values, unknown ids). The detail says which.

**Likely cause and exact fix — macOS.** Follow the detail; `--list-modes` shows what is allowed.

**Likely cause and exact fix — Windows.** Follow the detail; `--list-modes` shows what is allowed.

## `play-unrenderable`

Message: WARNING: NOT RENDERABLE OFFLINE: this state needs {count} render segments and the offline renderer allows {limit} ({over} over); {fix}

Printed by `play_state` (standard error).

**Meaning.** The state was written but is too long for the offline renderer; the Studio is not affected.

**Likely cause and exact fix — macOS.** Shorten `--duration`, or pass `--set limits.refuse_unrenderable=true` to refuse such states.

**Likely cause and exact fix — Windows.** Shorten `--duration`, or pass `--set limits.refuse_unrenderable=true` to refuse such states.
