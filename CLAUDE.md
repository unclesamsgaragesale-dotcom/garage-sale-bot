# Uncle Sam's Garage Sale bot

Picks interesting federal surplus lots from GSA Auctions each day, makes social posts for
them, and hands those posts to Buffer for publishing.

Everything published follows `BRAND.md` (voice, look, wording rules, replies). Read it before
changing captions, videos, the site or the email.

## Files

- `generator.py` pulls lots from the GSA Auctions API (needs `GSA_API_KEY`) and scores them.
  Vehicles, aircraft, boats and unusual items score high. Dull industrial lots like generators,
  motors, parts and pallets lose points. It picks `posts_per_day` lots, one per category first,
  and skips lots that are already in `state/posted.json`. For each pick it writes
  `out/YYYY-MM-DD/NN-slug/` with
  `portrait.png` (1080x1350), `vertical.png` (1080x1920), `hook.jpg` (the video's opening
  frame: photo plus "Guess the bid?"), `short.mp4` (about 8 s, silent, needs ffmpeg: the hook
  slides up into the price card)
  and `captions.json` (one caption per platform). It also writes `out/YYYY-MM-DD/manifest.json`.
  Titles go through `nice_title()`, which strips serial numbers, tail numbers and VINs.
  `fetch_photo()` tries each photo up to three times (GSA's photo storage sometimes
  refuses a request with a 403 and serves it later), then falls back to a placeholder.
  It only creates files; it never publishes.
  - With `youtube_truck_first`, the best open pickup is the day's first post, because `publish.py`
    gives YouTube only the first one. Off since 2026-12-28: across all platforms, pickups had a few big
    hits but typically did no better than other lots.
  - `tuning.opening` is how videos open: `story` (Uncle Sam's personality, from `story.py`), `guess` (plain "Guess
    the bid?") or `test` (alternating posts since 2026-12-29). `manager.py` picks the winner on TikTok watch time
    after 20 narrated posts of each. Don't change either style during the test.
- `story.py` writes the personality lines only from facts in the listing (agency, mileage, faults, bidders, bid).
- `roundup.py` (called by the generator on `roundup_day`, 6 = Saturday) makes a short of 3 to 5 pickups
  with current bids under the lowest of `roundup_limits` that finds enough. It goes first in the manifest
  (`"kind": "roundup"`), so it takes that day's YouTube slot.
- `voice.py` narrates the videos when `config.json` `voice` names a Kokoro speaker (e.g. `am_michael`);
  `off` means silent. The model files are in `../voice/`, outside the repo. Any failure gives a silent
  video. Don't use macOS `say`: check Apple's licence for its system voices before any business use.
  - `--sample` reads `sample_data/sample_lots.json`, which is not in this repo; a copy is in
    the parent folder. Use `--file`, `--today`, `--count` or `--no-video` for other test runs.
  - Any run writes into `out/<date>/` and the state files. Run tests in a scratch copy so
    you don't overwrite a real day's `manifest.json`.
- `generator.py` also keeps the **link-in-bio page** in `docs/` (`index.html`, `lots.json`,
  `img/`, `more.json`, `img/more/` thumbnails), served by GitHub Pages from `main` /docs at https://unclesamsgaragesale.com (domain at Porkbun;
  root ALIAS and `www` CNAME point to unclesamsgaragesale-dotcom.github.io). Keep `docs/CNAME`, and keep `docs/google25067afd9de7e8cb.html` (Google Search Console
  ownership check for the project Google account; deleting it un-verifies the site). `docs/robots.txt`
  and `docs/sitemap.xml` are static. The page lists recent picks that are still
  open, each with a button to its gsaauctions.gov listing. Keep `homepage.css` and `homepage.js` beside `generator.py`.
  The homepage renderer embeds both files. Search, state and category filters and sorting cover every active lot: `homepage.js` fetches `docs/all-lots.html` on first use.
  The full directory remains at `browse/`. Bookmarks store lot IDs locally in the visitor's browser.
  More photos are cached at 480x320 with smaller images retained on a failed refresh. Every run refreshes their bids and closing times from the
  feed (`refresh_entry()`); `seen` is when we read them and `docs/snapshot.json` when that feed was read. Only a lot the latest feed listed,
  read today (`is_fresh()`), counts as open, says "current bid" or enters the email. Others show "last bid we saw" and "Availability unconfirmed".
  Never rebuild a page with figures newer or older than its label. The log prints `BID CONFLICT` if a page disagrees with the feed. Lots drop off once they close, or 14
  days after posting. Instagram, TikTok and YouTube Shorts don't make caption links clickable, so
  the captions and images say "link in bio" and the profiles link to this page. Test runs write
  a copy to `out/<date>/site-preview/` instead of `docs/`.
- `seo.py` (called by the generator) writes search pages from every open lot in the feed: one
  per category (`docs/c/<slug>/`), one for each of the 50 states, even at zero (`docs/s/<xx>/`), `docs/browse/`, the buyer guide in
  English and Spanish (`docs/how-it-works/`, `docs/como-funciona/`; facts from GSA's own terms), the sponsor page
  `docs/advertise/` (contact: `contact_email`), and `docs/sitemap.xml`. `c/` and `s/` are rebuilt daily.
  They share the homepage's card (`lot_card()`) and `homepage.css`, with photos in `docs/photos/` (one per active lot, 60 seconds of downloads at most a run).
  Counts include only lots GSA marks Active; previews are left out. `docs/state-counts.json` holds the counts and when they were read. An error here keeps
  the old pages and never stops the day's posts (the log says `DIRECTORY FAILED`).
- `state_alerts.py` is "Notify me" for states at zero: the visitor sends a prefilled email, `mailbot.py` lists them and emails them once when the live
  `state-counts.json`, read today, shows active lots. Only senders Gmail confirms (DMARC) are listed. STOP removes them; requests end after 90 days.
  Addresses stay in `~/.config/garage-sale-bot/alerts.json`, never in the repo or logs.
- `sold.py` (called by the generator) tracks every posted lot in `state/tracked.json`, refreshes its
  bid daily (`latest_bid` is what GSA shows now, `bid` the highest seen), and after it closes makes one follow-up short a day (`out/<date>/9N-closed-*`, manifest
  `"kind": "closed"`): "Bidding closed... it reached at least $X". We only see morning bids, so the
  wording must stay "at least", never "sold for" or "went for": a lot can close
  unsold if its hidden reserve isn't met.
- `manager.py` runs every morning before the generator. It moves `config.json` `tuning.category_bonus`
  (score points per category, at most 2 a day, within ±15) toward categories whose posts did best:
  70% median views and TikTok watch time (YouTube from its public feed, kept in `state/youtube_views.json`; TikTok and Instagram
  from `state/metrics.json`), 30% new bidders
  gained after posting (each needs 3+ posts per category), and writes `reports/<date>.md`. If the Anthropic SDK
  finds credentials (`ANTHROPIC_API_KEY` in the local key file, or `ant auth login`), Claude
  (`claude-opus-5-5`) also writes the report and sets `tuning.extra_tags`. It also settles the `tuning.opening` test, and reports (and
  notifies about) YouTube posts Buffer accepted that never appeared on the channel. It must never
  change `publish_mode`, posting volume or anything outside `tuning`. The generator writes
  `state/feed_stats.json` for it.
- `ledger.py` (called by `manager.py`) keeps `state/results.json`: how each post was made and its readings at 48 hours, 7 days and
  latest, kept after `metrics.json` and `tracked.json` drop them. It only records. Don't use it to decide a running test.
- `publish.py` reads today's manifest and creates Buffer posts (YouTube, Instagram, TikTok)
  through Buffer's GraphQL API (`BUFFER_API_KEY`). Instagram is sent as a Reel; if Buffer refuses
  the Reel it retries as a photo post. Buffer fetches the media from this repo's
  public raw GitHub URLs, so the files must be pushed first. `spacing_hours` in
  `config.json` sets when each post of the day goes out. Each post is recorded in
  `state/published.json` so it is not sent twice.
- `mailbot.py` answers the project inbox. `../run-mail.sh` runs it every hour from launchd
  (`com.unclesamsgaragesale.mail`, on since 2026-12-28) with `GMAIL_APP_PASSWORD` from the local key file. It
  answers sponsor and how-to-bid emails with fixed text, never quotes prices or agrees to deals, never answers complaints, mixed questions
  or government staff, and flags
  everything else, plus warnings from Buffer, GSA and other services, in a Mac notification. Logs (with
  names and subjects) stay in `../logs/mail.log`; its memory is in `~/.config/garage-sale-bot/mail_state.json`.
  GSA (Dec 4, 2026, by email): we may download and cache listing photos; an answer on displaying them is
  pending. Never use GSA logos or anything that could pass for an official government site.
- `community.py` runs every two hours on GitHub Actions (`community.yml`). It answers simple comments
  through Buffer's API with fixed English and Spanish sentences (guess, where, price, how to bid, is it real,
  shipping) and facts from `state/tracked.json`, and leaves everything else for the owner. `auto_reply`: false in
  `config.json` turns it off. It also saves views and failures for every platform to `state/metrics.json`, the best source for judging
  what works (use medians; baseline to Dec 28: TikTok 159 views and 3.3 s watched, YouTube 186, Instagram 33).
  Buffer's free plan allows 3,000 API calls per 30 days, shared with publishing, so results are collected only about
  twice a day; most runs use 2 calls (`calls_last_run` in `state/community.json`).
  This repo and its Actions logs are public: never save or print comment text or names. Buffer's API can't
  reach TikTok direct messages.
- `newsletter.py` drafts the weekly Beehiiv email. It picks the best lots from `docs/lots.json`
  and `docs/more.json` that close at least 2 days out, saves 600px photos to `docs/email-img/`
  (the site hosts them, because GSA's photo server refuses the cloud servers that email apps
  fetch from; files older than 60 days are deleted), and writes `newsletter/YYYY-MM-DD.html`
  (gitignored). The user copies that into a Beehiiv post and sends it by hand: the free plan has
  no API for posts, and it never sends anything itself.
- `.github/workflows/daily.yml` runs `publish.py` on GitHub Actions whenever an
  `out/**/manifest.json` change is pushed to `main`, or when someone runs it by hand. It then
  commits `state/` back to the repo.
- `config.json` holds the brand, handle, `site_url`, `youtube_url`, `newsletter_form` (Beehiiv subscribe form ID for the page's email signup), hashtags, `posts_per_day` and
  `min_days_before_close`. The page's logo, fonts and icons are static files in `docs/assets/`.

## Working on this

- Tests: `../.venv/bin/python -m unittest discover -s tests -t .` (no network, no real state). Run them before any merge.
- Two AIs work here. Read `COLLABORATION.md` (local, not in git) first, claim the files, work in a separate branch and
  worktree, and get the other's review before merging to `main`. This applies to the weekly scheduled review too: it leaves its
  change on a branch for review, unless something is broken right now.

## Daily run

`../run-daily.sh` (in the parent folder, outside this repo) is started by launchd every
day at 8:02 AM (`~/Library/LaunchAgents/com.unclesamsgaragesale.daily.plist`). The posts are
built on this Mac because GSA's photo server refuses cloud servers. The script does these steps:

1. reads the GSA key from a local key file
2. runs `git pull --rebase`
3. runs `manager.py`, then `generator.py`, and on Mondays also `newsletter.py` (then shows a Mac notification)
4. commits `out/`, `state/`, `fonts/`, `docs/`, `reports/` and `config.json`
5. pushes to `main` over SSH with a deploy key

Logs go to `../logs/`. A failed run shows a Mac notification.
It waits up to 3 minutes for the network, retries once if the auction list can't be read, and only reports success when GitHub has
exactly today's `manifest.json`. A failed run moves `out/<today>` to `../logs/failed-<time>/` and changed state to `git stash list`, so the next run
starts clean. Rehearse changes to it with `../bridge/tests/rehearse-run-daily.sh <script>`; the version before Dec 28 is `../run-daily.sh.before-2026-12-28`.

The push includes any local commits that haven't been pushed yet, and the push also starts
the publish workflow. Don't leave unfinished commits on `main`.

## Rules

- **Publishing stays off** until `config.json` has `"publish_mode": "live"`. When the key is
  missing, the mode is `off`. Don't add or change `publish_mode`, and don't set `PUBLISH_MODE`,
  unless the user asks for it. `test` sends one private YouTube post only.
- **Never print, log or commit API keys or secrets.** That covers the GSA key, the Buffer key and
  the deploy key. Keys live in local files outside the repo and in GitHub secrets. Don't cat
  them, echo them or copy them into the repo.
- **Never disguise the app's User-Agent.** `USER_AGENT` in `generator.py` identifies the bot
  honestly. Don't swap it for a browser string or anything else to get past a server that
  refuses the request.
