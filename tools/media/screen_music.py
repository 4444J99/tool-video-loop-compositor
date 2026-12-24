#!/usr/bin/env python3
"""Write the music and speech verdict file that ``build_space.py --music`` requires, ENTIRELY LOCALLY (Apple SoundAnalysis).

Only clips that already pass every other screen are classified. For each, the file holds the number of one-second
windows analysed (``windows``), how many had music, singing or an instrument (``music``) or speech (``speech``) as the top label,
the highest speech confidence in any window (``max_speech``), the count of every top label (``tops``), and the highest
confidence each label reached in any window (``peaks``). The builder decides from ``tops`` and ``peaks``.
A clip the classifier could not read gets no entry, which the builder treats as held. Faint or unusual music and
voices can still be missed: listen before showing anyone.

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

def verdict(entry: dict) -> dict:
    """The stored counts and speech confidence for one parsed classifier line."""
    return {"windows": entry["windows"], "speech": entry["speech_top"], "max_speech": entry["max_speech"],
            "tops": entry["tops"], "peaks": entry["peaks"],
            "music": sum(count for label, count in entry["tops"].items() if label in build_space.MUSIC_LABELS)}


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
    parser.add_argument("--gap-minutes", type=build_space.gap_length, default=60)
    args = parser.parse_args(argv)
    root = resolve_private_root(args.root)
    out = resolve_private_root(args.out)
    if is_within(out, root) or out.exists():
        raise SystemExit("--out must be a new file outside the private root")
    held = build_space.read_holds(args.exclude)
    options = demo.build_parser().parse_args(["--root", str(root), "--out", str(out)])
    originals, sessions, _, _, _ = build_space.eligible_sessions(root, held, options, args.gap_minutes)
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
