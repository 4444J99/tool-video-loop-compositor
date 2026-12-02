"""``independent-loop-compositor composition check FILE...``: check composition files as the Studio opens them.

Each file is read the way the Studio's **Open file** reads it (docs/COMPOSITION_FORMAT.md): over 64 KiB is
refused unread, the rest is decoded as UTF-8 and checked by the composition reader
(``simvltanea.authoring.composition_file``), which agrees with the Studio's reader field for field.

For each file the command prints ``ok NAME`` on standard output, or one line ``NAME: This composition cannot
be opened: REASON.`` on standard error with the Studio's own reason. ``--json`` prints each accepted file's
normalised record instead, one JSON object per line, written as ``JSON.stringify`` writes it. The exit status
is 0 when every file opens, 1 when any is refused and 2 for a usage error.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROGRAM = "independent-loop-compositor composition"
ACTIONS = {"check": "check composition files: print ok NAME, or the reason the Studio would refuse each one"}
EPILOG = (
    "actions:\n"
    + "\n".join(f"  {name:<8}{summary}" for name, summary in ACTIONS.items())
    + "\n\nexit status: 0 every file opens, 1 a file is refused, 2 usage error.\n\n"
    "example:\n"
    "  independent-loop-compositor composition check examples/starting-points/*.simvltanea.json\n"
    "  independent-loop-compositor composition check --json night-window.simvltanea.json\n"
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROGRAM,
        description="Check SIMVLTANEA composition files (simvltanea.composition/N) as the Studio opens them.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("action", choices=tuple(ACTIONS), metavar="ACTION", help="one of: " + ", ".join(ACTIONS))
    parser.add_argument("files", nargs="+", type=Path, metavar="FILE", help="composition files to check")
    parser.add_argument("--json", action="store_true",
                        help="print each accepted file's normalised record as one line of JSON instead of ok NAME")
    return parser


def check_file(path: Path) -> dict:
    """The normalised record of one file, or :class:`CompositionFileError` with the Studio's message."""
    from simvltanea.authoring import CompositionFileError, read_composition_bytes
    try:
        from simvltanea.authoring.composition_file import COMPOSITION_FILE_MAX_UNITS
        with path.open('rb') as source:
            data = source.read(COMPOSITION_FILE_MAX_UNITS + 1)
    except OSError:
        raise CompositionFileError("it is not text") from None
    return read_composition_bytes(data)


def _print(text: str, stream, *, json_output: bool = False) -> None:
    """One line, with any character the stream cannot encode (a lone surrogate, or non-ASCII on a legacy
    Windows console) written as a backslash escape instead of failing."""
    encoding = getattr(stream, "encoding", None) or "utf-8"
    errors = "backslashreplace"
    if json_output:
        # Re-serializing with ensure_ascii is the only portable way to keep a
        # JSON line valid on an ASCII/legacy console (including surrogate pairs).
        text = json.dumps(json.loads(text), ensure_ascii=True, separators=(',', ':'))
        errors = "strict"
    print(text.encode(encoding, errors).decode(encoding), file=stream, flush=True)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from simvltanea.authoring import CompositionFileError, json_stringify
    refused = 0
    for path in args.files:
        try:
            record = check_file(path)
        except CompositionFileError as error:
            refused += 1
            _print(f"{path}: {error}", sys.stderr)
            continue
        _print(json_stringify(record) if args.json else f"ok {path}", sys.stdout, json_output=args.json)
    return 1 if refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
