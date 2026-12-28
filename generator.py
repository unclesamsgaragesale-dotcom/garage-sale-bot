#!/usr/bin/env python3
"""
Uncle Sam's Garage Sale - daily post generator.

Pulls federal surplus lots from the GSA Auctions API, picks the most
interesting ones, and writes for each pick:
  portrait.png   1080x1350  Instagram / Facebook / Threads / X / Pinterest
  vertical.png   1080x1920  TikTok photo post / Stories
  short.mp4      1080x1920  YouTube Shorts / Reels / TikTok video (silent)
  captions.json  one caption per platform, trimmed to each platform's limit

Usage:
  python3 generator.py --sample                 # use sample_data/sample_lots.json
  GSA_API_KEY=xxxx python3 generator.py         # live feed (free key from api.data.gov)

This script only creates files. It does not publish anything.
"""
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent
API_URL = "https://api.gsa.gov/assets/gsaauctions/v2/auctions"
USER_AGENT = "UncleSamsGarageSale/1.0 (+mailto:unclesamsgaragesale@gmail.com)"

# ---------------------------------------------------------------- palette
NAVY = (11, 31, 58)
NAVY_2 = (20, 48, 86)
PANEL = (16, 40, 72)
CREAM = (247, 240, 222)
GOLD = (255, 196, 61)
RED = (214, 48, 49)
WHITE = (255, 255, 255)
MUTED = (160, 178, 204)

# ---------------------------------------------------------------- categories
CATEGORIES = [
    ("AIRCRAFT", 40, ["aircraft", "airplane", "cessna", "helicopter", "piper", "beechcraft"]),
    ("BOAT", 35, ["boat", "vessel", "outboard", "pontoon", "barge", "skiff"]),
    ("HEAVY EQUIPMENT", 30, ["backhoe", "dump truck", "loader", "excavator", "tractor", "forklift", "dozer",
                             "caterpillar", "grader", "crane"]),
    ("VEHICLE", 30, ["ford", "chevrolet", "chevy", "dodge", "ram ", "toyota", "jeep", "truck", "kia ",
                     "honda", "nissan", "hyundai", "subaru", "gmc", "mazda", "volkswagen", "tesla",
                     "suv", "sedan", "ambulance", "van", "bus", "trailer", "motorcycle", "atv", "utv"]),
    ("POWERSPORTS", 30, ["snowmobile", "ski doo", "ski-doo", "skandic", "polaris", "arctic cat", "golf cart",
                         "club car", "jet ski", "waverunner", "dirt bike"]),
    ("LAB GEAR", 15, ["laboratory", "microscope", "centrifuge", "spectrometer", "oscilloscope"]),
    ("ELECTRONICS", 12, ["laptop", "computer", "monitor", "server", "printer", "camera", "radio"]),
    ("FURNITURE", 0, ["chair", "desk", "cabinet", "table", "shelving", "furniture"]),
]
DEFAULT_CATEGORY = ("SURPLUS", 10)
PARTS_WORDS = ["accessor", " parts", " part ", "component", "misc", " tires", " tire ", " kit", " manual", "spare"]

# Dull industrial lots: they sell, but they make boring posts. Scored down so vehicles,
# aircraft, boats and odd one-off items win the day's slots.
DULL_PENALTY = 40
DULL_PATTERNS = [
    r"\bgenerators?\b", r"\bgen ?sets?\b", r"\bmotors?\b(?! ?(?:home|coach|cycle|scooter|bike))",
    r"\bparts?\b", r"\baccessor", r"\bcomponents?\b", r"\bspares?\b", r"\bmisc", r"\bassorted\b",
    r"\bpallets?\b", r"\bskids?\b", r"\blot of\b", r"\bpumps?\b", r"\bcompressors?\b",
    r"\btransformers?\b", r"\bswitchgear\b", r"\bbreakers?\b", r"\bvalves?\b", r"\bfittings?\b",
    r"\bhvac\b", r"\bair handler", r"\bboilers?\b", r"\bchillers?\b", r"\bcables?\b", r"\bwire\b",
    r"\bscrap\b", r"\bbuckets?\b", r"\battachments?\b", r"\bbatter(?:y|ies)\b", r"\bindustrial\b",
]

HOOKS = {
    "AIRCRAFT": "The U.S. government is selling an aircraft.",
    "BOAT": "The U.S. government is selling a boat.",
    "HEAVY EQUIPMENT": "Uncle Sam is clearing out the equipment yard.",
    "VEHICLE": "The U.S. government is selling this vehicle.",
    "POWERSPORTS": "The U.S. government is selling this ride.",
    "LAB GEAR": "A federal lab is clearing out its shelves.",
    "ELECTRONICS": "Federal surplus electronics, open for bids.",
    "FURNITURE": "Federal office surplus, open for bids.",
    "SURPLUS": "Uncle Sam is clearing out the garage.",
}

# Caption length limits. Instagram 2,200 and Threads 500 are from Meta's docs;
# TikTok photo title 90 / description 4,000 are from TikTok's API reference.
# X, YouTube and Pinterest limits are commonly cited values: confirm before going live.
# Hashtags people who'd want each kind of lot actually follow, added to config.json's general ones.
CATEGORY_TAGS = {
    "AIRCRAFT": ["#aviation", "#airplane", "#pilotlife"],
    "BOAT": ["#boats", "#boatlife", "#fishing"],
    "HEAVY EQUIPMENT": ["#heavyequipment", "#tractor", "#construction"],
    "VEHICLE": ["#trucks", "#carsforsale", "#cheapcars"],
    "POWERSPORTS": ["#golfcart", "#snowmobile", "#offroad"],
    "LAB GEAR": ["#science", "#lab", "#thrift"],
    "ELECTRONICS": ["#tech", "#electronics", "#flipping"],
    "FURNITURE": ["#officefurniture", "#thrift", "#flipping"],
    "SURPLUS": ["#thrift", "#flipping", "#deals"],
}

LIMITS = {"instagram": 2200, "facebook": 2200, "threads": 500, "x": 280,
          "tiktok_title": 90, "tiktok": 4000, "youtube_title": 100, "youtube": 4000,
          "pinterest_title": 100, "pinterest": 500}


# ---------------------------------------------------------------- helpers
def font(name, size):
    """Load a bundled font, falling back to Pillow's default."""
    path = ROOT / "fonts" / name
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        return ImageFont.load_default(size)


def parse_date(text):
    if not text:
        return None
    text = str(text).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%m/%d/%Y %I:%M %p",
                "%m/%d/%Y %H:%M", "%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "")[:19])
    except ValueError:
        return None


def parse_money(text):
    try:
        return float(re.sub(r"[^0-9.]", "", str(text)) or 0)
    except ValueError:
        return 0.0


SMALL = {"of", "and", "with", "or", "in", "for", "on", "to", "x"}
KEEP = {"SUV", "GSA", "LED", "HP", "ATV", "UTV", "RV", "CAT", "I", "II", "III", "IV", "FT", "LB", "LBS"}


# Identifiers that clutter a post title: serial numbers, aircraft tail numbers, VINs, hull IDs.
ID_PATTERNS = [
    # labelled ids: "SN:T20608061", "S/N 1234", "SERIAL NO. 55-A", "VIN: 1FT...", "HIN ABC123", "TAIL # N123AB"
    # The label must be followed by ":", "#" or a space, and the id must contain a digit,
    # so words like SNOW, SERVER, HINGE or TAILGATE are left alone.
    r"[,;]?\s*\(?\b(?:S\s*/\s*N|SN|SER(?:IAL)?\.?(?:\s*(?:NO\.?|NUMBER|NUM|#))?|VIN|HIN"
    r"|TAIL(?:\s*(?:NO\.?|NUMBER|#))?|REG(?:ISTRATION)?\.?(?:\s*(?:NO\.?|#))?)"
    r"(?:\s*[:#]\s*|\s+)(?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]*\)?",
    r"[,;]?\s*\(\s*N\d[A-Z0-9]{0,4}\s*\)",                   # tail number in brackets: "(N2638U)"
    r"[,;]?\s*\b(?=[A-HJ-NPR-Z0-9]*\d)(?=[A-HJ-NPR-Z0-9]*[A-HJ-NPR-Z])[A-HJ-NPR-Z0-9]{17}\b",  # bare 17-char VIN
]


def strip_ids(raw):
    """Remove serial numbers, tail numbers and VINs from a listing title."""
    text = str(raw)
    for pat in ID_PATTERNS:
        text = re.sub(pat, "", text, flags=re.IGNORECASE)
    text = re.sub(r"\(\s*\)", "", text)                     # brackets left empty
    text = re.sub(r"\s+([,;:])", r"\1", text)
    return " ".join(text.split()).strip(" ,;:-")


def nice_title(raw):
    """Turn an ALL-CAPS listing title into readable title case, minus serials/VINs."""
    raw = strip_ids(" ".join(str(raw).split()))
    if raw != raw.upper():
        return raw
    words = []
    for i, w in enumerate(raw.split()):
        core = w.strip(",.;:()")
        if "." in core and len(core) <= 6:
            words.append(w.upper())
        elif any(c.isdigit() for c in core):
            words.append(re.sub(r"(?<=\d)X(?=\d)", "x", w))
        elif core.upper() in KEEP:
            words.append(w.upper())
        elif core.lower() in SMALL and i > 0:
            words.append(w.lower())
        else:
            words.append("/".join("-".join(p.capitalize() for p in q.split("-")) for q in w.split("/")))
    return " ".join(words)


WHOLE_WORDS = {"van", "bus", "atv", "utv", "suv", "ford"}


def categorize(name):
    low = " " + str(name).lower() + " "
    if any(w in low for w in PARTS_WORDS):
        return DEFAULT_CATEGORY  # parts and accessories are not the vehicle itself
    for label, pts, keys in CATEGORIES:
        # short words must stand alone: "van" is also in "advanced", "bus" in "business"
        if any(re.search(rf"\b{k}s?\b", low) if k in WHOLE_WORDS else k in low for k in keys):
            return label, pts
    return DEFAULT_CATEGORY


def is_dull(name):
    low = str(name).lower()
    return any(re.search(p, low) for p in DULL_PATTERNS)


def agency_name(lot):
    name = lot.get("BureauName") or lot.get("AgencyName") or ""
    return nice_title(re.sub(r"\s*\([^)]*\)", "", name))


def lot_id(lot):
    return f"{lot.get('SaleNo', '')}-{lot.get('LotNo', '')}"


def clip(text, limit):
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# ---------------------------------------------------------------- data
def normalize(lot):
    """The live feed uses camelCase keys (saleNo); the docs use SaleNo. Accept both."""
    return {k[:1].upper() + k[1:]: v for k, v in lot.items()}


def load_lots(sample, api_key, file=None):
    if file:
        data = json.loads(Path(file).read_text())
    elif sample:
        data = json.loads((ROOT / "sample_data" / "sample_lots.json").read_text())
    else:
        import requests
        if not api_key:
            sys.exit("Set GSA_API_KEY (free key from https://api.data.gov/signup/) or use --sample.")
        r = requests.get(API_URL, headers={"X-API-KEY": api_key},
                         params={"api_key": api_key, "format": "JSON"}, timeout=90)
        r.raise_for_status()
        data = r.json()
    return [normalize(l) for l in data.get("Results", data.get("results", []))]


def score(lot, now, min_days, bonus=None):
    """Higher is better. Returns None when the lot should not be posted.
    `bonus` is config.json's tuning.category_bonus, set each week by manager.py."""
    name = lot.get("ItemName") or ""
    if not name.strip():
        return None
    end = parse_date(lot.get("AucEndDt"))
    if end is None:
        return None
    days_left = (end.date() - now.date()).days
    if days_left < min_days:
        return None  # closes too soon for followers to act
    cat, pts = categorize(name)
    pts += int((bonus or {}).get(cat, 0))
    if is_dull(name):
        pts -= DULL_PENALTY
    pts += min(int(lot.get("BiddersCount") or 0), 25)
    if days_left <= 4:
        pts += 20
    elif days_left <= 7:
        pts += 10
    if lot.get("ImageURL"):
        pts += 10
    if (lot.get("AuctionStatus") or "").strip().upper().startswith("A"):
        pts += 5
    if parse_money(lot.get("HighBidAmount")) > 0:
        pts += 10
    return pts


PHOTO_RETRY_WAITS = (5, 20)  # seconds to wait before the 2nd and 3rd tries


def fetch_photo(url, waits=PHOTO_RETRY_WAITS, limit=None):
    """Download a lot photo. GSA's photo storage sometimes refuses a request (403) and then
    serves the same photo a little later, so try up to three times before giving up."""
    if not url:
        return None
    import time
    import requests
    for attempt in range(len(waits) + 1):
        try:
            stop = time.monotonic() + (limit or 0)       # `limit`: seconds for the whole download, for photos that can wait
            r = requests.get(url, timeout=min(limit, 30) if limit else 30, stream=limit is not None,
                             headers={"User-Agent": USER_AGENT, "Accept": "image/*"})
            r.raise_for_status()
            if limit is None:
                return Image.open(io.BytesIO(r.content)).convert("RGB")
            data = b""
            for chunk in r.iter_content(65536):
                data += chunk
                if time.monotonic() > stop:
                    raise TimeoutError("photo took too long")
            return Image.open(io.BytesIO(data)).convert("RGB")
        except Exception as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            final = attempt == len(waits) or status == 404
            print(f"   photo {'failed' if final else 'try ' + str(attempt + 1) + ' failed'}: "
                  f"{type(e).__name__}: {str(e)[:160]}")
            if final:
                return None
            time.sleep(waits[attempt])


# ---------------------------------------------------------------- drawing
def wrap(draw, text, fnt, max_w, max_lines):
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if draw.textlength(trial, font=fnt) <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while draw.textlength(lines[-1] + "…", font=fnt) > max_w and " " in lines[-1]:
            lines[-1] = lines[-1].rsplit(" ", 1)[0]
        lines[-1] += "…"
    return lines


def fit_font(draw, text, name, size, max_w, min_size=28):
    while size > min_size and draw.textlength(text, font=font(name, size)) > max_w:
        size -= 2
    return font(name, size)


def placeholder(size, label):
    w, h = size
    img = Image.new("RGB", size, NAVY_2)
    d = ImageDraw.Draw(img)
    for i in range(-h, w, 46):  # diagonal stripes
        d.line([(i, h), (i + h, 0)], fill=PANEL, width=18)
    f = fit_font(d, label, "InterDisplay-Black.otf", 150, w - 160)
    tw = d.textlength(label, font=f)
    d.text(((w - tw) / 2, h / 2 - f.size * 0.62), label, font=f, fill=(46, 82, 130))
    return img


def render(lot, size, cfg, sample=False, photo=None):
    W, H = size
    tall = H > 1500
    M = 64                                   # side margin
    top = 150 if tall else 0                 # keep clear of app chrome on 9:16
    photo_h = 680 if tall else 560
    cat, _ = categorize(lot.get("ItemName", ""))
    img = Image.new("RGB", size, NAVY)
    d = ImageDraw.Draw(img)

    # header
    hy = top + 44
    d.text((M, hy), cfg["brand"], font=font("Inter-Bold.otf", 30), fill=CREAM)
    tag = "LOT OF THE DAY"
    tf = font("Inter-Bold.otf", 24)
    tw = d.textlength(tag, font=tf)
    d.rounded_rectangle([W - M - tw - 36, hy - 6, W - M, hy + 40], radius=23, fill=RED)
    d.text((W - M - tw - 18, hy + 3), tag, font=tf, fill=WHITE)

    # photo
    py = top + 120
    pic = ImageOps.fit(photo, (W, photo_h), Image.LANCZOS) if photo else placeholder((W, photo_h), cat)
    img.paste(pic, (0, py))
    cf = font("Inter-Bold.otf", 26)
    cw = d.textlength(cat, font=cf)
    d.rounded_rectangle([M, py + photo_h - 26, M + cw + 40, py + photo_h + 26], radius=26, fill=GOLD)
    d.text((M + 20, py + photo_h - 16), cat, font=cf, fill=NAVY)
    if sample:
        sf = font("Inter-Bold.otf", 26)
        sw = d.textlength("SAMPLE DATA", font=sf)
        d.rectangle([W - sw - 60, py + 20, W - 20, py + 68], fill=RED)
        d.text((W - sw - 40, py + 28), "SAMPLE DATA", font=sf, fill=WHITE)

    # title
    y = py + photo_h + 60
    tfnt = font("Inter-Bold.otf", 54)
    for line in wrap(d, nice_title(lot.get("ItemName", "")), tfnt, W - 2 * M, 2):
        d.text((M, y), line, font=tfnt, fill=WHITE)
        y += 66
    y += 28 if tall else 14

    # bid
    bid = parse_money(lot.get("HighBidAmount"))
    d.text((M, y), "CURRENT BID", font=font("Inter-SemiBold.otf", 26), fill=MUTED)
    y += 36
    bid_text = f"${bid:,.0f}" if bid else "See listing"
    bf = fit_font(d, bid_text, "InterDisplay-Black.otf", 132 if bid else 96, W - 2 * M)
    d.text((M, y), bid_text, font=bf, fill=GOLD)
    y += int(bf.size * 1.12) + (40 if tall else 14)

    # stats row
    end = parse_date(lot.get("AucEndDt"))
    place = ", ".join(p for p in [str(lot.get("PropertyCity") or "").title(),
                                  str(lot.get("PropertyState") or "").upper()] if p)
    stats = [("BIDDERS", str(int(lot["BiddersCount"])) if lot.get("BiddersCount") is not None else "See listing"),
             ("CLOSES", end.strftime("%a, %b %-d") if end else "See listing"),
             ("LOCATION", place or "See listing")]
    col_w = (W - 2 * M) // 3
    d.line([(M, y), (W - M, y)], fill=NAVY_2, width=3)
    y += 22
    for i, (label, value) in enumerate(stats):
        x = M + i * col_w
        d.text((x, y), label, font=font("Inter-SemiBold.otf", 22), fill=MUTED)
        vf = fit_font(d, value, "Inter-Bold.otf", 38, col_w - 24, 22)
        d.text((x, y + 34), value, font=vf, fill=WHITE)
    y += 98
    agency = agency_name(lot)
    if agency:
        af = fit_font(d, "Seller: " + agency, "Inter-Regular.otf", 28, W - 2 * M, 20)
        d.text((M, y), "Seller: " + agency, font=af, fill=MUTED)
        y += 44

    # footer
    fy = (y + 50) if tall else H - 74
    d.line([(M, fy - 18), (W - M, fy - 18)], fill=NAVY_2, width=3)
    d.text((M, fy), "Link in bio to bid  ·  Not affiliated with GSA",
           font=font("Inter-Regular.otf", 24), fill=MUTED)
    hf = font("Inter-SemiBold.otf", 24)
    hw = d.textlength(cfg["handle"], font=hf)
    if tall:
        d.text((M, fy + 38), cfg["handle"], font=hf, fill=CREAM)
    else:
        d.text((W - M - hw, fy), cfg["handle"], font=hf, fill=CREAM)
    return img


TRUCK = re.compile(r"\bf[- ]?[1-4]50\b|silverado|\bsierra\b|\bram\s?[1-3]500\b|\btundra\b|\btacoma\b|"
                   r"\bcolorado\b|\bcanyon\b|\bford ranger\b|\bfrontier\b|\btitan\b|\bpickup\b", re.I)


def is_pickup(name):
    return bool(TRUCK.search(name)) and categorize(name)[0] == "VEHICLE" and not is_dull(name)


def opening_for(cfg, now, n):
    """How post number n opens: "guess" (plain: "Guess the bid?") or "story" (Uncle Sam's personality,
    story.py). config.json tuning.opening is "test" until manager.py picks the winner: posts then
    alternate, and the order flips every day, so both kinds share the same days and time slots."""
    choice = cfg.get("tuning", {}).get("opening", "story")
    return ("story" if (now.toordinal() + n) % 2 else "guess") if choice == "test" else choice


def script_for(lot, opening, used=()):
    """{"kind", "lines" (spoken over each scene), "headline" (on screen; None for the plain opening)}."""
    import story
    import voice
    title = nice_title(lot.get("ItemName", ""))
    bid, bidders = parse_money(lot.get("HighBidAmount")), int(lot.get("BiddersCount") or 0)
    if opening == "story":
        kind, lines, headline = story.tell(lot, title, categorize(lot.get("ItemName", ""))[0], bid, bidders, used)
        return {"kind": kind, "lines": lines, "headline": headline}
    name = voice.spoken_name(title)
    second = f"It's at {voice.money(bid)}." if bid else "Nobody has bid yet."
    return {"kind": "guess", "lines": (f"Guess the bid on this {name}.", f"{second} Follow for a new one every day."), "headline": None}


def render_hook(lot, photo, size=(1080, 1920), headline=None):
    """Opening frame of the short: the whole photo and a question. The "guess" opening keeps the
    price for the next scene; with a `headline` (story.py) that line leads instead."""
    W, H = size
    cat, _ = categorize(lot.get("ItemName", ""))
    img = Image.new("RGB", size, NAVY)
    d = ImageDraw.Draw(img)
    M = 72
    y = 230                                                    # below the app's top bar
    title = nice_title(lot.get("ItemName", ""))
    d.text((M, y), "UNCLE SAM'S GARAGE SALE" if headline else "UNCLE SAM IS SELLING", font=font("Inter-Bold.otf", 40), fill=GOLD)
    y += 66
    tf = font("InterDisplay-Black.otf", 88)
    lines = wrap(d, headline or title, tf, W - 2 * M, 3)
    for line in lines:
        d.text((M, y), line, font=tf, fill=WHITE)
        y += 100
    ph = 820
    py = max(y + 40, 560)
    pic = ImageOps.fit(photo, (W, ph), Image.LANCZOS) if photo else placeholder((W, ph), cat)
    img.paste(pic, (0, py))
    y = py + ph + 70
    if headline:
        for line in wrap(d, title, font("InterDisplay-Black.otf", 76), W - 2 * M, 2):
            d.text((M, y), line, font=font("InterDisplay-Black.otf", 76), fill=GOLD)
            y += 88
        return img
    else:
        q, sub = "Guess the bid?", "Comment your guess, then keep watching."
    qf = fit_font(d, q, "InterDisplay-Black.otf", 120, W - 2 * M)
    d.text((M, y), q, font=qf, fill=GOLD)
    d.text((M, y + 150), sub,
           font=font("Inter-SemiBold.otf", 38), fill=CREAM)
    return img


def make_video(hook_path, card_path, out_path, hook_s=3, card_s=5, lines=None, speaker=None):
    """Two scenes: the hook (photo + question), then the price card, each with a slow push-in.
    H.264, 30 fps, about 8 seconds. With `lines` (one per scene) and a `speaker` it is narrated and
    the scenes stretch to fit; otherwise, or if the voice fails, it is silent."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    fade = 0.4
    wavs = [Path(out_path).with_suffix(f".{n}.wav") for n in (0, 1)]
    spoken = False
    if lines and speaker and speaker != "off":
        import voice
        secs = [voice.speak(text, wav, speaker) for text, wav in zip(lines, wavs)]
        if all(secs):
            spoken = True
            hook_s, card_s = max(hook_s, secs[0] + 0.7), max(card_s, secs[1] + 1.1)

    def scene(n, secs):
        frames = int(secs * 30)
        return (f"[{n}:v]scale=2160:3840,zoompan=z='1+0.05*on/{frames}':x='iw/2-(iw/zoom/2)':"
                f"y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,setsar=1[v{n}]")
    graph = ";".join([scene(0, hook_s), scene(1, card_s),
                      f"[v0][v1]xfade=transition=slideup:duration={fade}:offset={hook_s - fade},format=yuv420p[out]"])
    sound_in, sound_out = [], []
    if spoken:
        second = int((hook_s - fade + 0.3) * 1000)          # the second line starts as the card lands
        graph += (f";[2:a]adelay=100:all=1[a0];[3:a]adelay={second}:all=1[a1];[a0][a1]amix=inputs=2:duration=longest:"
                  f"normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,apad[aud]")
        sound_in = ["-i", str(wavs[0]), "-i", str(wavs[1])]
        sound_out = ["-map", "[aud]", "-c:a", "aac", "-b:a", "128k", "-ac", "2",
                     "-t", f"{int(hook_s * 30) / 30 + int(card_s * 30) / 30 - fade:.2f}"]
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", str(hook_path), "-i", str(card_path), *sound_in,
           "-filter_complex", graph, "-map", "[out]", *sound_out, "-c:v", "libx264", "-preset", "medium",
           "-crf", "20", "-movflags", "+faststart", str(out_path)]
    ok = subprocess.run(cmd).returncode == 0
    for wav in wavs:
        wav.unlink(missing_ok=True)
    if spoken and not ok:                        # never lose a post over the sound
        return make_video(hook_path, card_path, out_path)
    return ok


def video_info(path):
    """(length in seconds, has sound), read from ffmpeg's description of the file."""
    out = subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    return (round(int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]), 1) if m else None), "Audio:" in out


# ---------------------------------------------------------------- captions
def captions(lot, cfg, script=None):
    name = nice_title(lot.get("ItemName", ""))
    cat, _ = categorize(lot.get("ItemName", ""))
    bid = parse_money(lot.get("HighBidAmount"))
    bidders = int(lot.get("BiddersCount") or 0)
    end = parse_date(lot.get("AucEndDt"))
    place = ", ".join(p for p in [str(lot.get("PropertyCity") or "").title(),
                                  str(lot.get("PropertyState") or "").upper()] if p)
    agency = agency_name(lot)
    bid_line = (f"Current bid: ${bid:,.0f} ({bidders} bidder{'s' if bidders != 1 else ''})"
                if bid else "Current bid: see listing")
    close_line = f"Closes: {end.strftime('%a, %b %-d')}" if end else "Closing date: see listing"
    find = (f"Tap the link in our bio to bid. (On gsaauctions.gov it is sale {lot.get('SaleNo')}, "
            f"lot {lot.get('LotNo')}.)")
    url = lot.get("ItemDescURL") or "https://www.gsaauctions.gov"
    legal = ("Uncle Sam's Garage Sale is an independent auction discovery service and is not affiliated "
             "with or endorsed by the U.S. government. All bidding and purchases take place through the "
             "official government auction websites. Prices and availability are subject to change.")
    hook = HOOKS[cat]
    import story
    headline = (script or {}).get("headline")
    question = f"{headline} {name}. What would you pay? 👇" if headline else f"Guess what this {name} is going for 👇"
    short_name = clip(name, 42)
    a = "an" if short_name[:1].lower() in "aeiou" else "a"
    stop = "" if short_name.endswith("…") else "."
    ask = " Guess the bid?"
    extra = cfg.get("tuning", {}).get("extra_tags", {}).get(cat, [])
    tag_list = list(dict.fromkeys(cfg["hashtags"] + CATEGORY_TAGS.get(cat, []) + extra))
    tags = " ".join(tag_list)
    follow = "Follow for a new government auction find every day."

    listed = story.facts(lot)                    # what the seller admits, which most posts leave out
    extra_facts = ([f"Miles: {listed['miles']:,} (per listing)"] if listed["miles"] else []) + \
                  ([f"Heads up: {', '.join(short for _, short in listed['faults'])}"] if listed["faults"] else [])
    facts = [name, bid_line, close_line, *extra_facts]
    if place:
        facts.append(f"Location: {place}")
    if agency:
        facts.append(f"Seller: {agency}")
    long = "\n".join([question, "", hook, *facts, "", "What's your max bid? Comment it.", follow,
                      "", find, cfg["signup_line"], *filter(None, [cfg.get("spanish_line")]), "", legal])
    long_link = "\n".join([hook, "", *facts, "", f"Listing: {url}", "", legal])
    # YouTube Shorts do not make description links clickable, so point to the channel link too.
    long_yt = "\n".join([question, "", hook, *facts, "", "What's your max bid? Comment it.",
                          "Subscribe for a new government auction find every day.",
                          "", "Bid link: tap the link on our channel page.",
                          f"Listing: {url}", "", legal])
    short = f"{hook} {name}. {bid_line}. {close_line.replace('Closes: ', 'Closes ')}."

    return {
        "instagram": clip(long + "\n\n" + tags, LIMITS["instagram"]),
        "facebook": clip(long_link, LIMITS["facebook"]),
        "threads": clip(f"{short}\n\n{url}\nNot affiliated with GSA.", LIMITS["threads"]),
        "x": clip(f"{hook} {name}. {bid_line}.", LIMITS["x"] - 25) + " " + url,
        "tiktok_title": clip(f"{headline} {short_name}", LIMITS["tiktok_title"]) if headline else clip(f"Uncle Sam is selling {a} {short_name}{stop}{ask}", LIMITS["tiktok_title"]),
        "tiktok": clip(long + "\n\n" + tags, LIMITS["tiktok"]),
        "youtube_title": clip(f"{headline} {short_name}", LIMITS["youtube_title"] - 8) + " #Shorts" if headline else clip(f"The government is selling {a} {short_name}{stop}{ask}",
                              LIMITS["youtube_title"] - 8) + " #Shorts",
        "youtube": clip(long_yt, LIMITS["youtube"]),
        "pinterest_title": clip(name, LIMITS["pinterest_title"]),
        "pinterest": clip(f"{short} Not affiliated with GSA.", LIMITS["pinterest"]),
        "link": url,
    }


# ---------------------------------------------------------------- link-in-bio page
SITE_KEEP_DAYS = 14          # drop a lot from the page this long after it was posted, even if still open
MORE_COUNT = 40              # extra open lots listed under "More lots closing soon"
MORE_PER_CATEGORY = 12       # so the list is not all pickup trucks


def pick_more(ranked, exclude, day):
    """Best-scoring open lots that were not posted, skipping dull industrial ones."""
    more, per_cat = [], {}
    for _, lot in ranked:
        name = lot.get("ItemName", "")
        preview = str(lot.get("AuctionStatus") or "").strip().lower() == "preview"     # bidding hasn't opened
        if lot_id(lot) in exclude or is_dull(name) or preview:
            continue
        cat = categorize(name)[0]
        if per_cat.get(cat, 0) >= MORE_PER_CATEGORY:
            continue
        per_cat[cat] = per_cat.get(cat, 0) + 1
        more.append(site_entry(lot, day, None))
        if len(more) >= MORE_COUNT:
            break
    return more


def safe_url(url):
    url = str(url or "").strip()
    return url if url.startswith("https://") else "https://www.gsaauctions.gov"


def site_entry(lot, day, img_name):
    end = parse_date(lot.get("AucEndDt"))
    return {
        "lot": lot_id(lot), "posted": day, "title": nice_title(lot.get("ItemName", "")),
        "category": categorize(lot.get("ItemName", ""))[0],
        "bid": parse_money(lot.get("HighBidAmount")), "bidders": int(lot.get("BiddersCount") or 0),
        "closes": end.isoformat() if end else None,
        "place": ", ".join(p for p in [str(lot.get("PropertyCity") or "").title(),
                                       str(lot.get("PropertyState") or "").upper()] if p),
        "url": safe_url(lot.get("ItemDescURL")), "img": img_name,
        "photo_url": lot.get("ImageURL") or "",
    }


def save_thumb(photo, portrait_path, dest):
    """A small JPG for the web page: the listing photo if we have one, else the post image."""
    if photo is None:   # no listing photo: use just the picture band of the post image, not its text
        photo = Image.open(portrait_path).convert("RGB").crop((0, 120, 1080, 650))
    img = ImageOps.fit(photo, (720, 480), Image.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, "JPEG", quality=80, optimize=True)


def add_more_thumbs(more, site_dir):
    """Cache 480px card photos. Retain usable smaller thumbnails if a refresh fails."""
    from concurrent.futures import ThreadPoolExecutor
    thumbs = site_dir / "img" / "more"
    thumbs.mkdir(parents=True, exist_ok=True)

    def one(m):
        name = re.sub(r"[^A-Za-z0-9-]+", "-", m["lot"]) + ".jpg"
        dest = thumbs / name
        try:
            with Image.open(dest) as cached:
                width = cached.width
        except OSError:
            width = 0
        if width < 480:
            photo = fetch_photo(m.get("photo_url"))
            if photo is not None:
                tmp = dest.with_suffix(".tmp")
                ImageOps.fit(photo, (480, 320), Image.LANCZOS).save(tmp, "JPEG", quality=78, optimize=True)
                tmp.replace(dest)
            elif not width:
                return {k: v for k, v in m.items() if k != "img"}
        return {**m, "img": "more/" + name}
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(one, more))


def refresh_entry(entry, feed, now):
    """Bring an older card up to date from today's feed: bid, bidders and closing time as GSA lists them now,
    even if the bid went down. "seen" is when we last read them. A lot missing from the feed keeps its old
    figures and its old "seen", and is marked unconfirmed: it may be sold, withdrawn or closed early."""
    lot = feed.get(entry["lot"])
    from seo import active
    preview = bool(lot) and str(lot.get("AuctionStatus") or "").strip().lower() == "preview"
    if not lot or not (preview or active(lot, now)):
        return {**entry, "confirmed": False}
    start = parse_date(lot.get("AucStartDt")) if preview else None
    entry = {**{k: v for k, v in entry.items() if k != "opens"}, **({"opens": start.isoformat()} if start else {})}
    end = parse_date(lot.get("AucEndDt"))
    return {**entry, "bid": parse_money(lot.get("HighBidAmount")), "bidders": int(lot.get("BiddersCount") or 0),
            "closes": end.isoformat() if end else entry.get("closes"), "seen": now.isoformat(timespec="seconds"), "confirmed": True}


def full_time(text):
    """True only for a complete time as build_site() writes it, so a bare date can't pass for midnight."""
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S").isoformat() == text
    except (TypeError, ValueError):
        return False


def load_snapshot(site_dir):
    """When the feed behind the page was read, or "" if unknown or unreadable."""
    try:
        at = json.loads((site_dir / "snapshot.json").read_text())["at"]
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    return at if full_time(at) else ""


def is_fresh(entry, snapshot, now):
    """May we call this lot open and its bid current? Only if the latest feed listed it, and we read that feed today.
    Anything missing or unclear counts as not fresh."""
    return full_time(snapshot) and entry.get("confirmed") is True and entry.get("seen") == snapshot and snapshot[:10] == now.strftime("%Y-%m-%d")


def seen_text(entry, snapshot):
    """When we last saw a lot's figures: the date, plus the time if that was on the day of the latest feed."""
    seen = parse_date(entry.get("seen") or entry.get("posted"))
    if seen is None:
        return "date unknown"
    same_day = full_time(entry.get("seen")) and entry["seen"][:10] == snapshot[:10]
    return seen.strftime("%b %-d, %-I:%M %p" if same_day else "%b %-d")


def still_open(entry, now):
    """The feed often gives a closing date without a time; such a lot stays open through that whole day."""
    end = parse_date(entry.get("closes"))
    if end is None:
        return True
    return end.date() >= now.date() if (end.hour, end.minute) == (0, 0) else end > now


def build_site(site_dir, new_entries, now, cfg, more=None, feed=None):
    """Keep a rolling list of recent picks that are still open and write index.html.
    `more` is today's list of other good open lots; None keeps the last saved list.
    `feed` is {lot id: lot} from this run; every card is checked against it, so an empty feed confirms nothing.
    None (a rebuild without a feed) changes no figures, no "seen" times and not the snapshot time."""
    data_file = site_dir / "lots.json"
    entries = json.loads(data_file.read_text()) if data_file.exists() else []
    new_ids = {e["lot"] for e in new_entries}
    entries = new_entries + [e for e in entries if e["lot"] not in new_ids]
    cutoff = (now - timedelta(days=SITE_KEEP_DAYS)).strftime("%Y-%m-%d")

    if feed is not None:
        (site_dir / "snapshot.json").parent.mkdir(parents=True, exist_ok=True)
        (site_dir / "snapshot.json").write_text(json.dumps({"at": now.isoformat(timespec="seconds")}))
        entries = [refresh_entry(e, feed, now) for e in entries]
    entries = [e for e in entries if still_open(e, now) and e["posted"] >= cutoff]
    entries.sort(key=lambda e: (e["posted"], e["lot"]), reverse=True)
    data_file.parent.mkdir(parents=True, exist_ok=True)
    data_file.write_text(json.dumps(entries, indent=2))

    more_file = site_dir / "more.json"
    if more is None:
        more = json.loads(more_file.read_text()) if more_file.exists() else []
    if feed is not None:
        more = [refresh_entry(m, feed, now) for m in more]
    shown = {e["lot"] for e in entries}
    more = [m for m in more if m["lot"] not in shown and still_open(m, now)]
    more.sort(key=lambda m: (m.get("closes") or "9999", m["lot"]))
    more_file.write_text(json.dumps(more, indent=2))

    keep = {e["img"] for e in entries} | {m["img"] for m in more if m.get("img")}
    for f in (site_dir / "img").rglob("*.jpg"):         # remove photos of lots no longer listed
        if f.relative_to(site_dir / "img").as_posix() not in keep:
            f.unlink()

    (site_dir / ".nojekyll").write_text("")
    from seo import inventory
    snapshot = load_snapshot(site_dir)
    if feed is not None:
        catalog = inventory(list(feed.values()), now)
    else:
        try:
            catalog = json.loads((site_dir / "state-counts.json").read_text())
        except (OSError, ValueError):
            catalog = {}
    counts = catalog.get("counts") if catalog.get("at") == snapshot and snapshot[:10] == now.date().isoformat() else None
    (site_dir / "index.html").write_text(site_html(entries, now, cfg, more, snapshot, counts, catalog.get("total") if counts else None))


def bid_conflicts(site_dir, feed):
    """Every place the saved page data disagrees with the feed it was just built from. Should be empty."""
    problems = []
    for name in ("lots.json", "more.json"):
        for x in json.loads((site_dir / name).read_text()) if (site_dir / name).exists() else []:
            lot = feed.get(x["lot"])
            if lot and abs(x["bid"] - parse_money(lot.get("HighBidAmount"))) >= 0.01:
                problems.append(f"{name} {x['lot']}: page {x['bid']:,.0f}, feed {parse_money(lot.get('HighBidAmount')):,.0f}")
    return problems


def time_left(end, now):
    if not end:
        return "", ""
    days = (end.date() - now.date()).days
    if days <= 0:
        return "Ends today", "hot"
    if days == 1:
        return "Ends tomorrow", "hot"
    return f"{days} days left", ""


def signup_html(cfg, e):
    """Email signup box. Shown only once config.json has newsletter_form (a Beehiiv subscribe form ID)."""
    form_id = str(cfg.get("newsletter_form") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", form_id):
        return ""
    return f"""
  <section class="signup" id="signup">
    <div class="signup-text">
      <h2>Get the weekly picks</h2>
      <p>A free roundup of government auction finds. Unsubscribe anytime.</p>
    </div>
    <div class="signup-form">
      <script async src="https://subscribe-forms.beehiiv.com/v3/loader.js" data-beehiiv-form="{form_id}"></script>
    </div>
  </section>"""


def lot_card(x, snapshot, now, eager=False):
    """One lot, as shown on the homepage and on every directory page. `src` is a ready image path; `img` is a file in docs/img/."""
    from html import escape as e
    from seo import STATES, state_of
    fresh = is_fresh(x, snapshot, now)
    end = parse_date(x.get("closes"))
    closes = end.strftime("%b %-d") if end else "See listing"
    left, hot = time_left(end, now)
    bid = f"${x['bid']:,.0f}" if x["bid"] else "No bids yet"
    bidders = x.get("bidders") or 0
    bid_note = f"{bidders} bidder{'s' if bidders != 1 else ''}" if x["bid"] else "Check the opening bid at GSA"
    label = "current bid" if x["bid"] else ""
    opens = parse_date(x.get("opens"))
    if opens and not x["bid"]:
        bid, bid_note = "Preview", f"bidding opens {opens.strftime('%b %-d')}"
    if not fresh:
        label = f"last bid we saw, {seen_text(x, snapshot)}"
        if not x["bid"]:
            bid, bid_note, label = "See listing", f"no bids when we looked {seen_text(x, snapshot)}", ""
    cat = x.get("cat") or categorize(x["title"])[0]
    state = state_of(x) or ""
    src = x.get("src") or (f"img/{x['img']}" if x.get("img") else "")
    photo = (f'<img src="{e(src)}" alt="{e(x["title"])}" loading="{"eager" if eager else "lazy"}">'
             if src else '<span>See listing for photos</span>')
    if fresh:
        timing = f'<span class="{"hot" if hot else "closing"}">{e(left)} · {e(closes)}</span>' if end else "See listing"
    else:
        timing = f'<span>Availability unconfirmed · Last seen {e(seen_text(x, snapshot))}</span>'
    url = e(safe_url(x.get("url")))
    truck = "truck pickup" if is_pickup(x["title"]) else ""
    keywords = f"{x['title']} {x['place']} {STATES.get(state, '')} {cat} {truck} {x['lot']}"
    return f"""
    <article class="card" data-id="{e(x['lot'])}" data-search="{e(keywords)}" data-cat="{e(cat)}" data-state="{state}"
             data-end="{e(x.get('closes') or '')}" data-bid="{float(x['bid']) if fresh and x['bid'] else ''}">
      <a class="photo" href="{url}" rel="noopener" target="_blank" aria-label="View {e(x['title'])} at GSA Auctions">{photo}</a>
      <button type="button" class="save" aria-label="Save {e(x['title'])}" aria-pressed="false" hidden><svg aria-hidden="true"><use href="#bookmark"/></svg></button>
      <div class="body">
        <div class="category">{e(cat)}</div>
        <h3>{e(x['title'])}</h3>
        <div class="place"><svg aria-hidden="true"><use href="#pin"/></svg>{e(x['place'] or 'See listing')}</div>
        <div class="bidline"><span class="bid">{e(bid)}</span><span class="bidnote">{e(" · ".join(filter(None, [label, bid_note])))}</span></div>
        <div class="timing">{timing}</div>
        <a class="btn" href="{url}" rel="noopener" target="_blank">View at GSA <span aria-hidden="true">↗</span></a>
      </div>
    </article>"""


def site_html(entries, now, cfg, more=(), snapshot="", counts=None, everything=None):
    from html import escape as e
    more = list(more)
    today = now.strftime("%Y-%m-%d")
    from seo import STATES, US, CATEGORY_PAGES, state_of, notify_link
    entries = list(entries)
    picks, others, categories, states = [], [], set(), set()
    for i, x in enumerate(entries + more):
        cat, state = categorize(x["title"])[0], state_of(x) or ""
        categories.add(cat)
        if state:
            states.add(state)
        fresh = is_fresh(x, snapshot, now)
        card = lot_card(x, snapshot, now, eager=i < 3)
        featured = i < len(entries) and fresh and x["posted"] == today
        if featured:
            picks.append(card)
        else:
            others.append((not fresh, x.get("closes") or "9999", card))
    options = "".join(f'<option value="{e(c)}">{e(c.title())}</option>' for c in sorted(categories | set(CATEGORY_PAGES)))
    counts = counts or {}
    def option(st):
        number = counts.get(st)
        label = f" ({number})" if number is not None else ""
        return f'<option value="{st}">{e(STATES[st])}{label}</option>'
    places = "".join(option(st) for st in sorted(US, key=STATES.get))
    extra = sorted((states | {st for st, n in counts.items() if n}) - US, key=STATES.get)
    if extra:
        places += '<optgroup label="District and territories">' + "".join(map(option, extra)) + '</optgroup>'
    state_panels = []
    for st in sorted(US | set(extra)):
        n = counts.get(st)
        name = e(STATES[st])
        if n is None:
            action = '<a href="browse/#states">Check the state directory →</a>'
        elif n:
            action = f'<a href="s/{st.lower()}/">View all {n} active lot{"s" if n != 1 else ""} in {name} →</a>'
        else:
            action = f'<strong>No active lots in {name} at the last check.</strong> {notify_link(cfg, st)}'
        state_panels.append(f'<div id="region-{st}" data-count="{n or 0}" hidden>{action}</div>')
    signup = signup_html(cfg, e)
    email = '<a class="email" href="#signup">Weekly picks</a>' if signup else ""
    css = (ROOT / "homepage.css").read_text()
    js = (ROOT / "homepage.js").read_text()
    brand = e(cfg["brand"].title().replace("'S", "'s"))
    handle = cfg["handle"].lstrip("@")
    socials = [("Instagram", f"https://www.instagram.com/{handle}/"),
               ("TikTok", f"https://www.tiktok.com/@{handle}"),
               ("YouTube", cfg.get("youtube_url", ""))]
    social_links = "".join(f'<a href="{e(u)}" rel="noopener" target="_blank">{n}</a>' for n, u in socials if u)
    total = everything or sum(is_fresh(x, snapshot, now) for x in [*entries, *more])
    open_count = f"{total} open lot{'' if total == 1 else 's'}" if total else "No lots confirmed open right now"
    # when the figures were read from GSA, which is not when the page was drawn
    read_at = parse_date(snapshot) if full_time(snapshot) else None
    updated = f"Bids as of {read_at.strftime('%a, %b %-d, %-I:%M %p ET')}" if read_at else "Check each listing for the current bid"
    site_url = cfg.get("site_url", "")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{brand}: government auction finds, picked daily</title>
<meta name="description" content="Interesting federal surplus lots, picked daily: vehicles, boats, aircraft and odd finds. Tap any lot to bid on the official GSA Auctions site.">
<meta name="theme-color" content="#0b1f3a">
<link rel="icon" href="assets/favicon.png">
<link rel="apple-touch-icon" href="assets/apple-touch-icon.png">
<meta property="og:type" content="website">
<meta property="og:title" content="{brand}">
<meta property="og:description" content="Government auction finds, picked daily. Tap a lot to bid on gsaauctions.gov.">
<meta property="og:image" content="{e(site_url)}/assets/og.jpg">
<link rel="canonical" href="{e(site_url)}/">
<meta property="og:url" content="{e(site_url)}/">
<meta name="twitter:card" content="summary_large_image">
<style>{css}</style>
</head>
<body data-at="{e(str(snapshot))}">
<svg class="icons" aria-hidden="true"><defs>
  <symbol id="bookmark" viewBox="0 0 24 24"><path d="M6 3h12a1 1 0 0 1 1 1v17l-7-5-7 5V4a1 1 0 0 1 1-1Z"/></symbol>
  <symbol id="pin" viewBox="0 0 24 24"><path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/></symbol>
</defs></svg>
<header>
 <div class="mast wrap">
  <h1><picture>
    <source type="image/webp" srcset="assets/banner-1000.webp 1000w, assets/banner-2000.webp 2000w" sizes="(max-width:760px) 100vw, 460px">
    <img src="assets/banner-1000.jpg" width="2000" height="667" alt="{brand} — government auctions">
  </picture></h1>
  <div class="tools">
    <nav aria-label="Main"><a href="browse/">Browse all</a><a href="how-it-works/">How to bid</a>{email}
      <button id="saved" aria-pressed="false" hidden><svg aria-hidden="true"><use href="#bookmark"/></svg>Saved <span id="number">0</span></button>
    </nav>
    <label class="search" hidden><svg aria-hidden="true" viewBox="0 0 24 24"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
      <input id="query" type="search" placeholder="Search by item, city or lot" aria-label="Search all lots by item, city or lot number">
    </label>
  </div>
 </div>
</header>
<main class="wrap">
  <div class="filters" hidden>
    <select id="category" aria-label="Category"><option value="">All categories</option>{options}</select>
    <select id="state" aria-label="Pickup state and active lots in full directory"><option value="">All states</option>{places}</select>
    <select id="sort" aria-label="Sort by"><option value="">Featured</option><option value="end">Closing soon</option><option value="low">Bid low to high</option><option value="high">Bid high to low</option></select>
    <button id="reset" hidden>Clear filters</button>
    <div class="meta"><span>{open_count}</span> · {e(updated)}</div>
  </div>
  <noscript>{open_count} · {e(updated)}</noscript>
  <div class="regions" aria-live="polite">{''.join(state_panels)}</div>
  <div id="notice" role="status"></div>
  <section id="featured"{"" if picks else " hidden"}>
    <div class="title"><h2>Today’s picks</h2><a href="#more"{"" if others else " hidden"}>More lots ↓</a></div>
    <div class="grid">{''.join(picks)}</div>
  </section>
{signup}
  <section id="more">
    <div class="title"><h2 id="heading" aria-live="polite">More auction finds</h2><a href="browse/">All auctions ↗</a></div>
    <div class="grid">{''.join(c for _, _, c in sorted(others))}</div>
    <p id="partial" hidden>We couldn't load every lot, so this covers today's homepage lots only. <a href="browse/">Browse the full directory</a></p>
    <p id="empty"{' hidden' if others or picks else ''}>No lots to show. Try browsing by state or category.</p>
  </section>
  <a class="directory" href="browse/">Browse all auctions by state or category →</a>
</main>
<div class="wrap">
  <footer>
    <div class="social">{social_links}</div>
    <p><a href="how-it-works/">How to buy</a> · <a href="como-funciona/">Cómo comprar</a> · <a href="browse/">Browse every open lot by category or state</a> · <a href="advertise/">Advertise with us</a></p>
    <p>{brand} is an independent auction discovery service. It is not affiliated with or endorsed by the
    U.S. government or GSA. All bidding happens on gsaauctions.gov.</p>
    <p>Bids and closing dates are from when the page was last updated and may have changed. Check the listing before you bid.</p>
  </footer>
</div>
<script>{js}</script>
</body>
</html>
"""


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Generate today's auction posts.")
    ap.add_argument("--sample", action="store_true", help="use bundled sample lots")
    ap.add_argument("--file", help="read lots from a saved JSON file instead of the live feed")
    ap.add_argument("--today", help="override the current date/time, YYYY-MM-DDTHH:MM")
    ap.add_argument("--count", type=int, help="number of posts to make")
    ap.add_argument("--no-video", action="store_true")
    args = ap.parse_args()

    cfg = json.loads((ROOT / "config.json").read_text())
    now = datetime.fromisoformat(args.today) if args.today else datetime.now()
    count = args.count or cfg["posts_per_day"]

    state_file = ROOT / "state" / ("posted_sample.json" if (args.sample or args.file) else "posted.json")
    state_file.parent.mkdir(exist_ok=True)
    posted = set(json.loads(state_file.read_text())) if state_file.exists() else set()

    lots = load_lots(args.sample, os.environ.get("GSA_API_KEY"), args.file)
    if not (args.sample or args.file):           # daily market snapshot for manager.py
        stats_file = ROOT / "state" / "feed_stats.json"
        stats = json.loads(stats_file.read_text()) if stats_file.exists() else {}
        today_stats = {}
        for lot in lots:
            c = today_stats.setdefault(categorize(lot.get("ItemName", ""))[0], {"lots": 0, "bidders": 0})
            c["lots"] += 1
            c["bidders"] += int(lot.get("BiddersCount") or 0)
        stats[now.strftime("%Y-%m-%d")] = {c: {"lots": v["lots"], "avg_bidders": round(v["bidders"] / v["lots"], 2)}
                                           for c, v in today_stats.items()}
        keep = (now - timedelta(days=30)).strftime("%Y-%m-%d")
        stats_file.write_text(json.dumps({d: v for d, v in sorted(stats.items()) if d >= keep}, indent=2))
    ranked = []
    for lot in lots:
        if lot_id(lot) in posted:
            continue
        s = score(lot, now, cfg["min_days_before_close"], cfg.get("tuning", {}).get("category_bonus"))
        if s is not None:
            ranked.append((s, lot))
    ranked.sort(key=lambda t: (-t[0], lot_id(t[1])))
    picks, seen = [], set()
    for s, lot in ranked:                      # first pass: one per category
        cat = categorize(lot["ItemName"])[0]
        if cat not in seen and len(picks) < count:
            picks.append((s, lot)); seen.add(cat)
    for item in ranked:                        # second pass: fill what is left
        if len(picks) < count and item not in picks:
            picks.append(item)

    if cfg.get("youtube_truck_first"):           # publish.py gives YouTube only the first post of the day
        truck = next((item for item in ranked if is_pickup(item[1]["ItemName"])), None)
        if truck:
            others = [p for p in picks if p[1] is not truck[1]]
            # keep one per category: the truck stands in for the day's other vehicle, if there is one
            swap = next((p for p in others if categorize(p[1]["ItemName"])[0] == "VEHICLE"), None)
            if len(others) >= count and swap:
                others.remove(swap)
            picks = ([truck] + others)[:count]

    day = now.strftime("%Y-%m-%d")
    out_dir = ROOT / "out" / day
    # The live link-in-bio page lives in docs/ (served by GitHub Pages). Test runs get a preview copy.
    site_dir = (out_dir / "site-preview") if (args.sample or args.file) else (ROOT / "docs")
    manifest, site_entries, new_posts, used = [], [], [], []
    for n, (s, lot) in enumerate(picks, 1):
        slug = re.sub(r"[^a-z0-9]+", "-", nice_title(lot["ItemName"]).lower()).strip("-")[:40]
        folder = out_dir / f"{n:02d}-{slug}"
        folder.mkdir(parents=True, exist_ok=True)
        photo = None if args.sample else fetch_photo(lot.get("ImageURL"))
        watermark = args.sample
        render(lot, (1080, 1350), cfg, watermark, photo).save(folder / "portrait.png")
        render(lot, (1080, 1920), cfg, watermark, photo).save(folder / "vertical.png")
        script = script_for(lot, opening_for(cfg, now, n), used)
        used.append(script["kind"])
        render_hook(lot, photo, headline=script["headline"]).save(folder / "hook.jpg", quality=88)
        video = False if args.no_video else make_video(folder / "hook.jpg", folder / "vertical.png", folder / "short.mp4",
                                                       lines=script["lines"], speaker=cfg.get("voice"))
        caps = captions(lot, cfg, script)
        (folder / "captions.json").write_text(json.dumps(caps, indent=2, ensure_ascii=False))
        img_name = re.sub(r"[^A-Za-z0-9-]+", "-", lot_id(lot)) + ".jpg"
        save_thumb(photo, folder / "portrait.png", site_dir / "img" / img_name)
        site_entries.append(site_entry(lot, day, img_name))
        manifest.append({"lot": lot_id(lot), "score": s, "folder": str(folder.relative_to(ROOT)),
                         "video": bool(video), "listing": lot.get("ItemDescURL", "")})
        posted.add(lot_id(lot))
        length, sound = video_info(folder / "short.mp4") if video else (None, False)
        new_posts.append((lot, str(folder.relative_to(ROOT)),
                          {"opening": "story" if script["headline"] else "guess", "hook": script["kind"], "seconds": length, "voice": sound}))
        print(f"{n}. score {s:>3}  {lot_id(lot):<14} {nice_title(lot['ItemName'])[:60]}")

    if manifest:
        state_file.write_text(json.dumps(sorted(posted), indent=2))
    if not (args.sample or args.file):           # follow-up "it closed at $X" posts for earlier picks
        import sold
        tracked = sold.update(sold.load(), lots, new_posts, day)
        try:
            manifest += sold.make_followups(tracked, now, out_dir, cfg, cfg.get("followups_per_day", 1))
        except Exception as err:                 # a follow-up must never block the day's posts
            print(f"follow-up failed: {type(err).__name__}: {err}")
        sold.save(tracked)
    if cfg.get("roundup_day") == now.isoweekday() and not (args.sample or args.file or args.no_video):
        import roundup
        try:
            entry = roundup.make(lots, now, out_dir, cfg)
            if entry:
                manifest.insert(0, entry)        # first, so it gets the day's YouTube slot
        except Exception as err:                 # a roundup must never block the day's posts
            print(f"roundup failed: {type(err).__name__}: {err}")
    if manifest:
        (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))
    more = pick_more(ranked, {lot_id(l) for _, l in picks}, day)
    if not (args.sample or args.file):
        more = add_more_thumbs(more, site_dir)
    feed = {lot_id(l): l for l in lots}
    build_site(site_dir, site_entries, now, cfg, more, feed)
    for problem in bid_conflicts(site_dir, feed):
        print(f"BID CONFLICT: {problem}")
    print(f"link-in-bio page updated: {site_dir / 'index.html'}")
    import seo
    try:
        print(f"search pages: {seo.publish(site_dir, lots, now, cfg, cfg.get('followers'))} in sitemap")
    except Exception as err:                     # the old pages stay up; a directory error must never block the day's posts
        print(f"DIRECTORY FAILED, yesterday's pages kept: {type(err).__name__}: {err}")
    print(f"{len(manifest)} post(s) written to {out_dir}  ({len(lots)} lots read, {len(ranked)} eligible)")


if __name__ == "__main__":
    main()
