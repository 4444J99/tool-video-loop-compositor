"""Public site text must not reveal the build machine's absolute paths."""
from pathlib import Path
import shutil
from simvltanea import subprocess_retry as retry
import tempfile
import unittest

from tools.verification.verify_public_site import private_path_fragments, scan_text_files


class PrivatePathScanTests(unittest.TestCase):
    def scan(self, name: str, text: str) -> list[str]:
        with tempfile.TemporaryDirectory() as temp:
            site = Path(temp)
            (site / name).write_text(text, encoding="utf-8")
            errors: list[str] = []
            scan_text_files(site, errors)
            # Report only the file-relative part; the temporary root is not under test.
            return [error.split(": ", 1)[1] for error in errors]

    def test_every_private_root_is_rejected_in_public_text(self):
        cases = {
            "/Users/": "<p>/Users/alice/proofs</p>",
            "/Volumes/": "<p>/Volumes/Archive/proofs</p>",
            "/private/": 'note = "/private/tmp/site";',
            "/home/": "Looked at /home/runner/work/time-moment-brief\n",
            "/var/": "Looked at /var/folders/xy/proofs\n",
            "/tmp/": '{"root": "/tmp/build/site"}',
            "C:\\": '{"root": "C:\\\\Users\\\\alice\\\\site"}',
            "C:/": "<a href='C:/Users/alice/site/index.html'>local</a>",
            "d:\\": "Looked at d:\\builds\\site\n",
            "/volumes/": '<p>"/volumes/archive/proofs"</p>',
            "/opt/": 'cache = "/opt/build/site";',
            "/root/": "Looked at /root/work/site\n",
            "/mnt/": '{"root": "/mnt/disk/site"}',
            "/srv/": "<p>/srv/www/site</p>",
            "/__w/": 'path = "/__w/repo/repo/site";',
        }
        for fragment, text in cases.items():
            for suffix in (".html", ".txt", ".json", ".js"):
                with self.subTest(fragment=fragment, suffix=suffix):
                    errors = self.scan("page" + suffix, text)
                    self.assertTrue(errors, f"{fragment!r} leaked through a {suffix} file")
                    self.assertTrue(all("private" in error for error in errors), errors)

    def test_file_urls_to_drive_paths_are_rejected(self):
        self.assertEqual(private_path_fragments("<a href=\"file:///C:/site\">x</a>"),
                         ["file:///C:"])

    def test_staged_preview_unavailable_note_in_old_form_is_rejected(self):
        """The message format the preview used to publish must not pass."""
        leaked = ("shared engine not found. Looked at the documented sibling layout only:\n"
                  "  /Volumes/Archive4T/Projects/time-moment-brief\n"
                  "  /private/var/folders/xy/time-moment-brief\n")
        errors = self.scan("shared-engine-unavailable.txt", leaked)
        self.assertEqual(sorted(errors), sorted([
            "contains private absolute path '/Volumes/'",
            "contains private absolute path '/private/'",
        ]))

    def test_relative_paths_urls_and_code_are_public(self):
        public = "\n".join((
            '<a href="https://example.org/home/tmp/var/">home</a>',
            '<script src="../var/site/runtime.js"></script>',
            "See var/site/index.html and simvltanea/tmp/notes.",
            "const pick = ready?a:/x/.test(s); const re = {a:/re/};",
            "https://example.org:8080/private/page",
            '<a href="https://example.org/opt/root/mnt/srv/__w/volumes/">dirs</a>',
            "See ../opt/site, ./root/notes and mnt/srv/index.html.",
            "Time 12:30/14:00 and ratio 1:/2.",
            "Shared engine not included in this build (not found at build time); "
            "loops play with their authored framing.",
        ))
        self.assertEqual(private_path_fragments(public), [])
        self.assertEqual(self.scan("index.html", public), [])

    def test_binary_media_suffixes_are_not_scanned_as_text(self):
        self.assertEqual(self.scan("clip.mp4", "/Volumes/Archive/clip"), [])

    def test_iterations_copy_controls_have_names_and_live_statuses(self):
        from html.parser import HTMLParser
        from simvltanea.browser.browser_shell import ITERATIONS_HTML

        class Controls(HTMLParser):
            def __init__(self):
                super().__init__()
                self.buttons = []
                self.statuses = []

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "button" and attrs.get("class") == "copy-link":
                    self.buttons.append(attrs)
                if tag == "span" and attrs.get("class") == "copy-status":
                    self.statuses.append(attrs)

        controls = Controls()
        controls.feed(ITERATIONS_HTML)
        self.assertTrue(controls.buttons)
        self.assertEqual(len(controls.buttons), len(controls.statuses))
        self.assertTrue(all(button.get("type") == "button" and
                            button.get("data-permalink", "").startswith("https://")
                            for button in controls.buttons))
        self.assertTrue(all(status.get("role") == "status" and
                            status.get("aria-live") == "polite"
                            for status in controls.statuses))

    def test_external_version_pages_offer_plain_permanent_catalog_fallbacks(self):
        from simvltanea.browser import ENGINEERED_ITERATIONS, version_page_files

        files = version_page_files()
        external = [item for item in ENGINEERED_ITERATIONS if item["kind"] == "deployment"]
        self.assertEqual(len(external), 8)
        for item in external:
            page = files[f'versions/{item["slug"]}/index.html'].decode()
            expected = f'../../iterations.html#v-{item["slug"]}'
            self.assertIn(expected, page)
            self.assertIn("If the external preview is unavailable", page)
            self.assertIn("preserved external site", page)
            self.assertIn("Last checked by automated page load", page)

    def test_catalog_cards_carry_a_compact_dated_availability_line(self):
        from simvltanea.browser import ENGINEERED_ITERATIONS
        from simvltanea.browser.browser_shell import _iteration_cards

        external = [item for item in ENGINEERED_ITERATIONS if item["kind"] == "deployment"]
        cards = _iteration_cards(ENGINEERED_ITERATIONS)
        self.assertEqual(cards.count('class="availability"'), len(external))
        for item in external:
            self.assertIn(f'datetime="{item["availability"]["last_verified"]}"', cards)
        self.assertIn("automated check", cards)
        self.assertNotIn("does not guarantee playback", cards)


class OfflineStudioTests(unittest.TestCase):
    """A site carrying the Studio's offline worker is refused when the worker's cache name is not its content's."""

    def test_worker_cache_name_must_match_the_site_content(self):
        from simvltanea.browser import stage_studio
        from tools.verification.verify_public_site import validate_offline_studio

        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "site"
            errors: list[str] = []
            validate_offline_studio(site.parent, errors)
            self.assertEqual(errors, [], "a site without the worker is not a Studio build")
            stage_studio(site)
            validate_offline_studio(site, errors)
            self.assertEqual(errors, [])
            (site / "watch.html").write_text("<!doctype html><title>changed</title>", encoding="utf-8")
            validate_offline_studio(site, errors)
            self.assertTrue(any("lists a digest for watch.html" in error for error in errors), errors)

    def test_web_manifest_is_scanned_as_public_text(self):
        from tools.verification.verify_public_site import TEXT_SUFFIXES

        self.assertIn(".webmanifest", TEXT_SUFFIXES)


if __name__ == "__main__":
    unittest.main()


class PublicMediaTagTests(unittest.TestCase):
    """#154: every probed public media file is refused when it carries capture metadata."""

    def test_private_tag_names_are_found_in_format_and_stream_tags(self):
        from tools.verification.verify_public_site import private_media_tags

        clean = {"format": {"tags": {"major_brand": "isom", "encoder": "Lavf"}},
                 "streams": [{"tags": {"handler_name": "VideoHandler", "language": "und", "vendor_id": "0"}}]}
        self.assertEqual(private_media_tags(clean), [])
        tagged = {"format": {"tags": {"location": "+40.7-074.0/", "com.apple.quicktime.make": "Apple"}},
                  "streams": [{"tags": {"creation_time": "2024-05-01T10:00:00Z"}}, {"codec_type": "audio"}]}
        self.assertEqual(private_media_tags(tagged),
                         ["com.apple.quicktime.make", "creation_time", "location"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg prerequisite")
    def test_ffprobe_reports_a_located_clip_and_passes_a_clean_one(self):
        from tools.verification.verify_public_site import ffprobe_json

        with tempfile.TemporaryDirectory() as tmp:
            base = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=64x48:rate=15:duration=1",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
            clean, located = Path(tmp) / "clean.mp4", Path(tmp) / "located.mp4"
            retry.run([*base, str(clean)], check=True, capture_output=True)
            retry.run([*base, "-metadata", "location=+40.7128-074.0060/", str(located)],
                      check=True, capture_output=True)
            errors: list[str] = []
            self.assertIsNotNone(ffprobe_json(clean, "clean", errors))
            self.assertEqual(errors, [])
            self.assertIsNotNone(ffprobe_json(located, "located", errors))
            self.assertEqual(len(errors), 1)
            self.assertIn("location", errors[0])
