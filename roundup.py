"""Saturday roundup: a short with up to five government pickups whose current bids are under a limit
(the lowest of config.json "roundup_limits" that finds enough of them).

generator.py calls make() on config.json "roundup_day" (ISO weekday, 6 = Saturday; 0 = never) and puts
the result first in the manifest, so it takes that day's YouTube slot. The bids are the ones in this
morning's feed. If there are not enough trucks with photos, there is no roundup that week.
"""

import json
import shutil
import subprocess

from PIL import Image, ImageDraw, ImageOps

import voice
from generator import (CATEGORY_TAGS, CREAM, GOLD, LIMITS, MUTED, NAVY, ROOT, WHITE, clip, fetch_photo, fit_font,
                       font, is_pickup, lot_id, nice_title, parse_date, parse_money, wrap)

MIN_TRUCKS, MAX_TRUCKS = 3, 5
WORDS = {3: "Three", 4: "Four", 5: "Five"}
W, H, M = 1080, 1920, 72


def choose(lots, now, limit):
    """Open pickups under the limit with at least two days left, most bidders first, no repeated titles."""
    found, titles = [], set()
    for lot in sorted(lots, key=lambda l: (-int(l.get("BiddersCount") or 0), lot_id(l))):
        end, bid = parse_date(lot.get("AucEndDt")), parse_money(lot.get("HighBidAmount"))
        title = nice_title(lot.get("ItemName") or "")
        if (not is_pickup(lot.get("ItemName") or "") or not 0 < bid < limit or not lot.get("ImageURL")
                or end is None or (end.date() - now.date()).days < 2 or title in titles):
            continue
        titles.add(title)
        found.append(lot)
    return found


def place_of(lot):
    return ", ".join(p for p in [str(lot.get("PropertyCity") or "").title(),
                                 str(lot.get("PropertyState") or "").upper()] if p)


def slide(photo, top, title, big, small):
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    d.text((M, 230), top, font=font("Inter-Bold.otf", 40), fill=GOLD)
    y, tf = 296, font("InterDisplay-Black.otf", 84)
    for line in wrap(d, title, tf, W - 2 * M, 3):
        d.text((M, y), line, font=tf, fill=WHITE)
        y += 96
    py = max(y + 40, 560)
    img.paste(ImageOps.fit(photo, (W, 820), Image.LANCZOS), (0, py))
    y = py + 820 + 60
    d.text((M, y), big, font=fit_font(d, big, "InterDisplay-Black.otf", 130, W - 2 * M), fill=GOLD)
    d.text((M, y + 165), small, font=fit_font(d, small, "Inter-SemiBold.otf", 38, W - 2 * M), fill=CREAM)
    d.text((M, H - 190), "Current bids. Not affiliated with GSA.", font=font("Inter-Regular.otf", 26), fill=MUTED)
    return img


def make_video(slides, lines, speaker, folder):
    """Join the slides, each with its spoken line. Falls back to silent slides if the voice fails."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    wavs = [folder / f"line{i}.wav" for i in range(len(slides))]
    spoken = []
    for text, wav in zip(lines, wavs):
        spoken.append(voice.speak(text, wav, speaker))
        if not spoken[-1]:
            break
    talking = len(spoken) == len(slides) and all(spoken)
    secs = [round(max(2.2, s + 0.45), 2) for s in spoken] if talking else [2.6] * len(slides)
    inputs, graph = [], []
    for i, path in enumerate(slides):
        inputs += ["-i", str(path)]
        n = round(secs[i] * 30)
        graph.append(f"[{i}:v]scale=2160:3840,zoompan=z='1+0.05*on/{n}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                     f"d={n}:s=1080x1920:fps=30,setsar=1[v{i}]")
    graph.append("".join(f"[v{i}]" for i in range(len(slides))) + f"concat=n={len(slides)}:v=1:a=0,format=yuv420p[v]")
    out = ["-map", "[v]"]
    if talking:
        for i, wav in enumerate(wavs):
            inputs += ["-i", str(wav)]
            n = round(secs[i] * 30)
            graph.append(f"[{len(slides) + i}:a]aresample=48000,adelay=120:all=1,apad,atrim=0:{n / 30:.4f},asetpts=PTS-STARTPTS[a{i}]")
        graph.append("".join(f"[a{i}]" for i in range(len(slides))) +
                     f"concat=n={len(slides)}:v=0:a=1,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]")
        out += ["-map", "[a]", "-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    ok = subprocess.run([ffmpeg, "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(graph), *out,
                         "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-movflags", "+faststart",
                         str(folder / "short.mp4")]).returncode == 0
    for wav in wavs:
        wav.unlink(missing_ok=True)
    return ok


def captions(trucks, cfg, limit):
    n = len(trucks)
    rows = [f"{i}. {nice_title(t['ItemName'])}: ${parse_money(t['HighBidAmount']):,.0f}, {place_of(t) or 'see listing'}, "
            f"closes {parse_date(t['AucEndDt']).strftime('%b %-d')}" for i, t in enumerate(trucks, 1)]
    head = f"{n} government trucks with bids under ${limit:,}. Which one would you bid on? 👇"
    legal = ("Current bids this morning; they usually go up before closing. Uncle Sam's Garage Sale is an independent "
             "auction discovery service, not affiliated with GSA or the U.S. government.")
    tags = " ".join(dict.fromkeys(cfg["hashtags"] + CATEGORY_TAGS["VEHICLE"]))
    body = "\n".join([head, "", *rows, "", "Bid at the link in our bio. Follow for a new find every morning.",
                      cfg.get("spanish_line", ""), "", legal, "", tags])
    title = f"{n} government trucks with bids under ${limit:,}"
    return {"instagram": clip(body, LIMITS["instagram"]), "tiktok": clip(body, LIMITS["tiktok"]),
            "tiktok_title": clip(title + ". Which one?", LIMITS["tiktok_title"]),
            "youtube_title": title + " #Shorts",
            "youtube": clip(body.replace("link in our bio", "link on our channel page").replace("en la bio", "en nuestro canal"),
                            LIMITS["youtube"]),
            "link": cfg.get("site_url", "")}


def make(lots, now, out_dir, cfg):
    """Returns a manifest entry, or None when there are not enough trucks."""
    limits = cfg.get("roundup_limits", [5000])
    # the lowest limit that finds enough trucks
    limit = next((l for l in limits if len(choose(lots, now, l)) >= MIN_TRUCKS), limits[-1])
    trucks, photos = [], []
    for lot in choose(lots, now, limit)[:MAX_TRUCKS + 3]:       # a few spares in case a photo fails
        photo = fetch_photo(lot["ImageURL"])
        if photo:
            trucks.append(lot)
            photos.append(photo)
        if len(trucks) == MAX_TRUCKS:
            break
    if len(trucks) < MIN_TRUCKS:
        print(f"roundup: only {len(trucks)} trucks under ${limit:,}; skipped this week")
        return None
    n, folder = len(trucks), out_dir / "00-truck-roundup"
    folder.mkdir(parents=True, exist_ok=True)
    slides = [slide(photos[-1], "UNCLE SAM'S GARAGE SALE", f"{n} government trucks", f"Bids under ${limit:,}", "Which one would you bid on?")]
    lines = [f"{WORDS[n]} government trucks, under {voice.quick_money(limit)}."]
    for i, (t, photo) in enumerate(zip(trucks, photos), 1):
        bid = parse_money(t["HighBidAmount"])
        closes = parse_date(t["AucEndDt"]).strftime("%b %-d")
        slides.append(slide(photo, f"{i} OF {n}", nice_title(t["ItemName"]), f"${bid:,.0f}", f"{place_of(t)}  ·  closes {closes}"))
        line = f"{voice.spoken_name(nice_title(t['ItemName']), 2)}, {voice.quick_money(bid)}."
        lines.append(line + (" Which one?" if i == n else ""))
    paths = []
    for i, img in enumerate(slides):
        paths.append(folder / f"slide{i}.jpg")
        img.save(paths[-1], quality=88)
    slides[0].crop((0, 230, W, 1580)).save(folder / "portrait.png")
    video = make_video(paths, lines, cfg.get("voice"), folder)
    (folder / "captions.json").write_text(json.dumps(captions(trucks, cfg, limit), indent=2, ensure_ascii=False))
    print(f"roundup: {n} trucks under ${limit:,}")
    return {"lot": f"roundup-{now:%Y-%m-%d}", "score": 0, "kind": "roundup",
            "folder": str(folder.resolve().relative_to(ROOT.resolve())), "video": bool(video), "listing": ""}
