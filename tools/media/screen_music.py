#!/usr/bin/env python3
"""Write the music and speech verdict file that ``build_space.py --music`` requires, ENTIRELY LOCALLY (Apple SoundAnalysis).

Only clips that already pass every other screen are classified. For each, the file holds the number of one-second
windows analysed (``windows``), how many had music, singing or an instrument (``music``) or speech (``speech``) as the top label,
the highest speech confidence in any window (``max_speech``), and the count of every top label (``tops``).
A clip the classifier could not read gets no entry, which the builder treats as held. The classifier reports only
the strongest label per window, so music under a louder sound can be missed: listen before showing anyone.

The file names private clips: keep it outside any commit. Needs macOS with ``swiftc`` and ffmpeg.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import tempfile

from tools.media import build_public_demo as demo
from tools.media import build_space
from tools.media.private_root import is_within, resolve_private_root
from tools.publishing import sound_classify

# Names from the classifier's own list (version 1). An instrument as the strongest sound counts as music.
INSTRUMENT_LABELS = frozenset("""
plucked_string_instrument guitar electric_guitar bass_guitar acoustic_guitar steel_guitar_slide_guitar
guitar_tapping guitar_strum banjo sitar mandolin zither ukulele keyboard_musical piano electric_piano organ
electronic_organ hammond_organ synthesizer harpsichord percussion drum_kit drum snare_drum bass_drum timpani tabla
cymbal hi_hat tambourine rattle_instrument gong mallet_percussion marimba_xylophone glockenspiel vibraphone steelpan
orchestra brass_instrument french_horn trumpet trombone bowed_string_instrument violin_fiddle cello double_bass
wind_instrument flute saxophone clarinet oboe bassoon harp harmonica accordion bagpipes didgeridoo shofar theremin
singing_bowl disc_scratching
""".split())
MUSIC_LABELS = INSTRUMENT_LABELS | {"music", "singing", "choir_singing", "rapping", "humming", "whistling", "yodeling"}


def verdict(entry: dict) -> dict:
    """The stored counts and speech confidence for one parsed classifier line."""
    return {"windows": entry["windows"], "speech": entry["speech_top"], "max_speech": entry["max_speech"],
            "tops": entry["tops"],
            "music": sum(count for label, count in entry["tops"].items() if label in MUSIC_LABELS)}


def classify(originals: dict[str, pathlib.Path], workdir: pathlib.Path) -> dict[str, dict]:
    """Verdicts by clip name. Raises rather than returning a partial answer when the classifier cannot run."""
    machine = sound_classify.compile_classifier(workdir)
    if machine is None:
        raise SystemExit("SoundAnalysis is not available here; no verdict file was written")
    wavs = {}
    for index, (name, original) in enumerate(sorted(originals.items())):
        wav = workdir / f"{index:04d}.wav"
        try:
            sound_classify.extract_wav(original, wav)
        except RuntimeError:
            continue  # unreadable sound: no entry, so the builder holds the clip
        wavs[wav.name] = (name, wav)
    if not wavs:
        return {}
    done = subprocess.run([str(machine), *(str(wav) for _, wav in wavs.values())],
                          capture_output=True, text=True, timeout=1800)
    if done.returncode != 0:
        raise SystemExit("the sound classifier failed; no verdict file was written")
    entries = (sound_classify.parse_line(line) for line in done.stdout.splitlines())
    return {wavs[entry["name"]][0]: verdict(entry) for entry in entries if entry and entry["name"] in wavs}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=pathlib.Path, required=True)
    parser.add_argument("--out", type=pathlib.Path, required=True, help="new verdict file, outside the private root")
    parser.add_argument("--exclude", type=pathlib.Path, required=True, help="the same hold file the builder gets")
    parser.add_argument("--gap-minutes", type=float, default=60)
    args = parser.parse_args(argv)
    root = resolve_private_root(args.root)
    out = resolve_private_root(args.out)
    if is_within(out, root) or out.exists():
        raise SystemExit("--out must be a new file outside the private root")
    held = build_space.read_holds(args.exclude)
    options = demo.build_parser().parse_args(["--root", str(root), "--out", str(out)])
    originals, sessions, _, _ = build_space.eligible_sessions(root, held, options, args.gap_minutes)
    wanted = {name: originals[name] for members in sessions for name in members}
    with tempfile.TemporaryDirectory(prefix="screen-music-") as folder:
        verdicts = classify(wanted, pathlib.Path(folder))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(verdicts, indent=1), encoding="utf-8")
    print(json.dumps({"clips_to_screen": len(wanted), "clips_classified": len(verdicts),
                      "sound_clear": sum(map(build_space.sound_clear, verdicts.values())),
                      "speech_top": sum(v["speech"] > 0 for v in verdicts.values())}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
