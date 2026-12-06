#!/usr/bin/env python3
"""Build release archives twice and prove that their bytes are reproducible.

The fixed build epoch is 2000-01-01 00:00:00 UTC (946684800).  Builds run from
two ``git archive`` exports under the operating system temporary directory;
they use no network and leave no duplicate release trees in the checkout.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import zipfile

from tools.paths import REPO_ROOT
from tools.publishing.deterministic_sdist import BUILD_EPOCH, stamp_sdist

SCHEMA = "simvltanea.reproducible-release/1"


class ReproducibilityError(Exception):
    """Two release builds differ."""


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def archive_members(path: Path) -> list[dict[str, object]]:
    """Return ordered member content and metadata without normalizing differences."""
    members: list[dict[str, object]] = []
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                members.append({"name": info.filename, "content_sha256": hashlib.sha256(archive.read(info)).hexdigest(),
                                "size": info.file_size, "date_time": list(info.date_time),
                                "compress_type": info.compress_type, "create_system": info.create_system,
                                "external_attr": info.external_attr, "flag_bits": info.flag_bits,
                                "extra": info.extra.hex(), "comment": info.comment.hex()})
        return members
    try:
        with tarfile.open(path, "r:*") as archive:
            for info in archive.getmembers():
                body = archive.extractfile(info) if info.isfile() else None
                members.append({"name": info.name, "content_sha256": hashlib.sha256(body.read() if body else b"").hexdigest(),
                                "size": info.size, "mtime": info.mtime, "mode": info.mode, "uid": info.uid,
                                "gid": info.gid, "uname": info.uname, "gname": info.gname,
                                "type": info.type.decode("latin1"), "linkname": info.linkname,
                                "pax_headers": info.pax_headers})
        return members
    except tarfile.TarError as error:
        raise ReproducibilityError(f"unsupported archive: {path.name}") from error


def compare_archives(first: Path, second: Path) -> None:
    """Compare outer bytes, ordered members, metadata, and member contents."""
    if digest(first) == digest(second):
        return
    left, right = archive_members(first), archive_members(second)
    for index in range(max(len(left), len(right))):
        if index >= len(left) or index >= len(right):
            raise ReproducibilityError(f"member count differs: {len(left)} != {len(right)}")
        if left[index]["name"] != right[index]["name"]:
            raise ReproducibilityError(
                f"first differing member at index {index}: order/name {left[index]['name']!r} != {right[index]['name']!r}")
        for field in left[index]:
            if left[index][field] != right[index].get(field):
                raise ReproducibilityError(
                    f"first differing member {left[index]['name']!r}: metadata field {field}: "
                    f"{left[index][field]!r} != {right[index].get(field)!r}")
    raise ReproducibilityError("archive container bytes differ after identical canonical members")


def verify_shipped_sdist(reproducible_sdist: Path, shipped_sdist: Path) -> None:
    """Prove an already-built sdist is byte-identical to the reproducible sdist."""
    if not shipped_sdist.is_file():
        raise ReproducibilityError(f"shipped sdist not found: {shipped_sdist}")
    try:
        compare_archives(reproducible_sdist, shipped_sdist)
    except ReproducibilityError as error:
        raise ReproducibilityError(
            f"shipped sdist {shipped_sdist.name} differs from reproducible build: {error}"
        ) from error


def _export(root: Path, destination: Path) -> str:
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True).stdout.strip()
    data = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=root, check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(destination, filter="data")
    return head


def _build(source: Path, output: Path, head: str) -> dict[str, Path]:
    env = os.environ.copy()
    env.update(SOURCE_DATE_EPOCH=str(BUILD_EPOCH), PYTHONHASHSEED="0", GITHUB_SHA=head,
               PYTHONPATH=os.pathsep.join((str(source), str(source / "src"))))
    dist = output / "dist"
    # git-archive extraction deliberately does not preserve checkout mtimes.  Set
    # every input to the documented epoch, and build the sdist before setuptools
    # creates its in-tree ``build/`` directory (whose parent mtime enters the tar).
    for path in sorted(source.rglob("*"), reverse=True) + [source]:
        os.utime(path, (BUILD_EPOCH, BUILD_EPOCH), follow_symlinks=False)
    for kind in ("--sdist", "--wheel"):
        subprocess.run([sys.executable, "-m", "build", "--no-isolation", kind, "--outdir", str(dist)],
                       cwd=source, env=env, check=True, stdout=subprocess.DEVNULL)
    # Same shared release step the pipeline runs on its sdist; compared unchanged below.
    stamp_sdist(next(dist.glob("*.tar.gz")), BUILD_EPOCH)
    script = r'''
from pathlib import Path
from tools.verification.verify_studio_accessibility import write_fixture_library
from tools.publishing.build_studio_site import build_studio_site
from tools.publishing.package_deployment import build_archive
root, out, commit = Path(__import__('sys').argv[1]), Path(__import__('sys').argv[2]), __import__('sys').argv[3]
write_fixture_library(root / 'library')
build_studio_site(root / 'site', library=root / 'library', commit=commit)
names = [p.relative_to(root / 'site').as_posix() for p in (root / 'site').rglob('*') if p.is_file()]
build_archive(root / 'site', names, out / 'public-site.zip')
'''
    subprocess.run([sys.executable, "-c", script, str(output), str(dist), head], cwd=source, env=env, check=True)
    wheels, sdists = list(dist.glob("*.whl")), list(dist.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise ReproducibilityError("a build must produce exactly one wheel and one sdist")
    return {"wheel": wheels[0], "sdist": sdists[0], "public_site": dist / "public-site.zip"}


def verify(root: Path = REPO_ROOT, *, shipped_sdist: Path | None = None) -> dict[str, object]:
    if shipped_sdist is not None:
        shipped_sdist = Path(shipped_sdist)
        if not shipped_sdist.is_file():
            raise ReproducibilityError(f"shipped sdist not found: {shipped_sdist}")
    with tempfile.TemporaryDirectory(prefix="reproducible-release-") as temporary:
        base = Path(temporary)
        products = []
        heads = []
        for number in (1, 2):
            source, output = base / f"source-{number}", base / f"output-{number}"
            source.mkdir(); output.mkdir()
            heads.append(_export(root, source))
            products.append(_build(source, output, heads[-1]))
        if heads[0] != heads[1]:
            raise ReproducibilityError("HEAD changed between builds")
        hashes = {}
        for kind in ("wheel", "sdist", "public_site"):
            compare_archives(products[0][kind], products[1][kind])
            hashes[kind] = digest(products[0][kind])
        if shipped_sdist is not None:
            verify_shipped_sdist(products[0]["sdist"], shipped_sdist)
        return {"schema": SCHEMA, "head": heads[0], "source_date_epoch": BUILD_EPOCH, "sha256": hashes}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--receipt", type=Path, help="Also write the compact JSON receipt outside the checkout.")
    parser.add_argument(
        "--check-sdist",
        type=Path,
        help="Also verify that this built sdist is byte-identical to the reproducible sdist.",
    )
    args = parser.parse_args(argv)
    try:
        receipt = verify(shipped_sdist=args.check_sdist)
        text = json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n"
        if args.receipt:
            try:
                args.receipt.resolve().relative_to(REPO_ROOT.resolve())
            except ValueError:
                args.receipt.parent.mkdir(parents=True, exist_ok=True)
                args.receipt.write_text(text, encoding="utf-8")
            else:
                raise ReproducibilityError("receipt must stay outside the checkout")
        print(text, end="")
        return 0
    except (OSError, subprocess.SubprocessError, ReproducibilityError) as error:
        print(f"reproducible release failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
