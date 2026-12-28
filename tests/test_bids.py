"""Bids must agree everywhere and be as fresh as the last feed. No network, no real state.

    ../.venv/bin/python -m unittest discover -s tests -t .
"""

import json
import re
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import generator as g
import newsletter
import seo
import sold

CFG = {"brand": "UNCLE SAM'S GARAGE SALE", "handle": "@x", "site_url": "https://example.com", "posts_per_day": 3,
       "hashtags": ["#a"], "contact_email": "x@example.com"}
NOW = datetime(2026, 12, 28, 8, 2)


def lot(n, name="2018 Ford F-150", bid=1000, bidders=3, closes="2026-12-31", **extra):
    return {"SaleNo": "1-1-QSC-I-27-000", "LotNo": f"{n:03d}", "ItemName": name, "HighBidAmount": str(bid), "BiddersCount": str(bidders),
            "AucEndDt": closes, "PropertyCity": "San Diego", "PropertyState": "CA", "ItemDescURL": f"https://www.gsaauctions.gov/auctions/preview/{n}",
            "ImageURL": "https://example.com/x.jpg", "AuctionStatus": "Active", **extra}


def card(l, posted="2026-12-25", **extra):
    return {**g.site_entry(l, posted, "x.jpg"), **extra}


class Site(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def build(self, old, feed_lots, now=NOW, new=(), more=None):
        (self.dir / "lots.json").write_text(json.dumps(old))
        feed = None if feed_lots is None else {g.lot_id(l): l for l in feed_lots}
        g.build_site(self.dir, list(new), now, CFG, more, feed)
        return json.loads((self.dir / "lots.json").read_text()), (self.dir / "index.html").read_text()

    def home_bid(self, html, n):
        block = html[html.index(f"preview/{n}"):]
        return re.search(r'class="bid">([^<]+)', block)[1], re.search(r'class="bidnote">([^<]+)', block)[1]

    def test_changed_bid_is_the_same_on_home_and_search_pages(self):
        now_lot = lot(1, bid=12100, bidders=9)
        cards, html = self.build([card(lot(1, bid=5800))], [now_lot])
        seo.build(self.dir, [now_lot], NOW, CFG)
        page = (self.dir / "s" / "ca" / "index.html").read_text()
        self.assertEqual(self.home_bid(html, 1), ("$12,100", "current bid · 9 bidders"))
        self.assertIn("$12,100", page)
        self.assertNotIn("$5,800", html + page)
        self.assertEqual(g.bid_conflicts(self.dir, {g.lot_id(now_lot): now_lot}), [])

    def test_corrected_lower_bid_replaces_the_higher_one(self):
        cards, html = self.build([card(lot(1, bid=9000))], [lot(1, bid=4000)])
        self.assertEqual(self.home_bid(html, 1)[0], "$4,000")

    def test_extension_is_followed(self):
        cards, _ = self.build([card(lot(1, closes="2026-12-27"))], [lot(1, closes="2027-01-02")])
        self.assertEqual(cards[0]["closes"][:10], "2027-01-02")

    def test_date_only_close_stays_through_its_day(self):
        cards, _ = self.build([card(lot(1, closes="2026-12-28"))], [lot(1, closes="2026-12-28")])
        self.assertEqual(len(cards), 1)
        cards, _ = self.build(cards, [], now=datetime(2026, 12, 29, 8, 2))
        self.assertEqual(cards, [])

    def test_timed_close_ends_at_its_time(self):
        cards, _ = self.build([card(lot(1, closes="2026-12-28T07:00:00"))], [lot(1, closes="2026-12-28T07:00:00")])
        self.assertEqual(cards, [])

    def test_lot_missing_from_the_feed_is_labelled_with_its_age(self):
        old = card(lot(1, bid=5000), seen="2026-12-26T08:02")
        cards, html = self.build([old, card(lot(2))], [lot(2, bid=700)])
        self.assertEqual(self.home_bid(html, 1), ("$5,000", "last bid we saw, Dec 26 · 3 bidders"))
        self.assertEqual(self.home_bid(html, 2)[1], "current bid · 3 bidders")

    def test_old_card_without_seen_uses_its_post_date(self):
        _, html = self.build([card(lot(1, bid=5000)), card(lot(2))], [lot(2)])
        self.assertIn("last bid we saw, Dec 25", self.home_bid(html, 1)[1])

    def test_rebuild_without_a_feed_changes_nothing_and_keeps_the_time(self):
        _, first = self.build([card(lot(1))], [lot(1, bid=2222)])
        before = (self.dir / "lots.json").read_text()
        g.build_site(self.dir, [], datetime(2026, 12, 28, 14, 30), CFG, None)
        after = (self.dir / "index.html").read_text()
        self.assertEqual(before, (self.dir / "lots.json").read_text())
        self.assertIn("Bids as of Mon, Dec 28, 8:02 AM ET", after)

    def test_conflicts_are_reported(self):
        self.build([card(lot(1, bid=5800))], None)
        self.assertEqual(len(g.bid_conflicts(self.dir, {g.lot_id(lot(1)): lot(1, bid=12100)})), 1)


class Tracking(unittest.TestCase):
    def test_highest_and_latest_are_kept_apart(self):
        a = lot(1, bid=1000)
        t = sold.update({}, [a], [(a, "out/x", {"opening": "story"})], "2026-12-26")
        t = sold.update(t, [lot(1, bid=9000, bidders=8)], [], "2026-12-27")
        t = sold.update(t, [lot(1, bid=4000, bidders=5)], [], "2026-12-28")
        r = t[g.lot_id(a)]
        self.assertEqual((r["start_bid"], r["bid"], r["latest_bid"], r["seen"]), (1000, 9000, 4000, "2026-12-28"))
        self.assertEqual((sold.final_view(r)["bid"], sold.final_view(r)["bidders"]), (4000, 5))
        self.assertEqual(r["opening"], "story")

    def test_records_from_before_this_change_still_work(self):
        self.assertEqual(sold.final_view({"bid": 700, "bidders": 2})["bid"], 700)


class Email(unittest.TestCase):
    def test_lots_missing_from_the_latest_feed_are_left_out(self):
        fresh, stale = card(lot(1), seen="2026-12-28T08:02"), card(lot(2, "2019 Ram 2500"), seen="2026-12-26T08:02")
        chosen, _ = newsletter.pick([fresh, stale], NOW, 8, 2)
        self.assertEqual([e["lot"] for _, _, e in chosen], [fresh["lot"]])


if __name__ == "__main__":
    unittest.main()
