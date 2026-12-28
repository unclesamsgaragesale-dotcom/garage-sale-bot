"""Follow-up posts for lots after their auction closes.

Every posted lot is tracked in state/tracked.json. Each morning its bid and bidder count are
updated from the feed while it is still open. Once it has closed, one closed lot a day (the one
with the highest last bid) gets a follow-up short: "Remember this? Bidding reached at least $X."
We only ever see the bid as of the morning, so the post says "at least" that amount.
"""

import json
import re
from datetime import timedelta

from PIL import Image, ImageDraw, ImageOps

import voice

from generator import (CATEGORY_TAGS, CREAM, GOLD, NAVY, RED, LIMITS, MUTED, WHITE, ROOT, categorize,
                       clip, fetch_photo, fit_font, font, lot_id, make_video, nice_title, parse_date,
                       parse_money, placeholder, wrap)

STATE = ROOT / "state" / "tracked.json"
FORGET_AFTER_DAYS = 10        # drop closed lots from tracking after this long


def load():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save(tracked):
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(tracked, indent=2, sort_keys=True))


def update(tracked, feed, new_posts, day):
    """Start tracking today's posts and refresh bids for tracked lots still in the feed."""
    by_id = {lot_id(l): l for l in feed}
    for lot, folder, made in new_posts:
        tracked[lot_id(lot)] = {
            "title": nice_title(lot.get("ItemName", "")), "category": categorize(lot.get("ItemName", ""))[0],
            "posted": day, "folder": folder, "photo_url": lot.get("ImageURL") or "",
            "closes": (parse_date(lot.get("AucEndDt")).isoformat() if parse_date(lot.get("AucEndDt")) else None),
            "start_bid": parse_money(lot.get("HighBidAmount")), "start_bidders": int(lot.get("BiddersCount") or 0),
            "bid": parse_money(lot.get("HighBidAmount")), "bidders": int(lot.get("BiddersCount") or 0),
            "place": ", ".join(p for p in [str(lot.get("PropertyCity") or "").title(),
                                           str(lot.get("PropertyState") or "").upper()] if p),
            "followup": None, **made,
        }
    for lid, t in tracked.items():
        lot = by_id.get(lid)
        if lot:
            # "bid" is the highest we ever saw; "latest_bid" is what GSA shows now, which can be lower
            # after a correction or a withdrawn bid. Say "latest" for open lots and in follow-ups.
            t["latest_bid"], t["latest_bidders"] = parse_money(lot.get("HighBidAmount")), int(lot.get("BiddersCount") or 0)
            t["seen"] = day
            t["bid"] = max(t["bid"], t["latest_bid"])
            t["bidders"] = max(t["bidders"], t["latest_bidders"])
            end = parse_date(lot.get("AucEndDt"))
            if end:
                t["closes"] = end.isoformat()      # GSA sometimes extends a closing date
    return tracked


def final_view(t):
    """The record as we last saw it, for a follow-up: a corrected (lower) bid replaces the higher one."""
    return {**t, "bid": t.get("latest_bid", t["bid"]), "bidders": t.get("latest_bidders", t["bidders"])}


def closed(t, now):
    end = parse_date(t.get("closes"))
    return end is not None and end.date() < now.date()


def render_card(t, photo, kind):
    """kind 'hook': photo + 'Remember this?'; kind 'card': the result."""
    W, H = 1080, 1920
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    M = 72
    y = 230
    if kind == "hook":
        d.text((M, y), "REMEMBER THIS?", font=font("Inter-Bold.otf", 40), fill=GOLD)
        y += 66
        tf = font("InterDisplay-Black.otf", 88)
        for line in wrap(d, t["title"], tf, W - 2 * M, 3):
            d.text((M, y), line, font=tf, fill=WHITE)
            y += 100
        ph, py = 820, max(y + 40, 560)
        pic = ImageOps.fit(photo, (W, ph), Image.LANCZOS) if photo else placeholder((W, ph), t["category"])
        img.paste(pic, (0, py))
        q = "Bidding closed."
        d.text((M, py + ph + 70), q, font=fit_font(d, q, "InterDisplay-Black.otf", 110, W - 2 * M), fill=GOLD)
        d.text((M, py + ph + 210), "Did you guess right?", font=font("Inter-SemiBold.otf", 40), fill=CREAM)
        return img
    tag = "AUCTION CLOSED"
    tf = font("Inter-Bold.otf", 30)
    tw = d.textlength(tag, font=tf)
    d.rounded_rectangle([M, y, M + tw + 44, y + 56], radius=28, fill=RED)
    d.text((M + 22, y + 11), tag, font=tf, fill=WHITE)
    y += 120
    for line in wrap(d, t["title"], font("InterDisplay-Black.otf", 72), W - 2 * M, 3):
        d.text((M, y), line, font=font("InterDisplay-Black.otf", 72), fill=WHITE)
        y += 84
    y += 60
    d.text((M, y), "BIDDING REACHED AT LEAST", font=font("Inter-SemiBold.otf", 36), fill=MUTED)
    y += 56
    bid = f"${t['bid']:,.0f}" if t["bid"] else "No bids"
    bf = fit_font(d, bid, "InterDisplay-Black.otf", 210, W - 2 * M)
    d.text((M, y), bid, font=bf, fill=GOLD)
    y += int(bf.size * 1.15) + 30
    lines = [f"{t['bidders']} bidder{'s' if t['bidders'] != 1 else ''}"]
    if t["start_bid"] and t["bid"] > t["start_bid"]:
        lines.append(f"Was ${t['start_bid']:,.0f} when we posted it")
    if t["place"]:
        lines.append(t["place"])
    for line in lines:
        d.text((M, y), line, font=font("Inter-Bold.otf", 44), fill=WHITE)
        y += 66
    y += 80
    d.text((M, y), "Follow for tomorrow's find.", font=font("InterDisplay-Black.otf", 64), fill=GOLD)
    d.text((M, H - 260), "Bid shown is the last one we saw before closing.  Not affiliated with GSA.",
           font=font("Inter-Regular.otf", 26), fill=MUTED)
    return img


def captions(t, cfg):
    name, bid = t["title"], (f"${t['bid']:,.0f}" if t["bid"] else "no bids")
    tags = " ".join(dict.fromkeys(cfg["hashtags"] + CATEGORY_TAGS.get(t["category"], [])))
    up = (f" It was ${t['start_bid']:,.0f} when we posted it." if t["start_bid"] and t["bid"] > t["start_bid"] else "")
    body = (f"Remember this {name}? Bidding just closed. It reached at least {bid} with "
            f"{t['bidders']} bidder{'s' if t['bidders'] != 1 else ''}.{up}\n\nWhat did you guess? 👇\n"
            f"Follow for a new government auction find every day. More open lots at the link in bio.\n\n"
            f"The amount is the last bid we saw before the auction closed; the final bid may be higher, and a lot can close without selling if its reserve isn't met. "
            f"Uncle Sam's Garage Sale is not affiliated with GSA or the U.S. government.")
    short = clip(name, 48)
    return {
        "instagram": clip(body + "\n\n" + tags, LIMITS["instagram"]),
        "tiktok": clip(body + "\n\n" + tags, LIMITS["tiktok"]),
        "tiktok_title": clip(f"Bidding closed on this {short}. Guess the final bid?", LIMITS["tiktok_title"]),
        "youtube_title": clip(f"Bidding closed on the government's {short}. Guess the final bid?", LIMITS["youtube_title"] - 8) + " #Shorts",
        "youtube": clip(body.replace("link in bio", "link on our channel page"), LIMITS["youtube"]),
        "link": "",
    }


def make_followups(tracked, now, out_dir, cfg, limit=1):
    """Build follow-up posts for closed lots. Returns manifest entries."""
    done_cut = (now - timedelta(days=FORGET_AFTER_DAYS)).date()
    for lid in [k for k, t in tracked.items() if closed(t, now) and parse_date(t["closes"]).date() < done_cut]:
        del tracked[lid]
    ready = [(lid, t) for lid, t in tracked.items() if closed(t, now) and not t["followup"] and final_view(t)["bid"]]
    ready.sort(key=lambda x: -final_view(x[1])["bid"])
    manifest = []
    for n, (lid, record) in enumerate(ready[:limit], 1):
        t = final_view(record)
        slug = re.sub(r"[^a-z0-9]+", "-", t["title"].lower()).strip("-")[:36]
        folder = out_dir / f"9{n}-closed-{slug}"
        folder.mkdir(parents=True, exist_ok=True)
        photo = fetch_photo(t["photo_url"])
        if photo is None:                       # fall back to the photo band of the original post
            portrait = ROOT / t["folder"] / "portrait.png"
            if portrait.exists():
                photo = Image.open(portrait).convert("RGB").crop((0, 120, 1080, 650))  # stops above the category badge
        render_card(t, photo, "hook").save(folder / "hook.jpg", quality=88)
        card = render_card(t, photo, "card")
        card.save(folder / "vertical.png")
        card.resize((1080, 1920)).crop((0, 285, 1080, 1635)).save(folder / "portrait.png")
        name = voice.spoken_name(t["title"])
        video = make_video(folder / "hook.jpg", folder / "vertical.png", folder / "short.mp4", speaker=cfg.get("voice"),
                           lines=(f"Bidding closed on this {name}.",
                                  f"It reached at least {voice.money(t['bid'], over=False)}. Did you guess right?"))
        (folder / "captions.json").write_text(json.dumps(captions(t, cfg), indent=2, ensure_ascii=False))
        record["followup"] = now.strftime("%Y-%m-%d")
        manifest.append({"lot": f"{lid}-closed", "score": 0, "kind": "closed",
                         "folder": str(folder.resolve().relative_to(ROOT.resolve())), "video": bool(video), "listing": ""})
        print(f"follow-up: {t['title'][:60]} closed at {t['bid']:,.0f}+")
    return manifest
