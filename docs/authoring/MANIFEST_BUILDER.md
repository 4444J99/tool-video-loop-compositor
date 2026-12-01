# Manifest builder

`tools.media.build_library_manifest` turns any folder of video clips into a
library the Studio can play. It needs no Photos export and no tags. Point it at a
folder and it writes the `library/` directory the Studio reads.

```bash
python3 -m tools.media.build_library_manifest /path/to/clips --out /path/to/library
python3 -m tools.media.build_library_manifest /path/to/clips --out /path/to/library --dry-run
```

To play the library, stage it beside the Studio and serve the site:

```bash
python3 -m tools.publishing.stage_library_site --studio-out var/site/studio \
    --library /path/to/library --site var/site/deploy
```

## What it writes

```text
<out>/manifest.json       schema simvltanea.public-demo/1, clips sorted by id
<out>/clips/<id>.mp4      the proxy each clip plays as
<out>/thumbs/<id>.jpg     a still from the middle of the proxy
<out>.cache.json          the incremental cache, beside the library (not inside it)
```

Each proxy follows the public-demo recipe in `build_public_demo`. It is H.264
`yuv420p` with the long side at most 480 px after rotation. Sound is AAC 64k mono,
or there is no audio stream with `--audio mute`. Metadata is stripped and the file
is `+faststart`. Each proxy is probed again after it is encoded and refused on any
doubt. A thumbnail is a JPEG of the middle frame, with the long side at most 160 px
and no EXIF.

Each manifest entry holds these facts:

| Field | Meaning |
| --- | --- |
| `id` | First 12 hex digits of the proxy's SHA-256; the Studio checks it again before playing |
| `file` | `clips/<id>.mp4` |
| `width`, `height`, `orientation` | Displayed proxy size; portrait when taller than wide |
| `bytes`, `duration_seconds` | Proxy size and duration |
| `has_audio` | Whether the proxy has a sound stream that is not silent |
| `lufs_integrated` | Integrated loudness (ITU-R BS.1770 with EBU R128 gates); null for silence or very short sound |
| `peak_dbfs` | Sample peak; null for silence |
| `envelope_hz`, `rms_envelope` | A coarse loudness envelope: RMS per 100 ms, from 0 to 1 |
| `thumbnail` | `thumbs/<id>.jpg` |
| `tags` | Empty keyword, mood, shot and palette fields, the same shape the tagged libraries use |

No file name, folder name or path from the source reaches the manifest.

## Stable ids

An id comes from content alone, so renaming or moving a source file keeps its id.
The cache records what each source content produced, keyed by the source's
SHA-256. A renamed file is hashed, found in the cache and reused without an
encode. Two files with identical content become one clip, because the library
never duplicates a clip.

## Incremental runs

A second run processes only new or changed clips:

- A file whose size and modification time match the cache is not even hashed.
- A file whose content was seen before is not encoded again. This holds when it
  was renamed or moved, as long as its proxy and thumbnail are still in the
  library and unchanged: the proxy must still hash to its id, and the
  thumbnail to the SHA-256 the cache recorded when it was written, and still
  be a whole JPEG.
- A file that failed before (unreadable, HDR, too short) is reported again from
  the cache and is not retried until its content changes.
- A clip whose source is gone, or whose content changed, leaves the manifest, and
  its proxy and thumbnail are deleted.

File records (size, time and hash) belong to one source folder. Pointing the same
cache at another folder hashes that folder's files again, but content it has
already seen is still not encoded again.

A cache made with another `--audio` setting, FFmpeg build or recipe version keeps
its file hashes but encodes again. The FFmpeg build is the whole
`ffmpeg -version` output, so a build with the same version number but other
configure flags or codec libraries also encodes again. Deleting the cache is safe, because the next
run hashes and encodes everything once more.

## Deterministic output

The same folder gives the same bytes. The manifest is sorted JSON, proxies are
encoded with FFmpeg's bitexact flags, and audio is measured single-threaded. The
same FFmpeg build is needed for the same bytes, because another encoder version
may produce other proxy bytes and so other ids.

## Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--out` | required | Library directory to create or update |
| `--cache` | `<out>.cache.json` | Cache file outside `--out`; a new file or a cache this command wrote, never a clip |
| `--recursive` | off | Also scan subfolders; hidden files and folders are skipped |
| `--audio` | `keep` | `keep` for AAC mono proxies, `mute` for silent ones |
| `--dry-run` | off | Hash and compare with the cache only; write nothing |

The extensions read are `.mov`, `.mp4`, `.m4v`, `.mkv`, `.webm`, `.avi`, `.3gp`,
`.mpg` and `.mpeg`, in any letter case. `--out` may sit inside the source folder,
because the scan skips it. It must not be the source folder or contain it. An
existing `--out` must be empty or a library this command wrote. Any other entry,
a linked `clips/` or `thumbs/`, or a file this command did not name is refused, so
a wrong path is never written into. A source subfolder that cannot be read stops the run before
the library changes, so its clips are never mistaken for deleted ones. A damaged
proxy is encoded again. A build that ends with no playable clips
leaves an empty `--out`, which the next run accepts.

The report is JSON on standard output. It holds counts (`scanned`, `hashed`,
`encoded`, `reused`, `duplicates`, `failed`, `removed`, `in_manifest`),
`failed_by_reason`, and `failed_files`, the source names that could not become
clips. Exit codes are 0 for success, even when some clips were refused, and 2 for
bad arguments, missing FFmpeg or an output that is not a library. Exit code 3
means the finished library failed the Studio's manifest contract, and 5 means a
local file error.

## Verification

`tools/media/test_build_library_manifest.py` builds tiny generated clips and
checks every manifest fact. It also checks byte-identical rebuilds, incremental
runs that encode only new content, ids that survive renames and moves, pruning,
refusals, staging beside the Studio and boomerang variants. Every library is also
checked with `stage_library_site.check_library`, the same rules the Studio applies
before it trusts a manifest.
