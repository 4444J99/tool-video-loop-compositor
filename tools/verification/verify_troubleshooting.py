"""Hold the troubleshooting guide and the tools to the registered diagnostics.

Fails when the guide differs from what the registry renders, or when a tool prints a registered message as a
literal instead of going through ``message()`` (so editing code text cannot silently leave the guide stale).
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from tools import paths as _paths  # noqa: F401  (puts src/ on sys.path before the engine import)
from independent_loop_compositor.diagnostics import BY_CODE, render_guide

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "authoring" / "TROUBLESHOOTING.md"
SOURCES = {
    "doctor": ROOT / "src" / "independent_loop_compositor" / "doctor.py",
    "proxy": ROOT / "src" / "independent_loop_compositor" / "proxy.py",
    "manifest builder": ROOT / "tools" / "media" / "build_library_manifest.py",
    "import_folder": ROOT / "tools" / "media" / "import_folder.py",
    "export": ROOT / "tools" / "media" / "export_photos_album.py",
    "play_state": ROOT / "tools" / "media" / "play_state.py",
}
_FIELD = re.compile(r"\{[^}]*\}")


def literal_fragment(template: str) -> str:
    """The longest fixed text of a message template (empty when it is only fields)."""
    return max(_FIELD.split(template), key=len).strip()


def unregistered(text: str, tool: str) -> list[str]:
    """Error or warning text a tool prints that never went through ``message()`` (so it is not in the guide)."""
    found = []
    for node in ast.walk(ast.parse(text)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args):
            continue
        if node.func.id in ("SystemExit", "ClipError"):
            first = node.args[0]
        elif node.func.id == "print" and any(k.arg == "file" and ast.unparse(k.value) == "sys.stderr"
                                             for k in node.keywords):
            first = node.args[0]
        else:
            continue
        if isinstance(first, (ast.Constant, ast.JoinedStr, ast.BinOp)) and not (
                isinstance(first, ast.Constant) and not isinstance(first.value, str)):
            shown = ast.unparse(first)
            if "message(" not in shown and ".message" not in shown:
                found.append(f"{tool} line {node.lineno} prints text that is not in the registry: {shown[:70]}")
    return found


def code_problems(sources: dict[str, str] | None = None) -> list[str]:
    texts = sources if sources is not None else {tool: path.read_text(encoding="utf-8") for tool, path in SOURCES.items()}
    issues = []
    for tool, text in texts.items():
        issues += unregistered(text, tool)
    for code, item in BY_CODE.items():
        text = texts.get(item.tool, "")
        if code in ("proxy-ffmpeg", "proxy-ffprobe"):
            used = 'message(f"proxy-{tool}")' in text
        else:
            used = f'"{code}"' in text
        if not used:
            issues.append(f"registered message is never printed by {item.tool}: {code}")
        fragment = literal_fragment(item.message)
        if len(fragment) >= 12 and (f'"{fragment}' in text or f"'{fragment}" in text):
            issues.append(f"{item.tool} prints the text of {code} as a literal; use message({code!r})")
    return sorted(set(issues))


def problems(text: str | None = None, sources: dict[str, str] | None = None) -> list[str]:
    source = GUIDE.read_text(encoding="utf-8") if text is None else text
    expected = render_guide()
    issues: list[str] = []
    found = set(re.findall(r"^## `([^`]+)`$", source, re.MULTILINE))
    issues += [f"missing guide entry: {code}" for code in sorted(BY_CODE.keys() - found)]
    issues += [f"stale guide entry: {code}" for code in sorted(found - BY_CODE.keys())]
    if not issues and source != expected:
        issues.append("guide differs from the registry; run python3 -m tools.verification.verify_troubleshooting --write")
    return issues + code_problems(sources)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--write"]:
        GUIDE.write_text(render_guide(), encoding="utf-8")
    issues = problems()
    if issues:
        print("\n".join(issues))
        return 1
    print(f"troubleshooting ok: {len(BY_CODE)} registered messages documented and printed through the registry")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
