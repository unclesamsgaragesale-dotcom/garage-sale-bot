"""State names, and the "Notify me" emails for states with nothing up for auction.

A visitor sends the prefilled email from a state page. mailbot.py (hourly) hands it to handle(), which puts the address
on a list, and deliver() sends one email when the live site says the state has active lots, then forgets the address.
Requests expire after KEEP_DAYS. The list is private: ~/.config/garage-sale-bot/alerts.json, never in this repo or its logs.
"""
import json
import os
import re
import urllib.request
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, make_msgid, parseaddr
from pathlib import Path
from urllib.parse import quote

FILE = Path.home() / ".config" / "garage-sale-bot" / "alerts.json"
KEEP_DAYS = 90
MAX_PER_PERSON = 5
MAX_PER_RUN = 20             # acknowledgements plus alerts; the rest wait an hour
MAX_LIST = 2000

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "Washington, D.C.",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "PR": "Puerto Rico", "GU": "Guam", "VI": "U.S. Virgin Islands",
}

US = set(STATES) - {"PR", "GU", "VI", "DC"}


SITE = "https://unclesamsgaragesale.com"
FOOTER = "\n\nUncle Sam's Garage Sale\n" + SITE + "\nAn independent site, not affiliated with the U.S. government or GSA."

ON_LIST = ("You're on the list for {name}",
           "Hi,\n\nWe'll email you once when our daily check finds a government auction open in {name}. "
           "If nothing opens within 90 days, your request ends by itself.\n\n"
           "This is only for that one alert, not a newsletter.\n\nChanged your mind? Reply STOP.")
OPEN = ("Government auctions are open in {name}",
        "Hi,\n\nYou asked us to tell you when {name} has something up for auction. Our latest check found {lots}:\n"
        "{url}\n\nBidding happens on gsaauctions.gov. Lots can close or change, so check the listing before you bid.\n\n"
        "That was your one alert, and you're off the list now. To get another, use Notify me on the site.")
STOPPED = ("You're off the list", "Hi,\n\nDone. We won't send you any state alerts.")


def request_link(me, code):
    name = STATES[code]
    return (f"mailto:{me}?subject=" + quote(f"Notify me about {name}")
            + "&body=" + quote(f"Please email me once when a government auction opens in {name}."))


def requested(subject):
    m = re.fullmatch(r"\s*notify me about (.+)", subject or "", re.I)
    names = {name.lower().rstrip("."): code for code, name in STATES.items()}
    return names.get(m.group(1).lower().rstrip(" .!")) if m else None


def is_stop(subject, body):
    first = next((line.strip() for line in (body or "").splitlines() if line.strip()), "")
    if first.startswith(">"):
        first = ""
    word = r"\W*(please )?(stop|cancel|unsubscribe)( (please|this|me|it|these|(sending |emailing )?(me )?(these |the )?(emails?|alerts?)?))?\W*"
    return bool(re.fullmatch(word, first, re.I) or (not first and re.fullmatch(word, subject or "", re.I)))


def genuine(msg, sender):
    """Did Gmail itself confirm the From address? Only the topmost result counts: a sender can add fake ones below it."""
    result = " ".join((msg.get_all("Authentication-Results") or [""])[0].split())
    if "\\" in result:                            # escaped quotes only turn up in a forged address
        return False
    if not re.match(r"mx\.google\.com\s*;", result, re.I) or len(re.findall(r";\s*dmarc\s*=", result, re.I)) != 1:
        return False
    # Remarks in brackets don't count: mail from Microsoft carries a second "dmarc=pass" in one. The sender's own envelope
    # address is repeated in here too, so anything left over that looks like a second result means a fake.
    plain, before = re.sub(r'"[^"]*"', " ", result), None
    while plain != before:
        before, plain = plain, re.sub(r"\([^()]*\)", " ", plain)
    if len(re.findall(r"dmarc\s*=", plain, re.I)) != 1:
        return False
    for part in plain.split(";"):
        m = re.fullmatch(r"\s*dmarc=pass\s+header\.from=([\w.-]+)\s*", part, re.I)
        if m:                                     # Gmail names the main domain for a sender on a subdomain
            domain = sender.lower().rsplit("@", 1)[-1]
            return domain == m.group(1).lower() or domain.endswith("." + m.group(1).lower())
    return False


def load():
    return json.loads(FILE.read_text()) if FILE.exists() else {"requests": []}


def save(data):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(data, f, indent=2)
    tmp.replace(FILE)


def live_counts(now):
    """Active lots per state from the published site, or {} if it can't be read or isn't from today."""
    try:
        req = urllib.request.Request(f"{SITE}/state-counts.json", headers={"User-Agent": "UncleSamsGarageSale/1.0"})
        data = json.load(urllib.request.urlopen(req, timeout=20))
        if str(data["at"])[:10] != now.strftime("%Y-%m-%d"):
            return {}
        return {code: int(n) for code, n in data["counts"].items() if code in STATES}
    except Exception:
        return {}


def letter(me, to, kind, code=None, n=0, reply_to=""):
    name = STATES.get(code, "")
    values = {"name": name, "lots": f"{n} active lot{'s' if n != 1 else ''}", "url": f"{SITE}/s/{(code or '').lower()}/"}
    out = EmailMessage()
    out["From"] = f"Uncle Sam's Garage Sale <{me}>"
    out["To"] = to
    out["Subject"] = kind[0].format(**values)
    if reply_to:
        out["In-Reply-To"] = out["References"] = reply_to
    out["Message-ID"] = make_msgid(domain="unclesamsgaragesale.com")
    out["Date"] = formatdate(localtime=True)
    out["Auto-Submitted"] = "auto-replied" if reply_to else "auto-generated"
    out.set_content(kind[1].format(**values) + FOOTER)
    return out


class NotReady(Exception):
    """The mail server can't be reached; try again next run."""


class Alerts:
    """One run. `send` takes a finished message; `now` and `counts` are fixed so a run is consistent."""

    def __init__(self, me, send, now=None, counts=None, dry=False, connect=lambda: None):
        self.me, self.send, self.dry, self.connect = me, send, dry, connect
        self.now = now or datetime.now()
        self.counts = live_counts(self.now) if counts is None else counts
        self.data, self.sent = load(), 0

    def _save(self):
        if not self.dry:
            save(self.data)

    def _ready(self):
        """Connect before changing anything, so with the mail server down nothing is lost."""
        if not self.dry:
            try:
                self.connect()
            except Exception as err:
                raise NotReady(type(err).__name__) from err

    def _send(self, message):
        self.sent += 1
        if not self.dry:
            self.send(message)

    def handle(self, msg, subject, body):
        """None: not about alerts. "wait": try again next run. "owner": a person should look. Otherwise it is dealt with."""
        froms = getaddresses(msg.get_all("From", []))
        sender = froms[0][1].lower() if len(froms) == 1 else ""
        mine = [r for r in self.data["requests"] if r["email"] == sender]
        if is_stop(subject, body) and mine:
            if self.sent >= MAX_PER_RUN:
                return "wait"
            self._ready()
            self.data["requests"] = [r for r in self.data["requests"] if r["email"] != sender]
            self._save()                          # off the list first, whatever happens to the confirmation
            self._send(letter(self.me, sender, STOPPED, reply_to=msg.get("Message-ID", "").strip()))
            return "alert:stopped"
        code = requested(subject)
        if not code:
            return None
        answer_to = parseaddr(msg.get("Reply-To", ""))[1].lower()
        if not sender or (answer_to and answer_to != sender) or not genuine(msg, sender):
            return "owner"                        # could be someone signing up another person
        if any(r["state"] == code for r in mine):
            return "alert:already on the list"
        if len(mine) >= MAX_PER_PERSON or len(self.data["requests"]) >= MAX_LIST:
            return "owner"
        if self.sent >= MAX_PER_RUN:
            return "wait"
        self._ready()
        mid = msg.get("Message-ID", "").strip()
        n = self.counts.get(code, 0)
        if n:                                     # it opened before we read the request: that is the alert
            self._send(letter(self.me, sender, OPEN, code, n, mid))
            return "alert:already open"
        self.data["requests"].append({"email": sender, "state": code, "at": self.now.isoformat(timespec="seconds"), "status": "waiting"})
        self._save()
        self._send(letter(self.me, sender, ON_LIST, code, reply_to=mid))
        return "alert:added"

    def deliver(self):
        """Send what is due. Returns notes for the owner, without addresses."""
        notes = []
        cutoff = (self.now - timedelta(days=KEEP_DAYS)).isoformat()
        stuck = [r for r in self.data["requests"] if r["status"] == "sending"]
        if stuck:                                 # a crash mid-send: one missed alert beats two copies
            notes.append(f"{len(stuck)} state alert(s) may not have been sent")
        keep = [r for r in self.data["requests"] if r["status"] == "waiting" and r["at"] >= cutoff]
        if keep != self.data["requests"]:
            self.data["requests"] = keep
            self._save()
        for r in list(self.data["requests"]):
            n = self.counts.get(r["state"], 0)
            if not n:
                continue
            if self.sent >= MAX_PER_RUN:
                break
            self._ready()
            r["status"] = "sending"
            self._save()
            self._send(letter(self.me, r["email"], OPEN, r["state"], n))
            self.data["requests"].remove(r)
            self._save()
        return notes
