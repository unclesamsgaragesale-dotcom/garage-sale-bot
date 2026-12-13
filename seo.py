"""Search pages for the link-in-bio site.

People search for things like "government trucks for sale" or "government auctions in Texas".
Each daily run writes one page per category (docs/c/<slug>/) and per state (docs/s/<xx>/) from
every open lot in the feed, a browse page linking them (docs/browse/), the advertise page
(docs/advertise/), and sitemap.xml. Every page links back to the home page and its email signup.
"""

import json
import re
import shutil
from html import escape as e

from generator import categorize, is_dull, parse_date, site_entry, time_left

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

# What people type into a search box, per category.
CATEGORY_PAGES = {
    "VEHICLE": ("government-vehicles", "Government vehicles for sale",
                "Trucks, cars, SUVs and vans the federal government is selling at auction"),
    "AIRCRAFT": ("government-aircraft", "Government aircraft for sale",
                 "Planes and helicopters the federal government is selling at auction"),
    "BOAT": ("government-boats", "Government boats for sale",
             "Boats and watercraft the federal government is selling at auction"),
    "HEAVY EQUIPMENT": ("government-heavy-equipment", "Government heavy equipment for sale",
                        "Tractors, loaders, dump trucks and more at federal surplus auction"),
    "POWERSPORTS": ("government-golf-carts-atvs", "Government golf carts, ATVs and snowmobiles",
                    "Golf carts, ATVs, snowmobiles and other rides at federal surplus auction"),
    "ELECTRONICS": ("government-surplus-electronics", "Government surplus electronics",
                    "Laptops, cameras and electronics at federal surplus auction"),
    "LAB GEAR": ("government-surplus-lab-equipment", "Government surplus lab equipment",
                 "Scientific and lab equipment at federal surplus auction"),
    "FURNITURE": ("government-surplus-furniture", "Government surplus furniture",
                  "Office furniture at federal surplus auction"),
    "SURPLUS": ("government-surplus", "Other government surplus",
                "Everything else the federal government is selling at auction"),
}

MAX_ROWS = 150


def state_of(entry):
    m = re.search(r",\s*([A-Z]{2})$", entry.get("place") or "")
    return m.group(1) if m and m.group(1) in STATES else None


def page(cfg, title, description, path, body, now):
    site = cfg.get("site_url", "").rstrip("/")
    brand = e(cfg["brand"].title().replace("'S", "'s"))
    gc = cfg.get("goatcounter")
    counter = (f'<script data-goatcounter="https://{e(gc)}.goatcounter.com/count" async '
               f'src="//gc.zgo.at/count.js"></script>') if gc else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} | {brand}</title>
<meta name="description" content="{e(description)}">
<link rel="canonical" href="{e(site)}/{path}">
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(description)}">
<meta property="og:image" content="{e(site)}/assets/og.jpg"><meta name="theme-color" content="#0b1f3a">
<link rel="icon" href="/assets/favicon.png">
<style>
  @font-face {{ font-family:"Display"; src:url(/assets/display-black.woff) format("woff"); font-weight:900; font-display:swap; }}
  :root {{ --navy:#0b1f3a; --navy2:#0f2a4d; --panel:#132f55; --line:#1d3d68; --cream:#f7f0de; --gold:#ffc43d; --muted:#9fb3cf; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--navy); color:var(--cream); font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }}
  a {{ color:inherit; }}
  .wrap {{ max-width:980px; margin:0 auto; padding:18px; }}
  .top {{ display:flex; justify-content:space-between; align-items:center; gap:12px; padding:6px 0 18px; border-bottom:1px solid var(--line); }}
  .top a {{ text-decoration:none; font-weight:700; }}
  .home {{ font:900 18px/1 "Display",-apple-system,sans-serif; color:#fff; }}
  .cta {{ background:var(--gold); color:var(--navy); padding:10px 14px; border-radius:10px; font-size:14px; }}
  h1 {{ font:900 clamp(28px,6vw,42px)/1.1 "Display",-apple-system,sans-serif; color:#fff; margin:26px 0 8px; }}
  h2 {{ font:900 22px/1.2 "Display",-apple-system,sans-serif; color:#fff; margin:32px 0 10px; }}
  .lede {{ color:var(--muted); margin:0 0 22px; }}
  .rows {{ display:grid; gap:8px; }}
  @media (min-width:760px) {{ .rows {{ grid-template-columns:1fr 1fr; }} }}
  .row {{ display:flex; gap:12px; align-items:center; justify-content:space-between; background:var(--navy2); border:1px solid var(--line);
          border-radius:14px; padding:12px 14px; text-decoration:none; }}
  .row:hover {{ border-color:var(--gold); }}
  .rmain {{ display:grid; gap:2px; min-width:0; }}
  .rcat {{ font-size:10px; font-weight:700; letter-spacing:.08em; color:var(--gold); text-transform:uppercase; }}
  .rtitle {{ font-weight:700; color:#fff; }}
  .rmeta {{ font-size:13px; color:var(--muted); }}
  .rbid {{ flex:none; font:900 17px/1 "Display",-apple-system,sans-serif; color:var(--gold); }}
  .links {{ display:flex; flex-wrap:wrap; gap:8px; }}
  .links a {{ text-decoration:none; border:1px solid var(--line); background:var(--navy2); padding:9px 13px; border-radius:99px; font-size:14px; }}
  .links a:hover {{ border-color:var(--gold); }}
  .box {{ margin:34px 0; padding:20px; border:1px solid var(--gold); border-radius:16px; }}
  .stats {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; margin:14px 0; }}
  .stat {{ background:var(--navy2); border:1px solid var(--line); border-radius:14px; padding:14px; }}
  .stat b {{ display:block; font:900 28px/1 "Display",-apple-system,sans-serif; color:var(--gold); }}
  footer {{ margin-top:48px; padding-top:20px; border-top:1px solid var(--line); color:var(--muted); font-size:13px; }}
</style>{counter}
</head><body><div class="wrap">
<div class="top"><a class="home" href="/">Uncle Sam's Garage Sale</a><a class="cta" href="/#signup">Get the best lots by email</a></div>
{body}
<footer><p><a href="/browse/">Browse all categories and states</a> · <a href="/advertise/">Advertise with us</a></p>
<p>{brand} is an independent auction discovery service, not affiliated with or endorsed by the U.S. government or GSA.
All bidding happens on gsaauctions.gov. Updated {now.strftime("%b %-d, %Y")}; bids change, so check the listing before you bid.</p></footer>
</div></body></html>
"""


def rows_html(entries, now):
    out = []
    for m in entries[:MAX_ROWS]:
        left, _ = time_left(parse_date(m.get("closes")), now)
        bid = f"${m['bid']:,.0f}" if m["bid"] else "No bids"
        meta = " · ".join(p for p in [left, m["place"]] if p)
        out.append(f"""<a class="row" href="{e(m['url'])}" rel="noopener" target="_blank" data-goatcounter-click="bid-{e(m['lot'])}">
  <span class="rmain"><span class="rcat">{e(m['category'])}</span><span class="rtitle">{e(m['title'])}</span><span class="rmeta">{e(meta)}</span></span>
  <span class="rbid">{e(bid)}</span></a>""")
    return '<div class="rows">' + "\n".join(out) + "</div>"


def advertise_html(cfg, stats, now):
    email = cfg.get("contact_email", "")
    handle = cfg["handle"]
    cards = "".join(f'<div class="stat"><b>{e(str(v))}</b>{e(k)}</div>' for k, v in stats)
    return page(cfg, "Advertise with Uncle Sam's Garage Sale",
                "Reach people who buy trucks, equipment and surplus at government auctions.",
                "advertise/", f"""
<h1>Advertise with us</h1>
<p class="lede">Our audience buys trucks, equipment, boats and surplus at government auctions: resellers, contractors,
farmers, mechanics and bargain hunters. Put your business in front of them.</p>
<div class="stats">{cards}</div>
<h2>What we offer</h2>
<div class="rows">
  <div class="row"><span class="rmain"><span class="rtitle">Sponsored mention in a daily post</span><span class="rmeta">Your name and offer in the caption of a lot post on TikTok, Instagram and YouTube Shorts ({e(handle)}).</span></span></div>
  <div class="row"><span class="rmain"><span class="rtitle">Weekly email sponsor</span><span class="rmeta">A short ad at the top of the weekly best-lots email.</span></span></div>
  <div class="row"><span class="rmain"><span class="rtitle">Featured spot on this site</span><span class="rmeta">A banner on the daily picks page, the first page our followers open.</span></span></div>
</div>
<p class="lede" style="margin-top:14px">Good fits: vehicle transport and towing, tools and parts, trailers, financing, insurance,
storage, repair shops and reseller services.</p>
<div class="box"><h2 style="margin-top:0">Get a quote</h2>
<p>Email <a href="mailto:{e(email)}?subject=Advertising%20on%20Uncle%20Sam's%20Garage%20Sale"><b>{e(email)}</b></a>
with your business, what you'd like to promote and your budget, and we'll get back to you with options.</p></div>
""", now)


def build(site_dir, lots, now, cfg, followers=None):
    """lots: every lot in today's feed. Writes the search pages, advertise page and sitemap."""
    day = now.strftime("%Y-%m-%d")
    entries = []
    for lot in lots:
        end = parse_date(lot.get("AucEndDt"))
        name = lot.get("ItemName") or ""
        if not name.strip() or end is None or end.date() < now.date():
            continue
        x = site_entry(lot, day, None)
        x["category"], x["points"] = categorize(name)
        x["dull"] = is_dull(name)
        entries.append(x)
    # headline lots (vehicles, aircraft, boats) first, dull ones last, then soonest closing
    entries.sort(key=lambda x: (x["dull"], -x["points"], x.get("closes") or "9999", -x["bidders"]))

    site = cfg.get("site_url", "").rstrip("/")
    urls = [f"{site}/", f"{site}/browse/", f"{site}/advertise/"]
    for sub in ("c", "s"):                       # rebuilt from scratch each day
        shutil.rmtree(site_dir / sub, ignore_errors=True)

    cat_links, state_links = [], []
    for cat, (slug, title, desc) in CATEGORY_PAGES.items():
        items = [x for x in entries if x["category"] == cat]
        if not items:
            continue
        body = (f"<h1>{e(title)}</h1><p class='lede'>{e(desc)}. {len(items)} open lots right now, headline lots first. "
                f"Tap any lot to see photos and bid on the official GSA Auctions site.</p>{rows_html(items, now)}")
        out = site_dir / "c" / slug
        out.mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text(page(cfg, f"{title} ({len(items)} open lots)",
                                             f"{desc}. {len(items)} open lots, updated daily.", f"c/{slug}/", body, now))
        urls.append(f"{site}/c/{slug}/")
        cat_links.append(f'<a href="/c/{slug}/">{e(title)} ({len(items)})</a>')

    by_state = {}
    for x in entries:
        st = state_of(x)
        if st:
            by_state.setdefault(st, []).append(x)
    for st in sorted(by_state, key=lambda s: STATES[s]):
        items, name = by_state[st], STATES[st]
        title = f"Government auctions in {name}"
        desc = f"Federal surplus vehicles, equipment and more for sale at auction in {name}"
        body = (f"<h1>{e(title)}</h1><p class='lede'>{e(desc)}. {len(items)} open lots right now, headline lots first. "
                f"Pickup is in {e(name)}. Tap any lot to see photos and bid on the official GSA Auctions site.</p>"
                f"{rows_html(items, now)}")
        out = site_dir / "s" / st.lower()
        out.mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text(page(cfg, f"{title} ({len(items)} open lots)",
                                             f"{desc}. Updated daily.", f"s/{st.lower()}/", body, now))
        urls.append(f"{site}/s/{st.lower()}/")
        state_links.append(f'<a href="/s/{st.lower()}/">{e(name)} ({len(items)})</a>')

    browse = page(cfg, "Browse government auctions by category and state",
                  "Every open federal surplus auction lot, sorted by category and by state.", "browse/",
                  f"""<h1>Browse government auctions</h1><p class="lede">{len(entries)} open lots across the country, updated every morning.</p>
<h2>By category</h2><div class="links">{''.join(cat_links)}</div>
<h2>By state</h2><div class="links">{''.join(state_links)}</div>""", now)
    (site_dir / "browse").mkdir(exist_ok=True)
    (site_dir / "browse" / "index.html").write_text(browse)

    stats = [("open lots tracked today", f"{len(entries):,}"), ("new posts every day", cfg.get("posts_per_day", 3)),
             ("platforms", "TikTok, Instagram, YouTube")]
    if followers:
        stats.insert(0, ("followers", f"{followers:,}"))
    (site_dir / "advertise").mkdir(exist_ok=True)
    (site_dir / "advertise" / "index.html").write_text(advertise_html(cfg, stats, now))

    (site_dir / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"  <url><loc>{u}</loc><lastmod>{day}</lastmod></url>\n" for u in urls) + "</urlset>\n")
    return len(urls)
