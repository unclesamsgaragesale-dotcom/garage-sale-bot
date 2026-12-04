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


def categorize(name):
    low = " " + str(name).lower() + " "
    if any(w in low for w in PARTS_WORDS):
        return DEFAULT_CATEGORY  # parts and accessories are not the vehicle itself
    for label, pts, keys in CATEGORIES:
        if any(k in low for k in keys):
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


def score(lot, now, min_days):
    """Higher is better. Returns None when the lot should not be posted."""
    name = lot.get("ItemName") or ""
    if not name.strip():
        return None
    end = parse_date(lot.get("AucEndDt"))
    if end is None:
        return None
    days_left = (end.date() - now.date()).days
    if days_left < min_days:
        return None  # closes too soon for followers to act
    _, pts = categorize(name)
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


def fetch_photo(url):
    if not url:
        return None
    try:
        import requests
        r = requests.get(url, timeout=30, headers={"User-Agent": USER_AGENT, "Accept": "image/*"})
        r.raise_for_status()
        return Image.open(io.BytesIO(r.content)).convert("RGB")
    except Exception as e:
        print(f"   photo failed: {type(e).__name__}: {str(e)[:160]}")
        return None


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


def make_video(still_path, out_path, seconds=7):
    """Slow push-in on the vertical image. Silent H.264, 30 fps."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    frames = seconds * 30
    vf = (f"scale=2160:3840,zoompan=z='1+0.06*on/{frames}':x='iw/2-(iw/zoom/2)':"
          f"y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,format=yuv420p")
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", str(still_path), "-vf", vf,
           "-frames:v", str(frames), "-c:v", "libx264", "-preset", "medium", "-crf", "20",
           "-movflags", "+faststart", str(out_path)]
    return subprocess.run(cmd).returncode == 0


# ---------------------------------------------------------------- captions
def captions(lot, cfg):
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
    tags = " ".join(cfg["hashtags"])

    facts = [name, bid_line, close_line]
    if place:
        facts.append(f"Location: {place}")
    if agency:
        facts.append(f"Seller: {agency}")
    long = "\n".join([hook, "", *facts, "", find, cfg["signup_line"], "", legal])
    long_link = "\n".join([hook, "", *facts, "", f"Listing: {url}", "", legal])
    # YouTube Shorts do not make description links clickable, so point to the channel link too.
    long_yt = "\n".join([hook, "", *facts, "", "Bid link: tap the link on our channel page.",
                          f"Listing: {url}", "", legal])
    short = f"{hook} {name}. {bid_line}. {close_line.replace('Closes: ', 'Closes ')}."

    return {
        "instagram": clip(long + "\n\n" + tags, LIMITS["instagram"]),
        "facebook": clip(long_link, LIMITS["facebook"]),
        "threads": clip(f"{short}\n\n{url}\nNot affiliated with GSA.", LIMITS["threads"]),
        "x": clip(f"{hook} {name}. {bid_line}.", LIMITS["x"] - 25) + " " + url,
        "tiktok_title": clip(f"{hook} {name}", LIMITS["tiktok_title"]),
        "tiktok": clip(long + "\n\n" + tags, LIMITS["tiktok"]),
        "youtube_title": clip(f"{name} | {f'${bid:,.0f} bid' if bid else 'Open for bids'}",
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
        if lot_id(lot) in exclude or is_dull(name):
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
    }


def save_thumb(photo, portrait_path, dest):
    """A small JPG for the web page: the listing photo if we have one, else the post image."""
    if photo is None:   # no listing photo: use just the picture band of the post image, not its text
        photo = Image.open(portrait_path).convert("RGB").crop((0, 120, 1080, 650))
    img = ImageOps.fit(photo, (720, 480), Image.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, "JPEG", quality=80, optimize=True)


def build_site(site_dir, new_entries, now, cfg, more=None):
    """Keep a rolling list of recent picks that are still open and write index.html.
    `more` is today's list of other good open lots; None keeps the last saved list."""
    data_file = site_dir / "lots.json"
    entries = json.loads(data_file.read_text()) if data_file.exists() else []
    new_ids = {e["lot"] for e in new_entries}
    entries = new_entries + [e for e in entries if e["lot"] not in new_ids]
    cutoff = (now - timedelta(days=SITE_KEEP_DAYS)).strftime("%Y-%m-%d")

    def still_open(e):
        end = parse_date(e.get("closes"))
        return (end is None or end > now) and e["posted"] >= cutoff
    entries = [e for e in entries if still_open(e)]
    entries.sort(key=lambda e: (e["posted"], e["lot"]), reverse=True)
    data_file.parent.mkdir(parents=True, exist_ok=True)
    data_file.write_text(json.dumps(entries, indent=2))

    more_file = site_dir / "more.json"
    if more is None:
        more = json.loads(more_file.read_text()) if more_file.exists() else []
    shown = {e["lot"] for e in entries}
    # the feed often gives a date only, so keep a lot through its whole closing day
    more = [m for m in more if m["lot"] not in shown and (parse_date(m.get("closes")) or now).date() >= now.date()]
    more.sort(key=lambda m: (m.get("closes") or "9999", m["lot"]))
    more_file.write_text(json.dumps(more, indent=2))

    keep = {e["img"] for e in entries}                  # remove photos of lots no longer listed
    for f in (site_dir / "img").glob("*.jpg"):
        if f.name not in keep:
            f.unlink()

    (site_dir / ".nojekyll").write_text("")
    (site_dir / "index.html").write_text(site_html(entries, now, cfg, more))


def more_html(more, e):
    if not more:
        return ""
    cats = sorted({m["category"] for m in more})
    chips = ['<button class="chip on" data-cat="">All</button>'] + [
        f'<button class="chip" data-cat="{e(c)}">{e(c.title())}</button>' for c in cats]
    rows = []
    for m in more:
        end = parse_date(m.get("closes"))
        bits = [f"${m['bid']:,.0f} bid" if m["bid"] else "No bids yet",
                "closes " + (end.strftime("%a %b %-d") if end else "see listing")]
        if m["place"]:
            bits.append(m["place"])
        rows.append(f"""
    <a class="row" data-cat="{e(m['category'])}" href="{e(m['url'])}" rel="noopener" target="_blank">
      <span class="rcat">{e(m['category'])}</span>
      <span class="rtitle">{e(m['title'])}</span>
      <span class="rmeta">{e(' · '.join(bits))}</span>
    </a>""")
    return f"""
  <section class="more">
    <h3>More lots closing soon</h3>
    <p class="sub">Not today's pick? Here are {len(more)} more open lots. Tap one to see it on gsaauctions.gov.</p>
    <div class="chips">{''.join(chips)}</div>
    <div class="rows">{''.join(rows)}
    </div>
  </section>
<script>
  document.querySelectorAll('.chip').forEach(function (b) {{
    b.addEventListener('click', function () {{
      document.querySelectorAll('.chip').forEach(function (x) {{ x.classList.toggle('on', x === b); }});
      document.querySelectorAll('.row').forEach(function (r) {{
        r.hidden = !!b.dataset.cat && r.dataset.cat !== b.dataset.cat;
      }});
    }});
  }});
</script>"""


def site_html(entries, now, cfg, more=()):
    from html import escape as e
    today = now.strftime("%Y-%m-%d")
    cards = []
    for x in entries:
        end = parse_date(x.get("closes"))
        closes = end.strftime("%a, %b %-d") if end else "See listing"
        bid = f"${x['bid']:,.0f}" if x["bid"] else "No bids yet"
        badge = '<span class="new">NEW TODAY</span>' if x["posted"] == today else ""
        cards.append(f"""
  <article class="lot">
    <a href="{e(x['url'])}" rel="noopener" target="_blank"><img src="img/{e(x['img'])}" alt="{e(x['title'])}" loading="lazy"></a>
    <div class="body">
      <div class="tags"><span class="cat">{e(x['category'])}</span>{badge}</div>
      <h2>{e(x['title'])}</h2>
      <dl>
        <div><dt>Current bid</dt><dd class="bid">{e(bid)}</dd></div>
        <div><dt>Closes</dt><dd>{e(closes)}</dd></div>
        <div><dt>Location</dt><dd>{e(x['place'] or 'See listing')}</dd></div>
      </dl>
      <a class="btn" href="{e(x['url'])}" rel="noopener" target="_blank">View &amp; bid on gsaauctions.gov &rarr;</a>
    </div>
  </article>""")
    body = "".join(cards) or '<p class="empty">No picks open right now. Check back tomorrow.</p>'
    body += more_html(list(more), e)
    brand = e(cfg["brand"].title().replace("'S", "'s"))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{brand}: today's government auction lots</title>
<meta name="description" content="Interesting federal surplus lots, picked daily. Tap any lot to bid on the official GSA Auctions site.">
<style>
  :root {{ --navy:#0b1f3a; --panel:#10284a; --line:#14305a; --cream:#f7f0de; --gold:#ffc43d; --red:#d63031; --muted:#a0b2cc; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--navy); color:var(--cream); font:16px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,sans-serif; }}
  header {{ padding:28px 20px 8px; max-width:720px; margin:0 auto; }}
  header h1 {{ margin:0; font-size:26px; letter-spacing:.02em; }}
  header p {{ margin:6px 0 0; color:var(--muted); }}
  main {{ max-width:720px; margin:0 auto; padding:12px 16px 40px; display:grid; grid-template-columns:minmax(0,1fr); gap:18px; }}
  .lot {{ background:var(--panel); border-radius:16px; overflow:hidden; }}
  .lot img {{ display:block; width:100%; max-width:100%; height:auto; aspect-ratio:3/2; object-fit:cover; background:var(--line); }}
  .body {{ padding:16px 18px 20px; }}
  .tags {{ display:flex; gap:8px; flex-wrap:wrap; }}
  .cat, .new {{ font-size:12px; font-weight:700; letter-spacing:.06em; padding:4px 10px; border-radius:99px; }}
  .cat {{ background:var(--gold); color:var(--navy); }}
  .new {{ background:var(--red); color:#fff; }}
  h2 {{ margin:10px 0 12px; font-size:21px; line-height:1.25; color:#fff; }}
  dl {{ display:grid; grid-template-columns:repeat(3,1fr); gap:10px; margin:0 0 16px; }}
  dt {{ font-size:12px; color:var(--muted); letter-spacing:.05em; text-transform:uppercase; }}
  dd {{ margin:2px 0 0; font-weight:600; }}
  dd.bid {{ color:var(--gold); font-size:20px; }}
  .btn {{ display:block; text-align:center; background:var(--gold); color:var(--navy); font-weight:800;
          text-decoration:none; padding:14px; border-radius:12px; font-size:17px; }}
  .btn:active {{ transform:translateY(1px); }}
  .empty {{ color:var(--muted); text-align:center; padding:40px 0; }}
  footer {{ max-width:720px; margin:0 auto; padding:0 20px 40px; color:var(--muted); font-size:13px; }}
  .more h3 {{ margin:18px 0 4px; font-size:20px; color:#fff; }}
  .more .sub {{ margin:0 0 12px; color:var(--muted); font-size:14px; }}
  .chips {{ display:flex; gap:8px; overflow-x:auto; padding-bottom:6px; margin-bottom:8px; }}
  .chip {{ flex:none; border:1px solid var(--line); background:transparent; color:var(--cream); font-family:inherit; font-weight:600; font-size:13px; line-height:1;
           padding:9px 14px; border-radius:99px; cursor:pointer; }}
  .chip.on {{ background:var(--gold); border-color:var(--gold); color:var(--navy); }}
  .rows {{ display:grid; gap:8px; }}
  .row {{ display:grid; gap:3px; background:var(--panel); border-radius:12px; padding:12px 40px 12px 14px;
          color:var(--cream); text-decoration:none; position:relative; }}
  .row::after {{ content:"\\2192"; position:absolute; right:16px; top:50%; transform:translateY(-50%); color:var(--gold); font-size:20px; }}
  .row[hidden] {{ display:none; }}
  .rcat {{ font-size:11px; font-weight:700; letter-spacing:.06em; color:var(--gold); }}
  .rtitle {{ font-weight:700; color:#fff; }}
  .rmeta {{ font-size:13px; color:var(--muted); }}
  @media (max-width:420px) {{ dl {{ grid-template-columns:1fr 1fr; }} }}
</style>
</head>
<body>
<header>
  <h1>{brand}</h1>
  <p>Government auction lots worth a look. Tap a lot to bid on the official site.</p>
</header>
<main>{body}
</main>
<footer>
  <p>{e(cfg["handle"])} is an independent auction discovery service. It is not affiliated with or endorsed by
  the U.S. government or GSA. All bidding happens on gsaauctions.gov. Bids and closing dates are from when each
  lot was posted and may have changed.</p>
</footer>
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
    ranked = []
    for lot in lots:
        if lot_id(lot) in posted:
            continue
        s = score(lot, now, cfg["min_days_before_close"])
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

    day = now.strftime("%Y-%m-%d")
    out_dir = ROOT / "out" / day
    # The live link-in-bio page lives in docs/ (served by GitHub Pages). Test runs get a preview copy.
    site_dir = (out_dir / "site-preview") if (args.sample or args.file) else (ROOT / "docs")
    manifest, site_entries = [], []
    for n, (s, lot) in enumerate(picks, 1):
        slug = re.sub(r"[^a-z0-9]+", "-", nice_title(lot["ItemName"]).lower()).strip("-")[:40]
        folder = out_dir / f"{n:02d}-{slug}"
        folder.mkdir(parents=True, exist_ok=True)
        photo = None if args.sample else fetch_photo(lot.get("ImageURL"))
        watermark = args.sample
        render(lot, (1080, 1350), cfg, watermark, photo).save(folder / "portrait.png")
        render(lot, (1080, 1920), cfg, watermark, photo).save(folder / "vertical.png")
        video = False if args.no_video else make_video(folder / "vertical.png", folder / "short.mp4")
        caps = captions(lot, cfg)
        (folder / "captions.json").write_text(json.dumps(caps, indent=2, ensure_ascii=False))
        img_name = re.sub(r"[^A-Za-z0-9-]+", "-", lot_id(lot)) + ".jpg"
        save_thumb(photo, folder / "portrait.png", site_dir / "img" / img_name)
        site_entries.append(site_entry(lot, day, img_name))
        manifest.append({"lot": lot_id(lot), "score": s, "folder": str(folder.relative_to(ROOT)),
                         "video": bool(video), "listing": lot.get("ItemDescURL", "")})
        posted.add(lot_id(lot))
        print(f"{n}. score {s:>3}  {lot_id(lot):<14} {nice_title(lot['ItemName'])[:60]}")

    if manifest:
        (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))
        state_file.write_text(json.dumps(sorted(posted), indent=2))
    more = pick_more(ranked, {lot_id(l) for _, l in picks}, day)
    build_site(site_dir, site_entries, now, cfg, more)
    print(f"link-in-bio page updated: {site_dir / 'index.html'}")
    print(f"{len(manifest)} post(s) written to {out_dir}  ({len(lots)} lots read, {len(ranked)} eligible)")


if __name__ == "__main__":
    main()
