import json
from html.parser import HTMLParser
from pathlib import Path
import struct
import tempfile
import unittest

from simvltanea.browser.browser_studio import studio_files
from tools.paths import REPO_ROOT
from tools.publishing.launch_files import png_chunk_types, write_launch_files
from tools.publishing.site_feeds import sitemap_paths
from tools.verification.verify_privacy import load_denylist, scan_text


class Gallery(HTMLParser):
    def __init__(self, data):
        super().__init__()
        self.ids = []
        self.links = []
        self.images = []
        self.dates = []
        self.scripts = 0
        self.feed(data.decode())

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "a":
            self.links.append(a["href"])
        if tag == "img":
            self.images.append(a)
        if tag == "time":
            self.dates.append(a["datetime"])
        self.scripts += tag == "script"


class ProcessPicturesTests(unittest.TestCase):
    def test_launch_build_stages_the_gallery_and_every_reviewed_picture(self):
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder)
            write_launch_files(site, [])
            page = site / "process/pictures/index.html"
            self.assertTrue(page.is_file(), "The Process Pictures route is missing")
            gallery = Gallery(page.read_bytes())
            process = Gallery(studio_files()["process.html"])
            self.assertIn("/process/pictures/", process.links)
            self.assertIn("process/pictures/", sitemap_paths((site / "sitemap.xml").read_bytes()))
            self.assertEqual(gallery.scripts, 0)

            raw_config = (REPO_ROOT / "config/process-pictures.json").read_text()
            self.assertEqual(scan_text(raw_config, load_denylist(REPO_ROOT)), [])
            config = json.loads(raw_config)
            evidence = REPO_ROOT / "evidence/visual-proof"
            inventory = {path.relative_to(evidence).as_posix()
                         for path in evidence.rglob("*") if path.suffix.lower() in {".png", ".jpg", ".jpeg",
                                                                                ".webp", ".gif", ".svg", ".avif"}}
            self.assertEqual(inventory, config["pictures"].keys() | config["omit"].keys())
            self.assertFalse(config["pictures"].keys() & config["omit"].keys())
            self.assertTrue(all(reason.strip() for reason in config["omit"].values()))
            originals = [href for href in gallery.links if href.startswith("/visual-proof/")]
            self.assertCountEqual(originals, ["/visual-proof/" + name for name in config["pictures"]])
            self.assertEqual(len(gallery.images), len(originals))
            for name in originals:
                with self.subTest(original=name):
                    original = (site / name.lstrip("/")).read_bytes()
                    self.assertEqual(original, (evidence / name.removeprefix("/visual-proof/")).read_bytes())
                    self.assertLessEqual(set(png_chunk_types(original)), {"IHDR", "IDAT", "IEND", "PLTE", "pHYs"})
            for attrs in gallery.images:
                with self.subTest(image=attrs["src"]):
                    thumb = (site / attrs["src"].lstrip("/")).read_bytes()
                    self.assertEqual(struct.unpack(">II", thumb[16:24]), (int(attrs["width"]), int(attrs["height"])))
                    self.assertTrue(attrs["alt"].strip())
                    self.assertFalse(attrs["alt"].lower().endswith(".png"))
                    self.assertEqual(attrs["loading"], "lazy")

            self.assertEqual(len(gallery.dates), len(originals))
            self.assertEqual(gallery.dates, sorted(gallery.dates))
            self.assertIn("2026-11-07", gallery.dates)  # Original modular instrument.
            self.assertIn("2026-12-01", gallery.dates)  # Launch captures.
            share_links = [href[1:] for href in gallery.links if href.startswith("#")]
            self.assertEqual(len(share_links), len(originals))
            self.assertEqual(len(set(share_links)), len(originals))
            self.assertTrue(set(share_links) <= set(gallery.ids))
            timeline_links = [href.split("#", 1)[1] for href in gallery.links if href.startswith("/process.html#")]
            self.assertEqual(len(timeline_links), len(originals))
            self.assertTrue(set(timeline_links) <= set(process.ids))


    def test_unreviewed_evidence_is_refused_until_explicitly_omitted(self):
        from tools.publishing.process_pictures import load_pictures

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            evidence = root / "visual-proof"
            evidence.mkdir()
            (evidence / "unreviewed.jpg").touch()
            data = {"schema": "simvltanea.process-pictures/1", "pictures": {}, "omit": {}}
            config = root / "config.json"
            config.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "inventory mismatch: unreviewed.jpg"):
                load_pictures(config, evidence)

            data["omit"]["unreviewed.jpg"] = ""
            config.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "needs a reason"):
                load_pictures(config, evidence)

            data["omit"]["unreviewed.jpg"] = "Provenance is unknown."
            config.write_text(json.dumps(data))
            self.assertEqual(load_pictures(config, evidence), [])
