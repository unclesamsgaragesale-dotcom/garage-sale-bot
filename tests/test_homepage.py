"""Homepage rendering without network, production state or media generation."""
import unittest
from datetime import datetime
import generator as g

NOW = datetime(2026, 12, 28, 14, 12)
AT = NOW.isoformat()
CFG = {"brand": "Uncle Sam's Garage Sale", "handle": "@test", "site_url": "https://example.org"}
LOT = dict(lot="A-2", title="2017 Ford F150", place="Tacoma, WA", posted="2026-12-28",
           confirmed=True, seen=AT, bid=550, bidders=2, closes="2026-12-29T00:00:00",
           url="https://www.gsaauctions.gov/auctions/preview/2", img="truck.jpg")


class Homepage(unittest.TestCase):
    def render(self, picks=(), more=(), snapshot=AT):
        return g.site_html(picks, NOW, CFG, more, snapshot)

    def test_empty_no_snapshot_keeps_directory_and_guides(self):
        html = self.render(snapshot="")
        for text in ['href="browse/"', 'href="how-it-works/"', 'href="como-funciona/"',
                     "No lots confirmed open right now", 'id="more"', 'id="featured" hidden']:
            self.assertIn(text, html)
        self.assertNotIn('href="#signup"', html)

    def test_only_today_is_featured_and_all_slots_are_searchable(self):
        html = self.render([LOT, dict(LOT, lot="B", posted="2026-12-27")],
                           [dict(LOT, lot="C", title="2015 Chevrolet Silverado")])
        first, more = html.split('id="more"')
        self.assertEqual(first.count('<article '), 1)
        self.assertEqual(more.count('<article '), 2)
        self.assertIn('data-id="A-2"', first)
        self.assertIn('value="WA">Washington', first)
        self.assertIn('truck pickup', first)
        self.assertIn('<span>3 open lots</span>', first)

    def test_unknown_bid_does_not_sort_as_a_current_bid(self):
        html = self.render([dict(LOT, confirmed=False)])
        self.assertIn('data-bid=""', html)
        self.assertIn('Availability unconfirmed', html)
        self.assertIn('id="featured" hidden', html)

    def test_missing_image_and_unsafe_title_are_safe(self):
        html = self.render([dict(LOT, title='"><script>bad()</script>' + 'A'*300, img=None,
                                 url="javascript:bad()", place="A & B", bid=0)])
        self.assertNotIn('<script>bad()', html)
        self.assertNotIn('javascript:bad()', html)
        self.assertIn('See listing for photos', html)
        self.assertIn('A &amp; B', html)
        self.assertIn('No bids yet', html)


class Thumbnails(unittest.TestCase):
    def test_upgrade_reuse_and_failed_refresh(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp, patch.object(g, "fetch_photo") as fetch:
            site = Path(tmp)
            path = site / "img/more/A-2.jpg"
            path.parent.mkdir(parents=True)
            Image.new("RGB", (192, 144)).save(path)
            original = path.read_bytes()
            fetch.return_value = None
            self.assertEqual(g.add_more_thumbs([LOT], site)[0]["img"], "more/A-2.jpg")
            self.assertEqual(path.read_bytes(), original)
            fetch.return_value = Image.new("RGB", (1200, 960))
            g.add_more_thumbs([LOT], site)
            with Image.open(path) as img:
                self.assertEqual(img.size, (480, 320))
            fetch.reset_mock()
            g.add_more_thumbs([LOT], site)
            fetch.assert_not_called()
