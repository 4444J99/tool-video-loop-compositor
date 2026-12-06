#!/usr/bin/env python3
"""A deterministic CycloneDX software bill of materials for one release candidate.

The SBOM is the fourth typed deliverable of a candidate (kind ``sbom``). It is an inventory, not a
vulnerability report: it makes no network lookup and says nothing about known flaws.

Schema: CycloneDX JSON, ``specVersion`` 1.5 (https://cyclonedx.org/docs/1.5/json/). It names:

* the project (``metadata.component``): name, version and the 40-character source commit;
* the **verification dependencies** declared by ``pyproject.toml`` (the ``verification`` extra, kind
  ``verification-direct``, with the declared range) and everything they resolve to in
  ``constraints/verification.txt`` (kind ``verification-transitive``), each pinned ``name==version``;
* the **Python packages** the wheel ships (kind ``python-package``);
* the **public site assets** the site manifest lists, with their SHA-256 (kind ``site-asset``).

Scope and limits: the verification dependencies are what verifies a build, not what the wheel needs at
run time (the wheel declares none); the shipped inventory is the wheel's packages and the site's files,
not the Python interpreter, build tools or operating system; dependency edges below the direct level are
not known offline, so only the project's edges to its direct pins are recorded. There is no clock, host,
absolute path or random identifier: the serial number is derived from the version and commit, and two
generations from the same inputs are byte-identical.
"""
from __future__ import annotations

import json
import re
import tomllib
import uuid
from pathlib import PurePosixPath

EXTRA = "verification"
SCHEMA_ID = "CycloneDX"
SPEC_VERSION = "1.5"
PROJECT_NAME = "simvltanea"
KIND = "simvltanea:kind"
KIND_DIRECT, KIND_TRANSITIVE = "verification-direct", "verification-transitive"
KIND_PACKAGE, KIND_ASSET = "python-package", "site-asset"
KINDS = (KIND_DIRECT, KIND_TRANSITIVE, KIND_PACKAGE, KIND_ASSET)
SITE_MANIFEST = "manifest.json"
_NAMESPACE = uuid.UUID("0b5fb9a2-6c3e-5d0e-9a47-5c1f5a0e7d11")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_HEX = re.compile(r"[0-9a-f]{64}")
# A machine path or drive letter must never reach a shipped inventory.
_MACHINE_PATH = re.compile(r"(?:^|[\s\"'=(])/(?:home|tmp|root|Users|var|private|mnt|opt)/|[A-Za-z]:\\")
_TIME_KEYS = frozenset({"timestamp", "time", "date", "created", "modified"})
LIMITATIONS = (
    "Inventory only: no vulnerability, license-compliance or provenance claim is made, and no network lookup was made.",
    "Verification dependencies are the pins that verify a build; the wheel itself declares no run-time dependencies.",
    "The Python interpreter, build tools and operating system are not listed; dependency edges below the "
    "direct pins are not recorded.",
)


class SbomError(ValueError):
    """The inputs cannot produce an honest SBOM, or a candidate's SBOM is not one."""


def _need_packaging():
    """Import ``packaging`` on first use: the candidate verifier itself must import with the standard library alone."""
    global Requirement, InvalidRequirement, canonicalize_name, Version, InvalidVersion, parse
    try:
        from packaging.requirements import InvalidRequirement, Requirement
        from packaging.utils import canonicalize_name
        from packaging.version import InvalidVersion, Version
    except ImportError as error:
        raise SbomError("the 'packaging' library is not installed; install the verification extra") from error
    from tools.verification.sync_constraints import parse


def _check(commit: str, version: str) -> None:
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise SbomError("source commit is not a 40-character commit")
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SbomError("version is not X.Y.Z")


def declared_requirements(pyproject_text: str) -> dict[str, Requirement]:
    """The requirements the ``verification`` extra names, keyed by canonical name."""
    _need_packaging()
    try:
        data = tomllib.loads(pyproject_text)
        names = data["project"]["optional-dependencies"][EXTRA]
        requirements = [Requirement(name) for name in names]
    except (tomllib.TOMLDecodeError, KeyError, TypeError, InvalidRequirement) as error:
        raise SbomError(f"pyproject.toml does not declare a readable '{EXTRA}' extra ({type(error).__name__})") from error
    result = {canonicalize_name(req.name): req for req in requirements}
    if len(result) != len(requirements):
        raise SbomError(f"pyproject.toml names a '{EXTRA}' requirement twice")
    if not result:
        raise SbomError(f"pyproject.toml's '{EXTRA}' extra is empty")
    return result


def pinned(constraints_text: str) -> tuple[dict[str, str], dict[str, str]]:
    """Direct and transitive exact pins, or ``SbomError`` naming every malformed line."""
    _need_packaging()
    direct, transitive, problems = parse(constraints_text)
    if problems:
        raise SbomError("constraints are not exact pins: " + "; ".join(problems[:5]))
    return direct, transitive


def _display_names(constraints_text: str) -> dict[str, str]:
    _need_packaging()
    names: dict[str, str] = {}
    for line in constraints_text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            req = Requirement(line)
            names[canonicalize_name(req.name)] = req.name
    return names


def _purl(name: str, version: str) -> str:
    _need_packaging()
    return f"pkg:pypi/{canonicalize_name(name)}@{version}"


def dependency_pins(pyproject_text: str, constraints_text: str) -> tuple[list[dict], list[dict]]:
    """(direct, transitive) pin records, failing on anything unpinned or not satisfying pyproject."""
    wanted = declared_requirements(pyproject_text)
    direct, transitive = pinned(constraints_text)
    display = _display_names(constraints_text)
    found: list[str] = []
    for name, req in sorted(wanted.items()):
        if name not in direct:
            found.append(f"{req.name} is declared by pyproject.toml but not pinned as direct")
            continue
        try:
            ok = req.specifier.contains(Version(direct[name]), prereleases=True)
        except InvalidVersion:
            found.append(f"{req.name}=={direct[name]} is not a valid version")
            continue
        if not ok:
            found.append(f"{req.name}=={direct[name]} does not satisfy pyproject.toml's {req.name}{req.specifier}")
    for name in sorted(set(direct) - set(wanted)):
        found.append(f"{display[name]} is pinned as direct but pyproject.toml does not declare it")
    for name, version in sorted(transitive.items()):
        try:
            Version(version)
        except InvalidVersion:
            found.append(f"{display[name]}=={version} is not a valid version")
    if found:
        raise SbomError("dependency data does not agree: " + "; ".join(found[:5]))
    return ([{"name": display[n], "version": direct[n], "range": str(wanted[n].specifier)} for n in sorted(direct)],
            [{"name": display[n], "version": v, "range": ""} for n, v in sorted(transitive.items())])


def wheel_packages(names: list[str]) -> list[str]:
    """Dotted names of the packages (directories holding ``__init__.py``) a wheel installs."""
    found = set()
    for name in names:
        path = PurePosixPath(name)
        if path.name == "__init__.py" and path.parent.parts and not path.parts[0].endswith((".dist-info", ".data")):
            found.add(".".join(path.parent.parts))
    return sorted(found)


def site_assets(manifest_text: str, manifest_digest: str) -> dict[str, str]:
    """Path to SHA-256 for every file the staged site manifest lists, plus the manifest itself."""
    try:
        files = json.loads(manifest_text)["files"]
        assets = {name: row["sha256"] for name, row in files.items()}
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise SbomError(f"the site manifest is not readable ({type(error).__name__})") from error
    for name, digest in assets.items():
        if not isinstance(digest, str) or not _HEX.fullmatch(digest):
            raise SbomError(f"site asset {name!r} has no SHA-256 in the site manifest")
    assets[SITE_MANIFEST] = manifest_digest
    return assets


def _component(kind: str, name: str, version: str | None, **extra) -> dict:
    properties = [{"name": KIND, "value": kind}] + [{"name": k, "value": v} for k, v in sorted(extra.pop("properties", {}).items())]
    component = {"bom-ref": f"{kind}:{name}", "type": extra.pop("type", "library"), "name": name,
                 "properties": properties, **extra}
    if version is not None:
        component["version"] = version
    return component


def build_sbom(*, version: str, commit: str, pyproject_text: str, constraints_text: str,
               packages: list[str], assets: dict[str, str]) -> bytes:
    """The canonical SBOM bytes. Raises ``SbomError`` when any input is unpinned, mismatched or unsafe."""
    _check(commit, version)
    _need_packaging()
    direct, transitive = dependency_pins(pyproject_text, constraints_text)
    if not packages:
        raise SbomError("the wheel ships no Python package")
    if not assets:
        raise SbomError("the site lists no assets")
    components = []
    for row in direct:
        components.append(_component(KIND_DIRECT, canonicalize_name(row["name"]), row["version"], scope="optional",
                                     purl=_purl(row["name"], row["version"]),
                                     properties={"simvltanea:declared-range": row["range"]}))
    for row in transitive:
        components.append(_component(KIND_TRANSITIVE, canonicalize_name(row["name"]), row["version"], scope="optional",
                                     purl=_purl(row["name"], row["version"])))
    for name in sorted(set(packages)):
        components.append(_component(KIND_PACKAGE, name, version, scope="required"))
    for name in sorted(assets):
        components.append(_component(KIND_ASSET, name, None, type="file", scope="required",
                                     hashes=[{"alg": "SHA-256", "content": assets[name]}]))
    root_ref = f"{PROJECT_NAME}@{version}"
    document = {
        "bomFormat": SCHEMA_ID, "specVersion": SPEC_VERSION, "version": 1,
        "serialNumber": f"urn:uuid:{uuid.uuid5(_NAMESPACE, f'{PROJECT_NAME}:{version}:{commit}')}",
        "metadata": {"component": {"bom-ref": root_ref, "type": "application", "name": PROJECT_NAME, "version": version,
                                   "properties": [{"name": "simvltanea:source-commit", "value": commit}]},
                     "properties": [{"name": "simvltanea:limitation", "value": text} for text in LIMITATIONS]},
        "components": components,
        "dependencies": [{"ref": root_ref, "dependsOn": [c["bom-ref"] for c in components if c["properties"][0]["value"] == KIND_DIRECT]}],
    }
    return render(document)


def render(document: dict) -> bytes:
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, str):
        yield value


def _time_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key.lower() in _TIME_KEYS:
                yield key
            yield from _time_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _time_keys(item)


def _props(owner) -> dict:
    """The name/value properties of a CycloneDX object; anything malformed reads as empty."""
    found = owner.get("properties") if isinstance(owner, dict) else None
    return {p.get("name"): p.get("value") for p in found if isinstance(p, dict)} if isinstance(found, list) else {}


def _kind(component: dict) -> str | None:
    return _props(component).get(KIND)


def verify_sbom(data: bytes, *, version: str, commit: str, packages: list[str], assets: dict[str, str],
                sdist_pyproject_text: str | None, sdist_constraints_text: str | None) -> list[str]:
    """One reason per way ``data`` is not the SBOM of this candidate's wheel, site and sdist, or ``[]``.

    Reads bytes only. The shipped packages and site assets are compared exactly with those of the
    candidate's own wheel and site; the direct and resolved pins exactly with the sdist's
    ``pyproject.toml`` and ``constraints/verification.txt``.
    """
    try:
        return _verify(data, version, commit, packages, assets, sdist_pyproject_text, sdist_constraints_text)
    except (TypeError, AttributeError, KeyError, ValueError, IndexError) as error:
        return [f"sbom: malformed ({type(error).__name__})"]


def _verify(data: bytes, version: str, commit: str, packages: list[str], assets: dict[str, str],
            sdist_pyproject_text: str | None, sdist_constraints_text: str | None) -> list[str]:
    _need_packaging()
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return ["sbom: not readable JSON"]
    if not isinstance(document, dict):
        return ["sbom: not a JSON object"]
    problems: list[str] = []
    if document.get("bomFormat") != SCHEMA_ID or document.get("specVersion") != SPEC_VERSION:
        problems.append(f"sbom: not a {SCHEMA_ID} {SPEC_VERSION} document")
    if render(document) != data:
        problems.append("sbom: bytes are not the canonical rendering (key order, spacing or newline)")
    if any(_time_keys(document)):
        problems.append("sbom: carries a timestamp field")
    if any(_MACHINE_PATH.search(text) for text in _strings(document)):
        problems.append("sbom: carries a machine path")
    expected_serial = f"urn:uuid:{uuid.uuid5(_NAMESPACE, f'{PROJECT_NAME}:{version}:{commit}')}"
    if document.get("serialNumber") != expected_serial:
        problems.append("sbom: serial number is not the one derived from this version and commit")
    root = (document.get("metadata") or {}).get("component") if isinstance(document.get("metadata"), dict) else None
    root = root if isinstance(root, dict) else {}
    recorded = _props(root)
    if root.get("name") != PROJECT_NAME or root.get("version") != version:
        problems.append(f"sbom: project is {root.get('name')!r} {root.get('version')!r}, not {PROJECT_NAME!r} {version!r}")
    if recorded.get("simvltanea:source-commit") != commit:
        problems.append("sbom: source commit differs from the candidate's")
    components = document.get("components")
    if not isinstance(components, list) or not all(isinstance(c, dict) for c in components):
        return problems + ["sbom: components are missing or malformed"]
    refs = [c.get("bom-ref") for c in components]
    duplicated = sorted({str(r) for r in refs if refs.count(r) > 1})
    if duplicated:
        problems.append("sbom: component listed more than once: " + ", ".join(duplicated[:5]))
    by_kind: dict[str, list[dict]] = {kind: [] for kind in KINDS}
    for component in components:
        kind = _kind(component)
        if kind in by_kind:
            by_kind[kind].append(component)
        else:
            problems.append(f"sbom: component {component.get('name')!r} has unknown kind {kind!r}")
    problems += _compare("python package", sorted(str(c.get("name")) for c in by_kind[KIND_PACKAGE]), sorted(set(packages)))
    problems += _compare("site asset", sorted(str(c.get("name")) for c in by_kind[KIND_ASSET]), sorted(assets))
    for component in by_kind[KIND_PACKAGE]:
        if component.get("version") != version:
            problems.append(f"sbom: package {component.get('name')!r} is not at version {version}")
    for component in by_kind[KIND_ASSET]:
        hashes = component.get("hashes")
        digest = hashes[0].get("content") if isinstance(hashes, list) and len(hashes) == 1 and isinstance(hashes[0], dict) else None
        if digest != assets.get(component.get("name")):
            problems.append(f"sbom: site asset {component.get('name')!r} digest differs from the site's")
    for kind in (KIND_DIRECT, KIND_TRANSITIVE):
        for component in by_kind[kind]:
            name, pin = component.get("name"), component.get("version")
            try:
                valid = isinstance(name, str) and isinstance(pin, str) and bool(Version(pin)) \
                    and component.get("purl") == _purl(name, pin) and name == canonicalize_name(name)
            except InvalidVersion:
                valid = False
            if not valid:
                problems.append(f"sbom: dependency {name!r} is not an exact pinned name and version")
    names = [c.get("name") for c in by_kind[KIND_DIRECT] + by_kind[KIND_TRANSITIVE]]
    for name in sorted({str(n) for n in names if names.count(n) > 1}):
        problems.append(f"sbom: dependency {name!r} is listed more than once")
    if sdist_pyproject_text is None or sdist_constraints_text is None:
        problems.append("sbom: the sdist lacks pyproject.toml or constraints/verification.txt to compare the dependencies with")
    else:
        try:
            direct, transitive = dependency_pins(sdist_pyproject_text, sdist_constraints_text)
        except SbomError as error:
            problems.append(f"sbom: the sdist's dependency data does not agree: {error}")
        else:
            for kind, rows in ((KIND_DIRECT, direct), (KIND_TRANSITIVE, transitive)):
                recorded_pins = {c.get("name"): c.get("version") for c in by_kind[kind]}
                expected_pins = {canonicalize_name(r["name"]): r["version"] for r in rows}
                problems += _compare(f"{kind} dependency", sorted(map(str, recorded_pins)), sorted(expected_pins))
                if kind == KIND_DIRECT:
                    ranges = {c.get("name"): _props(c).get("simvltanea:declared-range") for c in by_kind[kind]}
                    for row in rows:
                        name = canonicalize_name(row["name"])
                        if name in ranges and ranges[name] != row["range"]:
                            problems.append(f"sbom: {name} declares range {ranges[name]!r} but the sdist's pyproject.toml declares {row['range']!r}")
                for name, pin in sorted(expected_pins.items()):
                    if name in recorded_pins and recorded_pins[name] != pin:
                        problems.append(f"sbom: {name} is pinned {recorded_pins[name]!r} but the sdist's constraints pin {pin!r}")
    edges = document.get("dependencies")
    direct_refs = sorted(str(c.get("bom-ref")) for c in by_kind[KIND_DIRECT])
    if not (isinstance(edges, list) and len(edges) == 1 and isinstance(edges[0], dict)
            and edges[0].get("ref") == root.get("bom-ref") and isinstance(edges[0].get("dependsOn"), list)
            and sorted(map(str, edges[0]["dependsOn"])) == direct_refs):
        problems.append("sbom: the project's dependency edges are not exactly its direct pins")
    return problems


def _compare(label: str, found: list, expected: list) -> list[str]:
    problems = []
    missing, extra = sorted(set(expected) - set(found)), sorted(set(found) - set(expected))
    if missing:
        problems.append(f"sbom: {label} missing: " + ", ".join(map(str, missing[:5])))
    if extra:
        problems.append(f"sbom: {label} not in the candidate: " + ", ".join(map(str, extra[:5])))
    return problems
