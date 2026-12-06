from pathlib import Path
import subprocess
import sys

from independent_loop_compositor import diagnostics
from tools.verification import verify_troubleshooting as check


def test_current_guide_and_code_match_registry() -> None:
    assert check.problems() == []


def test_missing_stale_and_changed_entries_are_reported() -> None:
    text = check.GUIDE.read_text(encoding="utf-8")
    first = next(iter(check.BY_CODE.values()))
    result = check.problems(text.replace(f"## `{first.code}`", "## `stale-code`", 1))
    assert f"missing guide entry: {first.code}" in result
    assert "stale guide entry: stale-code" in result
    changed = check.problems(text.replace(first.meaning, "different words", 1))
    assert any(issue.startswith("guide differs from the registry") for issue in changed)


def test_a_message_edited_in_the_registry_makes_the_guide_stale(monkeypatch) -> None:
    item = diagnostics.BY_CODE["proxy-input"]
    monkeypatch.setattr(diagnostics, "DIAGNOSTICS", tuple(
        diagnostics.Diagnostic(**{**item.__dict__, "message": "input missing: {name}"}) if d is item else d
        for d in diagnostics.DIAGNOSTICS))
    assert any(i.startswith("guide differs") for i in check.problems())


def test_code_that_prints_a_registered_text_as_a_literal_is_reported() -> None:
    sources = {tool: path.read_text(encoding="utf-8") for tool, path in check.SOURCES.items()}
    sources["proxy"] += '\nraise SystemExit("no video files found in the given inputs (looked for x)")\n'
    assert any("prints the text of proxy-empty as a literal" in i for i in check.code_problems(sources))


def test_a_registered_message_no_tool_prints_is_reported() -> None:
    sources = {tool: path.read_text(encoding="utf-8").replace('"play-exists"', '"x"') for tool, path in check.SOURCES.items()}
    assert "registered message is never printed by play_state: play-exists" in check.code_problems(sources)


def test_tools_print_the_registered_text(tmp_path) -> None:
    from independent_loop_compositor import proxy
    import pytest
    with pytest.raises(SystemExit) as raised:
        proxy.collect_inputs([str(tmp_path / "nothing here")])
    assert str(raised.value) == diagnostics.message("proxy-input", name="nothing here")


def test_checkout_commands_run_without_an_editable_install(tmp_path) -> None:
    for module in ("tools.media.play_state", "tools.media.build_library_manifest", "tools.media.export_photos_album",
                   "tools.verification.verify_troubleshooting"):
        done = subprocess.run([sys.executable, "-c", f"import {module}"], cwd=check.ROOT, capture_output=True, text=True,
                              env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONNOUSERSITE": "1"})
        assert done.returncode == 0, (module, done.stderr[-400:])


def test_a_new_unregistered_error_in_a_covered_tool_is_reported() -> None:
    sources = {tool: path.read_text(encoding="utf-8") for tool, path in check.SOURCES.items()}
    sources["export"] += '\nraise SystemExit("a brand new failure nobody documented")\n'
    sources["play_state"] += '\nprint(f"warning: new {1}", file=sys.stderr)\n'
    issues = check.code_problems(sources)
    assert any("export line" in i and "brand new failure" in i for i in issues)
    assert any("play_state line" in i and "warning: new" in i for i in issues)


def test_registered_text_and_non_text_exits_are_not_reported() -> None:
    clean = 'raise SystemExit(message("play-exists"))\nraise SystemExit(3)\nprint("ok")\n'
    assert check.unregistered(clean, "play_state") == []


def test_an_unregistered_clip_error_is_reported_even_when_printed_via_dot_message() -> None:
    proxy = Path(check.SOURCES["proxy"]).read_text(encoding="utf-8")
    assert check.code_problems({**{t: p.read_text(encoding="utf-8") for t, p in check.SOURCES.items()},
                                "proxy": proxy + '\nraise ClipError("a brand new per-clip failure")\n'}) != []
    assert check.unregistered('raise ClipError("a brand new per-clip failure")', "proxy")
    assert check.unregistered('raise ClipError(message("proxy-no-video"))', "proxy") == []
