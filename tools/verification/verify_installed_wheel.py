"""Verify a wheel or sdist in a fresh consumer environment outside the checkout.

The consumer receives no editable install, source PYTHONPATH, user site, or
verification extras. It generates only synthetic media. A successful receipt
proves this bounded package/render path, not browser playback or artistic/media
acceptance. FFmpeg and ffprobe are explicit external system prerequisites.
"""
from __future__ import annotations

import argparse
import fnmatch
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import uuid
import venv


CONSUMER = r'''
import hashlib
from importlib import metadata, resources, util
import json
from pathlib import Path
import subprocess
import sys
import tomllib

import simvltanea
import independent_loop_compositor
assert independent_loop_compositor.Composition is simvltanea.CompositionModel
from simvltanea.authoring import build_artifact001, composition as c
from independent_loop_compositor.browser import build_preview
from simvltanea.paths import REPO_ROOT, PROOFS_DIR

console = Path(sys.executable).with_name("independent-loop-compositor")
subprocess.run([str(console), "--help"], check=True, capture_output=True, text=True)
workspace = Path.cwd().resolve()
package = Path(simvltanea.__file__).resolve()
assert package.is_relative_to(Path(sys.prefix).resolve()), "package is not installed in the isolated venv"
assert REPO_ROOT == workspace, "installed package resolved a source checkout instead of its caller workspace"
assert all(util.find_spec(name) is None for name in ("PIL", "pytest", "playwright")), "verification extras leaked into consumer"
for entry in sys.path:
    assert not (Path(entry) / "pyproject.toml").is_file(), "a checkout is on the consumer import path"
assets = {}
for module, names in (("simvltanea", ("layout.toml", "py.typed")),
                      ("simvltanea.browser", ("browser.runtime.js", "browser.continuity.js"))):
    for name in names:
        data = resources.files(module).joinpath(name).read_bytes()
        assets[module + ":" + name] = hashlib.sha256(data).hexdigest()
layout = tomllib.loads(resources.files("simvltanea").joinpath("layout.toml").read_text())
root = PROOFS_DIR / "consumer"
(root / "media").mkdir(parents=True)
source_map = {}
for number, pattern in enumerate(("testsrc2", "smptebars"), 1):
    target = root / "media" / f"source-{number}.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                    f"{pattern}=size=160x160:rate=24", "-t", "2", "-an", "-c:v", "libx264",
                    "-threads", "1", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(target)],
                   check=True, timeout=60)
    source_map[f"fixtures/loop-{number}.mp4"] = dict(
        id=f"source-{number}", path=f"media/source-{number}.mp4", kind="video",
        duration="2", sha256=c.sha256_file(target))
state = c.from_authoring_model(build_artifact001(2), source_map, frames=24, fps=24)
state_path = root / "state.json"
c.save_state(state, state_path)
plan = build_preview(state_path, root / "preview")
assert len(plan["tracks"]) == 2
assert (root / "preview" / "runtime.js").read_bytes() == resources.files("simvltanea.browser").joinpath("browser.runtime.js").read_bytes()
assert c.presentation_at(state, 12, 320, 180)["loops"] == c.presentation_at(state, 12, 180, 320)["loops"]
outputs = []
for orientation, width, height in (("portrait", 180, 320), ("landscape", 320, 180)):
    output = root / (orientation + ".mp4")
    command = ["simvltanea.render_triptych"] if orientation == "portrait" else ["independent_loop_compositor", "render"]
    subprocess.run([sys.executable, "-I", "-m", *command, "--state", str(state_path),
                    "--orientation", orientation, "--output", str(output), "--width", str(width),
                    "--height", str(height), "--preset", "ultrafast", "--crf", "30"],
                   check=True, timeout=120)
    facts = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                       "-show_entries", "stream=codec_name,pix_fmt,width,height,nb_frames", "-of", "json", str(output)],
                      check=True, capture_output=True, text=True, timeout=30).stdout)
    stream = facts["streams"][0]
    assert (stream["codec_name"], stream["pix_fmt"], stream["width"], stream["height"], int(stream["nb_frames"])) == ("h264", "yuv420p", width, height, 24)
    outputs.append(dict(orientation=orientation, sha256=c.sha256_file(output), stream=stream))
result = dict(package_version=metadata.version("simvltanea"), python=sys.version,
              installed_in_venv=True, caller_workspace=True, verification_extras_absent=True,
              functional_api_identity=True, functional_console_entrypoint=True,
              legacy_and_functional_render_commands=True,
              layout_contract=layout["contract"]["version"], packaged_assets=assets,
              loop_count=2, frames=24, preview_compilation=True, orientation_model_identity=True,
              ffmpeg=subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, check=True).stdout.splitlines()[0],
              renders=outputs)
Path("consumer-result.json").write_text(json.dumps(result, indent=2) + "\n")
'''


def sanitized_environment() -> dict[str, str]:
    """Remove Python/source-root overrides rather than inheriting host imports."""
    blocked = {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "SIMVLTANEA_ROOT", "SIMVLTANEA_LAYOUT"}
    result = {key: value for key, value in os.environ.items() if key not in blocked}
    result["PYTHONNOUSERSITE"] = "1"
    return result


def sdist_members(sdist: Path) -> dict[str, bytes | None]:
    """Read a source distribution into {path-below-root: bytes (files) or None (directories)}.

    Raises ValueError with an explanatory message for anything that is not a
    well-formed single-root gzip tarball.
    """
    try:
        with tarfile.open(sdist, "r:gz") as archive:
            names = archive.getnames()
            roots = {name.split("/", 1)[0] for name in names if name not in ("", ".")}
            if len(roots) != 1:
                raise ValueError(f"sdist must contain exactly one top-level directory, found {sorted(roots)[:3] or 'none'}")
            root = next(iter(roots))
            members: dict[str, bytes | None] = {}
            for member in archive.getmembers():
                relative = member.name[len(root):].lstrip("/")
                if member.name != root and (member.name.startswith("/") or ".." in Path(member.name).parts):
                    raise ValueError(f"sdist member escapes the archive root: {member.name}")
                if not relative:
                    continue
                if member.isdir():
                    members[relative] = None
                elif member.isfile():
                    members[relative] = archive.extractfile(member).read()
            return members
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise ValueError(f"sdist is not a readable .tar.gz archive: {exc}") from exc


def inspect_sdist(sdist: Path) -> dict:
    """Prove the sdist carries its metadata and every documented package-data file."""
    members = sdist_members(sdist)
    problems = []
    for required in ("PKG-INFO", "pyproject.toml"):
        if members.get(required) is None:
            problems.append(f"missing {required}")
    declared: dict[str, list[str]] = {}
    if members.get("pyproject.toml"):
        try:
            config = tomllib.loads(members["pyproject.toml"].decode("utf-8"))
            declared = config["tool"]["setuptools"]["package-data"]
            where = config["tool"]["setuptools"]["packages"]["find"]["where"][0]
        except (KeyError, IndexError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            problems.append(f"pyproject.toml does not declare package data readably: {exc!r}")
            where = "src"
    else:
        where = "src"
    files = sorted(name for name, data in members.items() if data is not None)
    matched = {}
    for package, patterns in declared.items():
        folder = where + "/" + package.replace(".", "/")
        for pattern in patterns:
            hits = [name for name in files if fnmatch.fnmatchcase(name, folder + "/" + pattern)]
            if not hits:
                problems.append(f"package data {package}:{pattern} is declared but absent from the sdist")
            matched[f"{package}:{pattern}"] = len(hits)
    if not any(name.startswith(where + "/simvltanea/") and name.endswith(".py") for name in files):
        problems.append("no simvltanea Python sources in the sdist")
    if problems:
        raise ValueError("incomplete sdist: " + "; ".join(problems))
    return dict(files=len(files), package_data_matches=matched)


def verify(archive: Path, checkout: Path) -> dict:
    archive = archive.resolve(strict=True)
    sdist = archive.name.endswith(".tar.gz")
    if not sdist and archive.suffix != ".whl":
        raise ValueError("archive must be a built wheel (.whl) or source distribution (.tar.gz)")
    if not archive.is_file():
        raise ValueError("archive must be a file")
    inspection = inspect_sdist(archive) if sdist else None
    for executable in ("ffmpeg", "ffprobe"):
        if shutil.which(executable) is None:
            raise RuntimeError(f"missing required system executable: {executable}")
    env = sanitized_environment()
    with tempfile.TemporaryDirectory(prefix="simvltanea-consumer-") as temporary:
        base = Path(temporary).resolve()
        if base.is_relative_to(checkout.resolve()):
            raise ValueError("consumer temporary directory must be outside the checkout")
        environment, workspace = base / "venv", base / "workspace"
        workspace.mkdir()
        venv.EnvBuilder(with_pip=True, system_site_packages=False).create(environment)
        python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        # A wheel installs offline. An sdist must be built, which fetches only the
        # declared build backend (setuptools); the project itself gets no dependencies.
        install = [str(python), "-I", "-m", "pip", "install", "--no-deps", str(archive)]
        if not sdist:
            install.insert(5, "--no-index")
        subprocess.run(install, cwd=workspace, env=env, check=True, timeout=300 if sdist else 120)
        subprocess.run([str(python), "-I", "-m", "pip", "check"],
                       cwd=workspace, env=env, check=True, timeout=60)
        script = workspace / "consumer.py"
        script.write_text(CONSUMER, encoding="utf-8")
        subprocess.run([str(python), "-I", str(script)], cwd=workspace, env=env, check=True, timeout=360)
        result = json.loads((workspace / "consumer-result.json").read_text(encoding="utf-8"))
        if inspection is not None:
            result["sdist_contents"] = inspection
        return result


def main() -> int:
    from tools.paths import PROOFS_DIR, REPO_ROOT, require_in_var
    parser = argparse.ArgumentParser(description=__doc__)
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--wheel", type=Path)
    which.add_argument("--sdist", type=Path)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    kind = "sdist" if args.sdist else "wheel"
    target = require_in_var(args.receipt or PROOFS_DIR / f"installed-{kind}" / ("run-" + uuid.uuid4().hex) / "receipt.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise SystemExit("receipt already exists; preserve dated evidence and choose a new path")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout.strip()
    receipt = dict(schema=f"simvltanea.installed-{kind}-proof.v1", observed_at=datetime.now(timezone.utc).isoformat(),
                   tested_git_head=head, success=False,
                   limitations=["Synthetic two-loop engineering proof only", "Preview compilation is not live browser playback",
                                "No personal-media custody, historical fidelity, target-device or artist approval",
                                "System packages, Python patch version and build dependency inputs are not fully immutable"])
    try:
        archive = (args.sdist or args.wheel).resolve(strict=True)
        receipt[kind] = dict(name=archive.name, bytes=archive.stat().st_size,
                             sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
        receipt["consumer"] = verify(archive, REPO_ROOT)
        receipt["success"] = True
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, tarfile.TarError) as exc:
        receipt["error"] = str(exc)
    with target.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(dict(success=receipt["success"], receipt=str(target.relative_to(REPO_ROOT)))))
    return 0 if receipt["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
