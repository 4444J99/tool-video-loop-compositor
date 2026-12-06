#!/usr/bin/env python3
"""Make a setuptools sdist's timestamps deterministic (shared release-build step).

Setuptools copies its transient staging directory's fractional mtime into the
sdist root entry (and the gzip header) even when SOURCE_DATE_EPOCH is set, so a
raw sdist differs from build to build.  Every release build that ships an sdist
runs this step, and the reproducibility check compares the files this step
produced, unchanged.  Only timestamps are rewritten (tar mtime, pax
mtime/atime/ctime headers, gzip header); names, order, modes, ownership, link
targets and file bytes are preserved.
"""
from __future__ import annotations

import argparse
import gzip
import io
from pathlib import Path
import tarfile

BUILD_EPOCH = 946684800  # 2000-01-01 00:00:00 UTC


def stamp_sdist(path: Path, epoch: int = BUILD_EPOCH) -> None:
    entries = []
    with tarfile.open(path, "r:gz") as archive:
        for info in archive.getmembers():
            body = archive.extractfile(info) if info.isfile() else None
            entries.append((info, body.read() if body else None))
    with path.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=epoch) as compressed:
        with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive:
            for info, body in entries:
                info.mtime = epoch
                for field in ("mtime", "atime", "ctime"):
                    info.pax_headers.pop(field, None)
                archive.addfile(info, io.BytesIO(body) if body is not None else None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sdist", nargs="+", type=Path)
    parser.add_argument("--epoch", type=int, default=BUILD_EPOCH)
    args = parser.parse_args(argv)
    for path in args.sdist:
        stamp_sdist(path, args.epoch)
        print(f"stamped {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
