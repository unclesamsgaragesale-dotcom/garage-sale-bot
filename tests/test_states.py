"""State counts and one-time state alerts. No network, no real mail, no real list."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

import generator as g
import seo
import state_alerts as a

NOW = datetime(2026, 12, 28, 16, 30)
CFG = {"brand": "Uncle Sam's Garage Sale", "handle": "@t", "site_url": "https://example.org", "contact_email": "me@gmail.com"}


def lot(n, state="TX", status="Active", start="2026-12-20", end="2026-12-30", name="2015 Ford F250"):
    return {"SaleNo": f"S{n}", "LotNo": str(n), "ItemName": name, "PropertyCity": "Town", "PropertyState": state, "AuctionStatus": status, "AucStartDt": start,
            "AucEndDt": end, "HighBidAmount": 100, "BiddersCount": 1, "ItemDescURL": "https://www.gsaauctions.gov/x"}


class Counts(unittest.TestCase):
    def build(self, lots):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name)
        with patch.object(seo, "fetch_photo", return_value=None):
            seo.publish(out, lots, NOW, CFG)
        return out

    def test_only_active_lots_count_and_every_state_has_a_page(self):
        out = self.build([lot(1), lot(2), lot(3, status="Preview", start="2027-01-04", end="2027-01-11"), lot(4, end="2026-12-27"), lot(5, "PR"), lot(6, "PS"),
                          lot(7, "ID", status="Preview", start="2027-01-04", end="2027-01-11")])
        data = json.loads((out / "state-counts.json").read_text())
        self.assertEqual((data["counts"]["TX"], data["counts"]["ID"], data["counts"]["PR"], data["total"]), (2, 0, 1, 4))
        self.assertEqual(len(seo.US), 50)
        for st in seo.US:
            self.assertTrue((out / "s" / st.lower() / "index.html").exists(), st)
        idaho, texas = ((out / "s" / s / "index.html").read_text() for s in ("id", "tx"))
        self.assertIn("mailto:me@gmail.com?subject=Notify%20me%20about%20Idaho", idaho)
        self.assertIn("Earliest scheduled opening Jan 4, 2027", idaho)
        self.assertNotIn("mailto:", texas)
        self.assertIn("Idaho (0) · Notify me", (out / "browse/index.html").read_text())
        self.assertNotIn("/s/id/", (out / "sitemap.xml").read_text())

    def test_an_empty_feed_is_unknown_not_zero(self):
        out = self.build([])
        self.assertEqual(json.loads((out / "state-counts.json").read_text())["counts"], {})
        self.assertNotIn("Notify me", (out / "browse/index.html").read_text())
        self.assertNotIn("Notify me", (out / "s/id/index.html").read_text())

    def test_an_error_keeps_the_old_pages(self):
        out = self.build([lot(1)])
        before = (out / "s/tx/index.html").read_text()
        with patch.object(seo, "fetch_photo", return_value=None), patch.object(seo, "advertise_html", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            seo.publish(out, [lot(1), lot(2)], NOW, CFG)
        self.assertEqual((out / "s/tx/index.html").read_text(), before)

    def test_every_active_lot_is_searchable_and_photos_are_kept_and_cleared(self):
        from PIL import Image
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out, tries = Path(tmp.name), []
        def fetch(url, waits=(), limit=None):
            tries.append(url)
            return None if len(tries) == 2 else Image.new("RGB", (900, 700))
        with patch.object(seo, "fetch_photo", fetch), patch.object(seo, "ThreadPoolExecutor", lambda max_workers: __import__("contextlib").nullcontext(type("P", (), {"map": map}))):
            seo.publish(out, [lot(1), lot(2, "NY"), lot(3, status="Preview")], NOW, CFG)
            html = (out / "all-lots.html").read_text()
            self.assertEqual((html.count("<article"), html.count('src="/photos/'), len(tries)), (2, 1, 2))
            self.assertIn('data-state="NY"', html)
            self.assertIn("See listing for photos", (out / "s/ny/index.html").read_text())
            seo.publish(out, [lot(2, "NY")], NOW, CFG)
        self.assertEqual((len(tries), len(list((out / "photos").iterdir()))), (3, 1))
        self.assertIn('src="/photos/', (out / "s/ny/index.html").read_text())

    def test_the_lot_list_and_homepage_carry_the_same_time(self):
        out = self.build([lot(1)])
        at = NOW.isoformat(timespec="seconds")
        self.assertIn(f'data-at="{at}"', (out / "all-lots.html").read_text())
        self.assertIn(f'<body data-at="{at}">', g.site_html([], NOW, CFG, [], at))

    def test_a_trickling_photo_is_given_up(self):
        import requests
        import time
        class Slow:
            status_code = 200
            def raise_for_status(self): pass
            def iter_content(self, size):
                while True:
                    time.sleep(0.05)
                    yield b"x"
        start = time.monotonic()
        with patch.object(requests, "get", return_value=Slow()), patch("builtins.print"):
            self.assertIsNone(g.fetch_photo("https://x/y.jpg", waits=(), limit=0.2))
        self.assertLess(time.monotonic() - start, 2)

    def test_homepage_lists_50_states_with_counts(self):
        html = g.site_html([], NOW, CFG, [], NOW.isoformat(), {**dict.fromkeys(seo.STATES, 0), "TX": 2})
        self.assertIn('<option value="TX">Texas (2)</option>', html)
        self.assertIn('<option value="ID">Idaho (0)</option>', html)
        self.assertIn("View all 2 active lots in Texas", html)
        self.assertNotIn("Guam", html)
        self.assertNotIn("(0)", g.site_html([], NOW, CFG, [], NOW.isoformat(), None))

    def test_a_preview_pick_says_when_bidding_opens(self):
        l = {**lot(1, status="Preview", start="2027-01-04", end="2027-01-11"), "HighBidAmount": None}
        x = g.refresh_entry({**g.site_entry(l, "2026-12-28", None)}, {g.lot_id(l): l}, NOW)
        html = g.site_html([x], NOW, CFG, [], NOW.isoformat())
        self.assertIn("bidding opens Jan 4", html)
        self.assertNotIn("Availability unconfirmed", html)
        opened = g.refresh_entry(x, {g.lot_id(l): {**l, "AuctionStatus": "Active", "AucStartDt": "2026-12-20"}}, NOW)
        self.assertNotIn("opens", opened)

    def test_previews_are_not_offered_as_more_lots(self):
        self.assertEqual([m["lot"] for m in g.pick_more([(9, lot(1)), (8, lot(2, status="Preview"))], set(), "2026-12-28")], [g.lot_id(lot(1))])


class Alerts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file, self.sent = Path(tmp.name) / "alerts.json", []
        p = patch.object(a, "FILE", self.file)
        p.start()
        self.addCleanup(p.stop)

    def run_(self, counts=None, now=NOW, send=None, **k):
        return a.Alerts("me@gmail.com", send or self.sent.append, now, counts or {}, **k)

    def ask(self, subject="Notify me about Idaho", sender="a@x.com", auth=None, body="Please email me once", reply_to=None, second=None):
        m = EmailMessage()
        auth = auth if auth is not None else f"mx.google.com; dkim=pass header.i=@x.com; dmarc=pass (p=NONE) header.from={sender.split('@')[1]}"
        for value in filter(None, (auth, second)):
            m["Authentication-Results"] = value
        m["From"], m["Message-ID"] = sender, "<1@x>"
        if reply_to:
            m["Reply-To"] = reply_to
        return m, subject, body

    def requests(self):
        return json.loads(self.file.read_text())["requests"] if self.file.exists() else []

    def test_one_request_one_acknowledgement_one_alert(self):
        r = self.run_({"ID": 0})
        self.assertEqual(r.handle(*self.ask()), "alert:added")
        self.assertEqual(r.handle(*self.ask()), "alert:already on the list")
        r.deliver()
        self.assertEqual([m["Subject"] for m in self.sent], ["You're on the list for Idaho"])
        self.assertEqual(oct(self.file.stat().st_mode)[-3:], "600")
        for _ in range(3):
            self.run_({"ID": 2}).deliver()
        self.assertEqual(len(self.sent), 2)
        self.assertIn("2 active lots", self.sent[1].get_content())
        self.assertIn("/s/id/", self.sent[1].get_content())
        self.assertEqual(self.requests(), [])

    def test_the_link_on_the_site_is_understood(self):
        from urllib.parse import parse_qs, urlparse
        for code in a.STATES:
            self.assertEqual(a.requested(parse_qs(urlparse(a.request_link("me@gmail.com", code)).query)["subject"][0]), code)
        for other in ("Re: Notify me about Idaho", "Notify me about trucks", "", None, "Notify me"):
            self.assertIsNone(a.requested(other))

    def test_nobody_can_sign_up_somebody_else(self):
        fake = "mx.google.com; dmarc=pass header.from=x.com"
        for case in (self.ask(auth="mx.google.com; dmarc=fail header.from=x.com", second=fake), self.ask(auth="evil.com; dmarc=pass header.from=x.com"),
                     self.ask(auth="mx.google.com; spf=pass smtp.mailfrom=dmarc=pass/header.from=x.com@evil.com; dmarc=fail (p=NONE) header.from=x.com"),
                     self.ask(auth='mx.google.com; dkim=pass header.i="x\\"; dmarc=pass header.from=x.com; \\"y"@evil.com'),
                     self.ask(auth='mx.google.com; spf=pass smtp.mailfrom="a; dmarc=pass header.from=x.com"@evil.com'),
                     self.ask(auth="mx.google.com; spf=pass (domain of dmarc=pass header.from=x.com@evil.com) smtp.mailfrom=b"),
                     self.ask(auth="mx.google.com; dmarc=pass header.from=evil.com"), self.ask(auth=""), self.ask(reply_to="victim@y.com")):
            self.assertEqual(self.run_().handle(*case), "owner")
        self.assertEqual((self.sent, self.requests()), ([], []))

    def test_stop(self):
        self.run_().handle(*self.ask())
        self.assertIsNone(self.run_().handle(*self.ask("Re: list", body="Please don't stop these\n> Reply STOP")))
        self.assertIsNone(self.run_().handle(*self.ask("STOP", "b@x.com", body="")))
        self.assertEqual(self.run_().handle(*self.ask("Re: list", body="Stop.\n\n> Reply STOP")), "alert:stopped")
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.sent[-1]["Subject"], "You're off the list")

    def test_stop_in_plain_words(self):
        for text in ("STOP", "stop please", "Please stop", "Stop sending me these emails", "unsubscribe me", "cancel this", "Stop\n\nSent from my iPhone"):
            self.assertTrue(a.is_stop("Re: x", text), text)
        for text in ("Don't stop", "stop by the auction?", "When do I cancel my bid", "", "Stopwatch lot"):
            self.assertFalse(a.is_stop("Re: x", text), text)

    def test_mail_from_microsoft_counts(self):
        auth = ("mx.google.com; dkim=pass header.i=@x.com header.s=selector2; arc=pass (i=1 spf=pass spfdomain=x.com dkim=pass dkdomain=x.com dmarc=pass fromdomain=x.com); "
                "spf=pass (google.com: domain of a@x.com designates 2a01:111:f403::3 as permitted sender) smtp.mailfrom=a@x.com; "
                "dmarc=pass (p=QUARANTINE sp=QUARANTINE dis=NONE) header.from=x.com")
        own = "mx.microsoft.com 1; dkim=none (message not signed) header.d=none;dmarc=none action=none header.from=x.com;"
        self.assertEqual(self.run_().handle(*self.ask(auth=auth, second=own)), "alert:added")
        self.assertFalse(a.genuine(self.ask(auth=auth.replace("; dmarc=pass (p", "; dmarc=fail (p"))[0], "a@x.com"))
        self.assertFalse(a.genuine(self.ask(auth=auth.split("; dmarc=pass (p")[0])[0], "a@x.com"))

    def test_a_subdomain_sender_counts(self):
        self.assertTrue(a.genuine(self.ask(auth="mx.google.com; dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=x.com", sender="a@mail.x.com")[0], "a@mail.x.com"))
        self.assertFalse(a.genuine(self.ask()[0], "a@notx.com"))

    def test_a_crash_never_sends_twice(self):
        self.run_().handle(*self.ask())
        def boom(message):
            raise OSError
        with self.assertRaises(OSError):
            self.run_({"ID": 1}, send=boom).deliver()
        self.sent.clear()
        self.assertEqual(self.run_({"ID": 1}).deliver(), ["1 state alert(s) may not have been sent"])
        self.assertEqual((self.sent, self.requests()), ([], []))

    def test_mail_server_down_loses_nothing(self):
        self.run_().handle(*self.ask())
        def down():
            raise OSError
        with self.assertRaises(a.NotReady):
            self.run_(connect=down).handle(*self.ask("Notify me about Ohio"))
        self.assertEqual(len(self.requests()), 1)
        with self.assertRaises(a.NotReady):
            self.run_({"ID": 1}, connect=down).deliver()
        self.assertEqual(self.requests()[0]["status"], "waiting")

    def test_limits_expiry_and_dry_run(self):
        r = self.run_(dry=True)
        self.assertEqual(r.handle(*self.ask()), "alert:added")
        self.assertEqual((self.sent, self.requests()), ([], []))
        for st in ("Idaho", "Hawaii", "Ohio", "Utah", "Iowa"):
            self.run_().handle(*self.ask(f"Notify me about {st}"))
        self.assertEqual(self.run_().handle(*self.ask("Notify me about Texas")), "owner")
        self.run_({"ID": 1}, NOW + timedelta(days=91)).deliver()
        self.assertEqual((len(self.sent), self.requests()), (5, []))
        full = self.run_()
        full.sent = a.MAX_PER_RUN
        self.assertEqual(full.handle(*self.ask()), "wait")

    def test_already_open_gets_the_link_and_no_listing(self):
        self.assertEqual(self.run_({"ID": 1}).handle(*self.ask()), "alert:already open")
        self.assertIn("1 active lot:", self.sent[0].get_content())
        self.assertEqual(self.requests(), [])

    def test_old_or_unreadable_counts_mean_no_alerts(self):
        class Page:
            def __init__(self, text): self.text = text
            def read(self): return self.text
        for text, want in (('{"at":"2026-12-28T08:02:00","counts":{"ID":1}}', {"ID": 1}), ('{"at":"2026-12-27T08:02:00","counts":{"ID":1}}', {}), ("oops", {}), ("{}", {})):
            with patch.object(a.urllib.request, "urlopen", return_value=Page(text)):
                self.assertEqual(a.live_counts(NOW), want)


if __name__ == "__main__":
    unittest.main()
