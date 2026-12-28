#!/usr/bin/env python3
"""Write this week's email for the Beehiiv newsletter.

Reads the link-in-bio page's data (docs/lots.json and docs/more.json, which the daily run
refreshes), picks the best lots that are still open for a few more days, saves their photos
to docs/email-img/ (the site hosts them for the email), and writes newsletter/YYYY-MM-DD.html. Open that file in a browser, select the email part, copy it,
and paste it into a new Beehiiv post. It never sends anything.

    python3 newsletter.py              # 8 lots, closing at least 2 days from now
    python3 newsletter.py --count 10 --min-days 3
"""

import argparse
import html
import json
from datetime import datetime
from pathlib import Path

from generator import categorize, fetch_photo, is_dull, is_fresh, load_snapshot, parse_date, safe_url

ROOT = Path(__file__).resolve().parent
IMG_DIR = ROOT / "docs" / "email-img"   # served by the site, so email apps can load the photos
IMG_KEEP_DAYS = 60                      # old emails keep working this long
PER_CATEGORY = 2


def load(name):
    path = ROOT / "docs" / name
    return json.loads(path.read_text()) if path.exists() else []


def pick(entries, snapshot, now, count, min_days):
    """Only lots the latest feed listed today. Choosing nothing is right when nothing is confirmed."""
    seen, ranked = set(), []
    for e in entries:
        if e["lot"] in seen or is_dull(e["title"]):
            continue
        seen.add(e["lot"])
        if not is_fresh(e, snapshot, now):
            continue
        end = parse_date(e.get("closes"))
        if end is None or (end.date() - now.date()).days < min_days:
            continue
        cat, pts = categorize(e["title"])
        ranked.append((pts + min(int(e.get("bidders") or 0), 25), cat, end, e))
    ranked.sort(key=lambda r: -r[0])
    chosen, per_cat = [], {}
    for _, cat, end, e in ranked:
        if per_cat.get(cat, 0) >= PER_CATEGORY:
            continue
        per_cat[cat] = per_cat.get(cat, 0) + 1
        chosen.append((cat, end, e))
        if len(chosen) == count:
            break
    top = chosen[0][2] if chosen else None  # highest scoring, for the subject line
    return sorted(chosen, key=lambda c: c[1]), top  # list closing soonest first


def money(n):
    return f"${n:,.0f}" if n else "No bids yet"


def email_image(e, site_url):
    """Save a 600px copy of the lot photo on the site. GSA's photo server refuses the cloud
    servers that Beehiiv and mail apps fetch images from, so we host our own copy."""
    name = f"{e['lot']}.jpg"
    path = IMG_DIR / name
    if not path.exists():
        photo = fetch_photo(e.get("photo_url"))
        if photo is None:
            local = ROOT / "docs" / "img" / e["img"]
            if not local.exists():
                return ""
            from PIL import Image
            photo = Image.open(local).convert("RGB")
        photo.thumbnail((600, 600))
        IMG_DIR.mkdir(parents=True, exist_ok=True)
        photo.save(path, "JPEG", quality=78, optimize=True, progressive=True)
    return f"{site_url}/email-img/{name}"


def prune_images(now):
    for f in IMG_DIR.glob("*.jpg"):
        if (now.timestamp() - f.stat().st_mtime) > IMG_KEEP_DAYS * 86400:
            f.unlink()


def lot_block(cat, end, e, site_url):
    t = html.escape
    img = email_image(e, site_url)
    url = safe_url(e["url"])
    bids = f"{e.get('bidders') or 0} bidder{'s' if e.get('bidders') != 1 else ''}"
    return f"""
<h3 style="margin:28px 0 6px;font:800 20px/1.25 -apple-system,Helvetica,Arial,sans-serif;">
  <a href="{t(url)}" style="color:#0b1f3a;text-decoration:none;">{t(e['title'])}</a></h3>
{f'<p><a href="{t(url)}"><img src="{t(img)}" alt="{t(e["title"])}" width="560" style="max-width:100%;border-radius:8px;"></a></p>' if img else ''}
<p style="margin:6px 0;"><strong>{money(e.get('bid'))}</strong> current bid · {bids}<br>
{t(cat.title())} · {t(e.get('place') or '')} · closes {end.strftime('%a %b')} {end.day}</p>
<p style="margin:6px 0 0;"><a href="{t(url)}">View and bid on gsaauctions.gov →</a></p>"""


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--count", type=int, default=8)
    ap.add_argument("--min-days", type=int, default=2, help="skip lots closing sooner than this")
    args = ap.parse_args()

    cfg = json.loads((ROOT / "config.json").read_text())
    site_url = cfg.get("site_url", "").rstrip("/")
    now = datetime.now()
    chosen, top = pick(load("lots.json") + load("more.json"), load_snapshot(ROOT / "docs"), now, args.count, args.min_days)
    if not chosen:
        raise SystemExit("No lots confirmed open today with enough time left, so there is no draft. Run it after the daily update.")

    first = top["title"]
    subjects = [
        f"{first} and {len(chosen) - 1} more government auction finds",
        f"This week's government surplus: {len(chosen)} lots worth a look",
        f"Uncle Sam is selling a {first}",
    ]
    body = "".join(lot_block(cat, end, e, site_url) for cat, end, e in chosen)
    email = f"""
<p>Here are this week's best finds from federal surplus auctions. Anyone can bid. Each one links
straight to the official listing on gsaauctions.gov.</p>
{body}
<hr style="margin:32px 0;border:0;border-top:1px solid #ddd;">
<p>More open lots, updated every morning: <a href="{html.escape(site_url)}">{html.escape(site_url.split('//')[-1])}</a></p>
<p style="color:#666;font-size:13px;">Uncle Sam's Garage Sale is not affiliated with GSA. Bids, prices and
closing times change; check the listing before you bid.</p>"""

    page = f"""<!doctype html><html><head><meta charset="utf-8">
<title>Newsletter draft {now:%Y-%m-%d}</title>
<style>body{{font:16px/1.5 -apple-system,Helvetica,Arial,sans-serif;color:#1a1a1a;max-width:640px;margin:24px auto;padding:0 16px}}
.how{{background:#fff6dd;border:1px solid #ffc43d;border-radius:8px;padding:12px 16px;font-size:14px}}
.email{{border:1px dashed #bbb;border-radius:8px;padding:8px 20px 20px;margin-top:20px}}</style></head><body>
<div class="how"><strong>How to send:</strong> in Beehiiv click Start writing. Paste a subject line,
then select everything inside the dashed box below, copy it and paste it into the post body.
Preview it, then send or schedule.<br><br><strong>Subject ideas:</strong><br>
{'<br>'.join(html.escape(s) for s in subjects)}</div>
<div class="email">{email}</div></body></html>"""

    prune_images(now)
    out = ROOT / "newsletter" / f"{now:%Y-%m-%d}.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(page)
    print(f"{len(chosen)} lots -> {out}")
    for cat, end, e in chosen:
        print(f"  {end:%b %d}  {cat:<16} {e['title']}")


if __name__ == "__main__":
    main()
