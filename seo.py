"""Search pages for the link-in-bio site.

People search for things like "government trucks for sale" or "government auctions in Texas".
Each daily run writes one page per category (docs/c/<slug>/) and per state (docs/s/<xx>/) from
every open lot in the feed, a browse page linking them (docs/browse/), the advertise page
(docs/advertise/), and sitemap.xml. Every page links back to the home page and its email signup.
"""

import json
import re
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from html import escape as e
from pathlib import Path

from PIL import Image, ImageOps

from generator import categorize, fetch_photo, is_dull, lot_card, lot_id, parse_date, site_entry, still_open
from state_alerts import STATES, US, request_link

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

CSS_FILE = Path(__file__).resolve().parent / "homepage.css"
SHARED_CSS = CSS_FILE.read_text().replace("url(assets/", "url(/assets/")
PAGE_CSS = """
.bar{display:flex;align-items:center;justify-content:space-between;gap:24px;padding:10px 0}
.logo img{display:block;width:240px;height:auto;border-radius:7px}
.bar nav{gap:28px}
main h1{font:900 clamp(28px,5vw,42px)/1.1 Display,sans-serif;letter-spacing:-.025em;margin:30px 0 10px;width:auto}
main h2{font-size:26px;margin:34px 0 14px}
.lede{color:var(--muted);margin:0 0 22px;max-width:800px}
.links{display:flex;flex-wrap:wrap;gap:9px}
.links a{text-decoration:none;background:white;border:1px solid var(--line);padding:11px 15px;border-radius:8px;font:700 14px InterB,sans-serif}
.links a:hover{border-color:var(--ink)}
.links a.none{background:none;color:var(--muted)}
.box{margin:30px 0;padding:22px;background:white;border:1px solid var(--line);border-left:5px solid var(--gold);border-radius:10px;overflow-wrap:anywhere}
.box p{margin-top:12px}
.cta{display:inline-block;padding:12px 18px;border-radius:8px;background:var(--gold);color:var(--ink);text-decoration:none;font:700 16px InterB,sans-serif}
.rows{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(260px,1fr))}
.row,.stat,.steps li{background:white;border:1px solid var(--line);border-radius:12px;padding:16px}
.rmain{display:grid;gap:4px}
.rtitle{font-weight:700}
.rmeta{font-size:14px;color:var(--muted)}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:14px 0}
.stat b{display:block;font:900 28px/1.1 Display,sans-serif}
.steps{padding:0;margin:0;list-style:none;counter-reset:n;display:grid;gap:12px}
.steps li{counter-increment:n;padding-left:58px;position:relative}
.steps li::before{content:counter(n);position:absolute;left:20px;top:13px;font:900 26px/1 Display,sans-serif;color:var(--red)}
.know p{margin:0 0 14px;max-width:760px}
main+.wrap{margin-top:48px}
@media(max-width:760px){.bar{display:block}.logo img{width:min(100%,280px);margin:auto}.bar nav{gap:4px}.bar nav a{padding:12px 0 4px}}
"""
PHOTO_SECONDS = 60           # stop starting new photo downloads after this long; the rest come the next day


def state_of(entry):
    m = re.search(r",\s*([A-Z]{2})$", entry.get("place") or "")
    code = m.group(1) if m else entry.get("place", "")
    return code if code in STATES else None


def active(lot, now):
    start = parse_date(lot.get("AucStartDt"))
    end = parse_date(lot.get("AucEndDt"))
    return bool(str(lot.get("AuctionStatus") or "").strip().lower() == "active"
                and (lot.get("ItemName") or "").strip() and (not start or start <= now)
                and end and still_open({"closes": end.isoformat()}, now))


def inventory(lots, now):
    counts = dict.fromkeys(STATES, 0)
    total = 0
    for lot in lots:
        if active(lot, now):
            total += 1
            code = str(lot.get("PropertyState") or "").strip().upper()
            if code in counts:
                counts[code] += 1
    return {"at": now.isoformat(timespec="seconds"), "total": total, "counts": counts if lots else {}}


def count_text(items):
    return f"{len(items)} lot{'s' if len(items) != 1 else ''}"


def notify_link(cfg, st):
    me = cfg.get("contact_email")
    if not me:
        return ""
    return (f'<a class="cta" href="{e(request_link(me, st))}">Notify me by email</a>'
            f'<p>Opens an email that is ready to send. We email you once, when our daily check finds an active lot in '
            f'{e(STATES[st])}. The request ends after 90 days, and it is not a newsletter.</p>'
            f'<p>Button not working? Email {e(me)} with the subject <b>Notify me about {e(STATES[st])}</b>.</p>')


def page(cfg, title, description, path, body, now, lang="en", head=""):
    site = cfg.get("site_url", "").rstrip("/")
    brand = e(cfg["brand"].title().replace("'S", "'s"))
    gc = cfg.get("goatcounter")
    counter = (f'<script data-goatcounter="https://{e(gc)}.goatcounter.com/count" async '
               f'src="//gc.zgo.at/count.js"></script>') if gc else ""
    return f"""<!DOCTYPE html>
<html lang="{lang}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} | {brand}</title>
<meta name="description" content="{e(description)}">
<link rel="canonical" href="{e(site)}/{path}">{head}
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(description)}">
<meta property="og:image" content="{e(site)}/assets/og.jpg"><meta name="theme-color" content="#0b1f3a">
<link rel="icon" href="/assets/favicon.png">
<style>{SHARED_CSS}{PAGE_CSS}</style>{counter}
</head><body>
<svg class="icons" aria-hidden="true"><defs>
  <symbol id="bookmark" viewBox="0 0 24 24"><path d="M6 3h12a1 1 0 0 1 1 1v17l-7-5-7 5V4a1 1 0 0 1 1-1Z"/></symbol>
  <symbol id="pin" viewBox="0 0 24 24"><path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/></symbol>
</defs></svg>
<header><div class="bar wrap">
  <a class="logo" href="/"><picture><source type="image/webp" srcset="/assets/banner-1000.webp"><img src="/assets/banner-1000.jpg" width="2000" height="667" alt="{brand}, home"></picture></a>
  <nav aria-label="Main"><a href="/">Home</a><a href="/browse/">Browse all</a><a href="/how-it-works/">How to bid</a><a href="/#signup">Weekly picks</a></nav>
</div></header>
<main class="wrap">
{body}
</main>
<div class="wrap"><footer><p><a href="/how-it-works/">How it works</a> · <a href="/como-funciona/">En español</a> · <a href="/browse/">Browse all categories and states</a> · <a href="/advertise/">Advertise with us</a></p>
<p>{brand} is an independent auction discovery service, not affiliated with or endorsed by the U.S. government or GSA.
All bidding happens on gsaauctions.gov. Updated {now.strftime("%b %-d, %Y")}; bids change, so check the listing before you bid.</p></footer>
</div></body></html>
"""


def cards_html(entries, now):
    at = now.isoformat(timespec="seconds")
    return '<div class="grid">' + "".join(lot_card(x, at, now) for x in entries) + "</div>"


def save_photos(site_dir, lots, now):
    """Keep one 480x320 photo per active lot in docs/photos/. Returns {lot id: path}. A photo that fails is tried again next run."""
    folder = site_dir / "photos"
    folder.mkdir(parents=True, exist_ok=True)
    wanted = {re.sub(r"[^A-Za-z0-9-]+", "-", lot_id(l)) + ".jpg": l for l in lots if active(l, now)}
    stop = time.monotonic() + PHOTO_SECONDS

    def one(item):
        name, lot = item
        if (folder / name).exists() or time.monotonic() > stop:
            return
        try:
            photo = fetch_photo(lot.get("ImageURL"), waits=(2,), limit=15)
            if photo is not None:
                tmp = folder / (name + ".tmp")
                ImageOps.fit(photo, (480, 320), Image.LANCZOS).save(tmp, "JPEG", quality=70, optimize=True)
                tmp.replace(folder / name)
        except Exception as err:
            print(f"   directory photo failed: {type(err).__name__}")
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(one, wanted.items()))
    return {lot_id(l): f"/photos/{name}" for name, l in wanted.items() if (folder / name).exists()}


# Buyer rules on these two pages come from gsaauctions.gov (FAQs, and Terms and Conditions effective
# 08/29/2026), read on 2026-12-28. If GSA changes them, change both languages.
HOW = {
    "en": ("how-it-works/", "How to buy at a government auction",
           "How GSA government auctions work: registering, bidding, paying and picking up, in plain words.",
           """<h1>How it works</h1>
<p class="lede">We find the good stuff. The government sells it. Here is how to go from a video to a set of keys.</p>
<ol class="steps">
<li><b>Find something you like.</b> Every lot here links to its official listing on gsaauctions.gov.</li>
<li><b>Register with GSA.</b> On gsaauctions.gov, click Register and sign up as a person or a company. You must be 18 or older, and they check your identity, so do it before the day you want to bid.</li>
<li><b>Read the whole listing.</b> Check the condition, the location and the pickup rules. GSA encourages you to inspect items before the sale; the listing says who to contact.</li>
<li><b>Bid on gsaauctions.gov.</b> You can bid yourself or set a maximum and let the site bid for you. A bid is a commitment: you can't cancel it.</li>
<li><b>Pay within 2 business days if you win.</b> GSA takes major credit cards up to $24,999.99, or a wire transfer.</li>
<li><b>Pick it up within 10 business days.</b> GSA doesn't ship. Loading and transport are up to you, or someone you authorize in writing. Some listings set different deadlines.</li>
</ol>
<h2>Good to know</h2>
<div class="know">
<p><b>Is the price real?</b> Yes, but it's the current bid, not the final price. We update it every morning, and bids usually climb before closing.</p>
<p><b>The highest bid doesn't always win.</b> Lots can have a hidden minimum, called a reserve. If bidding ends below it, GSA doesn't have to sell.</p>
<p><b>Closing times can move.</b> Most auctions stay open until several minutes pass with no new bids.</p>
<p><b>Don't bid unless you'll pay.</b> If you win and don't pay or pick up, GSA can charge you: usually $325, or 5% above $100,000.</p>
<p><b>Buying a vehicle?</b> You get a certificate to take to your DMV for a title, not the title itself. Some are sold as salvage or for parts only, so check the listing. The federal government charges no sales tax, but your state may.</p>
<p><b>Watch for scams.</b> Real GSA emails come from an @gsa.gov address. We never take bids, payments or deposits.</p>
</div>
<div class="box"><h2 style="margin-top:0">Who are we?</h2>
<p>Uncle Sam's Garage Sale is an independent site. We aren't the government, we don't own these items and we can't bid for you.
For help with your account or a purchase, contact GSA Auctions at 1-866-333-7472, option 3, or gsaauctionshelp@gsa.gov.</p>
<p><a href="/browse/"><b>Browse every open lot</b></a> or <a href="/#signup"><b>get the best ones by email</b></a>.</p></div>"""),
    "es": ("como-funciona/", "Cómo comprar en una subasta del gobierno",
           "Cómo funcionan las subastas del gobierno de EE. UU. (GSA): registro, ofertas, pago y recogida, en palabras sencillas.",
           """<h1>Cómo funciona</h1>
<p class="lede">Nosotros encontramos lo bueno. El gobierno lo vende. Así se pasa de un video a tener las llaves.</p>
<ol class="steps">
<li><b>Encuentra algo que te guste.</b> Cada artículo de este sitio lleva a su página oficial en gsaauctions.gov.</li>
<li><b>Regístrate con GSA.</b> En gsaauctions.gov, haz clic en Register y regístrate como persona o como empresa. Debes tener 18 años o más. Verifican tu identidad, así que hazlo antes del día en que quieras ofertar.</li>
<li><b>Lee toda la página del artículo.</b> Revisa el estado, la ubicación y las reglas para recogerlo. GSA recomienda ver el artículo antes de la venta; la página dice a quién contactar.</li>
<li><b>Haz tu oferta en gsaauctions.gov.</b> Puedes ofertar tú mismo o poner un máximo y dejar que el sitio oferte por ti. Una oferta es un compromiso: no se puede cancelar.</li>
<li><b>Si ganas, paga en 2 días hábiles.</b> GSA acepta las principales tarjetas de crédito hasta $24,999.99, o una transferencia bancaria.</li>
<li><b>Recógelo en 10 días hábiles.</b> GSA no hace envíos. La carga y el transporte corren por tu cuenta, o de alguien que autorices por escrito. Algunos artículos tienen otros plazos.</li>
</ol>
<h2>Lo que debes saber</h2>
<div class="know">
<p><b>¿El precio es real?</b> Sí, pero es la oferta actual, no el precio final. Lo actualizamos cada mañana, y las ofertas suelen subir antes del cierre.</p>
<p><b>La oferta más alta no siempre gana.</b> Puede haber un mínimo oculto, llamado reserva. Si las ofertas no llegan a ese mínimo, GSA no está obligada a vender.</p>
<p><b>La hora de cierre puede cambiar.</b> La mayoría de las subastas siguen abiertas hasta que pasan varios minutos sin ofertas nuevas.</p>
<p><b>No ofertes si no vas a pagar.</b> Si ganas y no pagas o no recoges el artículo, GSA puede cobrarte: normalmente $325, o el 5% si pasa de $100,000.</p>
<p><b>¿Vas a comprar un vehículo?</b> Recibes un certificado para tramitar el título en el DMV, no el título. Algunos se venden como salvage o solo para piezas, así que revisa la página. El gobierno federal no cobra impuesto de venta, pero tu estado puede cobrarlo.</p>
<p><b>Cuidado con las estafas.</b> Los correos reales de GSA vienen de una dirección @gsa.gov. Nosotros nunca recibimos ofertas, pagos ni depósitos.</p>
</div>
<div class="box"><h2 style="margin-top:0">¿Quiénes somos?</h2>
<p>Uncle Sam's Garage Sale es un sitio independiente. No somos el gobierno, no somos dueños de los artículos y no podemos ofertar por ti.
Para ayuda con tu cuenta o una compra, contacta a GSA Auctions al 1-866-333-7472, opción 3, o en gsaauctionshelp@gsa.gov.</p>
<p><a href="/browse/"><b>Ver todos los artículos abiertos</b></a> (en inglés).</p></div>"""),
}


def write_how_pages(site_dir, cfg, now):
    site = cfg.get("site_url", "").rstrip("/")
    head = "".join(f'<link rel="alternate" hreflang="{l}" href="{e(site)}/{v[0]}">' for l, v in HOW.items())
    for lang, (path, title, desc, body) in HOW.items():
        (site_dir / path).mkdir(parents=True, exist_ok=True)
        (site_dir / path / "index.html").write_text(page(cfg, title, desc, path, body, now, lang, head))
    return [f"{site}/{v[0]}" for v in HOW.values()]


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


def build(site_dir, lots, now, cfg, followers=None, photos=None):
    """lots: every lot in today's feed. Writes the search pages, advertise page and sitemap."""
    day = now.strftime("%Y-%m-%d")
    lots = list({lot_id(l): l for l in lots}.values())
    stats_by_state = inventory(lots, now)
    (site_dir / "state-counts.json").write_text(json.dumps(stats_by_state, indent=2, sort_keys=True))
    entries, previews = [], {}
    for lot in lots:
        if not active(lot, now):
            code = str(lot.get("PropertyState") or "").strip().upper()
            start = parse_date(lot.get("AucStartDt"))
            if str(lot.get("AuctionStatus")).lower() == "preview" and start and start.date() > now.date():
                previews.setdefault(code, []).append(start)
            continue
        name = lot["ItemName"]
        x = site_entry(lot, day, None)
        x["state"] = str(lot.get("PropertyState") or "").strip().upper()
        x["category"], x["points"] = categorize(name)
        x["dull"] = is_dull(name)
        x.update(cat=x["category"], confirmed=True, seen=now.isoformat(timespec="seconds"), src=(photos or {}).get(x["lot"]))
        entries.append(x)
    # headline lots (vehicles, aircraft, boats) first, dull ones last, then soonest closing
    entries.sort(key=lambda x: (x["dull"], -x["points"], x.get("closes") or "9999", -x["bidders"]))

    site = cfg.get("site_url", "").rstrip("/")
    urls = [f"{site}/", f"{site}/browse/", f"{site}/advertise/", *write_how_pages(site_dir, cfg, now)]
    for sub in ("c", "s"):                       # rebuilt from scratch each day
        shutil.rmtree(site_dir / sub, ignore_errors=True)

    (site_dir / "all-lots.html").write_text('<!DOCTYPE html><html lang="en" data-at="' + now.isoformat(timespec="seconds") + '"><meta charset="utf-8"><meta name="robots" content="noindex"><title>All lots</title>'
                                            + cards_html(entries, now))      # read by homepage.js

    cat_links, state_links = [], []
    for cat, (slug, title, desc) in CATEGORY_PAGES.items():
        items = [x for x in entries if x["category"] == cat]
        if not items:
            continue
        body = (f"<h1>{e(title)}</h1><p class='lede'>{e(desc)}. {count_text(items)} marked active by GSA, headline lots first. "
                f"Tap any lot to see photos and bid on the official GSA Auctions site.</p>{cards_html(items, now)}")
        out = site_dir / "c" / slug
        out.mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text(page(cfg, f"{title} ({len(items)} open lots)",
                                             f"{desc}. {len(items)} open lots, updated daily.", f"c/{slug}/", body, now))
        urls.append(f"{site}/c/{slug}/")
        cat_links.append(f'<a href="/c/{slug}/">{e(title)} ({len(items)})</a>')

    by_state = {}
    for x in entries:
        st = x["state"]
        if st in STATES:
            by_state.setdefault(st, []).append(x)
    extra_links = []
    for st in sorted(US | set(by_state), key=STATES.get):
        items, name = by_state.get(st, []), STATES[st]
        title = f"Government auctions in {name}"
        desc = f"Federal surplus vehicles, equipment and more for sale at auction in {name}"
        body = (f"<h1>{e(title)}</h1><p class='lede'>{e(desc)}. {count_text(items)} marked active by GSA, headline lots first. "
                f"Pickup is in {e(name)}. Tap any lot to see photos and bid on the official GSA Auctions site.</p>"
                f"{cards_html(items, now)}")
        if not items:
            body = (f"<h1>{e(title)}</h1><p class='lede'>No active lots in {e(name)} in the "
                    f"{now.strftime('%b %-d')} update.</p><div class='box'>{notify_link(cfg, st)}</div>")
            desc = f"Track government auction openings in {name}"
        if not lots:
            body = f"<h1>{e(title)}</h1><p>Counts unavailable. Check GSA Auctions for current listings.</p>"
        if st in previews:
            body += (f"<p>{len(previews[st])} upcoming. Earliest scheduled opening "
                     f"{min(previews[st]).strftime('%b %-d, %Y')}. Previews are excluded from the active count.</p>")
        out = site_dir / "s" / st.lower()
        out.mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text(page(cfg, f"{title} ({count_text(items)})" if items else title,
                                             f"{desc}. Updated daily.", f"s/{st.lower()}/", body, now))
        if items:
            urls.append(f"{site}/s/{st.lower()}/")
        label = " · Notify me" if lots and not items and cfg.get("contact_email") else ""
        links = state_links if st in US else extra_links
        count = str(len(items)) if lots else "—"
        links.append(f'<a{"" if items or not lots else ' class="none"'} href="/s/{st.lower()}/">{e(name)} ({count}){label}</a>')

    extras = f'<h2>District and territories</h2><div class="links">{"".join(extra_links)}</div>' if extra_links else ""
    unassigned = len(entries) - sum(stats_by_state["counts"].values())
    other = f" {unassigned} are outside the states and territories listed here. Find them by category." if unassigned else ""
    summary = (f"{len(entries)} lots marked active by GSA on {now.strftime('%b %-d at %-I:%M %p ET')}. "
               f"Previews excluded. Verify closing times on GSA.{other}" if lots else "Counts unavailable. Please check back later.")
    browse = page(cfg, "Browse government auctions by category and state",
                  "Every open federal surplus auction lot, sorted by category and by state.", "browse/",
                  f"""<h1>Browse government auctions</h1><p class="lede">{summary}</p>
<h2>By category</h2><div class="links">{''.join(cat_links)}</div>
<h2 id="states">All 50 states</h2><div class="links">{''.join(state_links)}</div>{extras}""", now)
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


def publish(site_dir, lots, now, cfg, followers=None):
    """build() in a scratch folder, then swap it in, so an error halfway can't leave the site without its pages."""
    photos = save_photos(site_dir, lots, now)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        number = build(tmp, lots, now, cfg, followers, photos)
        for sub in ("c", "s"):
            shutil.rmtree(site_dir / sub, ignore_errors=True)
        shutil.copytree(tmp, site_dir, dirs_exist_ok=True)
    keep = {re.sub(r"[^A-Za-z0-9-]+", "-", lot_id(l)) + ".jpg" for l in lots if active(l, now)}
    if keep:                                     # only now: until the swap, the old pages still used the old photos
        for f in (site_dir / "photos").iterdir():
            if f.name not in keep:
                f.unlink()
    return number
