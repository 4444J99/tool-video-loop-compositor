import tempfile
import unittest
from pathlib import Path

from simvltanea import deployment_catalog as catalog
from simvltanea import media_metadata as media

# A minimal MP4-ish file: an empty eight-byte ilst box, then a free box holding video bytes.
EMPTY_ILST = b"\x00\x00\x00\x08ilst"
VIDEO = b"\x00\x00\x00\x0cfree" + b"\x9a\x00\x11xyz"  # looks like, but is not, the \xa9xyz marker
CLEAN_FILE = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + EMPTY_ILST + VIDEO
CLEAN_PROBE = {"streams": [{"tags": {"handler_name": "VideoHandler", "language": "und", "vendor_id": "[0][0][0][0]",
                                    "encoder": "Lavc libx264"}},
                           {"tags": {"handler_name": "SoundHandler", "encoder": "Lavc aac"}}],
               "format": {"tags": {"major_brand": "isom", "minor_version": "512", "compatible_brands": "isomiso2"}}}


class MetadataProblemTests(unittest.TestCase):
    def scan(self, data, blob=CLEAN_FILE, directory=None):
        directory = directory or tempfile.TemporaryDirectory()
        path = Path(directory.name) / 'out.mp4'
        path.write_bytes(blob)
        return media.metadata_problem(path, data)

    def test_clean_probe_and_clean_bytes_pass(self):
        self.assertIsNone(self.scan(CLEAN_PROBE))

    def test_missing_or_empty_probe_sections_pass_the_tag_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'out.mp4'
            path.write_bytes(CLEAN_FILE)
            for data in ({}, {"streams": None}, {"format": None}, {"streams": [{}], "format": {}}):
                self.assertIsNone(media.metadata_problem(path, data), data)

    def test_every_allowed_stream_tag_value_passes(self):
        for key, values in media.ALLOWED_STREAM_TAGS.items():
            for value in values:
                data = {"streams": [{"tags": {key: value}}], "format": {}}
                self.assertIsNone(self.scan(data), (key, value))

    def test_disallowed_stream_tag_value_is_reported(self):
        for tags in ({"encoder": "Lavc libx264.1"}, {"language": "eng"}, {"handler_name": "OtherHandler"},
                     {"creation_time": "2026-01-01T00:00:00Z"}, {"make": "Apple"}):
            data = {"streams": [{"tags": {}}], "format": {}}
            data["streams"][0]["tags"] = tags
            self.assertEqual(self.scan(data), "unexpected stream tag", tags)

    def test_a_later_stream_with_a_bad_tag_is_reported(self):
        data = dict(CLEAN_PROBE, streams=CLEAN_PROBE["streams"] + [{"tags": {"encoder": "x264"}}, {"codec_type": "audio"}])
        self.assertEqual(self.scan(data), "unexpected stream tag")

    def test_every_allowed_container_tag_passes(self):
        for key in media.ALLOWED_FORMAT_TAGS:
            data = {"format": {"tags": {key: "x"}}}
            self.assertIsNone(self.scan(data), key)

    def test_any_other_container_tag_is_reported(self):
        for key in ("encoder", "creation_time", "com.apple.quicktime.location.ISO6709", ""):
            self.assertEqual(self.scan({"format": {"tags": {key: "x"}}}), "unexpected container tag", key)

    def test_stream_tags_are_checked_before_container_tags(self):
        data = {"streams": [{"tags": {"encoder": "Lavc libx264.1"}}], "format": {"tags": {"encoder": "x"}}}
        self.assertEqual(self.scan(data), "unexpected stream tag")

    def test_every_forbidden_marker_in_the_file_is_reported(self):
        for marker in media.FORBIDDEN_BYTES:
            blob = b"\x00\x00\x00\x10free" + marker + b"\x00" + CLEAN_FILE
            self.assertEqual(self.scan(CLEAN_PROBE, blob), "metadata marker in file bytes", marker)

    def test_marker_looking_video_bytes_are_not_reported(self):
        # b"\x9a\x00\x11xyz" shares its tail with b"\xa9xyz" and must not trip the scan.
        self.assertIn(b"xyz", VIDEO)
        self.assertNotIn(b"\xa9xyz", VIDEO)
        self.assertIsNone(self.scan(CLEAN_PROBE))

    def test_several_empty_ilist_boxes_pass(self):
        blob = CLEAN_FILE + VIDEO + EMPTY_ILST + EMPTY_ILST
        self.assertIsNone(self.scan(CLEAN_PROBE, blob))

    def test_a_non_empty_ilist_box_is_reported(self):
        blob = CLEAN_FILE + b"\x00\x00\x00\x1cilst" + b"\x00\x00\x00\x18\xc2\xa9too" + b"data" + b"\x00\x00\x00\x04"
        self.assertEqual(self.scan(CLEAN_PROBE, blob), "non-empty metadata item list")

    def test_an_ilist_box_with_a_non_eight_byte_size_is_reported_even_before_an_empty_one(self):
        blob = b"\x00\x00\x00\x40ilst" + b"\x00" * 60 + EMPTY_ILST + VIDEO
        self.assertEqual(self.scan(CLEAN_PROBE, blob), "non-empty metadata item list")

    def test_the_word_ilist_in_the_first_four_bytes_has_no_size_field_and_is_reported(self):
        self.assertEqual(self.scan(CLEAN_PROBE, b"ilst" + VIDEO), "non-empty metadata item list")

    def test_an_empty_ilist_box_at_the_start_of_the_file_passes(self):
        self.assertIsNone(self.scan(CLEAN_PROBE, EMPTY_ILST + VIDEO))

    def test_a_marker_is_reported_before_an_ilist_problem(self):
        blob = EMPTY_ILST + b"com.apple" + b"\x00\x00\x00\x40ilst"
        self.assertEqual(self.scan(CLEAN_PROBE, blob), "metadata marker in file bytes")

    def test_an_empty_file_cannot_be_memory_mapped_and_is_reported_as_unscannable(self):
        # mmap refuses a zero-length file with ValueError, which the scan treats like an unreadable one.
        self.assertEqual(self.scan(CLEAN_PROBE, b""), "cannot scan output metadata")

    def test_a_missing_file_is_reported_as_unscannable(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(media.metadata_problem(Path(directory) / 'absent.mp4', CLEAN_PROBE),
                             "cannot scan output metadata")

    def test_a_file_that_cannot_be_memory_mapped_is_reported_as_unscannable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'pipe'
            path.write_bytes(CLEAN_FILE)
            original = Path.open
            error = OSError("nope")

            def refuse(self, *args, **kwargs):
                if self == path:
                    raise error
                return original(self, *args, **kwargs)

            Path.open = refuse
            try:
                self.assertEqual(media.metadata_problem(path, CLEAN_PROBE), "cannot scan output metadata")
            finally:
                Path.open = original

    def test_tag_checks_do_not_open_the_file(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(media.metadata_problem(Path(directory) / 'absent.mp4', {"format": {"tags": {"encoder": "x"}}}),
                             "unexpected container tag")

    def test_scan_errors_do_not_hide_a_bad_probe(self):
        # The probe verdict comes first, so an unreadable file never masks a tag problem.
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(media.metadata_problem(Path(directory) / 'absent.mp4', {"streams": [{"tags": {"encoder": "x"}}]}),
                             "unexpected stream tag")


class DeploymentCatalogTests(unittest.TestCase):
    def test_the_catalog_is_a_tuple_of_eight_deployments(self):
        self.assertIsInstance(catalog.DEPLOYED_ITERATIONS, tuple)
        self.assertEqual(len(catalog.DEPLOYED_ITERATIONS), 8)
        for entry in catalog.DEPLOYED_ITERATIONS:
            self.assertIsInstance(entry, dict)

    def test_every_entry_has_exactly_the_documented_fields_filled_in(self):
        fields = {"slug", "title", "date", "committed_at", "kind", "revision", "url", "description"}
        for entry in catalog.DEPLOYED_ITERATIONS:
            self.assertEqual(set(entry), fields, entry.get("slug"))
            for key, value in entry.items():
                self.assertIsInstance(value, str, (entry.get("slug"), key))
                self.assertTrue(value, (entry.get("slug"), key))

    def test_every_entry_is_a_source_pinned_deployment(self):
        for entry in catalog.DEPLOYED_ITERATIONS:
            slug = entry["slug"]
            self.assertEqual(entry["kind"], "deployment", slug)
            self.assertRegex(entry["slug"], r"^[a-z0-9]+(-[a-z0-9]+)*$", slug)
            self.assertRegex(entry["revision"], r"^[0-9a-f]{40}$", slug)
            self.assertRegex(entry["date"], r"^\d{4}-\d{2}-\d{2}$", slug)
            self.assertRegex(entry["committed_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", slug)
            self.assertEqual(entry["committed_at"][:10], entry["date"], slug)
            self.assertEqual(entry["title"], entry["title"].strip(), slug)
            self.assertEqual(entry["description"], entry["description"].strip(), slug)
            self.assertTrue(entry["description"].endswith("."), slug)

    def test_every_url_is_a_unique_https_pages_dev_deployment(self):
        urls = [entry["url"] for entry in catalog.DEPLOYED_ITERATIONS]
        self.assertEqual(len(set(urls)), len(urls))
        for entry in catalog.DEPLOYED_ITERATIONS:
            self.assertRegex(entry["url"], r"^https://[0-9a-f]{8}\.loop-compositor-studio\.pages\.dev/([a-z]*\.html)?$", entry["slug"])

    def test_slugs_and_revisions_are_unique(self):
        for key in ("slug", "revision", "committed_at"):
            values = [entry[key] for entry in catalog.DEPLOYED_ITERATIONS]
            self.assertEqual(len(set(values)), len(values), key)

    def test_known_entries(self):
        first, last = catalog.DEPLOYED_ITERATIONS[0], catalog.DEPLOYED_ITERATIONS[-1]
        self.assertEqual(first["slug"], "continuous-studio")
        self.assertEqual(first["url"], "https://c1054351.loop-compositor-studio.pages.dev/")
        self.assertEqual(last["slug"], "parallel-workspace")
        self.assertEqual(last["url"], "https://bf6d702a.loop-compositor-studio.pages.dev/workspace.html")
        self.assertIn("lab.html", catalog.DEPLOYED_ITERATIONS[3]["url"])


if __name__ == '__main__':
    unittest.main()
