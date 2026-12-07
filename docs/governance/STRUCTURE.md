# Repository structure governance

`src/simvltanea/layout.toml` declares physical path roles and placement policy.
`tools/verification/verify_repository_structure.py` executes that contract.
See [configurable layout](LAYOUT.md) for role references and relocation steps.

Run the contract from the repository root:

```bash
python3 -m tools.verification.verify_repository_structure
```

## Source and command boundaries

- `src/independent_loop_compositor/` is the functional public API and CLI.
- `src/simvltanea/` retains the shared implementation and legacy import paths.
- `ace-manifest.json` declares typed identities and implementation bindings;
  source registrations and production edition details retain their existing authority.
- `tools/` contains operational commands grouped by workflow: `editions`,
  `media`, `publishing`, `preservation`, and `verification`.
- Tests and feature guides live beside their owning source; `tests/` preserves
  the historical unittest discovery entry point.
- `examples/` contains safe configuration templates.
- `constraints/` holds `verification.txt`, the exact versions of the verification dependencies
  (`tools/verification/sync_constraints.py` checks it against `pyproject.toml`).
- `fixtures/` contains small, tracked regression inputs. Artifact 001's pinned
  baseline is under `fixtures/artifact-001/`.
- `docs/`, `archive/`, and `evidence/` remain separate because active guidance,
  historical records, and reviewed evidence have different lifecycles.

## Generated-output boundary

All generated or private local output belongs below `var/`:

```text
var/
├── artifact-001/
├── packages/
├── proofs/
├── renders/
├── samples/
├── site/
└── work/
```

Only `var/.gitkeep` is Git-visible. Everything else below `var/` is ignored and
regenerable. Commands resolve these paths through `simvltanea.paths`; they must
not create parallel output trees relative to their own script directories.

Reviewed visual evidence remains under `evidence/visual-proof/`. Its generated
`media/` and `renders/` children stay local, while the ledger and inspected PNG
frames may be tracked. The reviewed, bounded replay-card PNGs are tracked in
`versions/`; their single packaged alt-text catalog is the registered
`src/simvltanea/browser/version_still_alt.json` source exception.

## Approved root

The root files are `README.md`, `CHANGELOG.md`, `LICENSE`, `pyproject.toml`,
`.gitignore`, `MANIFEST.in` (it ships `constraints/verification.txt` in the sdist so a release candidate's SBOM can be checked against its exact pins), and `ace-manifest.json`. `CHANGELOG.md` is the release record; its
version sections are checked against `pyproject.toml` by
`python3 -m tools.verification.verify_version`.
Python packaging, the `verification` optional dependencies, and pytest settings
share `pyproject.toml`. Install with `python3 -m pip install -e ".[verification]"`.

GitHub governance lives in `.github/`; lint configuration lives in `config/lint/`.
Run naming checks with `ls-lint --config config/lint/ls-lint.yml`.
Production declarations live in `editions/registry.json`; examples remain separate.

Active docs are grouped into `architecture/`, `authoring/`, `governance/`,
`provenance/`, `plans/`, and `continuations/`. Retained incubation records live in
`archive/incubation/`, with their original contents preserved.

`archive/engineered-iterations/` retains exact source inputs for the playable
historical versions. The layout contract explicitly registers four early runtime
files and their provenance record, plus eight Studio and modular Lab snapshot
roots. Each snapshot root allows `manifest.json`, `README.md`, and source files
under `source/src/`, authored JSON under `source/examples/layout-presets/`, or
`source/pyproject.toml`, restricted to that snapshot's declared extensions.
The publishing tools verify the recorded source hashes before building a replay.
Media, datasets, generated site files, caches, and output directories do not belong
in these snapshots; generated replays remain under `var/`. Existing historical
archive categories retain their own rules and contents.

Engine implementations are grouped into `authoring/`, `browser/`, `rendering/`,
and `generators/`. Root package modules retain compatibility with existing
imports and CLI commands. Browser JavaScript is distributed with its subpackage.
Feature APIs use ordinary imports with explicit `__all__` declarations.

The playable lab, `src/simvltanea/lab/`, is a static web app distributed with its
subpackage (see [the lab](../authoring/LAB.md)). `src/` allows `.js`, `.md`, `.py`
and `.typed` files; one scoped `source_extensions` entry in the layout contract also
allows `.css`, `.html` and `.mjs` (Node unit tests) below `{package}/lab` only, and
`{package}/lab/package.json` is a registered source file exception. The most
specific matching entry wins, so the rest of `src/` is unchanged. The
`private_dataset_directories` policy names the dataset folders (`data/`, `media/`,
`still/`) that must never appear below the lab: the structure verifier rejects them
even when force-added, and `sync_layout` derives matching ignore rules.

Feature tests live directly in `authoring/`, `browser/`, `lab/`, `rendering/`,
`tools/editions/`, and `tools/verification/`. Pytest uses importlib mode with qualified test imports. Both pytest and the historical
`python3 -m unittest discover -s tests` command discover these suites.

Cross-feature imports use explicit exports in feature `__init__.py` files.
Run `python3 -m tools.verification.verify_feature_boundaries` to enforce this
barrier. Python does not provide runtime access control; this AST gate enforces
static imports in active source and tools, while feature tests may inspect internals.

Approved root directories are `.github`, `config`, `editions`, `archive`, `docs`,
`evidence`, `examples`, `fixtures`, `src`, `tests`, `tools`, and `var`;
`.vscode` is optional. Obsolete `core/` and `runtime-proof/` trees must not be
recreated; generated runtime proofs belong in `var/proofs/`.

The verifier inventories indexed files and nonignored untracked files with
NUL-delimited Git output. It reports violations without moving or deleting
files. CI runs the structure contract before dependency installation.

## Complementary checks

- `ls-lint` enforces file and directory names.
- Markdown lint checks changed documentation.
- `tools.verification.verify_local_lifecycle` rejects generated-output leaks,
  Python caches, and local metadata.
- Unit tests exercise required paths, linked worktrees, staged removals,
  arbitrary filenames, and every generated-output visibility state.

Continuation handoffs live in `docs/continuations/`. Markdown guides follow the
normal documentation rules; JSON receipts require an explicit
`documentation_file_exceptions` entry in the layout contract.
