"""Build and verify a Muse scheduling package from a pinned season directory.

Reads a pinned season directory (``plan.md``, ``sheet.html`` and the numbered
post media files it references), verifies its ``manifest.sha256`` without
modifying any source file, and writes a self-contained ``for_muse/`` package:

* ``manifest.csv`` / ``manifest.json``
  (``seq,id,post_at,timezone,video,cover,caption_file,alt_text,caption``)
* ``held.csv`` (posts left out on purpose, empty by default)
* ``sheet.html`` dated approval view matching the scheduled ``post_at`` values
* ``START_HERE.md`` with a pause-and-report checkpoint after posts 1 to 3
* ``contact_sheet.jpg`` grid of covers in posting order
* byte-for-byte verified ``posts/<id>/`` copies

``--verify-only`` exits 0 when every package file matches the pinned season and
non-zero on any drift. ``--write-sha256`` (re)writes the season's
``manifest.sha256`` from the pinned files.

Season directory convention
---------------------------
``plan.md`` holds a markdown table
``| NN | date label | post-NN.png | caption |``. ``sheet.html`` holds one
``<figure id="post-NN">`` per post with an ``<img alt="...">`` and a
``<figcaption><time datetime="YYYY-MM-DD">...</time>caption</figcaption>``.
Post media files sit directly in the season directory (``post-01.png`` ...).
``manifest.sha256`` (sha256sum format, ``<digest>  <path>``) lists the pinned
files and their digests.

    python3 -m tools.publishing.muse_package /path/to/season
    python3 -m tools.publishing.muse_package /path/to/season \
        --start-date 2027-01-11 --post-time 12:00 --timezone America/New_York
    python3 -m tools.publishing.muse_package /path/to/season --verify-only
    python3 -m tools.publishing.muse_package /path/to/season --write-sha256
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import html
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

MANIFEST_SHA256 = "manifest.sha256"
OUT_DIR_NAME = "for_muse"
HELD_HEADER = "id,reason"
DEFAULT_POST_TIME = "12:00"
DEFAULT_TIMEZONE = "America/New_York"
THUMB_SIZE = (240, 300)  # exact 4:5 of a 1080 x 1350 cover
CONTACT_COLS = 7

PLAN_ROW = re.compile(
    r"^\|\s*(?P<seq>\d{1,2})\s*\|\s*(?P<label>[^|]*?)\s*\|\s*`(?P<file>[^`]+?)`\s*\|\s*(?P<caption>.*?)\s*\|$",
    re.M,
)
FIGURE = re.compile(
    r'<figure id="(?P<id>post-\d+)">\s*<div class="art">\s*'
    r'<img [^>]*?src="(?P<src>[^"]+?)"[^>]*?alt="(?P<alt>[^"]*?)".*?'
    r'<figcaption><time datetime="(?P<date>\d{4}-\d{2}-\d{2})">[^<]*?</time>(?P<caption>.*?)</figcaption>\s*</figure>',
    re.S | re.I,
)
SHA256_LINE = re.compile(r"^(?P<digest>[0-9a-f]{64})\s+(?P<path>.+)$")
PUBLIC_FIELDS = [
    "seq",
    "id",
    "post_at",
    "timezone",
    "video",
    "cover",
    "caption_file",
    "alt_text",
    "caption",
]


class MusePackageError(RuntimeError):
    """Raised when the pinned season or its package fails a check."""


def sha256_file(path: Path) -> str:
    """The SHA-256 hex digest of a file's bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_post_time(text: str) -> str:
    """Validate and return an ``HH:MM`` post time."""
    try:
        if not re.fullmatch(r"\d{2}:\d{2}", text):
            raise ValueError(text)
        dt.datetime.strptime(text, "%H:%M")
    except ValueError as error:
        raise MusePackageError(f"--post-time must be HH:MM, got {text!r}") from error
    return text


def parse_start_date(text: str) -> dt.date:
    """Validate and return a ``YYYY-MM-DD`` start date."""
    try:
        return dt.date.fromisoformat(text)
    except ValueError as error:
        raise MusePackageError(f"--start-date must be YYYY-MM-DD, got {text!r}") from error


def read_plan(season_dir: Path) -> list[dict]:
    """Read the post table from ``plan.md``: seq, date label, file, caption."""
    plan_path = season_dir / "plan.md"
    if not plan_path.is_file():
        raise MusePackageError(f"missing plan.md in {season_dir}")
    text = plan_path.read_text(encoding="utf-8")
    rows = PLAN_ROW.findall(text)
    if not rows:
        raise MusePackageError(f"no post rows found in {plan_path}")
    posts = []
    for seq, label, file_name, caption in rows:
        posts.append(
            {
                "seq": int(seq),
                "label": label.strip(),
                "file": file_name.strip(),
                "caption": caption.strip(),
            }
        )
    posts.sort(key=lambda p: p["seq"])
    return posts


def read_figures(season_dir: Path) -> dict[str, dict]:
    """Read alt text, date and caption per post id from ``sheet.html``."""
    sheet_path = season_dir / "sheet.html"
    if not sheet_path.is_file():
        raise MusePackageError(f"missing sheet.html in {season_dir}")
    text = sheet_path.read_text(encoding="utf-8")
    figures: dict[str, dict] = {}
    for match in FIGURE.finditer(text):
        pid = match.group("id")
        figures[pid] = {
            "id": pid,
            "src": html.unescape(match.group("src")),
            "alt": html.unescape(match.group("alt")),
            "date": match.group("date"),
            "caption": html.unescape(match.group("caption")).strip(),
        }
    if not figures:
        raise MusePackageError(f"no post figures found in {sheet_path}")
    return figures


def load_season(
    season_dir: Path,
    start_date: dt.date | None,
    post_time: str,
    timezone: str,
) -> list[dict]:
    """Cross-check plan.md against sheet.html and build one record per post.

    ``post_at`` is ``start-date + (seq - 1) days`` at ``post_time`` in
    ``timezone``. The date printed in sheet.html must agree with the computed
    schedule; plan and sheet captions must agree too.
    """
    posts = read_plan(season_dir)
    figures = read_figures(season_dir)
    if start_date is None:
        dated = sorted(
            (f for f in figures.values() if f["date"]), key=lambda f: f["date"]
        )
        if not dated:
            raise MusePackageError("no dated posts in sheet.html; pass --start-date")
        start_date = dt.date.fromisoformat(dated[0]["date"])
    records: list[dict] = []
    for index, post in enumerate(posts, 1):
        seq = index
        pid = Path(post["file"]).stem
        expected_date = start_date + dt.timedelta(days=seq - 1)
        figure = figures.get(pid)
        if figure is None:
            raise MusePackageError(f"sheet.html has no figure for {pid}")
        expected_file = f"{pid}.png"
        if post["file"] != expected_file or figure["src"] != expected_file:
            raise MusePackageError(
                f"file mismatch for {pid}: plan {post['file']!r}, sheet {figure['src']!r}"
            )
        if figure["date"] != expected_date.isoformat():
            raise MusePackageError(
                f"date mismatch for {pid}: sheet {figure['date']} != schedule {expected_date.isoformat()}"
            )
        if post["caption"] != figure["caption"]:
            raise MusePackageError(
                f"caption mismatch for {pid}: plan and sheet disagree"
            )
        media = season_dir / post["file"]
        if not media.is_file():
            raise MusePackageError(f"missing media file {media}")
        records.append(
            {
                "seq": seq,
                "id": pid,
                "post_at": f"{expected_date.isoformat()}T{post_time}",
                "timezone": timezone,
                "video": f"posts/{pid}/{pid}.png",
                "cover": f"posts/{pid}/{pid}.png",
                "caption_file": f"posts/{pid}/caption.txt",
                "alt_text": figure["alt"],
                "caption": post["caption"],
                "_media": media,
                "_date_label": post["label"],
            }
        )
    return records


def pinned_files(season_dir: Path, records: list[dict]) -> list[Path]:
    """The pinned source set: plan.md, sheet.html and every post media file."""
    files: list[Path] = [season_dir / "plan.md", season_dir / "sheet.html"]
    files.extend(rec["_media"] for rec in records)
    seen: set[Path] = set()
    unique: list[Path] = []
    for path in files:
        if path not in seen:
            seen.add(path)
            unique.append(path)
    return unique


def verify_season_manifest(season_dir: Path, records: list[dict], write: bool) -> None:
    """Verify ``manifest.sha256`` against the pinned files, or (re)write it."""
    manifest_path = season_dir / MANIFEST_SHA256
    files = pinned_files(season_dir, records)
    digests = {path: sha256_file(path) for path in files}
    if write:
        lines = [f"{digests[path]}  {path.relative_to(season_dir)}" for path in files]
        manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return
    if not manifest_path.is_file():
        raise MusePackageError(
            f"missing {MANIFEST_SHA256} in {season_dir}; run with --write-sha256 first"
        )
    expected: dict[str, str] = {}
    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = SHA256_LINE.match(line)
        if not match:
            raise MusePackageError(f"unreadable {MANIFEST_SHA256} line: {line!r}")
        expected[match.group("path")] = match.group("digest")
    expected_paths = {path.relative_to(season_dir).as_posix() for path in files}
    missing = expected_paths - set(expected)
    if missing:
        raise MusePackageError(
            f"{MANIFEST_SHA256} does not cover: {', '.join(sorted(missing))}"
        )
    for path in files:
        rel = path.relative_to(season_dir).as_posix()
        actual = digests[path]
        if actual != expected.get(rel):
            raise MusePackageError(
                f"pinned file drifted: {rel} ({actual} != {expected.get(rel)})"
            )


def _thumb(path: Path) -> Image.Image:
    with Image.open(path) as im:
        rgb = im.convert("RGB")
        thumb = ImageOps.fit(rgb, THUMB_SIZE, Image.Resampling.LANCZOS)
    return thumb


def build_contact_sheet(records: list[dict], out_path: Path, season_name: str) -> None:
    """A grid of covers in posting order."""
    count = len(records)
    cols = min(CONTACT_COLS, count)
    rows = (count + cols - 1) // cols
    thumb_w, thumb_h = THUMB_SIZE
    pad = 18
    label_h = 30
    header_h = 80
    margin = 28
    width = margin * 2 + cols * thumb_w + (cols - 1) * pad
    height = margin * 2 + header_h + rows * (thumb_h + label_h + pad)
    canvas = Image.new("RGB", (width, height), (248, 244, 235))
    draw = ImageDraw.Draw(canvas)
    title_font = ImageFont.load_default(size=26)
    sub_font = ImageFont.load_default(size=16)
    label_font = ImageFont.load_default(size=14)
    first = records[0]["post_at"][:10]
    last = records[-1]["post_at"][:10]
    draw.text(
        (margin, margin),
        f"{season_name} — Contact Sheet ({count} posts, {first} – {last})",
        fill=(34, 44, 39),
        font=title_font,
    )
    draw.text(
        (margin, margin + 34),
        "Private draft for Muse scheduling · pinned manifest · do not post before owner approval",
        fill=(76, 92, 82),
        font=sub_font,
    )
    for index, rec in enumerate(records):
        col = index % cols
        row = index // cols
        x = margin + col * (thumb_w + pad)
        y = margin + header_h + row * (thumb_h + label_h + pad)
        canvas.paste(_thumb(rec["_media"]), (x, y))
        draw.rectangle(
            [x, y, x + thumb_w - 1, y + thumb_h - 1], outline=(196, 190, 176), width=1
        )
        draw.text(
            (x + 2, y + thumb_h + 6),
            f"{rec['seq']:02d} · {rec['_date_label']}",
            fill=(34, 44, 39),
            font=label_font,
        )
    canvas.save(out_path, format="JPEG", quality=90, optimize=True)


def render_start_here(records: list[dict], season_name: str, timezone: str) -> str:
    """The publishing instruction sheet shipped inside the package."""
    first = records[0]
    last = records[-1]
    checkpoint = "\n".join(
        f"- `seq` {rec['seq']} (`{rec['id']}`): {rec['post_at']} {timezone}"
        for rec in records[:3]
    )
    lines = [
        f"# {season_name}: posts 1 to {len(records)}",
        "",
        "Read this file first. It is the complete set of instructions.",
        "",
        "**HOLD — PRIVATE DRAFT.** Do not schedule or publish anything until the "
        "owner gives one whole-season approval on `sheet.html` in this folder covering the "
        "full post set, the provisional schedule and the target social account.",
        "",
        "Account: **pending owner choice** (creating or opening a new social "
        "account is an account change that requires the owner's yes once per "
        "account).",
        "",
        "## The job",
        "",
        f"Publish {len(records)} single-media feed posts, one card each, in "
        "order, on the schedule given. Everything needed is in this folder. "
        "Nothing has to be written, edited or decided.",
        "",
        "## Where everything is",
        "",
        "| Path | What |",
        "|---|---|",
        "| `manifest.csv` | The schedule and the full text of every post, one row per post. `manifest.json` holds the same data. |",
        f"| `posts/<id>/<id>.png` | The exact pinned media for that post, byte-for-byte unchanged from the season directory. |",
        "| `posts/<id>/caption.txt` | The caption (same text as the manifest and `../plan.md`). |",
        "| `posts/<id>/alt_text.txt` | The alt text (same text as the manifest and `sheet.html`). |",
        "| `contact_sheet.jpg` | All covers, in posting order, for a visual check. |",
        "| `held.csv` | Posts left out on purpose, with the reason. Empty here (0 held posts). |",
        "",
        "Manifest columns: `seq` (posting order), `id`, `post_at`, `timezone`, "
        "`video`, `cover`, `caption_file`, `alt_text`, `caption`.",
        "",
        "## How to publish each post",
        "",
        "1. Take the next row of `manifest.csv` in `seq` order. Publish it at "
        "`post_at`, timezone given in the `timezone` column.",
        f"2. Feed post with one media item: the file in the `video` column "
        f"(the `cover` column is the same pinned file for single-media posts).",
        "3. Caption: the `caption` column, character for character.",
        "4. Alt text: the `alt_text` column, character for character.",
        "5. After publishing, report the `id` and the time it went out.",
        "",
        "## Do not",
        "",
        "- Rewrite, shorten, translate or add to a caption. No emoji, no extra "
        "hashtags, no call to action, no links.",
        "- Crop, filter, resize or re-export the media.",
        "- Add music, a location, tagged accounts or collaborators.",
        "- Skip, reorder or repeat a post.",
        "- Reply to comments or messages, follow accounts, or change the profile.",
        "",
        "## Checkpoint",
        "",
        f"After the first three posts (`seq` 1 to 3), stop and report the "
        "published `id`s, timestamps and live links to the lane check log so "
        "the lane can verify that the media, captions and alt text match the "
        "approved manifest verbatim. **Do not ask the owner for a second "
        "sign-off**: the owner gives one whole-season approval before "
        "scheduling begins. Resume with `seq` 4 through "
        f"`seq` {len(records)} once the lane confirms the first three posts "
        "match the manifest (or pause to fix any defect found).",
        "",
        checkpoint,
        "",
        "## If something goes wrong",
        "",
        "If a post fails or cannot be published exactly as specified, stop and "
        "report what happened. Do not skip ahead or try a different format.",
        "",
        "## Schedule",
        "",
        f"- Provisional window: {first['post_at'][:10]} through "
        f"{last['post_at'][:10]}, one post daily at {first['post_at'][11:16]}, "
        f"timezone {timezone}.",
        f"- First post: `seq` 1 (`{first['id']}`) on {first['post_at']}.",
        f"- Last post: `seq` {len(records)} (`{last['id']}`) on {last['post_at']}.",
        "",
        "Captions do not contain dates, so the owner can shift all `post_at` "
        "values together before approval without changing any caption, alt "
        "text or media.",
        "",
        "## Notes for the owner",
        "",
        "- Every media file, caption and alt text in this folder comes "
        "verbatim from the pinned season directory. No pinned file was "
        "edited during packaging.",
        "",
    ]
    return "\n".join(lines)


def render_sheet_html(records: list[dict], season_name: str) -> str:
    """A dated approval view matching the scheduled ``post_at`` values."""
    rows = []
    for rec in records:
        when = dt.date.fromisoformat(rec["post_at"][:10])
        day = f"{when.strftime('%b')} {when.day}, {when.year}"
        rows.append(
            f'    <figure id="{rec["id"]}">\n'
            f'      <img src="{rec["video"]}" alt="{html.escape(rec["alt_text"])}" width="1080" height="1350">\n'
            f'      <figcaption><time datetime="{rec["post_at"]}">{day} {rec["post_at"][11:]} {rec["timezone"]}</time>{html.escape(rec["caption"])}</figcaption>\n'
            f"    </figure>"
        )
    first = records[0]["post_at"][:10]
    last = records[-1]["post_at"][:10]
    return "\n".join(
        [
            '<!doctype html>',
            '<html lang="en">',
            '<head>',
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{html.escape(season_name)} — season approval</title>",
            '<style>',
            'body{font-family:system-ui,sans-serif;max-width:76rem;margin:2.5rem auto;padding:0 1rem;line-height:1.5;color:#222c27;background:#f8f4eb}',
            'h1{font:500 clamp(2.2rem,6vw,4.5rem)/1 Georgia,serif;margin-bottom:.3em}',
            'figure{margin:0 0 1.5rem 0;border:1px solid #ddd;background:#fff;padding:1rem}',
            'img{display:block;width:100%;height:auto;max-width:36rem}',
            'figcaption{padding-top:.55rem;font-size:.9rem}',
            'time{display:block;font-weight:700;color:#666}',
            '</style>',
            '</head>',
            '<body>',
            f'<h1>{html.escape(season_name)} — season approval</h1>',
            f'<p>Private draft. {len(records)} posts, one per day, '
            f'{first} – {last}. Dates are provisional until owner approval.</p>',
            '<main>',
            '\n'.join(rows),
            '</main>',
            '</body>',
            '</html>',
            '',
        ]
    )


def write_post_dirs(out_dir: Path, records: list[dict], pinned_digests: dict[Path, str]) -> None:
    """Copy each post's media byte-for-byte and write caption + alt text files."""
    for rec in records:
        pid = rec["id"]
        post_dir = out_dir / "posts" / pid
        post_dir.mkdir(parents=True, exist_ok=True)
        dst_media = post_dir / f"{pid}.png"
        shutil.copyfile(rec["_media"], dst_media)
        if sha256_file(dst_media) != pinned_digests[rec["_media"]]:
            raise MusePackageError(f"copied media digest mismatch for {pid}")
        (post_dir / "caption.txt").write_text(rec["caption"] + "\n", encoding="utf-8")
        (post_dir / "alt_text.txt").write_text(rec["alt_text"] + "\n", encoding="utf-8")


def write_manifests(out_dir: Path, records: list[dict]) -> None:
    """Write manifest.csv and manifest.json with the public fields."""
    rows = [{k: rec[k] for k in PUBLIC_FIELDS} for rec in records]
    with (out_dir / "manifest.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=PUBLIC_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    (out_dir / "manifest.json").write_text(
        json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def build_package(season_dir: Path, out_dir: Path, records: list[dict]) -> None:
    """Write the complete ``for_muse/`` package into ``out_dir``."""
    pinned_digests = {path: sha256_file(path) for path in pinned_files(season_dir, records)}
    resolved_out = out_dir.resolve()
    resolved_season = season_dir.resolve()
    if resolved_out == resolved_season or resolved_out in resolved_season.parents:
        raise MusePackageError(
            f"--out {out_dir} is or contains the pinned season {season_dir}; refusing to delete it"
        )
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "posts").mkdir(parents=True, exist_ok=True)

    write_post_dirs(out_dir, records, pinned_digests)
    write_manifests(out_dir, records)
    (out_dir / "held.csv").write_text(HELD_HEADER + "\n", encoding="utf-8")
    (out_dir / "START_HERE.md").write_text(
        render_start_here(records, season_dir.name, records[0]["timezone"]),
        encoding="utf-8",
    )
    (out_dir / "sheet.html").write_text(
        render_sheet_html(records, season_dir.name), encoding="utf-8"
    )
    build_contact_sheet(records, out_dir / "contact_sheet.jpg", season_dir.name)


def package_digests(out_dir: Path) -> dict[str, str]:
    """Digest of every file in the package, relative paths as keys."""
    return {
        str(path.relative_to(out_dir)): sha256_file(path)
        for path in sorted(p for p in out_dir.rglob("*") if p.is_file())
    }


def verify_package(season_dir: Path, out_dir: Path, records: list[dict]) -> list[str]:
    """Return drift messages describing how ``out_dir`` differs from the pinned season."""
    drifts: list[str] = []
    if not out_dir.is_dir():
        return [f"missing package directory: {out_dir}"]
    required_top = ["START_HERE.md", "manifest.csv", "manifest.json", "contact_sheet.jpg", "held.csv"]
    for name in required_top:
        if not (out_dir / name).is_file():
            drifts.append(f"missing package file: {name}")
    pinned_digests = {path: sha256_file(path) for path in pinned_files(season_dir, records)}

    # manifest.csv / manifest.json must agree with the records and with each other.
    csv_path = out_dir / "manifest.csv"
    json_path = out_dir / "manifest.json"
    csv_rows: list[dict] = []
    json_rows: list[dict] = []
    if csv_path.is_file():
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            csv_rows = list(csv.DictReader(f))
    if json_path.is_file():
        json_rows = json.loads(json_path.read_text(encoding="utf-8"))
    if len(csv_rows) != len(records) or len(json_rows) != len(records):
        drifts.append(
            f"row count mismatch: csv={len(csv_rows)}, json={len(json_rows)}, expected={len(records)}"
        )
    else:
        for rec, crow, jrow in zip(records, csv_rows, json_rows):
            if list(crow.keys()) != PUBLIC_FIELDS or list(jrow.keys()) != PUBLIC_FIELDS:
                drifts.append(f"schema mismatch at row {rec['seq']}")
                continue
            for col in PUBLIC_FIELDS[1:]:
                if crow[col] != str(rec[col]):
                    drifts.append(f"csv {col} mismatch at row {rec['seq']}")
                if jrow[col] != str(rec[col]):
                    drifts.append(f"json {col} mismatch at row {rec['seq']}")
            media = out_dir / rec["video"]
            cap = out_dir / rec["caption_file"]
            alt = out_dir / f"posts/{rec['id']}/alt_text.txt"
            if media.is_file():
                if sha256_file(media) != pinned_digests[rec["_media"]]:
                    drifts.append(f"media digest mismatch for {rec['id']}")
            else:
                drifts.append(f"missing media copy for {rec['id']}")
            if cap.is_file() and cap.read_text(encoding="utf-8").rstrip("\n") != rec["caption"]:
                drifts.append(f"caption.txt mismatch for {rec['id']}")
            if not cap.is_file():
                drifts.append(f"missing caption.txt for {rec['id']}")
            if alt.is_file() and alt.read_text(encoding="utf-8").rstrip("\n") != rec["alt_text"]:
                drifts.append(f"alt_text.txt mismatch for {rec['id']}")
            if not alt.is_file():
                drifts.append(f"missing alt_text.txt for {rec['id']}")

    held_path = out_dir / "held.csv"
    if held_path.is_file():
        with held_path.open("r", encoding="utf-8", newline="") as f:
            held_rows = list(csv.DictReader(f))
        if held_rows:
            drifts.append(f"held.csv is not empty ({len(held_rows)} held row(s))")
    else:
        drifts.append("missing package file: held.csv")

    cs_path = out_dir / "contact_sheet.jpg"
    if cs_path.is_file():
        try:
            with Image.open(cs_path) as cs:
                if cs.size[0] == 0 or cs.size[1] == 0:
                    drifts.append(f"contact sheet is empty: {cs.size}")
        except OSError as error:
            drifts.append(f"contact sheet not a valid image: {error}")
    else:
        drifts.append("missing package file: contact_sheet.jpg")

    # Byte-level comparison against a freshly built expected package.
    tmp = Path(tempfile.mkdtemp(prefix="muse-package-verify-"))
    try:
        build_package(season_dir, tmp, records)
        expected = package_digests(tmp)
        actual = package_digests(out_dir)
        if expected != actual:
            only_expected = set(expected) - set(actual)
            only_actual = set(actual) - set(expected)
            changed = {name for name in set(expected) & set(actual) if expected[name] != actual[name]}
            for name in sorted(only_actual):
                drifts.append(f"unexpected package file: {name}")
            for name in sorted(only_expected):
                drifts.append(f"missing package file: {name}")
            for name in sorted(changed):
                drifts.append(f"package file drifted: {name}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    return drifts


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.publishing.muse_package",
        description="Build and verify a Muse scheduling package from a pinned season directory.",
    )
    parser.add_argument("season", type=Path, help="pinned season directory (plan.md, sheet.html, post media)")
    parser.add_argument("--out", type=Path, default=None, help="where to write for_muse/ (default: <season>/for_muse/)")
    parser.add_argument("--start-date", type=parse_start_date, default=None, help="schedule start date YYYY-MM-DD (default: first date in sheet.html)")
    parser.add_argument("--post-time", type=parse_post_time, default=DEFAULT_POST_TIME, help="daily post time HH:MM (default 12:00)")
    parser.add_argument("--timezone", default=DEFAULT_TIMEZONE, help="timezone for post_at (default America/New_York)")
    parser.add_argument("--verify-only", action="store_true", help="verify an existing package without writing anything")
    parser.add_argument("--write-sha256", action="store_true", help="(re)write the season's manifest.sha256 from the pinned files")
    args = parser.parse_args(argv)

    if args.verify_only and args.write_sha256:
        print("muse_package: --verify-only cannot be combined with --write-sha256 (verify-only writes nothing)", file=sys.stderr)
        return 2

    season_dir: Path = args.season
    if not season_dir.is_dir():
        print(f"muse_package: not a directory: {season_dir}", file=sys.stderr)
        return 2
    out_dir: Path = args.out if args.out is not None else season_dir / OUT_DIR_NAME

    try:
        records = load_season(season_dir, args.start_date, args.post_time, args.timezone)
    except MusePackageError as error:
        print(f"muse_package: {error}", file=sys.stderr)
        return 2

    try:
        verify_season_manifest(season_dir, records, write=args.write_sha256)
    except MusePackageError as error:
        print(f"muse_package: {error}", file=sys.stderr)
        return 2

    if args.verify_only:
        drifts = verify_package(season_dir, out_dir, records)
        if drifts:
            print(f"muse_package: {len(drifts)} drift(s) in {out_dir}", file=sys.stderr)
            for drift in drifts:
                print(f"DRIFT {drift}", file=sys.stderr)
            return 1
        print(f"muse_package: package matches pinned season ({len(records)} posts) -> {out_dir}")
        return 0

    try:
        build_package(season_dir, out_dir, records)
    except MusePackageError as error:
        print(f"muse_package: {error}", file=sys.stderr)
        return 2

    # Re-verify the pinned season was not modified by the build, then verify the package.
    try:
        verify_season_manifest(season_dir, records, write=False)
    except MusePackageError as error:
        print(f"muse_package: {error}", file=sys.stderr)
        return 2
    drifts = verify_package(season_dir, out_dir, records)
    if drifts:
        print(f"muse_package: {len(drifts)} drift(s) in built package", file=sys.stderr)
        for drift in drifts:
            print(f"DRIFT {drift}", file=sys.stderr)
        return 1
    print(f"muse_package: built {len(records)} post(s) -> {out_dir}")
    for top in ["START_HERE.md", "manifest.csv", "manifest.json", "held.csv", "contact_sheet.jpg", "sheet.html"]:
        print(f"  {top}: {sha256_file(out_dir / top)}")
    return 0


if __name__ == "__main__":
    sys.exit(run())
