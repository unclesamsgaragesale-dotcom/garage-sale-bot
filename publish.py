#!/usr/bin/env python3
"""
Send today's generated posts to Buffer, which publishes them to the connected
channels (YouTube, Instagram, TikTok).

Modes (PUBLISH_MODE env, else "publish_mode" in config.json, else "off"):
  off   do nothing
  test  one post, YouTube only, uploaded as PRIVATE so only the owner sees it
  live  every post of the day to every connected channel, spaced through the day

Media is fetched by Buffer from this repository's public raw file addresses,
so this must run after the day's files have been pushed.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
API = "https://api.buffer.com"
STATE = ROOT / "state" / "published.json"
SPACING_HOURS = [0.25, 5, 10]          # when each of the day's posts goes out, after the run

Q_ORGS = "query { account { organizations { id } } }"
Q_CHANNELS = """query($org: OrganizationId!) {
  channels(input: {organizationId: $org}) { id name service }
}"""
M_CREATE = """mutation($input: CreatePostInput!) {
  createPost(input: $input) {
    ... on PostActionSuccess { post { id status dueAt } }
    ... on MutationError { message }
  }
}"""


def gql(key, query, variables=None):
    r = requests.post(API, json={"query": query, "variables": variables or {}},
                      headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                      timeout=60)
    try:
        body = r.json()
    except ValueError:
        sys.exit(f"Buffer returned HTTP {r.status_code}: {r.text[:300]}")
    if body.get("errors"):
        raise RuntimeError(json.dumps(body["errors"])[:600])
    return body["data"]


def build_input(channel, post, caps, base, due, mode, ig_reel=True):
    service = channel["service"].lower()
    inp = {"channelId": channel["id"], "schedulingType": "automatic", "mode": "customScheduled",
           "dueAt": due.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "needsApproval": False}
    video = {"video": {"url": f"{base}/{post['folder']}/short.mp4"}}
    image = {"image": {"url": f"{base}/{post['folder']}/portrait.png"}}
    if service == "youtube":
        inp.update(text=caps["youtube"], assets=[video], metadata={"youtube": {
            "title": caps["youtube_title"], "categoryId": "22", "madeForKids": False,
            "privacy": "private" if mode == "test" else "public",
            "notifySubscribers": mode != "test"}})
    elif service == "instagram" and ig_reel and post.get("video"):
        # Reels reach far more people than photo posts. If Buffer refuses, main() retries as a photo.
        inp.update(text=caps["instagram"], assets=[video],
                   metadata={"instagram": {"type": "reel", "shouldShareToFeed": True}})
    elif service == "instagram":
        inp.update(text=caps["instagram"], assets=[image],
                   metadata={"instagram": {"type": "post", "shouldShareToFeed": True}})
    elif service == "tiktok":
        inp.update(text=caps["tiktok"], assets=[video],
                   metadata={"tiktok": {"title": caps["tiktok_title"]}})
    else:
        return None
    return inp


def main():
    cfg = json.loads((ROOT / "config.json").read_text())
    mode = (os.environ.get("PUBLISH_MODE") or cfg.get("publish_mode") or "off").strip().lower()
    if mode not in ("test", "live"):
        print(f"publish mode is '{mode}': nothing sent")
        return
    key = os.environ.get("BUFFER_API_KEY")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not key or not repo:
        sys.exit("BUFFER_API_KEY and GITHUB_REPOSITORY are required")
    base = f"https://raw.githubusercontent.com/{repo}/main"

    day = datetime.now().strftime("%Y-%m-%d")
    manifest_file = ROOT / "out" / day / "manifest.json"
    if not manifest_file.exists():
        print("no posts generated today: nothing sent")
        return
    posts = json.loads(manifest_file.read_text())
    done = json.loads(STATE.read_text()) if STATE.exists() else {}

    org = gql(key, Q_ORGS)["account"]["organizations"][0]["id"]
    channels = gql(key, Q_CHANNELS, {"org": org})["channels"]
    print("channels:", ", ".join(f"{c['service']}:{c['name']}" for c in channels))
    if mode == "test":
        channels = [c for c in channels if c["service"].lower() == "youtube"]
        posts = posts[:1]

    now = datetime.now(timezone.utc)
    spacing = cfg.get("spacing_hours") or SPACING_HOURS
    # YouTube refuses more than 3 uploads in any 24 hours on this channel, so it gets
    # only the day's top picks (default 1); Instagram and TikTok get every post.
    youtube_per_day = int(cfg.get("youtube_posts_per_day", 1))
    failures = 0
    for n, post in enumerate(posts):
        if not post.get("video"):
            print(f"skip {post['lot']}: no video file")
            continue
        caps = json.loads((ROOT / post["folder"] / "captions.json").read_text())
        due = now + timedelta(hours=spacing[min(n, len(spacing) - 1)])
        for ch in channels:
            tag = f"{post['lot']}@{ch['service'].lower()}"
            if tag in done:
                continue
            if ch["service"].lower() == "youtube" and n >= youtube_per_day:
                continue
            inp = build_input(ch, post, caps, base, due, mode)
            if inp is None:
                continue
            try:
                res = gql(key, M_CREATE, {"input": inp})["createPost"]
            except RuntimeError as e:
                res = {"message": str(e)}
            if not res.get("post") and ch["service"].lower() == "instagram" and inp["metadata"]["instagram"]["type"] == "reel":
                print(f"reel refused for {tag} ({res.get('message', res)}); posting the image instead")
                inp = build_input(ch, post, caps, base, due, mode, ig_reel=False)
                try:
                    res = gql(key, M_CREATE, {"input": inp})["createPost"]
                except RuntimeError as e:
                    res = {"message": str(e)}
            if res.get("post"):
                done[tag] = {"buffer_post": res["post"]["id"], "due": inp["dueAt"], "mode": mode}
                print(f"queued {tag} for {inp['dueAt']}  (Buffer post {res['post']['id']})")
            else:
                failures += 1
                print(f"FAILED {tag}: {res.get('message', res)}")

    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(done, indent=2, sort_keys=True))
    if failures:
        sys.exit(f"{failures} post(s) were not accepted by Buffer")


if __name__ == "__main__":
    main()
