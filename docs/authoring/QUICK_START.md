# Quick start

See [Command-line troubleshooting](TROUBLESHOOTING.md) for every doctor and media-tool message and its exact fix.

This page takes a new person from nothing to their own videos playing in the
Studio in about ten minutes, on a Mac or a Windows PC. It then introduces the
play modes and session playlists, which need a prepared library folder.

Every command in a code block on this page is run, as written, by
`tests/test_quick_start.py`, which CI runs on each pull request. The test reads
the commands from this file, so the page cannot drift from what works.
Temporary folders stand in for yours, and a local copy of the repository stands
in for the GitHub address. CI runs on Linux, where the test runs the macOS block
and checks that the PowerShell block is its Windows spelling; on Windows the
test runs the PowerShell block instead.

The commands are the same in macOS Terminal and Windows PowerShell, with two
exceptions shown as separate blocks: starting Python before the environment
exists, and activating the environment.

## 1. Install (about five minutes)

You need three things. The installer commands below are the only commands on
this page that the test does not run, because they install software on your
computer.

- **Python 3.12 or newer.** On Windows, install it from python.org and use the
  `py` launcher it adds. On macOS, install it from python.org or with
  `brew install python@3.12`.
- **Git.** On Windows, `winget install Git.Git`. On macOS, Git comes with the
  Xcode command line tools (`xcode-select --install`).
- **FFmpeg**, for `ffmpeg` and `ffprobe`. On Windows,
  `winget install Gyan.FFmpeg`. On macOS, `brew install ffmpeg`. See
  [Windows and macOS](WINDOWS_AND_MAC.md#install-ffmpeg) for details.

Close and reopen the terminal after installing, so that the new programs are on
`PATH`. Then get the code:

```bash
git clone https://github.com/4444J99/tool-video-loop-compositor.git
cd tool-video-loop-compositor
```

Create a private Python environment inside the checkout. On macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

On Windows, in PowerShell:

```powershell
py -3 -m venv .venv
.venv\Scripts\Activate.ps1
```

From here on, `python` means the environment's Python on both systems. Install
the tools and check the computer:

```bash
python -m pip install -e .
python -m independent_loop_compositor doctor
```

`doctor` prints one line per check and ends with `all required checks passed`.
A `FAIL` line names the problem and the fix. The `shared engine` line is
optional information, not a failure.

## 2. Make your clips playable (about two minutes)

Put the videos you want to play in one folder. Copy the folder into the
checkout and name it `your clips`, or replace `your clips` below with the full
path to your folder, in double quotes. Phone clips from an iPhone or Android
phone work, and so do Live Photo `.MOV` files.

```bash
python -m independent_loop_compositor proxy "your clips" --out var/work/proxies
```

This writes one small H.264 copy of each clip to `var/work/proxies`, prints one
line per clip, and leaves your originals untouched. Proxies play smoothly in
every browser, including on Windows, where many browsers cannot decode iPhone
HEVC video. Everything under `var/` stays out of Git. See
[Proxy clips](PROXY_CLIPS.md) for the settings.

## 3. Play them in the Studio (about one minute)

Stage the Studio, which is a static web page, and serve it from your own
computer:

```bash
python -m simvltanea.browser.browser_studio --output var/work/studio
python -m http.server 8000 --bind 127.0.0.1 --directory var/work/studio
```

The second command keeps running. Leave it open and visit
<http://127.0.0.1:8000/watch.html> in Chrome, Edge, Safari or Firefox. The
page is already playing its own generative loops. Click the camera icon with
a plus at the bottom, labelled **Add your own videos**, and choose the files in
`var/work/proxies`, or drag them onto the page. Your clips replace the built-in loops: up to twelve play at once,
each in its own panel and on its own clock. Click once to turn the sound on.

Your videos never leave the computer. The page reads them in the browser and
uploads nothing. Press Ctrl+C in the terminal to stop the server.

The public Studio needs none of these steps. Its folder icon, **Your library**,
plays a whole folder of your clips with thumbnails and durations, read only in
the browser. See [Your own library](BROWSER_STUDIO.md#your-own-library).

To point the Studio at a whole library, with clips fetched only as panels need
them, see [Your own library](OWN_LIBRARY.md).

## Keyboard controls

Press **?** in the Studio to see this list. The test compares this table with
the list the Studio shows.

| Keys | What they do |
| --- | --- |
| Space | Play or pause |
| R | Shuffle |
| ↑ ↓ ← → or + − | More or fewer panels |
| L | Next layout (strips, authored) |
| B | Boomerang or forward loops, when offered |
| H | Hold changes or let it evolve |
| E | Filters on or off |
| T | Filter settings |
| G | Clocking: rates and phases of the panels |
| D | Show or hide where each loop is in its cycle |
| 1–9, 0 | Choose panel 1 to 10 |
| [ ] | Previous or next panel |
| N or . | Next clip in the chosen panel |
| P or , | Previous clip in the chosen panel |
| X | Mute or unmute the chosen panel |
| J K | Chosen panel quieter or louder |
| M | All sound on or off |
| O | Your library: play a folder of your own clips |
| S | Save, open or share this composition |
| V | Export this composition as a video with sound |
| F | Full screen |
| C | Calm mode on or off |
| ? | Show or hide these keys |
| Esc | Close this list |

[Browser studio](BROWSER_STUDIO.md#controls) describes each control in full.

## Play modes

The Studio rolls its compositions by chance. The `play_state` command chooses
clips by rule instead: a **play mode** decides which clip each loop shows and
when it changes, and writes the result as a composition state. Run it from the
checkout:

```bash
python -m tools.media.play_state --list-modes
```

The command reads a **library folder**: the folder that
[Photos export and tagging](LIVE_PHOTOS_EDITION.md#exporting-the-album-originals)
write on a Mac, with each clip's export receipt in `originals/` and its tag
record in `analysis/tags/`. Tagging is what lets a mode compare clips and keep
unsafe or private clips out. It sends material to a model service, so read
[what the tagger uploads](LIVE_PHOTOS_EDITION.md#what-the-tagger-uploads)
before you run it. Making that
folder takes longer than ten minutes, and Photos export runs only on macOS. On
Windows, copy a library folder made on a Mac. The Studio steps above need no
library folder.

These are the built-in modes. Each runs the same engine with different
settings, and the test checks that this list names every mode the command knows.

**random.** Each change picks uniformly among the clips not on screen. A clip
never follows itself, and a recently shown clip waits out a cooldown.

**chronological.** Clips play in order of capture time, oldest first. The loops
start evenly spaced along the timeline and wrap at the end.

**reverse_chronological.** The same timeline, newest first.

**oldest_meets_newest.** Loops alternate between the oldest and the newest end of
the library and walk toward each other. They meet in the middle and bounce back
out.

**newest_meets_oldest.** The same walk, with the first loop starting at the newest
end. With an odd number of loops, that end gets the extra loop.

**drift.** Mild gravity: clips related to what is already on screen are slightly
more likely, about 1.3 times uniform with five loops.

**sticky.** Gravity: related clips tend to appear together, about 2.5 times
uniform with five loops. Its values are the starting point of every setting.

**magnetic.** Strong gravity: tight clusters of related clips, about 4.8 times
uniform with five loops.

**opposites.** Repulsion: clips unlike what is on screen are favoured. It tilts
the odds toward unlike clips; it does not pick the least related one.

**calm_to_intense.** Clips are ordered by measured motion, and the field moves from
calm to intense and back, with mild gravity among the next five clips in that
order.

**dark_to_light.** Clips are ordered by brightness, dark to light, with the loops
side by side along that order and the same mild gravity over five clips.

**rainbow.** Clips are ordered by hue around the colour wheel, with the loops side
by side, wrapping round the wheel.

**city_vs_nature.** Clips that match in colour and tone are favoured, but an urban
clip is set beside a nature clip.

**near_vs_far.** Close-ups are set beside wide shots. Nothing else is weighed.

**round_clips.** A round, as in music: the first loop walks the timeline and each
later loop plays the same clips three beats (six seconds) behind the one before.
Nothing in it is random, so every seed gives the same clips.

**round_tags.** A round of shot sizes: every loop follows the same sequence of
shot sizes, each on different clips of that size.

**polyrhythm.** Locked clocks: the loops play at 1, 3/2 and 2 times the master
speed in turn and start evenly spaced through a four-second cycle, so the whole
field comes back to where it started every eight seconds. Clips are chosen as in
sticky.

**phasing.** Drifting clocks: every loop starts in unison at the master speed,
but each is detuned by a small seeded amount, so the loops slide slowly out of
step with one another. Clips are chosen as in sticky.

Every setting of every mode can be changed with `--set`, and you can save your
own modes in a file. See [Play modes](../architecture/PLAY_MODES.md).

## Save and reopen a session

A session playlist records what one run showed: the mode, the seed, the
settings and every clip by its id, in order. Reopening it on the same library
plays the same clips at the same moments. Here the library folder is
`var/work/live-photos`, inside the checkout where Git ignores it. Put yours
there, or replace that path with your folder's path:

```bash
python -m tools.media.play_state --root var/work/live-photos --mode drift --n 4 --duration 120 --seed 7 --out var/work/live-photos/play-state.json --save-session var/work/live-photos/evening.session.json
python -m tools.media.play_state --root var/work/live-photos --open-session var/work/live-photos/evening.session.json --out var/work/live-photos/reopened.json
```

The first command writes the state, its `.play.json` record and the session.
The second plays the session again and writes a state with the same bytes as
the first. On a library that lacks some of the session's clips, it skips them
and names them. The files hold library ids, so keep them private and out of
synced folders. [Session playlists](SESSION_PLAYLISTS.md) covers the file and
the reopen rules.

## Common failures

| What you see | Why | Fix |
| --- | --- | --- |
| `doctor` prints `FAIL  ffmpeg` or `FAIL  ffprobe` with `not found on PATH` | FFmpeg is not installed, or the terminal was opened before it was | Install FFmpeg, then close and reopen the terminal |
| `doctor` prints `FAIL  python >= 3.12` | The environment was made with an older Python | Delete `.venv` and make it again with `python3.12 -m venv .venv` on macOS or `py -3.12 -m venv .venv` on Windows |
| `python3` or `python` opens the Microsoft Store, or is not found, on Windows | The Store's placeholder answers before python.org's Python | Use `py -3` to make the environment; after activation `python` works |
| PowerShell says running scripts is disabled when activating | Windows blocks local scripts by default | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, then activate again |
| `pip` says `externally-managed-environment` | The environment is not active, so pip reached the system Python | Activate `.venv` first |
| `No module named 'tools'` | The command ran outside the checkout | `cd` into `tool-video-loop-compositor` and activate `.venv` |
| `http.server` stops with an error saying the address is already in use | Another program is using port 8000 | Use another port, such as `8001`, in the command and in the address |
| Nothing plays when `watch.html` is opened by double-clicking it | The Studio must be served over `http://`, not opened as a file | Run the `http.server` command and use the `127.0.0.1` address |
| The Studio refuses a clip and names its codec | The browser cannot decode it, often iPhone HEVC on Windows | Add the proxies from `var/work/proxies` instead of the originals |
| `proxy` says a file `already exists in --out` | The proxy was made on an earlier run | Nothing to do, or add `--force` to make it again |
| `play_state` says `--out must stay under var/work/ or be outside every Git working tree.` | The output path is inside the checkout | Write under `var/work/`, as above, or outside every Git checkout |
| `play_state` says `--root has no analysis/tags directory.` | The folder is not a tagged library folder | Point `--root` at the folder Photos export and tagging made |
| `play_state` refuses `--n 8` with `play: authored layouts exist for N = 2..7` | Authored layouts exist for 2 to 7 loops | Add `--layout-preset strips` for up to 12 loops |
