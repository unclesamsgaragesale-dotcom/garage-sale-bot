#!/usr/bin/env python3
"""Daily manager: learns which kinds of lots draw the most interest and tunes the bot.

Runs every morning from run-daily.sh, before the generator. No accounts needed: it reads
  - state/tracked.json   every posted lot, its bid and bidders when posted and since (sold.py)
  - state/feed_stats.json  daily per-category counts and average bidders across the whole feed
  - the YouTube channel's public feed (views per video), kept in state/youtube_views.json
  - state/published.json what reached Buffer
and adjusts config.json "tuning":
  - category_bonus  points added to a category's score, so the generator picks more of what
                    draws bidders. Moves at most STEP points a day, always within +/-LIMIT.
  - extra_tags      up to 3 extra hashtags per category (only when Claude is available)
It writes reports/YYYY-MM-DD.md, and on Sundays shows a Mac notification with the week.

If the Anthropic SDK finds credentials (ANTHROPIC_API_KEY or an `ant auth login` profile), Claude
also reviews the week, writes the report in plain English and suggests hashtags. Without them the
rules alone run. It never touches publish_mode, posting volume, keys or anything outside "tuning".
"""

import html
import json
import re
import statistics
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
STEP, LIMIT, MIN_POSTS = 2, 15, 3    # runs daily, so small steps: at most 14 points a week
VIEW_WEIGHT = 0.7
TEST_POSTS = 20         # posts of each opening before the test is decided (about two weeks)
OLD_LENGTH = 7.6        # seconds; videos made before lengths were recorded
MODEL = "claude-opus-5-5"
TAG_RE = re.compile(r"^#[a-z0-9]{2,30}$")


def load(name, default):
    p = ROOT / "state" / name
    return json.loads(p.read_text()) if p.exists() else default


def youtube_views(cfg, now):
    """Views per category from the channel's public feed (no account needed). The feed only lists the
    15 newest videos, so counts are kept in state/youtube_views.json. Returns {category: [views]}."""
    from generator import USER_AGENT, categorize
    seen = load("youtube_views.json", {})
    m = re.search(r"/channel/([\w-]+)", cfg.get("youtube_url", ""))
    if m:
        try:
            import requests
            r = requests.get("https://www.youtube.com/feeds/videos.xml", params={"channel_id": m.group(1)},
                             headers={"User-Agent": USER_AGENT}, timeout=30)
            r.raise_for_status()
            ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
                  "m": "http://search.yahoo.com/mrss/"}
            for v in ET.fromstring(r.content).findall("a:entry", ns):
                stats = v.find(".//m:statistics", ns)
                if stats is not None:
                    seen[v.findtext("yt:videoId", "", ns)] = {
                        "title": html.unescape(v.findtext("a:title", "", ns)),
                        "published": v.findtext("a:published", "", ns)[:10], "views": int(stats.get("views", 0))}
        except Exception as err:                # keep going on the saved counts
            print(f"manager: YouTube views not refreshed ({type(err).__name__})")
    oldest = (now - timedelta(days=60)).strftime("%Y-%m-%d")
    seen = {k: v for k, v in seen.items() if v["published"] >= oldest}
    (ROOT / "state" / "youtube_views.json").write_text(json.dumps(seen, indent=2, sort_keys=True))
    settled = (now - timedelta(days=2)).strftime("%Y-%m-%d")     # newer videos are still gathering views
    per_cat = {}
    for v in seen.values():
        if v["published"] <= settled and not re.match(r"Bidding closed|\d government", v["title"]):
            per_cat.setdefault(categorize(v["title"])[0], []).append(v["views"])
    return per_cat, sorted(seen.values(), key=lambda v: -v["views"])[:5]


def platform_views(tracked):
    """Median views per category on TikTok and Instagram, from state/metrics.json (community.py).
    Only posts at least two days old count. Returns {platform: {category: median}}."""
    settled = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
    per = {}
    for tag, m in load("metrics.json", {}).get("posts", {}).items():
        lot, _, service = tag.partition("@")
        t = tracked.get(lot)
        if t and service in ("tiktok", "instagram") and m.get("views") and t["posted"] <= settled:
            per.setdefault(service, {}).setdefault(t["category"], []).append(m["views"])
    return {s: {c: statistics.median(v) for c, v in cats.items() if len(v) >= MIN_POSTS} for s, cats in per.items()}


def gather(now, cfg):
    tracked = load("tracked.json", {})
    feed = load("feed_stats.json", {})
    published = load("published.json", {})
    since = (now - timedelta(days=28)).strftime("%Y-%m-%d")
    posts = [t for t in tracked.values() if t.get("posted", "") >= since]
    per_cat = {}
    for t in posts:
        gain = max(0, t["bidders"] - t["start_bidders"])
        per_cat.setdefault(t["category"], []).append(gain)
    week = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    days = sorted(d for d in feed if d >= week)
    market = {}
    for d in days:
        for cat, v in feed[d].items():
            market.setdefault(cat, []).append(v["avg_bidders"])
    sent = sum(1 for v in published.values() if v.get("due", "") >= week)
    views, top_videos = youtube_views(cfg, now)
    rows = scorecard(tracked, now)
    return {
        "youtube_views_per_post": {c: {"posts": len(v), "median_views": statistics.median(v)} for c, v in views.items()},
        "top_youtube_videos": top_videos,
        "platform_views_per_post": platform_views(tracked),
        "failed_posts": load("metrics.json", {}).get("failed", []),
        "tiktok_by_opening": compare(rows, "opening"),
        "tiktok_by_hook": compare(rows, "hook"),
        "tiktok_narrated_vs_silent": {("narrated" if k else "silent"): v for k, v in compare(rows, "voice").items()},
        "tiktok_by_category": compare(rows, "category"),
        "_rows": rows,
        "comments_waiting": load("community.json", {}).get("waiting", 0),
        "comments_answered_last_7_days": sum(v["on"] >= (now - timedelta(days=7)).strftime("%Y-%m-%d")
                                             for v in load("community.json", {}).get("answered", {}).values()),
        "posts_last_28_days": len(posts),
        "posts_sent_to_platforms_last_7_days": sent,
        "bidder_gain_after_posting": {c: {"posts": len(g), "avg_new_bidders": round(statistics.mean(g), 2)}
                                       for c, g in per_cat.items()},
        "feed_avg_bidders_last_7_days": {c: round(statistics.mean(v), 2) for c, v in market.items()},
        "top_posts": sorted(({"title": t["title"], "category": t["category"], "new_bidders": t["bidders"] - t["start_bidders"],
                              "bid_now": t["bid"], "bid_when_posted": t["start_bid"]} for t in posts),
                            key=lambda x: -x["new_bidders"])[:5],
    }


def missing_on_youtube(now):
    """Days in the last week when Buffer accepted a YouTube post but no video appeared on the channel."""
    videos = load("youtube_views.json", {})
    if not videos:
        return []
    live = {v["published"] for v in videos.values()}
    after = max((now - timedelta(days=7)).strftime("%Y-%m-%d"), min(live))
    due = {v["due"][:10] for k, v in load("published.json", {}).items() if k.endswith("@youtube")}
    return sorted(d for d in due if after <= d < now.strftime("%Y-%m-%d") and d not in live)


def scorecard(tracked, now):
    """Every settled post with its results: how it was made (opening, hook, voice) next to views, the share
    of the video people watched, and shares + saves per 1,000 views. From state/metrics.json (Buffer).
    Not available from any platform here: three-second retention, TikTok followers per video, link clicks."""
    settled = (now - timedelta(days=2)).strftime("%Y-%m-%d")
    rows = []
    for tag, m in load("metrics.json", {}).get("posts", {}).items():
        lot, _, service = tag.partition("@")
        t = tracked.get(lot)
        if not t or t["posted"] > settled or not m.get("views"):
            continue
        seconds, watched = t.get("seconds") or OLD_LENGTH, m.get("averageTimeWatched")
        rows.append({"service": service, "category": t["category"], "opening": t.get("opening"), "hook": t.get("hook"),
                     "voice": bool(t.get("voice")), "views": m["views"], "watched_seconds": watched or None,
                     "watched_share": min(watched / seconds, 1.5) if watched else None,
                     "shares_saves_per_1000": 1000 * (m.get("shares", 0) + m.get("saves", 0)) / m["views"]})
    return rows


def compare(rows, key, service="tiktok"):
    """{value of key: medians} for one platform, so unlike audiences are never mixed."""
    groups = {}
    for r in rows:
        if r["service"] == service and r.get(key) is not None:
            groups.setdefault(r[key], []).append(r)
    med = lambda rs, f: round(statistics.median([r[f] for r in rs if r[f] is not None]), 3) if any(r[f] is not None for r in rs) else None
    return {k: {"posts": len(rs), "views": med(rs, "views"), "watched_seconds": med(rs, "watched_seconds"),
                "watched_share": med(rs, "watched_share"),
                "shares_saves_per_1000": round(statistics.mean(r["shares_saves_per_1000"] for r in rs), 2)} for k, rs in groups.items()}


def opening_result(rows):
    """Personality ("story") or plain ("guess") openings? Judged on TikTok, which shows every post and
    reports watch time. Watching (seconds and share together) decides if it differs by 10% or more; otherwise views do, with twice
    the posts. Returns (winner or None, text)."""
    c = compare([r for r in rows if r["voice"]], "opening")
    story, plain = c.get("story", {"posts": 0}), c.get("guess", {"posts": 0})
    text = "; ".join(f"{name}: {g['posts']} posts" + (f", {g['views']:.0f} views, {g['watched_share'] or 0:.0%} watched" if g["posts"] else "")
                     for name, g in (("personality", story), ("plain", plain)))
    n = min(story["posts"], plain["posts"])
    if n >= TEST_POSTS and story["watched_share"] and plain["watched_share"]:
        # personality videos run a little longer: seconds alone would favour them, share alone the plain ones
        ratio = ((story["watched_share"] / plain["watched_share"]) * (story["watched_seconds"] / plain["watched_seconds"])) ** 0.5
        if ratio >= 1.1 or ratio <= 1 / 1.1:
            return ("story" if ratio > 1 else "guess"), f"decided on how much people watched ({text})"
    if n >= 2 * TEST_POSTS:
        return ("story" if story["views"] >= plain["views"] else "guess"), f"decided on views, watching was about equal ({text})"
    return None, f"still running, needs {TEST_POSTS} posts of each ({text})"


def relative(values):
    """{category: value} -> {category: how far above (+) or below (-) the average it is}."""
    mean = statistics.mean(values.values()) if len(values) > 1 else 0
    return {c: v / mean - 1 for c, v in values.items()} if mean else {}


def rule_bonus(metrics, current):
    """Move categories up or down by how their posts did against our average. views are what
    grow the channels, so they count most (VIEW_WEIGHT); new bidders after posting fill in the rest.
    Each measure needs MIN_POSTS in a category. Feed-wide bidder averages are not used: they favour
    cheap lots."""
    views = {c: v["median_views"] for c, v in metrics["youtube_views_per_post"].items() if v["posts"] >= MIN_POSTS}
    gains = {c: v["avg_new_bidders"] for c, v in metrics["bidder_gain_after_posting"].items()
             if v["posts"] >= MIN_POSTS}
    # views on each platform, and how much of the video TikTok viewers watch, count equally
    watched = {c: g["watched_share"] for c, g in metrics["tiktok_by_category"].items() if g["posts"] >= MIN_POSTS and g["watched_share"]}
    scores = [relative(v) for v in [views, *metrics.get("platform_views_per_post", {}).values(), watched]]
    by_views = {c: statistics.mean(s[c] for s in scores if c in s) for c in {c for s in scores for c in s}}
    by_gain = relative(gains)
    new, why = dict(current), {}
    for c in set(by_views) | set(by_gain):
        if c in by_views and c in by_gain:
            signal = VIEW_WEIGHT * by_views[c] + (1 - VIEW_WEIGHT) * by_gain[c]
        else:
            signal = by_views.get(c, by_gain.get(c, 0))
        target = max(-LIMIT, min(LIMIT, round(10 * signal)))
        cur = int(current.get(c, 0))
        moved = max(cur - STEP, min(cur + STEP, target))
        if moved != cur:
            new[c] = moved
            facts = ([f"views and watching {by_views[c]:+.0%} against our average"] if c in by_views else []) + \
                    ([f"{gains[c]:.1f} new bidders per post"] if c in by_gain else [])
            why[c] = f"{cur:+d} -> {moved:+d} ({', '.join(facts)})"
    return new, why


def ask_claude(metrics, tuning, rule_changes):
    """Optional. Returns {"report": str, "extra_tags": {cat: [tags]}} or None."""
    try:
        import anthropic
        client = anthropic.Anthropic()
        schema = {
            "type": "object",
            "properties": {
                "report": {"type": "string"},
                "extra_tags": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"category": {"type": "string"},
                                   "tags": {"type": "array", "items": {"type": "string"}}},
                    "required": ["category", "tags"], "additionalProperties": False}},
            },
            "required": ["report", "extra_tags"], "additionalProperties": False,
        }
        prompt = (
            "You manage growth for Uncle Sam's Garage Sale, a bot that posts one interesting U.S. government "
            "surplus auction lot at a time to TikTok, Instagram and YouTube Shorts and links to a site where "
            "people bid on gsaauctions.gov. The goal is followers, site visits and, later, sponsor revenue.\n\n"
            f"This week's numbers:\n{json.dumps(metrics, indent=2)}\n\n"
            f"Current tuning:\n{json.dumps(tuning, indent=2)}\n\n"
            f"Category score changes the rules just made:\n{json.dumps(rule_changes, indent=2)}\n\n"
            "1. Write a short daily report for the owner, who is busy and not technical: what is working, "
            "what changed, and at most two concrete things they could do by hand this week (for example "
            "reply to comments, or share a specific lot in a relevant online group). Plain words, under 200 words.\n"
            "2. Suggest up to 3 extra hashtags for any category that would help reach buyers of that kind of "
            "lot. Lowercase, letters and digits only, starting with #. Only real, commonly used tags."
        )
        resp = client.beta.messages.create(
            model=MODEL, max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": prompt}],
        )
        if resp.stop_reason != "end_turn":
            print(f"manager: Claude stopped early ({resp.stop_reason}); using rules only")
            return None
        data = json.loads(next(b.text for b in resp.content if b.type == "text"))
        tags = {}
        for item in data["extra_tags"]:
            ok = [t.lower() for t in item["tags"] if TAG_RE.match(t.lower())][:3]
            if ok:
                tags[item["category"].upper()] = ok
        return {"report": data["report"], "extra_tags": tags}
    except Exception as err:                    # no credentials, no network, anything: rules still run
        print(f"manager: Claude not used ({type(err).__name__}: {str(err)[:160]})")
        return None


def notify(text):
    try:
        subprocess.run(["osascript", "-e", f'display notification "{text}" with title "Garage sale bot: manager"'],
                       timeout=10, check=False)
    except Exception:
        pass


def main():
    now = datetime.now()
    cfg = json.loads(CONFIG.read_text())
    tuning = cfg.get("tuning", {"category_bonus": {}, "extra_tags": {}})
    try:                                        # keep results before they expire; never blocks the manager
        import ledger
        from generator import categorize as by_title
        print("ledger: {} posts, {} new, {} fixed readings".format(*ledger.update(categorize=by_title)))
    except Exception as err:
        print(f"ledger not updated: {type(err).__name__}: {err}")
    metrics = gather(now, cfg)
    from generator import CATEGORIES, DEFAULT_CATEGORY
    known = {c[0] for c in CATEGORIES} | {DEFAULT_CATEGORY[0]}
    bonus, why = rule_bonus(metrics, tuning.get("category_bonus", {}))
    bonus = {c: v for c, v in bonus.items() if c in known and v}
    claude = ask_claude({k: v for k, v in metrics.items() if not k.startswith("_")}, tuning, why)
    tuning["category_bonus"] = bonus
    test_note = None
    if tuning.get("opening") == "test":
        winner, test_note = opening_result(metrics["_rows"])
        if winner:
            tuning["opening"] = winner
    if claude:
        tuning["extra_tags"] = {c: t for c, t in claude["extra_tags"].items() if c in known}
    cfg["tuning"] = tuning
    CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")

    day = now.strftime("%Y-%m-%d")
    lines = [f"# Manager report, {day}", ""]
    if claude:
        lines += [claude["report"], ""]
    lines += ["## Numbers", f"- Posts tracked (last 28 days): {metrics['posts_last_28_days']}",
              f"- Posts sent to platforms (last 7 days): {metrics['posts_sent_to_platforms_last_7_days']}", ""]
    lines += ["## Comments", f"- Answered automatically in the last 7 days: {metrics['comments_answered_last_7_days']}",
              f"- Waiting for a person: {metrics['comments_waiting']}", ""]
    if metrics["failed_posts"]:
        lines += ["## Failed posts in Buffer", *(f"- {t}" for t in metrics["failed_posts"]), ""]
    if metrics["comments_waiting"] and metrics["comments_waiting"] != load("notified.json", {}).get("waiting", 0):
        notify(f"{metrics['comments_waiting']} comment(s) need a person. Open Buffer, Community.")
    (ROOT / "state" / "notified.json").write_text(json.dumps({"waiting": metrics["comments_waiting"]}))
    expires = cfg.get("buffer_key_expires")
    if expires:
        left = (datetime.fromisoformat(expires) - now).days
        if left <= 21:
            lines += ["## Renew the Buffer key", f"- It expires on {expires}. After that nothing posts. Make a new one in Buffer "
                      "(Settings, API), save it as BUFFER_API_KEY in this repo's GitHub secrets, and update buffer_key_expires.", ""]
            if left % 3 == 0 or left <= 3:
                notify(f"The Buffer key that does all posting expires {expires}. Renew it soon.")
    missing = missing_on_youtube(now)
    if missing:
        lines += ["## Needs attention", f"- Sent to Buffer but never appeared on YouTube: {', '.join(missing)}", ""]
        if missing[-1] == (now - timedelta(days=1)).strftime("%Y-%m-%d"):
            notify("Yesterday's YouTube video never went live. Check the queue in Buffer.")
    if test_note:
        lines += ["## Opening test: personality vs plain", f"- {test_note}", ""]
    table = [(f"{label}: {k}", g) for label, part in (("Sound", "tiktok_narrated_vs_silent"), ("Opening", "tiktok_by_opening"), ("Hook", "tiktok_by_hook"))
             for k, g in sorted(metrics[part].items(), key=lambda x: -(x[1]["watched_share"] or 0))]
    if table:
        lines += ["## What holds attention on TikTok", "", "| | Posts | Views | Seconds watched | Share watched | Shares + saves per 1,000 |", "|---|---|---|---|---|---|"]
        lines += [f"| {k} | {g['posts']} | {g['views']:.0f} | {g['watched_seconds'] or 0:.1f} | {g['watched_share'] or 0:.0%} | {g['shares_saves_per_1000']} |" for k, g in table]
        lines += ["", "Middle values. Fewer than about 10 posts in a row is too few to trust.", ""]
    if metrics["top_youtube_videos"]:
        lines += ["## Most-watched on YouTube", *(f"- {v['views']:,} views: {v['title']}" for v in metrics["top_youtube_videos"]), ""]
    if metrics["top_posts"]:
        lines += ["## Lots that drew the most new bidders after we posted them"]
        lines += [f"- {p['title']} ({p['category'].title()}): +{p['new_bidders']} bidders, "
                  f"${p['bid_when_posted']:,.0f} -> ${p['bid_now']:,.0f}" for p in metrics["top_posts"]]
        lines.append("")
    lines += ["## Changes", *(f"- {c.title()} score {w}" for c, w in why.items())] if why else ["## Changes", "- None this week."]
    if claude and tuning.get("extra_tags"):
        lines += [f"- Extra hashtags for {c.title()}: {' '.join(t)}" for c, t in tuning["extra_tags"].items()]
    if not claude:
        lines += ["", "_Claude was not available, so only the score rules ran. Add an Anthropic key or run "
                  "`ant auth login` on this Mac to get a written review and hashtag suggestions._"]
    out = ROOT / "reports" / f"{day}.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    print(f"manager: {len(why)} score change(s); report {out}")
    if now.isoweekday() == 7:
        notify("Weekly report ready in garage-sale-bot/repo/reports.")


if __name__ == "__main__":
    main()
