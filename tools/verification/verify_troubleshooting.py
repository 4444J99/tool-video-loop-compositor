"""Require the troubleshooting guide to cover exactly the registered diagnostics."""
from __future__ import annotations

import re
from pathlib import Path

from independent_loop_compositor.diagnostics import BY_CODE

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "authoring" / "TROUBLESHOOTING.md"
ENTRY = re.compile(r"^## `([^`]+)`\n\nMessage: (.+)$", re.MULTILINE)


def problems(text: str | None = None) -> list[str]:
    source = GUIDE.read_text(encoding="utf-8") if text is None else text
    found = {code: pattern for code, pattern in ENTRY.findall(source)}
    issues = [f"missing guide entry: {code}" for code in sorted(BY_CODE.keys() - found.keys())]
    issues += [f"stale guide entry: {code}" for code in sorted(found.keys() - BY_CODE.keys())]
    issues += [f"message mismatch for {code}: expected {item.message!r}"
               for code, item in BY_CODE.items() if code in found and found[code] != item.message]
    return issues


def main() -> int:
    issues = problems()
    if issues:
        print("\n".join(issues))
        return 1
    print(f"troubleshooting ok: {len(BY_CODE)} registered messages documented")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
