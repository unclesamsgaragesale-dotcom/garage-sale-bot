"""A permanent record of how every post was made and how it did: state/results.json.

Buffer's results cover the last 30 days and state/tracked.json forgets a lot ten days after it closes, so
without this an experiment's data disappears while it is still running. manager.py calls update() each
morning. It only records: nothing reads this file to make decisions, and it never changes an experiment.

One row per "lot@platform":
  made      day, slot (1 = first of the day), kind, opening, hook, voice, seconds, category. Written once, never changed.
  due       when Buffer was asked to post it
  readings  {"48h": ..., "7d": ..., "last": ...}, each with "hours" since due and the platform's numbers.
            "48h" and "7d" are the first readings at or after that age and never change. "last" is the newest.
A reading taken long after 48 hours says so in "hours"; compare only rows with similar ages. Views are public
numbers and nothing personal is stored (this repo is public).
"""

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
AGES = {"48h": 48, "7d": 168}


def load(path):
    return json.loads(path.read_text()) if path.exists() else {}


def moment(text):
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def manifests(root):
    """{lot tag: (day, slot, kind, folder)} for every day still on disk."""
    found = {}
    for path in sorted((root / "out").glob("*/manifest.json")):
        for slot, m in enumerate(json.loads(path.read_text()), 1):
            found.setdefault(m["lot"], (path.parent.name, slot, m.get("kind", "pick"), m["folder"]))
    return found


def title_of(root, folder):
    path = root / folder / "captions.json"
    return json.loads(path.read_text()).get("youtube_title", "") if path.exists() else ""


def update(root=ROOT, categorize=None):
    """Add new posts and new readings. Returns (rows, new rows, new fixed readings)."""
    state = root / "state"
    out = state / "results.json"
    rows, tracked = load(out), load(state / "tracked.json")
    metrics, published = load(state / "metrics.json"), load(state / "published.json")
    made, added, fixed = manifests(root), 0, 0
    for tag, post in published.items():
        lot, _, service = tag.partition("@")
        if post.get("mode") != "live":                      # private tests are not results
            continue
        if tag not in rows:
            day, slot, kind, folder = made.get(lot, (post["due"][:10], None, None, None))
            t = tracked.get(lot, {})
            title = title_of(root, folder) if folder else ""
            rows[tag] = {"due": post["due"], "made": {
                "day": day, "slot": slot, "kind": kind, "service": service,
                "category": t.get("category") or (categorize(title)[0] if categorize and title else None),
                "opening": t.get("opening"), "hook": t.get("hook"), "voice": t.get("voice"), "seconds": t.get("seconds")}, "readings": {}}
            added += 1
        numbers = metrics.get("posts", {}).get(tag)
        if not numbers or "views" not in numbers or not metrics.get("collected"):
            continue
        hours = (moment(metrics["collected"]) - moment(post["due"])).total_seconds() / 3600
        reading = {"hours": round(hours, 1), **numbers}
        for name, age in AGES.items():
            if hours >= age and name not in rows[tag]["readings"]:
                rows[tag]["readings"][name] = reading
                fixed += 1
        rows[tag]["readings"]["last"] = reading
    temporary = out.with_suffix(".tmp")                     # never leave a half-written file
    temporary.write_text(json.dumps(rows, indent=1, sort_keys=True))
    temporary.replace(out)
    return len(rows), added, fixed


if __name__ == "__main__":
    from generator import categorize as by_title
    print("ledger: {} posts, {} new, {} fixed readings".format(*update(categorize=by_title)))
