"""Verify the metadata consumers actually receive in the wheel and sdist."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from email.message import Message
from email.parser import BytesParser
from email.policy import compat32
from pathlib import Path, PurePosixPath
import sys
import tarfile
import zipfile


EXPECTED = {
    "Name": "simvltanea",
    "Version": "0.1.0",
    "Summary": "Independent Loop Compositor: simultaneous audiovisual composition and rendering",
    "License-Expression": "MIT",
    "Requires-Python": ">=3.12",
    "Author": "Anthony James Padavano",
}
EXPECTED_URLS = {
    "Repository": "https://github.com/4444J99/simvltanea",
    "Documentation": "https://github.com/4444J99/simvltanea/blob/main/README.md",
    "Live Site": "https://loop-compositor-studio.pages.dev/",
}
REQUIRED_KEYWORDS = {"audiovisual", "compositor", "video", "video-loops"}
REQUIRED_CLASSIFIERS = {
    "Programming Language :: Python :: 3",
    "Programming Language :: Python :: 3.12",
    "Operating System :: OS Independent",
    "Topic :: Multimedia :: Video",
}


class MetadataError(ValueError):
    """An artifact does not carry the public distribution contract."""


@dataclass(frozen=True)
class Artifact:
    label: str
    metadata: Message
    readme: bytes
    license_file: bytes


def _one(names: list[str], predicate, description: str) -> str:
    matches = [name for name in names if predicate(PurePosixPath(name))]
    if len(matches) != 1:
        raise MetadataError(f"expected one {description}, found {len(matches)}")
    return matches[0]


def read_wheel(path: Path) -> Artifact:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        metadata = _one(
            names,
            lambda p: len(p.parts) == 2 and p.parts[0].endswith(".dist-info") and p.name == "METADATA",
            "wheel METADATA",
        )
        license_name = _one(
            names,
            lambda p: len(p.parts) == 3
            and p.parts[0].endswith(".dist-info")
            and p.parts[1] == "licenses"
            and p.name == "LICENSE",
            "wheel license file",
        )
        raw = archive.read(metadata)
        license_file = archive.read(license_name)
    message = BytesParser(policy=compat32).parsebytes(raw)
    return Artifact("wheel", message, message.get_payload(decode=True) or b"", license_file)


def read_sdist(path: Path) -> Artifact:
    with tarfile.open(path, "r:*") as archive:
        members = [member for member in archive.getmembers() if member.isfile()]
        names = [member.name for member in members]
        pkg_info = _one(names, lambda p: len(p.parts) == 2 and p.name == "PKG-INFO", "sdist PKG-INFO")
        readme = _one(names, lambda p: len(p.parts) == 2 and p.name == "README.md", "sdist README.md")
        license_name = _one(names, lambda p: len(p.parts) == 2 and p.name == "LICENSE", "sdist LICENSE")

        def body(name: str) -> bytes:
            extracted = archive.extractfile(name)
            if extracted is None:
                raise MetadataError(f"could not read {name}")
            return extracted.read()
        message = BytesParser(policy=compat32).parsebytes(body(pkg_info))
        return Artifact("sdist", message, body(readme), body(license_name))


def normalized(message: Message) -> dict[str, object]:
    urls: dict[str, str] = {}
    for value in message.get_all("Project-URL", []):
        if "," not in value:
            raise MetadataError(f"malformed Project-URL: {value!r}")
        label, url = (part.strip() for part in value.split(",", 1))
        if label in urls:
            raise MetadataError(f"duplicate Project-URL label: {label}")
        urls[label] = url
    return {
        **{field: message.get(field) for field in EXPECTED},
        "Project-URL": urls,
        "Keywords": frozenset(
            part.strip() for part in (message.get("Keywords") or "").split(",") if part.strip()
        ),
        "Classifier": frozenset(message.get_all("Classifier", [])),
        "Description-Content-Type": message.get("Description-Content-Type"),
        "License-File": frozenset(message.get_all("License-File", [])),
    }


def verify(wheel: Artifact, sdist: Artifact, version: str | None = None) -> None:
    """Check the pair; ``version`` overrides the checkout's own version for a candidate of another release."""
    wheel_fields, sdist_fields = normalized(wheel.metadata), normalized(sdist.metadata)
    if wheel_fields != sdist_fields:
        differing = sorted(key for key in wheel_fields if wheel_fields[key] != sdist_fields[key])
        raise MetadataError(f"wheel and sdist metadata drift: {', '.join(differing)}")
    for field, expected in EXPECTED.items():
        if field == "Version" and version is not None:
            expected = version
        if wheel_fields[field] != expected:
            raise MetadataError(f"{field} must be {expected!r}, got {wheel_fields[field]!r}")
    if wheel_fields["Project-URL"] != EXPECTED_URLS:
        raise MetadataError("Project-URL must contain the repository, documentation and live-site URLs")
    if wheel_fields["Keywords"] != REQUIRED_KEYWORDS:
        raise MetadataError("Keywords are missing or unexpected")
    if not REQUIRED_CLASSIFIERS <= wheel_fields["Classifier"]:
        raise MetadataError("required classifiers are missing")
    if wheel_fields["Description-Content-Type"] != "text/markdown":
        raise MetadataError("Description-Content-Type must be text/markdown")
    if wheel_fields["License-File"] != {"LICENSE"}:
        raise MetadataError("License-File must name LICENSE")
    if not wheel.readme.startswith(b"# Independent Loop Compositor") or wheel.readme != sdist.readme:
        raise MetadataError("README metadata and the sdist README.md must be identical")
    if wheel.license_file != sdist.license_file or not wheel.license_file.startswith(b"MIT License\n"):
        raise MetadataError("wheel and sdist must contain the identical MIT LICENSE file")


def verify_directory(dist_dir: Path) -> None:
    wheels = list(dist_dir.glob("*.whl"))
    # The sdist lives in dist_dir or dist_dir/sdist; source.tar.gz is the CI source snapshot, not an sdist.
    sdists = [
        path
        for pattern in ("*.tar.gz", "sdist/*.tar.gz")
        for path in dist_dir.glob(pattern)
        if path.name != "source.tar.gz"
    ]
    if len(wheels) != 1 or len(sdists) != 1:
        raise MetadataError(
            f"expected one wheel and one sdist under {dist_dir}; "
            f"found {len(wheels)} wheel(s) and {len(sdists)} sdist(s)"
        )
    verify(read_wheel(wheels[0]), read_sdist(sdists[0]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        verify_directory(args.dist_dir)
    except (MetadataError, OSError, tarfile.TarError, zipfile.BadZipFile) as error:
        print(f"distribution metadata invalid: {error}", file=sys.stderr)
        return 1
    print("distribution metadata ok: wheel and sdist agree")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
