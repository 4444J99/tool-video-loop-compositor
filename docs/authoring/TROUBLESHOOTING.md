# Command-line troubleshooting

Run commands from the repository checkout with the virtual environment active. Messages below are the stable one-line patterns in the command registry; text in braces varies by file, version, or count. Do not paste private paths into bug reports.

For every problem, preserve originals and retry on a copy. Paths containing spaces work only when quoted: use `proxy "C:\Users\me\My Clips"` in PowerShell or `proxy "/Users/me/My Clips"` in Terminal. An unquoted path commonly produces `input not found`.

## `doctor-python`

Message: FAIL  python >= 3.12  {version}

**Meaning.** The running Python is too old.

**Likely cause and exact fix — macOS.** Install Python 3.12+ from python.org or Homebrew and recreate `.venv`.

**Likely cause and exact fix — Windows.** Install Python 3.12+ from python.org, then run `py -3.12 -m venv .venv`.

## `doctor-ffmpeg`

Message: FAIL  ffmpeg  not found on PATH

**Meaning.** FFmpeg is absent or not on `PATH`.

**Likely cause and exact fix — macOS.** Run `brew install ffmpeg`, reopen Terminal, and rerun `doctor`.

**Likely cause and exact fix — Windows.** Run `winget install Gyan.FFmpeg`, reopen PowerShell, and rerun `doctor`.

## `doctor-ffprobe`

Message: FAIL  ffprobe  not found on PATH

**Meaning.** The FFmpeg probe program is absent or not on `PATH`.

**Likely cause and exact fix — macOS.** Run `brew reinstall ffmpeg` and reopen Terminal.

**Likely cause and exact fix — Windows.** Run `winget install --force Gyan.FFmpeg` and reopen PowerShell.

## `doctor-x264`

Message: FAIL  libx264 encoder  not listed by ffmpeg -encoders

**Meaning.** FFmpeg cannot encode the required H.264 proxy format.

**Likely cause and exact fix — macOS.** Run `brew reinstall ffmpeg`.

**Likely cause and exact fix — Windows.** Remove the limited build, run `winget install Gyan.FFmpeg`, and reopen PowerShell.

## `doctor-aac`

Message: FAIL  aac encoder  not listed by ffmpeg -encoders

**Meaning.** FFmpeg cannot encode AAC audio.

**Likely cause and exact fix — macOS.** Run `brew reinstall ffmpeg`.

**Likely cause and exact fix — Windows.** Install the full Gyan FFmpeg build with `winget install Gyan.FFmpeg`.

## `doctor-workspace`

Message: FAIL  workspace writable  {detail}

**Meaning.** The **doctor** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `doctor-shared`

Message: info  shared engine (optional)  not available: {detail}

**Meaning.** The **doctor** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `doctor-ok`

Message: all required checks passed

**Meaning.** The **doctor** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `proxy-input`

Message: input not found: {name}

**Meaning.** The input does not resolve; an unquoted path with spaces is usual.

**Likely cause and exact fix — macOS.** Quote the whole path and verify it with `ls`.

**Likely cause and exact fix — Windows.** Quote the whole path and verify it with `Test-Path`.

## `proxy-empty`

Message: no video files found in the given inputs (looked for {suffixes})

**Meaning.** The folder has no playable supported video. A Live Photo may contain only its still.

**Likely cause and exact fix — macOS.** In Photos export the unmodified original with Live Photo data, then select the paired `.MOV`.

**Likely cause and exact fix — Windows.** Copy the paired `.MOV` motion file from the phone, not only the `.HEIC`.

## `proxy-ffmpeg`

Message: ffmpeg not found on PATH. Run `independent-loop-compositor doctor` to check prerequisites.

**Meaning.** The **proxy** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `proxy-ffprobe`

Message: ffprobe not found on PATH. Run `independent-loop-compositor doctor` to check prerequisites.

**Meaning.** The **proxy** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `proxy-encoder`

Message: ffmpeg failed for {name}: {detail}

**Meaning.** The **proxy** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `proxy-clip`

Message: {name}: {detail}

**Meaning.** The **proxy** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `manifest-refused`

Message: refused: {detail}

**Meaning.** The **manifest builder** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `manifest-verify`

Message: VERIFICATION FAILED: {detail}

**Meaning.** The **manifest builder** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `manifest-io`

Message: local file error ({error}).

**Meaning.** The **manifest builder** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `import-source`

Message: Source folder not found: {path}

**Meaning.** The **import_folder** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `import-empty`

Message: No supported videos found. Supported: {suffixes}

**Meaning.** No supported motion file was found, including a Live Photo without its paired video.

**Likely cause and exact fix — macOS.** Export the unmodified original and Live Photo motion component from Photos.

**Likely cause and exact fix — Windows.** Transfer the paired `.MOV` from the phone, or export it on a Mac.

## `import-limit`

Message: --limit must be positive when provided.

**Meaning.** The **import_folder** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `export-platform`

Message: Photos export needs macOS (it drives Photos.app through osascript); on Windows, copy the clips from your phone or from an iCloud Photos web download into a folder and point the proxy, import_folder and render tools at that folder instead (see docs/authoring/WINDOWS_AND_MAC.md).

**Meaning.** The **export** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `export-empty`

Message: album returned no ids (check the exact album name and Photos automation permission)

**Meaning.** The **export** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `export-live-photo`

Message: round {round}: ok={ok} skipped={skipped} failed={failed} of {total} | {rate}/min | ETA {eta} h

**Meaning.** A Live Photo exists but its motion resource is not local.

**Likely cause and exact fix — macOS.** Open it in Photos, choose Download Original, and rerun.

**Likely cause and exact fix — Windows.** Run the exporter on a Mac, download the original in Photos, and rerun.

## `export-io`

Message: local file error ({error}); check permissions and free space under --root.

**Meaning.** The **export** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `play-root`

Message: --root is required (or use --list-modes / --describe).

**Meaning.** The **play_state** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `play-exists`

Message: output already exists; pass --force to replace it.

**Meaning.** The **play_state** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `play-error`

Message: play: {detail}

**Meaning.** The **play_state** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.

## `play-unrenderable`

Message: WARNING: NOT RENDERABLE OFFLINE: this state needs {count} render segments and the offline renderer allows {limit} ({over} over); {fix}

**Meaning.** The **play_state** command reported this check or stopped at this condition.

**Likely cause and exact fix — macOS.** Correct the named input, option, permission, or free-space problem and rerun the same command.

**Likely cause and exact fix — Windows.** Use a quoted PowerShell path, correct the named input, option, permission, or free-space problem, and rerun.
