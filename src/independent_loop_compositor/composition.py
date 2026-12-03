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
    from simvltanea.authoring import COMPOSITION_FILE_MAX_UNITS, CompositionFileError, read_composition_bytes
    try:
        # Read at most the ceiling and one byte: an oversized file is refused without being read whole.
        with path.open('rb') as source:
            data = source.read(COMPOSITION_FILE_MAX_UNITS + 1)
    except OSError:
        raise CompositionFileError("it is not text") from None
    return read_composition_bytes(data)


def _json_escape(text: str, encoding: str) -> str:
    """A JSON line with each character the stream cannot encode written as JSON's own ``\\uXXXX`` escape (a
    character beyond the BMP as its surrogate pair). Outside strings a JSON line is ASCII, so only string
    contents change, and they read back the same; every character the stream can encode is left as it is."""
    out = []
    for char in text:
        try:
            char.encode(encoding)
        except UnicodeEncodeError:
            code = ord(char)
            if code > 0xFFFF:
                code -= 0x10000
                out.append("\\u%04x\\u%04x" % (0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)))
            else:
                out.append("\\u%04x" % code)
        else:
            out.append(char)
    return "".join(out)


def _print(text: str, stream, *, json_output: bool = False) -> None:
    """One line, with any character the stream cannot encode (a lone surrogate, or non-ASCII on a legacy
    Windows console) written as an escape instead of failing: a JSON escape in a JSON line, so the line stays
    JSON, else a backslash escape. A line the stream can encode is written exactly as it is."""
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        text.encode(encoding)
    except UnicodeEncodeError:
        text = _json_escape(text, encoding) if json_output else text.encode(encoding, "backslashreplace").decode(encoding)
    print(text, file=stream, flush=True)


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
