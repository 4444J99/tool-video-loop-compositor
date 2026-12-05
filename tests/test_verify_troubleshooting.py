from tools.verification import verify_troubleshooting as check


def test_current_guide_matches_registry() -> None:
    assert check.problems() == []


def test_missing_stale_and_changed_entries_are_reported() -> None:
    text = check.GUIDE.read_text(encoding="utf-8")
    first = next(iter(check.BY_CODE.values()))
    changed = text.replace(f"## `{first.code}`\n\nMessage: {first.message}", "## `stale-code`\n\nMessage: changed", 1)
    result = check.problems(changed)
    assert f"missing guide entry: {first.code}" in result
    assert "stale guide entry: stale-code" in result
