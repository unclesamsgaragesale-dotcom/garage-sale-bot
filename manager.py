#!/usr/bin/env python3
"""Daily manager: learns which kinds of lots draw the most interest and tunes the bot.

Runs every morning from run-daily.sh, before the generator. No accounts needed: it reads
  - state/tracked.json   every posted lot, its bid and bidders when posted and since (sold.py)
  - state/feed_stats.json  daily per-category counts and average bidders across the whole feed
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

import json
import re
import statistics
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config.json"
STEP, LIMIT, MIN_POSTS = 2, 15, 3    # runs daily, so small steps: at most 14 points a week
MODEL = "claude-opus-5-5"
TAG_RE = re.compile(r"^#[a-z0-9]{2,30}$")


def load(name, default):
    p = ROOT / "state" / name
    return json.loads(p.read_text()) if p.exists() else default


def gather(now):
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
    return {
        "posts_last_28_days": len(posts),
        "posts_sent_to_platforms_last_7_days": sent,
        "bidder_gain_after_posting": {c: {"posts": len(g), "avg_new_bidders": round(statistics.mean(g), 2)}
                                       for c, g in per_cat.items()},
        "feed_avg_bidders_last_7_days": {c: round(statistics.mean(v), 2) for c, v in market.items()},
        "top_posts": sorted(({"title": t["title"], "category": t["category"], "new_bidders": t["bidders"] - t["start_bidders"],
                              "bid_now": t["bid"], "bid_when_posted": t["start_bid"]} for t in posts),
                            key=lambda x: -x["new_bidders"])[:5],
    }


def rule_bonus(metrics, current):
    """Categories whose posts gain more new bidders than our average move up; weaker ones move
    down. Only our own posts count (at least MIN_POSTS in a category): feed-wide bidder averages
    favour cheap lots, which would push out the aircraft and boats that make the best posts."""
    gains = {c: v["avg_new_bidders"] for c, v in metrics["bidder_gain_after_posting"].items()
             if v["posts"] >= MIN_POSTS}
    if len(gains) < 2:
        return dict(current), {}
    mean = statistics.mean(gains.values())
    new, why = dict(current), {}
    for c, gain in gains.items():
        signal = (gain / mean - 1) if mean else 0
        target = max(-LIMIT, min(LIMIT, round(10 * signal)))
        cur = int(current.get(c, 0))
        moved = max(cur - STEP, min(cur + STEP, target))
        if moved != cur:
            new[c] = moved
            why[c] = f"{cur:+d} -> {moved:+d} (posts gained {gain:.1f} new bidders on average vs {mean:.1f} overall)"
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
        subprocess.run(["osascript", "-e", f'display notification "{text}" with title "Garage sale bot: weekly manager"'],
                       timeout=10, check=False)
    except Exception:
        pass


def main():
    now = datetime.now()
    cfg = json.loads(CONFIG.read_text())
    tuning = cfg.get("tuning", {"category_bonus": {}, "extra_tags": {}})
    metrics = gather(now)
    from generator import CATEGORIES, DEFAULT_CATEGORY
    known = {c[0] for c in CATEGORIES} | {DEFAULT_CATEGORY[0]}
    bonus, why = rule_bonus(metrics, tuning.get("category_bonus", {}))
    bonus = {c: v for c, v in bonus.items() if c in known and v}
    claude = ask_claude(metrics, tuning, why)
    tuning["category_bonus"] = bonus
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
