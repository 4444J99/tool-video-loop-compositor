# Windows and macOS

See [Command-line troubleshooting](TROUBLESHOOTING.md) for every doctor and media-tool message and its exact fix.

The project is developed on macOS and is meant to work on Windows too. This page
says what runs where, how to install FFmpeg, how to run the Python tools from
PowerShell, and how to get clips from a phone onto a Windows PC.

Three test files back the claims on this page, and each is written to run
unchanged on Windows, macOS and Linux (see [Checks on every system](#checks-on-every-system)):

- `tests/test_cross_platform_playback.py` plays the Studio headless in Chromium:
  four panels from fixture clips, an audio track recognised and decoded in every
  panel, and a clip without audio reported as silent.
- `tests/test_cross_platform_paths.py` runs every command on this page on paths
  with spaces and accented letters, in every spelling the system accepts. On
  Windows that is `C:\...` with backslashes, `C:/...` and a lower-case drive
  letter. On every system it also feeds Windows-form paths and Windows error
  messages to the code that writes paths into files.
- `tests/test_platform_portability.py` reads the sources for patterns that break
  on Windows, such as text files opened without an encoding.

Linux CI runs all three on every pull request, and the `Windows playback
verification` workflow (`.github/workflows/windows.yml`) runs them on a Windows
runner on every pull request and push to main. The first run, green, is
[run 48643191365](https://github.com/4444J99/tool-video-loop-compositor/actions/runs/48643191365). [One command](#run-the-checks-on-a-windows-pc-with-one-command)
runs them on a Windows PC and writes a receipt. If a command fails on Windows,
please open an issue with the full error message.

## What works where

| Part | macOS | Windows | Notes |
| --- | --- | --- | --- |
| Browser studio | Yes | Yes | A static page; nothing to install. HEVC caveat below |
| `doctor`, `render`, `preview`, `proxy` commands | Yes | Yes | Python 3.12 or newer and FFmpeg (`ffmpeg`, `ffprobe`) on `PATH` |
| Folder import (`tools.media.import_folder`) | Yes | Yes | Copies clips by default on Windows (symlinks need Developer Mode) |
| Photos export (`tools.media.export_photos_album`) | Yes | No | Drives Photos.app through `osascript`, which exists only on macOS |
| Live Photos tagging, clip index, play states | Yes | Only with an export folder | These read the `originals/<id>/.done` receipts that Photos export writes |

**HEVC on Windows.** iPhones record HEVC (H.265) by default. Many Windows
browsers cannot decode it unless the HEVC Video Extensions from the Microsoft
Store are installed, and Firefox cannot decode it at all. The studio then names
the file and its codec in its refusal message. Either set the iPhone camera to
**Most Compatible** (H.264) before recording, or make H.264 proxies first with
`independent-loop-compositor proxy` (see [Proxy clips](PROXY_CLIPS.md)). Proxies
play in every browser.

**Replacing a browser preview on Windows.** `preview` publishes a new preview
by swapping directories atomically, and Windows has no atomic directory swap.
The first build into a new `--output` folder works. Rebuilding into an existing
preview folder stops with "atomic preview directory exchange unavailable".
Delete the old folder or choose a new one.

## Install FFmpeg

macOS, with [Homebrew](https://brew.sh):

```bash
brew install ffmpeg
```

Windows, with winget (included in Windows 10 and 11), in PowerShell:

```powershell
winget install Gyan.FFmpeg
```

Close and reopen PowerShell so the new `PATH` takes effect, then check that both
tools are found:

```powershell
ffmpeg -version
ffprobe -version
```

The tools find FFmpeg on `PATH` with `shutil.which`, which also finds
`ffmpeg.exe`. You do not need to set a path to FFmpeg anywhere.

## Run the tools from PowerShell

Install Python 3.12 or newer from python.org. Its `py` launcher picks the
version. From the repository root:

```powershell
py -3 -m pip install -e ".[verification]"
py -3 -m independent_loop_compositor doctor
```

After the install, `independent-loop-compositor doctor` works as well. To run
modules from a checkout without installing, set `PYTHONPATH` for the session.
PowerShell separates entries with `;`:

```powershell
$env:PYTHONPATH = "$PWD;$PWD\src"
py -3 -m independent_loop_compositor render --help
py -3 -m independent_loop_compositor preview --help
py -3 -m tools.media.import_folder --help
```

The macOS and Linux equivalent is:

```bash
PYTHONPATH=.:src python3 -m independent_loop_compositor render --help
```

Paths may use `\` or `/` on Windows, with an upper- or lower-case drive letter.
Paths the tools write into project files and site pages always use `/`, so a
project made on one system also opens on the other. Folder import keeps the base
project's `@samples/...` style references as written instead of expanding them to
this computer's folders. It records clips relative to the project file, and the
source folder as `C:/Users/...`. A clip on another drive than the project, which
has no relative path on Windows, is recorded as an absolute path with `/`.

When FFmpeg is missing, Windows reports only "The system cannot find the file
specified". The command then names the missing tool (`ffmpeg` or `ffprobe`) and
points at `doctor`, as it does on macOS and Linux.

## Bring clips from a phone to a folder on Windows

Photos export needs macOS. On Windows, put the clips in an ordinary folder
first, then point the tools at that folder.

- **Copy from the phone.** Connect the iPhone or Android phone with a cable and
  unlock it. On an iPhone, tap **Trust**. Then either open it in File Explorer
  (`This PC`, then the phone, then `Internal Storage\DCIM`) and copy the video
  files, or use **Import from a connected device** in the Windows Photos app. A
  Live Photo usually arrives as a still image plus a `.MOV` file with the same
  name; the `.MOV` is the clip.
- **Download from iCloud Photos.** Sign in at icloud.com, open **Photos**,
  select the clips, and choose **Download**. The browser saves them to your
  Downloads folder, or as a `.zip` file to extract when you pick several.
  iCloud for Windows can also sync the library to a local folder.

Then make proxies and stage them, for example:

```powershell
py -3 -m independent_loop_compositor proxy "$HOME\Videos\phone-clips" --out "$HOME\Videos\proxies"
py -3 -m tools.media.import_folder "$HOME\Videos\proxies"
```

You can also drop the proxies straight into the browser studio.

## Photos export on a Mac

`python3 -m tools.media.export_photos_album --root /path/to/live-photos` exports
an album's Live Photo originals and writes the receipts that tagging and play
states read. On any other system it exits with one sentence saying that Photos
export needs macOS. It never starts a partial export there.

## Checks on every system

From the repository root, after installing with the `verification` extra:

```powershell
py -3 -m playwright install chromium
py -3 -m pytest -q tests/test_cross_platform_playback.py tests/test_cross_platform_paths.py tests/test_platform_portability.py
```

On macOS and Linux, run the same with `python3`. The checks need FFmpeg and
ffprobe on `PATH` and Playwright's Chromium (or an installed Chrome or Chromium).
A missing tool fails the run; nothing is skipped.

The Studio check stages the Studio into a temporary folder and serves it from
`127.0.0.1`. It makes its clips with FFmpeg at test time, with all metadata
removed: no location, no creation time, no device. It also checks that the clips
carry none. No personal clip is read and nothing is uploaded.

### Windows job

This GitHub Actions job runs the checks on a Windows runner. It is also available
as the workflow `.github/workflows/windows.yml`, with a reference copy at
`docs/ci/windows-ci.yml`. The job below is checked against the job in the
reference copy, so the two cannot drift:

```yaml
  windows-playback:
    runs-on: windows-2025
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4
      - uses: actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065 # v5
        with:
          python-version: '3.12'
      - name: Install FFmpeg
        shell: pwsh
        run: |
          choco install ffmpeg --no-progress -y
          ffmpeg -version
          ffprobe -version
      - name: Install Python dependencies and Chromium
        shell: pwsh
        run: |
          python -m pip install --upgrade pip
          python -m pip install -e ".[verification]"
          python -m playwright install chromium
      - name: Cross-platform playback and path checks
        shell: pwsh
        env:
          PYTHONUTF8: '1'
        run: python -m pytest -q tests/test_cross_platform_playback.py tests/test_cross_platform_paths.py tests/test_platform_portability.py
```

GitHub's Windows runners include winget only on some images, so the job installs
FFmpeg with Chocolatey, which every image has. On GitHub's Windows images the
checkout is usually under `D:\a\` and temporary folders under `C:\Users\`, so
the path checks there also cover a project and its clips on different drives. The
same three files run on macOS by adding the last step to the existing `macOS
WebKit playback` job, with `python3` in place of `python`.

The native Swift test suite has its own complete, checked workflow at
`docs/ci/mac-swift-ci.yml`. Copy it to `.github/workflows/mac-swift-ci.yml` to
run `cd tools/mac-app && swift run --build-system native simv-tests` on macOS.

## Run the checks on a Windows PC with one command

The launch checklist asks for the three checks to run once on a real Windows PC.
`tools.verification.windows_check` does that in one command and writes a receipt
that anyone can verify later. It runs in PowerShell or cmd; it needs no other
shell.

On a fresh Windows 10 or 11 PC:

1. Install Python 3.12 or newer from [python.org](https://www.python.org/downloads/).
   The installer adds the `py` launcher used below.
2. In PowerShell, install Git and FFmpeg, then close and reopen PowerShell so the
   new `PATH` takes effect:

   ```powershell
   winget install Git.Git
   winget install Gyan.FFmpeg
   ```

3. Clone the repository, install it with its checks, and run the command:

   ```powershell
   git clone https://github.com/4444J99/tool-video-loop-compositor.git
   cd tool-video-loop-compositor
   py -3 -m pip install -e ".[verification]"
   py -3 -m playwright install chromium
   py -3 -m tools.verification.windows_check
   py -3 -m tools.verification.windows_check --verify-receipt var\proofs\windows-check\receipt.json
   ```

The command first checks the prerequisites and prints one line for each: Python,
Git and an unchanged checkout, FFmpeg and ffprobe (through `doctor`), pytest, and
a Chromium that Playwright can launch. A missing one is named with what to run,
and nothing else happens. Then it runs the three checks, prints one line per
check with its duration, and writes `var\proofs\windows-check\receipt.json`. The
output of each check is kept beside it in `logs\`.

The receipt records the commit, the Windows version, the Python, FFmpeg,
ffprobe, Playwright, pytest and browser versions, and each check's result. A
SHA-256 digest covers all of that; durations are kept in a separate `timings`
block that the digest does not cover, so the same PC and commit give the same
digest. The receipt holds no user name, computer name or home folder: the command
refuses to write one that would.

`--verify-receipt` recomputes the digest and confirms that the commit exists in
the repository, that the checks ran on an unchanged checkout, and that every
check passed. It prints one line and exits with status 0 only if all of that
holds.

**Where the receipt goes.** `var\` is never committed, so attach
`receipt.json` to a comment on
[#167](https://github.com/4444J99/tool-video-loop-compositor/issues/167), the
issue that asked for Windows. The launch checklist cites that comment once the
receipt verifies; anyone can download it into a checkout and run
`--verify-receipt` on it.
