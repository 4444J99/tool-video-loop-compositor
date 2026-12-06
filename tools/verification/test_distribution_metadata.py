"""Tests for the built-artifact distribution metadata gate."""

from email.message import Message
from email.policy import compat32

import pytest

from tools.verification import verify_distribution_metadata as verifier


UNFOLDED = compat32.clone(max_line_length=0)
README = b"# Independent Loop Compositor\n\nPublic documentation.\n"
LICENSE = b"MIT License\n\nCopyright (c) 2026 Anthony James Padavano / ORGANVM\n"


def metadata(**changes: str | None) -> Message:
    message = Message()
    fields = {**verifier.EXPECTED, "Description-Content-Type": "text/markdown", **changes}
    for key, value in fields.items():
        if value is not None:
            message[key] = value
    for label, url in verifier.EXPECTED_URLS.items():
        message["Project-URL"] = f"{label}, {url}"
    message["Keywords"] = ",".join(sorted(verifier.REQUIRED_KEYWORDS))
    for classifier in sorted(verifier.REQUIRED_CLASSIFIERS):
        message["Classifier"] = classifier
    message["License-File"] = "LICENSE"
    message.set_payload(README)
    return message


def artifact(label: str, message: Message | None = None) -> verifier.Artifact:
    return verifier.Artifact(label, message or metadata(), README, LICENSE)


def test_complete_matching_artifacts_pass():
    verifier.verify(artifact("wheel"), artifact("sdist"))


def test_wheel_and_sdist_field_drift_fails():
    with pytest.raises(verifier.MetadataError, match="metadata drift: Summary"):
        verifier.verify(artifact("wheel"), artifact("sdist", metadata(Summary="drifted")))


@pytest.mark.parametrize("field", ["License-Expression", "Requires-Python", "Summary", "Author"])
def test_missing_required_standard_field_fails(field):
    with pytest.raises(verifier.MetadataError, match=field):
        verifier.verify(artifact("wheel", metadata(**{field: None})), artifact("sdist", metadata(**{field: None})))


def test_missing_project_url_fails():
    wheel = metadata()
    del wheel["Project-URL"]
    with pytest.raises(verifier.MetadataError, match="Project-URL"):
        verifier.verify(artifact("wheel", wheel), artifact("sdist", wheel))


def test_readme_and_license_files_are_gated():
    broken = verifier.Artifact("sdist", metadata(), b"different", b"not a license")
    with pytest.raises(verifier.MetadataError, match="README"):
        verifier.verify(artifact("wheel"), broken)


def write_wheel(path, message=None):
    import zipfile

    message = message or metadata()
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("simvltanea-0.1.0.dist-info/METADATA", message.as_bytes(policy=UNFOLDED))
        archive.writestr("simvltanea-0.1.0.dist-info/licenses/LICENSE", LICENSE)


def write_sdist(path, message=None):
    import io
    import tarfile

    message = message or metadata()
    with tarfile.open(path, "w:gz") as archive:
        for name, data in (
            ("simvltanea-0.1.0/PKG-INFO", message.as_bytes(policy=UNFOLDED)),
            ("simvltanea-0.1.0/README.md", README),
            ("simvltanea-0.1.0/LICENSE", LICENSE),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


def test_verify_directory_reads_real_archives_in_ci_layout_ignoring_source_snapshot(tmp_path):
    write_wheel(tmp_path / "simvltanea-0.1.0-py3-none-any.whl")
    (tmp_path / "sdist").mkdir()
    write_sdist(tmp_path / "sdist" / "simvltanea-0.1.0.tar.gz")
    (tmp_path / "source.tar.gz").write_bytes(b"not an sdist")
    verifier.verify_directory(tmp_path)
    assert verifier.main(["--dist-dir", str(tmp_path)]) == 0


def test_verify_directory_detects_drift_in_real_archives(tmp_path):
    write_wheel(tmp_path / "simvltanea-0.1.0-py3-none-any.whl")
    write_sdist(tmp_path / "simvltanea-0.1.0.tar.gz", metadata(Summary="drifted"))
    with pytest.raises(verifier.MetadataError, match="metadata drift: Summary"):
        verifier.verify_directory(tmp_path)


def test_verify_directory_requires_exactly_one_sdist(tmp_path):
    write_wheel(tmp_path / "simvltanea-0.1.0-py3-none-any.whl")
    with pytest.raises(verifier.MetadataError, match="0 sdist"):
        verifier.verify_directory(tmp_path)
