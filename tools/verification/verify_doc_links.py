"""Check relative links and anchors in tracked Markdown, and that the docs index links every guide.

Every relative link in tracked Markdown outside ``archive/`` must resolve to a tracked file or a
directory that holds one, and every ``#anchor`` into Markdown must name a heading (GitHub's slug
rules) or an explicit ``<a id>``/``<a name>``. Every Markdown file under ``docs/authoring/`` and
``docs/architecture/`` must be linked from ``docs/README.md``. External URLs are never fetched.

Run ``python3 -m tools.verification.verify_doc_links``; each failure prints as ``path:line: target``
followed by the reason, and the exit status is non-zero when any failure is found.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

EXCLUDED_PREFIXES = ("archive/",)
INDEX = "docs/README.md"
GUIDE_DIRECTORIES = ("docs/authoring/", "docs/architecture/")

FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
SETEXT_UNDERLINE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
# A line that cannot be the text of a setext heading: blank, a list item, a quote, a table row,
# an ATX heading or an underline of its own.
PARAGRAPH_BREAKER = re.compile(r"^\s*$|^ {0,3}([-+*]|\d+[.)])(\s|$)|^ {0,3}[>|#]|^ {0,3}(=+|-+)[ \t]*$")
INLINE_CODE = re.compile(r"(`+)(.+?)\1")
# CommonMark permits at most one line ending around an inline destination and up to 32
# balanced pairs inside an unbracketed destination.
LINK_SPACE = r"[ \t]*(?:\r?\n[ \t]*)?"
LINK_SEPARATOR = r"(?:[ \t]+|[ \t]*\r?\n[ \t]*)"
DESTINATION_ATOM = r"\\[^\r\n]|[^()\s\\]"
BALANCED_DESTINATION = rf"\((?:{DESTINATION_ATOM})*\)"
for _depth in range(31):
    BALANCED_DESTINATION = rf"\((?:{DESTINATION_ATOM}|{BALANCED_DESTINATION})*\)"
INLINE_LINK = re.compile(
    rf"!?\[(?:[^\[\]]|\[[^\[\]]*\])*\]\({LINK_SPACE}"
    rf"(<(?:\\[^\r\n]|[^<>\r\n\\])*>|(?:{DESTINATION_ATOM}|{BALANCED_DESTINATION})+)"
    rf"(?:{LINK_SEPARATOR}(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|\([^\r\n)]*\)))?{LINK_SPACE}\)"
)
REFERENCE_DEFINITION = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(<[^>]*>|\S+)")
HTML_TARGET = re.compile(r"<(?:a|img)\b[^>]*?\b(?:href|src)\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
HTML_ANCHOR = re.compile(r"<a\b[^>]*?\b(?:id|name)\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
MARKDOWN_LINK_TEXT = re.compile(r"!?\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\([^)]*\)")
HTML_TAG = re.compile(r"<[^>]+>")
EMPHASIS_UNDERSCORE = re.compile(r"(?<![0-9A-Za-z])_+|_+(?![0-9A-Za-z])")
SLUG_DROP = re.compile(r"[^\w\- ]")


def tracked_files(root: Path) -> list[str]:
    """Return the repository's tracked paths, relative and POSIX-style, in sorted order."""
    output = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True,
                            stdout=subprocess.PIPE).stdout.decode("utf-8")
    return sorted(path for path in output.split("\0") if path)


def checked_markdown(files: list[str]) -> list[str]:
    return sorted(path for path in files
                  if path.lower().endswith(".md") and not path.startswith(EXCLUDED_PREFIXES))


def slug(text: str) -> str:
    """Return GitHub's heading id for rendered heading text (without the duplicate suffix)."""
    return SLUG_DROP.sub("", text.strip().lower()).replace(" ", "-")


def heading_text(raw: str) -> str:
    """Reduce a heading's Markdown source to the text GitHub renders for it."""
    text = MARKDOWN_LINK_TEXT.sub(lambda match: match.group(1), raw)
    text = HTML_TAG.sub("", text)
    parts = re.split(r"(`+)(.+?)\1", text)
    rendered = []
    # re.split with two groups yields: plain, fence, code, plain, fence, code, ...
    for index in range(0, len(parts), 3):
        plain = parts[index].replace("*", "")
        rendered.append(EMPHASIS_UNDERSCORE.sub("", plain))
        if index + 2 < len(parts):
            rendered.append(parts[index + 2])
    return "".join(rendered)


def scan(text: str) -> tuple[list[tuple[int, str]], set[str]]:
    """Return ``(line, target)`` for every link outside code, and the anchors the document defines."""
    found: list[tuple[int, int, str]] = []
    anchors: set[str] = set()
    assigned: set[str] = set()

    def add_heading(raw: str) -> None:
        base = slug(heading_text(raw))
        candidate, count = base, 0
        while candidate in assigned:
            count += 1; candidate = f"{base}-{count}"
        assigned.add(candidate); anchors.add(candidate)

    fence: str | None = None
    previous: str | None = None
    visible_lines: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        opener = FENCE.match(line)
        if fence is not None:
            if opener and opener.group(1)[0] == fence[0] and len(opener.group(1)) >= len(fence) \
                    and not line.strip()[len(opener.group(1)):].strip():
                fence = None
            previous = None
            visible_lines.append(" " * len(line))
            continue
        if opener:
            fence = opener.group(1)
            previous = None
            visible_lines.append(" " * len(line))
            continue
        heading = ATX_HEADING.match(line)
        if heading:
            add_heading(heading.group(2) or "")
        elif previous is not None and SETEXT_UNDERLINE.match(line) and not PARAGRAPH_BREAKER.match(previous):
            add_heading(previous.strip())
        visible = INLINE_CODE.sub(lambda match: " " * len(match.group(0)), line)
        visible_lines.append(visible)
        anchors.update(HTML_ANCHOR.findall(visible))
        for pattern in (REFERENCE_DEFINITION, HTML_TARGET):
            for match in pattern.finditer(visible):
                target = match.group(1)
                if target.startswith("<") and target.endswith(">"):
                    target = target[1:-1]
                found.append((number, match.start(), target))
        previous = line
    visible_text = "\n".join(visible_lines)
    for match in INLINE_LINK.finditer(visible_text):
        target = match.group(1)
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1]
        found.append((visible_text.count("\n", 0, match.start()) + 1, match.start(), target.replace("\\)", ")").replace("\\(", "(")))
    found.sort()
    return [(number, target) for number, _, target in found], anchors


HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
LABELLED_DEFINITION = re.compile(r"^ {0,3}\[((?:\\.|[^\]\\])+)\]:\s*(<[^>]*>|\S+)")
# A CommonMark open or closing tag (spec 6.6). `x < 3` or a `>` blockquote marker is prose, not a tag.
RAW_HTML_TAG = re.compile(
    r"</[A-Za-z][A-Za-z0-9-]*\s*>"
    r"|<[A-Za-z][A-Za-z0-9-]*"
    r"(?:\s+[A-Za-z_:][A-Za-z0-9_.:-]*(?:\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s\"'=<>`]+))?)*"
    r"\s*/?>"
)
HTML_OPEN_NAME = re.compile(r"<([A-Za-z][A-Za-z0-9-]*)")
HTML_ATTRIBUTE = re.compile(
    r"\s+([A-Za-z_:][A-Za-z0-9_.:-]*)"
    r"(?:\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'=<>`]+)))?"
)
# A reference link: full [text][label], collapsed [label][] or shortcut [label] (GFM). Inline links and
# definitions are taken out of the text before this runs.
REFERENCE_LINK = re.compile(r"!?\[((?:[^\[\]]|\[[^\[\]]*\])*)\](?:\[([^\[\]]*)\])?")


def label_key(label: str) -> str:
    """A link label as Markdown matches it: case-insensitive, with runs of whitespace as one space."""
    return " ".join(label.split()).casefold()


def image_opener(text: str, match: re.Match[str]) -> bool:
    """Whether a Markdown match starts with an unescaped image opener."""
    if not match.group(0).startswith("!"):
        return False
    backslashes = 0
    position = match.start() - 1
    while position >= 0 and text[position] == "\\":
        backslashes += 1
        position -= 1
    return backslashes % 2 == 0


# A backslash escape: in Markdown text it makes the next character literal, so `\[` neither opens nor closes link text.
BACKSLASH_ESCAPE = re.compile(r"\\[\s\S]")


def mask_escapes(text: str) -> str:
    """The text with every backslash escape replaced by two inert characters, keeping every offset."""
    return BACKSLASH_ESCAPE.sub("\x00\x00", text)


def tag_crosses(text: str, markdown: str, start: int, label_close: int) -> bool:
    """Whether a raw HTML tag that begins in link text `text[start:label_close]` runs past its closing `]`.
    `markdown` is `text` with its escapes masked, so an escaped `\\<` starts no tag. Only the `<` inside the
    link text are tried, so the cost is the length of the link text."""
    position = markdown.find("<", start, label_close)
    while position != -1:
        tag = RAW_HTML_TAG.match(text, position)
        if tag is not None:
            if tag.end() > label_close:
                return True
            position = tag.end()
        else:
            position += 1
        position = markdown.find("<", position, label_close)
    return False


def anchor_href(tag: str) -> str | None:
    """Return an anchor tag's effective href, accepting every CommonMark attribute value form."""
    element = HTML_OPEN_NAME.match(tag)
    if element is None or element.group(1).casefold() != "a":
        return None
    for attribute in HTML_ATTRIBUTE.finditer(tag, element.end()):
        if attribute.group(1).casefold() == "href":
            return next((value for value in attribute.groups()[1:] if value is not None), None)
    return None


def rendered_targets(text: str) -> set[str]:
    """Return the destination of every hyperlink the page renders: inline links, HTML anchors, and each reference
    definition that a full, collapsed or shortcut reference link actually uses. An unused definition
    renders nothing, so its destination is not counted, even when an inline link elsewhere shares it. Images and
    HTML comments render no hyperlink, so their destinations are not counted either."""
    lines: list[str] = []
    fence: str | None = None
    for line in text.splitlines():
        opener = FENCE.match(line)
        if fence is not None:
            if opener and opener.group(1)[0] == fence[0] and len(opener.group(1)) >= len(fence) \
                    and not line.strip()[len(opener.group(1)):].strip():
                fence = None
            lines.append("")
            continue
        if opener:
            fence = opener.group(1)
            lines.append("")
            continue
        lines.append(INLINE_CODE.sub(lambda match: " " * len(match.group(0)), line))
    # A commented-out link renders nothing. Blank comments out, keeping their line breaks.
    lines = HTML_COMMENT.sub(lambda match: re.sub(r"[^\n]", " ", match.group(0)), "\n".join(lines)).split("\n")
    definitions: dict[str, str] = {}
    prose: list[str] = []
    for line in lines:
        definition = LABELLED_DEFINITION.match(line)
        if definition:
            # The first definition of a label wins, as in CommonMark.
            definitions.setdefault(label_key(definition.group(1)), definition.group(2).strip("<>"))
            prose.append("")
        else:
            prose.append(line)
    body = "\n".join(prose)
    targets: set[str] = set()
    # Read inline links and raw HTML tags left to right, as a CommonMark parser does: whichever starts first
    # owns its span. So Markdown inside an attribute value is raw HTML, not a link, and an angle-bracket
    # destination such as `[G](<a guide.md>)` belongs to its link, not to a tag. An HTML anchor renders a
    # hyperlink (an <img> does not link anything). Both are blanked afterwards, keeping element text.
    # Markdown structure is read from `markdown`, where backslash escapes are inert (`\[Guide](g.md)` is text,
    # `[a \[b](c.md)` is one link); destinations are read from `body` at the same offsets. Raw HTML has no
    # backslash escapes, so tags are read from `body`, except one whose `<` is itself escaped.
    markdown = mask_escapes(body)
    blanked = list(body)
    position, link, tag = 0, None, None
    links_left, tags_left = True, True
    while True:
        # A match still ahead of the cursor stays valid, so each pattern is searched again only once passed,
        # and not at all once a search found nothing further.
        if links_left and (link is None or link.start() < position):
            link = INLINE_LINK.search(markdown, position)
            links_left = link is not None
        if tags_left and (tag is None or tag.start() < position):
            tag = RAW_HTML_TAG.search(body, position)
            while tag is not None and markdown[tag.start()] != "<":
                tag = RAW_HTML_TAG.search(body, tag.start() + 1)
            tags_left = tag is not None
        if not links_left:
            link = None
        if not tags_left:
            tag = None
        if link is None and tag is None:
            break
        # A raw tag that begins before the link, or begins in its text and runs past the closing `](`, owns
        # that span: CommonMark recognizes the tag before considering the surrounding brackets. A complete tag
        # inside the link text (`[<em>Guide</em>](dest)`) leaves the link intact, and a tag-looking angle
        # destination such as `[G](<a b>)` begins after the `](`, so it remains part of the link too.
        label_close = -1 if link is None else markdown.rfind("](", link.start(), link.start(1))
        tag_owns_span = tag is not None and (
            link is None or tag.start() < link.start() or tag_crosses(body, markdown, link.start(), label_close)
        )
        if tag_owns_span:
            href = anchor_href(tag.group(0))
            if href is not None:
                targets.add(href)
            span = tag
        else:
            span = link
            # An anchor written inside the link text renders as well (raw HTML is not a nested Markdown link).
            inner = markdown.find("<", link.start(), label_close)
            while inner != -1:
                anchor = RAW_HTML_TAG.match(body, inner, label_close)
                href = None if anchor is None else anchor_href(anchor.group(0))
                if href is not None:
                    targets.add(href)
                inner = markdown.find("<", inner + 1 if anchor is None else anchor.end(), label_close)
            if not image_opener(markdown, link):  # an image embeds its destination; it links nothing
                target = body[link.start(1):link.end(1)]
                if target.startswith("<") and target.endswith(">"):
                    target = target[1:-1]
                targets.add(target.replace("\\)", ")").replace("\\(", "("))
        blanked[span.start():span.end()] = " " * (span.end() - span.start())
        position = max(span.end(), span.start() + 1)
    reference_source = "".join(blanked)
    reference_body = mask_escapes(reference_source)
    for match in REFERENCE_LINK.finditer(reference_body):
        if image_opener(reference_body, match):
            continue  # a reference image links nothing either
        # The label is compared as written, escapes included, as its definition was read.
        group = 2 if match.group(2) else 1
        label = reference_source[match.start(group):match.end(group)]
        if label_key(label) in definitions:
            targets.add(definitions[label_key(label)])
    return targets


def resolve(source: str, path_part: str) -> str:
    """Resolve a link path against its source file, relative to the repository root."""
    decoded = unquote(path_part)
    if decoded.startswith("/"):
        joined = PurePosixPath(decoded.lstrip("/"))
    else:
        joined = PurePosixPath(source).parent / decoded
    parts: list[str] = []
    for part in joined.parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return "../" + decoded
            parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)


def check(root: Path, files: list[str]) -> list[str]:
    """Return every failure as ``path:line: target (reason)``, in a stable order."""
    file_set = set(files)
    directories = {str(parent) for path in files for parent in PurePosixPath(path).parents if str(parent) != "."}
    documents = checked_markdown(files)
    anchor_cache: dict[str, set[str]] = {}
    link_cache: dict[str, list[tuple[int, str]]] = {}

    def parsed(path: str) -> tuple[list[tuple[int, str]], set[str]]:
        if path not in link_cache:
            link_cache[path], anchor_cache[path] = scan((root / path).read_text(encoding="utf-8"))
        return link_cache[path], anchor_cache[path]

    failures: list[str] = []
    for document in documents:
        links, _ = parsed(document)
        for line, target in links:
            if not target or SCHEME.match(target) or target.startswith("//"):
                continue
            path_part, _, fragment = target.partition("#")
            path_part = path_part.split("?", 1)[0]
            resolved = resolve(document, path_part) if path_part else document
            if resolved.startswith("../"):
                failures.append(f"{document}:{line}: {target} (points outside the repository)")
                continue
            if resolved not in file_set and resolved not in directories and resolved != "":
                failures.append(f"{document}:{line}: {target} (no such file)")
                continue
            if fragment and resolved in file_set and resolved.lower().endswith(".md"):
                if resolved.startswith(EXCLUDED_PREFIXES):
                    anchors = scan((root / resolved).read_text(encoding="utf-8"))[1]
                else:
                    anchors = parsed(resolved)[1]
                if unquote(fragment) not in anchors:
                    failures.append(f"{document}:{line}: {target} (no such anchor)")

    if INDEX in file_set:
        # Only links the index renders count toward coverage; every destination is still checked above.
        linked = {resolve(INDEX, target.partition("#")[0])
                  for target in rendered_targets((root / INDEX).read_text(encoding="utf-8"))
                  if target.partition("#")[0] and not SCHEME.match(target) and not target.startswith("//")}
        for guide in documents:
            if guide.startswith(GUIDE_DIRECTORIES) and guide not in linked:
                failures.append(f"{INDEX}:1: {PurePosixPath(guide).relative_to('docs')} (guide not linked from the index)")
    elif any(path.startswith(GUIDE_DIRECTORIES) for path in documents):
        failures.append(f"{INDEX}:1: {INDEX} (documentation index is missing)")
    return failures


def main() -> int:
    from tools.paths import REPO_ROOT
    failures = check(REPO_ROOT, tracked_files(REPO_ROOT))
    for failure in failures:
        print(failure)
    if failures:
        print(f"{len(failures)} broken documentation link(s)")
        return 1
    print("documentation links ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
