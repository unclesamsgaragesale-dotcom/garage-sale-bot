"""Uncle Sam's personality: the opening line and the pay-off line for a video.

Dry, curious, a bit sarcastic (see BRAND.md). Every line is built from facts in GSA's listing and is used
only when that fact is there, so nothing is invented: which agency is selling, the listed mileage, listed
faults, the number of bidders, the current bid. "Your tax dollars probably..." is the only guess, and says so.
"""

import hashlib
import html
import re

import voice

# Agencies people recognise: text in the feed's AgencyName -> how to say it.
AGENCIES = [("Drug Enforcement", "The DEA"), ("Forest Service", "The Forest Service"), ("Indian Affairs", "The Bureau of Indian Affairs"),
            ("National Park", "The National Park Service"), ("Fish and Wildlife", "Fish and Wildlife"), ("Department of the Navy", "The Navy"),
            ("Department of the Air Force", "The Air Force"), ("Department of the Army", "The Army"), ("Corps of Engineers", "The Army Corps of Engineers"),
            ("Marine Corps", "The Marine Corps"), ("Coast Guard", "The Coast Guard"), ("Border Protection", "Border Protection"),
            ("Federal Bureau of Investigation", "The FBI"), ("Internal Revenue", "The IRS"), ("Aeronautics and Space", "NASA"),
            ("Geological Survey", "The Geological Survey"), ("Secret Service", "The Secret Service"), ("Marshals", "The U.S. Marshals"),
            ("Bureau of Prisons", "The Bureau of Prisons"), ("Land Management", "The Bureau of Land Management")]
FAULTS = [  # (pattern in the listing, how to say it, short form for captions)
    (r"(?<!no )check engine light (?:is |was )?(?:on\b|illuminated)", "the check engine light is on", "check engine light is on"),
    (r"\b(?:no keys?\b|keys? (?:is|are) (?:missing|not available)|missing (?:the )?keys?\b)", "there's no key", "no key"),
    (r"\b(?:vehicle|truck|unit|tractor|engine|it) (?:is |was )?(?:inoperable|not operable|non-?operational|does not (?:run|start)|will not (?:run|start)|"
     r"doesn't (?:run|start)|won't (?:run|start))", "it doesn't run", "listed as not running"),
    (r"\bsalvage condition\b|\bis in salvage\b", "it's salvage", "salvage condition"),
]
REAL_AIRCRAFT = re.compile(r"cessna|piper|beechcraft|helicopter|airplane|dornier|\baircraft$", re.I)


def plain(lot):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(lot.get("LotInfo") or ""))))


def facts(lot):
    """Mileage and faults as the listing states them, and the agency if people would know it."""
    text = plain(lot)
    m = re.search(r"\bmileage\s*:?\s*(\d{1,3}(?:,\d{3})+|\d{3,6})\b", text, re.I) or re.search(r"\bshowing (\d{1,3}(?:,\d{3})+) miles\b", text, re.I)
    miles = int(m.group(1).replace(",", "")) if m else None
    if miles and re.search(r"odometer is (?:inoperable|broken|not working)", text, re.I):
        miles = None                              # the listed number may be old
    faults = [(say, short) for pattern, say, short in FAULTS if re.search(pattern, text, re.I)]
    agency = next((say for key, say in AGENCIES if key.lower() in str(lot.get("AgencyName") or "").lower()), None)
    return {"miles": miles if miles and miles >= 500 else None, "faults": faults, "agency": agency}


def thousands(n):
    return f"{voice.number(n // 1000)} thousand" if n >= 1000 else voice.number(n)


def hooks(lot, title, category, bid, bidders):
    """Every opening this lot qualifies for: {kind: (spoken, headline on screen)}."""
    f, name = facts(lot), voice.spoken_name(re.sub(r"^\s*(19|20)\d\d\s+", "", title), 3)   # the year is on screen
    out = {}
    if category == "AIRCRAFT" and REAL_AIRCRAFT.search(title) and bid >= 5000:
        out["plane"] = ("Uncle Sam is selling an airplane. And yes, you're allowed to bid on it.", "Uncle Sam is selling an airplane.")
    if f["agency"]:
        verb = "are" if f["agency"].startswith("The U.S. Marshals") else "is"
        out["agency"] = (f"{f['agency'].replace('DEA', 'D E A').replace('FBI', 'F B I').replace('IRS', 'I R S')} {verb} getting rid of this {name}.",
                         f"{f['agency']} {verb} getting rid of this.")
    if not bidders and not bid:
        out["nobody"] = (f"Nobody has bid on this {name}. Not one person.", "Nobody has bid on this.")
    if 0 < bid < 1000 and category in ("VEHICLE", "HEAVY EQUIPMENT", "BOAT", "POWERSPORTS"):
        out["typo"] = (f"The bid on this {name} is {voice.quick_money(bid)} dollars. That's not a typo." if bid >= 100 else
                       f"The bid on this {name} is {voice.money(bid)}. That's not a typo.", f"${bid:,.0f}. Not a typo.")
    if bidders >= 12:
        out["fight"] = (f"{voice.number(bidders).capitalize()} people are fighting over this {name}.", f"{bidders} people are fighting over this.")
    if category in ("VEHICLE", "POWERSPORTS"):
        out["garage"] = (f"Uncle Sam is cleaning out his garage again. Today: a {name}.", "Uncle Sam is cleaning out his garage again.")
    if category == "BOAT":
        out["boat"] = ("Uncle Sam has a boat he doesn't want anymore.", "Uncle Sam doesn't want this boat anymore.")
    if category == "HEAVY EQUIPMENT":
        out["need"] = (f"You don't need this {name}. But you're going to look at it anyway.", "You don't need this. You're looking anyway.")
    if f["agency"] != "The DEA":                  # DEA vehicles may have been seized, not bought
        out["taxes"] = (f"Your tax dollars probably bought this {name}. Want it back?", "Your tax dollars probably bought this.")
    return out


# The strongest facts first; the general ones are for lots with nothing special.
SPECIAL, GENERAL = ["plane", "fight", "typo", "agency", "nobody"], ["garage", "boat", "need", "taxes"]
QUESTIONS = ["Would you pay that?", "What would you pay?", "Good deal?"]


def tell(lot, title, category, bid, bidders, used=()):
    """(kind, spoken lines for both scenes, headline). `used` are kinds already used today."""
    options = hooks(lot, title, category, bid, bidders)
    pick = int(hashlib.sha256(str(lot.get("SaleNo")).encode() + str(lot.get("LotNo")).encode()).hexdigest(), 16)
    pool = [k for k in SPECIAL if k in options and k not in used] or [k for k in GENERAL if k in options and k not in used] or list(options)
    kind = pool[pick % len(pool)]
    f = facts(lot)
    parts = [f"{thousands(f['miles'])} miles"] if f["miles"] else []
    parts += [say for say, _ in f["faults"][:1]]
    said = voice.quick_money(bid) if bid >= 1000 else voice.money(bid)
    if kind in ("typo", "nobody"):                # the opening already gave the bid
        body = " and ".join(parts) + "." if parts else "Bidding is still open."
    elif parts:
        body = ", ".join(parts) + (f", and the bid's at {said}." if bid else ", and still no bids.")
    else:
        body = f"The bid's at {said}." if bid else "Still no bids."
    line2 = f"{body[0].upper()}{body[1:]} {QUESTIONS[pick // 7 % len(QUESTIONS)]} Follow. He's got more."
    return kind, (options[kind][0], line2), options[kind][1]
