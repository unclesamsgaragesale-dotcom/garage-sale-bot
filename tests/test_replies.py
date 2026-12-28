"""Who gets a standard answer and who goes to the owner. Fake Buffer, mail server and notifications; nothing is sent."""

import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

import community as c
import mailbot as m
import state_alerts

LOT = {"bid": 9000, "latest_bid": 4000, "start_bid": 1000, "place": "San Diego, CA", "closes": (datetime.now() + timedelta(days=5)).isoformat()}


class Sorting(unittest.TestCase):
    def test_simple_questions_still_get_their_answer(self):
        for text, kind in {"How much?": "price", "Where is it?": "where", "how do i bid": "how", "do you ship?": "ship", "Is this real?": "real", "$4,500": "guess",
                           "¿Cuánto cuesta?": "price", "¿Dónde está?": "where", "cómo puedo comprar": "how", "hacen envíos?": "ship", "es real?": "real",
                           "link?": "how", "I'd say 5000": "guess", "where do i register": "how", "dónde puedo comprar": "how", "Where is the link?": "how", "¿Dónde está el link?": "how", "link please": "how"}.items():
            self.assertEqual(c.classify(text), kind, text)

    def test_complaints_and_mixed_comments_go_to_the_owner(self):
        for text in ("Is this real? You stole my money", "I want a refund, how do I register", "scammed me, where is it", "I never received it, do you ship?",
                     "how much and where is it?", "is this real and how do i bid", "worst site ever, link?", "¿Es real? Me robaron", "quiero mi reembolso, cuánto cuesta",
                     "nunca llegó, dónde está", "cuánto cuesta y dónde está?", "son unos ladrones, precio?", "does it run? how much", "You charged me twice, how do I bid?", "Me cobraron dos veces, ¿cuánto cuesta?",
                     "How much is the deposit?", "¿Cuánto cuesta el transporte?", "how much are the fees", "how much is shipping?", "Is this real? Link?",
                     "I was charged twice for shipping", "Me han cobrado dos veces, ¿cuánto cuesta?", "My card was charged $500 without permission. How do I bid?",
                     "How much does registration cost?", "¿Cuánto cuesta registrarse?", "how much do you make"):
            self.assertIsNone(c.classify(text), text)
            self.assertTrue(c.needs_person(text), text)

    def test_the_latest_bid_is_quoted_not_the_highest(self):
        now = datetime.now()
        self.assertIn("$4,000", c.answer("price", "how much", LOT, now))
        self.assertIn("$700", c.answer("price", "how much", {**{k: v for k, v in LOT.items() if k != "latest_bid"}, "bid": 700}, now))

    def test_emails(self):
        for subject, body, sender, kind in (
                ("Advertising", "We'd like to sponsor a post", "a@shop.com", "sponsor"), ("Question", "How do I bid on the truck?", "a@x.com", "bidding"),
                ("Refund", "I tried to register and lost money, I want a refund", "a@x.com", "other"), ("Scam", "is this real? you scammed me", "a@x.com", "other"),
                ("Hi", "Can I advertise here and how do I bid?", "a@x.com", "other"), ("Photos", "How does this work? About your use of our listing photos", "jo@gsa.gov", "other"),
                ("Pickup", "shipping terms", "x@sub.agency.mil", "other"), ("Queja", "How do I register? nunca llegó", "a@x.com", "other"),
                ("Legal notice", "partner", "a@law.com", "other"), ("Hello", "nice page", "a@x.com", "other"), ("Partnership", "from our team", "a@notgsa.gov.example.com", "sponsor")):
            with patch.object(m, "classify_claude", return_value=None):
                self.assertEqual(m.classify(subject, body, {sender}, ""), kind, (subject, body, sender))

    def test_sensitive_mail_never_reaches_the_model(self):
        with patch.object(m, "classify_claude", side_effect=AssertionError):
            self.assertEqual(m.classify("Refund", "refund please", {"a@x.com"}, ""), "other")
            self.assertEqual(m.classify("Hi", "advertise? how do I bid?", {"a@x.com"}, ""), "other")
            self.assertEqual(m.classify("Hi", "how do I bid", {"a@x.com", "jo@gsa.gov"}, ""), "other")
            for text in ("You charged me twice. How do I register?", "I was charged twice for shipping", "Me han cobrado dos veces, how do I bid?",
                         "My card was charged $500 without permission. How do I bid?"):
                self.assertEqual(m.classify("Hi", text, {"a@x.com"}, ""), "other")


class Sending(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def comments(self, items, dry=False, crash_at=None):
        now, sent = datetime.now(timezone.utc).isoformat(), []
        inbox = [{"__typename": "Comment", "isOwnEngagement": False, "isHidden": False, "isDeleted": False, "publishedAt": now, "id": i, "postId": "p", "text": t,
                  "author": {"username": who}} for i, who, t in items]

        def gql(key, query, variables=None):
            if query == c.M_REPLY:
                if crash_at == len(sent):
                    raise KeyboardInterrupt
                sent.append(variables["input"]["engagementId"])
                return {"replyToEngagement": {"__typename": "ReplyToEngagementSuccess"}}
            return {"engagementInboxByChannelIds": {"edges": [{"node": x} for x in inbox], "pageInfo": {"hasNextPage": False}}}
        with patch.object(c, "STATE", self.dir / "community.json"), patch.object(c, "gql", gql), contextlib.redirect_stdout(io.StringIO()):
            with contextlib.suppress(KeyboardInterrupt):
                c.answer_comments("k", "o", None, {}, {"auto_reply": True}, dry)
        return sent

    def test_a_crash_keeps_what_was_already_answered(self):
        items = [("1", "a", "how do i bid"), ("2", "b", "how do i bid"), ("3", "d", "how do i bid")]
        self.assertEqual(self.comments(items, crash_at=2), ["1", "2"])
        self.assertEqual(self.comments(items), ["3"])

    def test_dry_run_saves_nothing(self):
        self.assertEqual(self.comments([("1", "a", "how do i bid"), ("2", "a", "how do i bid")], dry=True), [])
        self.assertFalse((self.dir / "community.json").exists())

    def test_repeats_are_per_person_and_nameless_people_are_not_merged(self):
        self.assertEqual(self.comments([("1", "a", "how do i bid"), ("2", "a", "how do i bid"), ("3", None, "how do i bid"), ("4", None, "how do i bid")]), ["1", "3", "4"])

    def test_saved_state_has_no_names_or_text(self):
        self.comments([("1", "somebody", "how do i bid")])
        self.assertNotRegex((self.dir / "community.json").read_text(), "somebody|how do i")

    shown, works = [], True

    def mail(self, letters, crash_at=None):
        self.shown = []
        raws, sent = [], []
        for n, (sender, subject, body, *reply_to) in enumerate(letters):
            e = EmailMessage()
            e["From"], e["Subject"], e["Message-ID"] = sender, subject, f"<{n}@x>"
            if reply_to:
                e["Reply-To"] = reply_to[0]
            e.set_content(body)
            raws.append(e.as_bytes())

        class Imap:
            def __init__(self, *a, **k): pass
            def login(self, *a): pass
            def select(self, *a): pass
            def logout(self): pass
            def search(self, *a): return "OK", [b" ".join(str(i).encode() for i in range(len(raws)))]
            def fetch(self, n, what): return "OK", [(b"", raws[int(n)])]

        class Smtp:
            def __init__(self, *a, **k): pass
            def login(self, *a): pass
            def quit(self): pass
            def send_message(self, out):
                if crash_at == len(sent):
                    raise KeyboardInterrupt
                sent.append(out)
        with patch.object(m, "STATE", self.dir / "mail.json"), patch.object(state_alerts, "FILE", self.dir / "alerts.json"), \
                patch.object(state_alerts, "live_counts", lambda now: {}), patch.object(m.imaplib, "IMAP4_SSL", Imap), patch.object(m.smtplib, "SMTP_SSL", Smtp), \
                patch.object(m, "classify_claude", return_value=None), patch.object(m, "notify", lambda title, text: self.shown.append((title, text)) or self.works), patch.object(m, "check_jobs"), \
                patch.dict(m.os.environ, {"GMAIL_APP_PASSWORD": "x"}), patch("sys.argv", ["mailbot.py"]), contextlib.redirect_stdout(io.StringIO()):
            with contextlib.suppress(KeyboardInterrupt):
                m.main()
        return [(o["To"], o.get_content()) for o in sent]

    def test_only_the_right_people_are_answered_once_even_after_a_crash(self):
        letters = [("a@x.com", "Q", "How do I bid?"), ("b@x.com", "Refund", "I want a refund, how do I bid"), ("jo@gsa.gov", "Photos", "how does this work"),
                   ("c@shop.com", "Ads", "We want to advertise")]
        first = self.mail(letters, crash_at=1)
        self.assertEqual([to for to, _ in first], ["a@x.com"])
        second = self.mail(letters)
        self.assertEqual([to for to, _ in second], ["c@shop.com"])
        self.assertEqual(self.mail(letters), [])
        self.assertIn("gsaauctions.gov", first[0][1])

    def test_officials_behind_another_reply_address_and_platform_people_reach_the_owner(self):
        self.assertEqual(self.mail([("jo@gsa.gov", "Photos", "how does this work", "jo.private@mail.com"), ("sam@tiktok.com", "Partnership", "we'd like to promote you"),
                                    ("no-reply@tiktok.com", "Your weekly update", "promote more")]), [])
        self.assertIn("Photos", self.shown[0][1])
        self.assertIn("Partnership", self.shown[0][1])
        self.assertNotIn("weekly", self.shown[0][1])

    def test_an_alert_survives_a_crash_and_is_shown_once(self):
        letters = [("b@x.com", "Refund now", "refund"), ("a@x.com", "Q", "How do I bid?"), ("c@x.com", "Q", "How do I bid?")]
        self.mail(letters, crash_at=1)
        self.assertEqual(self.shown, [])
        self.mail(letters)
        self.assertIn("Refund now", str(self.shown))
        self.mail(letters)
        self.assertEqual(self.shown, [])

    def test_a_state_request_is_handled_apart_from_ordinary_mail(self):
        with patch.object(state_alerts, "genuine", return_value=True):
            letters = [("a@x.com", "Notify me about Idaho", "Please email me once"), ("b@x.com", "Q", "How do I bid?"), ("jo@gsa.gov", "Notify me about Idaho", "hi"),
                       ("c@x.com", "Notify me about Ohio", "Is this legit?")]
            self.assertEqual([to for to, _ in self.mail(letters)], ["a@x.com", "b@x.com", "c@x.com"])
            self.assertIn("2 emails need you", self.shown[-1][0])
            self.assertEqual(self.mail(letters), [])

    def test_many_alerts_are_counted_and_kept_until_shown(self):
        letters = [(f"p{n}@x.com", f"Problem {n}", "refund") for n in range(4)]
        self.works = False
        self.mail(letters)
        self.works = True
        self.mail(letters)
        self.assertIn("4 emails need you (+1 more", self.shown[0][0])
        self.assertIn("Problem 2", self.shown[0][1])
        self.mail(letters)
        self.assertEqual(self.shown, [])

    def test_a_strange_subject_cannot_change_the_notification_script(self):
        with patch.object(m.subprocess, "run") as run:
            run.return_value.returncode = 1
            self.assertFalse(m.notify("t", 'x" & (do shell script "id") & "\\'))
        script = [a for a in run.call_args[0][0] if "display" in a]
        self.assertEqual(script, ["display notification (item 1 of a) with title (item 2 of a)"])


if __name__ == "__main__":
    unittest.main()
