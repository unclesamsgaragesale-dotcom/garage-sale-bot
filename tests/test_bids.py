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


class SiteCase(unittest.TestCase):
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


class Site(SiteCase):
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
        self.assertIn("Availability unconfirmed", html)
        self.assertIn("<span>1 open lot</span>", html)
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


class Unconfirmed(SiteCase):
    """Astra's six cases (bridge discussion 229121f4): a lot is open and its bid current only if the latest feed listed it today."""
    LATER = datetime(2026, 12, 28, 12, 0)

    def check(self, cards, html, n, fresh, now=NOW):
        """The card, the open count and the email must all agree."""
        note = self.home_bid(html, n)[1]
        self.assertEqual(note.startswith("current bid") or note == "current bid · Be the first", fresh, note)
        chosen, _ = newsletter.pick(cards, g.load_snapshot(self.dir), now, 8, 2)
        self.assertEqual(g.lot_id(lot(n)) in [e["lot"] for _, _, e in chosen], fresh)

    def test_1_only_card_is_two_days_old(self):
        old = card(lot(1, bid=5000), seen="2026-12-26T08:02:00", confirmed=True)
        for feed in ([], [lot(9)]):
            cards, html = self.build([old], feed)
            self.check(cards, html, 1, False)
            self.assertEqual(self.home_bid(html, 1), ("$5,000", "last bid we saw, Dec 26 · 3 bidders"))
            # the total covers the whole directory, so the other lot counts and this one does not
            self.assertIn("<span>1 open lot</span>" if feed else "No lots confirmed open right now", html)

    def test_2_rebuild_the_next_day_without_a_feed(self):
        cards, _ = self.build([card(lot(1))], [lot(1)], now=datetime(2026, 12, 27, 8, 2))
        tomorrow, html = self.build(cards, None)
        self.assertEqual(tomorrow, cards)
        self.check(tomorrow, html, 1, False)
        self.assertIn("Bids as of Sun, Dec 27, 8:02 AM ET", html)
        self.assertIn("No lots confirmed open right now", html)

    def test_3_two_feeds_on_one_day(self):
        cards, _ = self.build([card(lot(1)), card(lot(2, "2019 Ram 2500"))], [lot(1), lot(2, "2019 Ram 2500")])
        cards, html = self.build(cards, [lot(2, "2019 Ram 2500")], now=self.LATER)
        self.check(cards, html, 1, False, self.LATER)
        self.check(cards, html, 2, True, self.LATER)
        self.assertEqual(self.home_bid(html, 1)[1], "last bid we saw, Dec 28, 8:02 AM · 3 bidders")
        self.assertIn("<span>1 open lot</span>", html)

    def test_4_empty_feed_after_a_good_one_the_same_day(self):
        cards, html = self.build([card(lot(1))], [lot(1)], more=[card(lot(2, "2019 Ram 2500"))])
        self.check(cards, html, 1, True)
        cards, html = self.build(cards, [], now=self.LATER)
        saved_more = json.loads((self.dir / "more.json").read_text())
        self.assertEqual([c["confirmed"] for c in cards + saved_more], [False, False])
        self.check(cards + saved_more, html, 1, False, self.LATER)
        self.assertIn("No lots confirmed open right now", html)
        self.assertIn("Last seen", html[html.index('id="more"'):])

    def test_5_missing_lot_comes_back_with_the_same_bid(self):
        cards, _ = self.build([card(lot(1))], [lot(1)], now=datetime(2026, 12, 26, 8, 2))
        cards, html = self.build(cards, [lot(9)], now=datetime(2026, 12, 27, 8, 2))
        self.check(cards, html, 1, False, datetime(2026, 12, 27, 8, 2))
        cards, html = self.build(cards, [lot(1)])
        self.check(cards, html, 1, True)
        self.assertIn("<span>1 open lot</span>", html)

    def test_6_old_card_without_seen_and_old_card_without_bids(self):
        legacy, no_bids = card(lot(1)), card(lot(2, bid=0, bidders=0), seen="2026-12-26T08:02:00", confirmed=True)
        cards, html = self.build([legacy, no_bids], None)
        self.check(cards, html, 1, False)
        self.check(cards, html, 2, False)
        self.assertEqual(self.home_bid(html, 2), ("See listing", "no bids when we looked Dec 26"))
        self.assertIn("Check each listing for the current bid", html)

    def test_confirmed_cards_with_different_times_are_not_both_current(self):
        """The time alone must decide, even when both are marked confirmed."""
        early = card(lot(1), seen="2026-12-28T08:02:00", confirmed=True)
        late = card(lot(2, "2019 Ram 2500"), seen="2026-12-28T12:00:00", confirmed=True)
        (self.dir / "snapshot.json").write_text('{"at": "2026-12-28T12:00:00"}')
        cards, html = self.build([early, late], None, now=self.LATER)
        self.check(cards, html, 1, False, self.LATER)
        self.check(cards, html, 2, True, self.LATER)

    def test_incomplete_or_broken_times_confirm_nothing(self):
        for bad in ("2026-12-28", "2026-12-28T08:02", "2026-12-28Tnonsense", "", None, 5):
            with self.subTest(bad):
                (self.dir / "snapshot.json").write_text(json.dumps({"at": bad}))
                cards, html = self.build([card(lot(1), seen=bad, confirmed=True)], None)
                self.assertFalse(g.is_fresh(cards[0], bad, NOW))
                self.assertEqual(newsletter.pick(cards, bad, NOW, 8, 2)[0], [])
                self.check(cards, html, 1, False)
                self.assertIn("No lots confirmed open right now", html)
                self.assertNotIn("12:00 AM", html + g.site_html(cards, NOW, CFG, [], bad))
        (self.dir / "snapshot.json").write_text("broken")
        self.assertEqual(g.load_snapshot(self.dir), "")

    def test_more_lots_follow_their_closing_time(self):
        timed, whole_day = lot(1, closes="2026-12-28T10:00:00"), lot(2, closes="2026-12-28")
        _, html = self.build([], [timed, whole_day], now=self.LATER, more=[card(timed), card(whole_day)])
        self.assertEqual([m["lot"] for m in json.loads((self.dir / "more.json").read_text())], [g.lot_id(whole_day)])
        self.assertIn("<span>1 open lot</span>", html)

    def test_more_lots_from_this_run_are_confirmed(self):
        _, html = self.build([], [lot(2)], more=[card(lot(2))])
        self.assertIn("<span>1 open lot</span>", html)
        self.assertNotIn("Last seen", html)


if __name__ == "__main__":
    unittest.main()
