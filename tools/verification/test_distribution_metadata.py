"""Tests for the built-artifact distribution metadata gate."""

from email.message import Message

import pytest

from tools.verification import verify_distribution_metadata as verifier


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
