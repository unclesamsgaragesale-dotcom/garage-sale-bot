"""The results ledger must outlive the sources it is built from. No network, no real state."""

import json
import tempfile
import unittest
from pathlib import Path

import ledger


class Ledger(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "state").mkdir()
        folder = self.root / "out" / "2026-12-29" / "01-truck"
        folder.mkdir(parents=True)
        (folder / "captions.json").write_text(json.dumps({"youtube_title": "2018 Ford F-150"}))
        (folder.parent / "manifest.json").write_text(json.dumps([{"lot": "A", "folder": "out/2026-12-29/01-truck"}]))
        self.put("tracked", {"A": {"category": "VEHICLE", "opening": "story", "hook": "agency", "voice": True, "seconds": 11.6}})
        self.put("published", {"A@tiktok": {"buffer_post": "1", "due": "2026-12-29T13:00:00.000Z", "mode": "live"},
                               "T@youtube": {"buffer_post": "2", "due": "2026-12-29T13:00:00.000Z", "mode": "test"}})

    def put(self, name, data):
        (self.root / "state" / f"{name}.json").write_text(json.dumps(data))

    def read(self, when, views):
        self.put("metrics", {"collected": when, "posts": {"A@tiktok": {"views": views, "averageTimeWatched": 4}}})
        return ledger.update(self.root)

    def row(self):
        return json.loads((self.root / "state" / "results.json").read_text())["A@tiktok"]

    def test_how_it_was_made_is_recorded_and_tests_are_left_out(self):
        self.assertEqual(self.read("2026-12-29T18:00:00+00:00", 10), (1, 1, 0))
        self.assertEqual(self.row()["made"], {"day": "2026-12-29", "slot": 1, "kind": "pick", "service": "tiktok", "category": "VEHICLE",
                                              "opening": "story", "hook": "agency", "voice": True, "seconds": 11.6})
        self.assertEqual(list(self.row()["readings"]), ["last"])

    def test_48h_reading_waits_for_48_real_hours_and_then_never_changes(self):
        self.read("2026-12-31T12:59:00+00:00", 100)
        self.assertNotIn("48h", self.row()["readings"])
        self.read("2026-12-31T13:00:00+00:00", 150)
        self.read("2027-01-02T13:00:00+00:00", 400)
        self.assertEqual((self.row()["readings"]["48h"]["views"], self.row()["readings"]["last"]["views"]), (150, 400))

    def test_survives_tracking_and_results_expiring(self):
        self.read("2026-12-31T14:00:00+00:00", 150)
        before = self.row()
        self.put("tracked", {})
        self.put("metrics", {"collected": "2027-02-10T13:00:00+00:00", "posts": {}})
        ledger.update(self.root)
        self.assertEqual(self.row(), before)

    def test_later_changes_to_tracking_do_not_rewrite_the_assignment(self):
        self.read("2026-12-29T18:00:00+00:00", 10)
        self.put("tracked", {"A": {"category": "BOAT", "opening": "guess"}})
        self.read("2026-12-30T18:00:00+00:00", 20)
        self.assertEqual((self.row()["made"]["opening"], self.row()["made"]["category"]), ("story", "VEHICLE"))

    def test_post_without_results_is_still_recorded(self):
        ledger.update(self.root)
        self.assertEqual(self.row()["readings"], {})


if __name__ == "__main__":
    unittest.main()
