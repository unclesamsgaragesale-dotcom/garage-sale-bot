# Uncle Sam's Garage Sale bot

Picks interesting federal surplus lots from GSA Auctions each day, makes social posts for
them, and hands those posts to Buffer for publishing.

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
  - `--sample` reads `sample_data/sample_lots.json`, which is not in this repo; a copy is in
    the parent folder. Use `--file`, `--today`, `--count` or `--no-video` for other test runs.
  - Any run writes into `out/<date>/` and the state files. Run tests in a scratch copy so
    you don't overwrite a real day's `manifest.json`.
- `generator.py` also keeps the **link-in-bio page** in `docs/` (`index.html`, `lots.json`,
  `img/`, `more.json`, `img/more/` thumbnails), served by GitHub Pages from `main` /docs at https://unclesamsgaragesale.com (domain at Porkbun;
  root ALIAS and `www` CNAME point to unclesamsgaragesale-dotcom.github.io). Keep `docs/CNAME`, and keep `docs/google25067afd9de7e8cb.html` (Google Search Console
  ownership check for the project Google account; deleting it un-verifies the site). `docs/robots.txt`
  and `docs/sitemap.xml` are static. The page lists recent picks that are still
  open, each with a button to its gsaauctions.gov listing. Lots drop off once they close, or 14
  days after posting. Instagram, TikTok and YouTube Shorts don't make caption links clickable, so
  the captions and images say "link in bio" and the profiles link to this page. Test runs write
  a copy to `out/<date>/site-preview/` instead of `docs/`.
- `publish.py` reads today's manifest and creates Buffer posts (YouTube, Instagram, TikTok)
  through Buffer's GraphQL API (`BUFFER_API_KEY`). Buffer fetches the media from this repo's
  public raw GitHub URLs, so the files must be pushed first. Each post is recorded in
  `state/published.json` so it is not sent twice.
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

## Daily run

`../run-daily.sh` (in the parent folder, outside this repo) is started by launchd every
day at 8:02 AM (`~/Library/LaunchAgents/com.unclesamsgaragesale.daily.plist`). The posts are
built on this Mac because GSA's photo server refuses cloud servers. The script does these steps:

1. reads the GSA key from a local key file
2. runs `git pull --rebase`
3. runs `generator.py`, and on Mondays also `newsletter.py` (then shows a Mac notification)
4. commits `out/`, `state/`, `fonts/` and `docs/`
5. pushes to `main` over SSH with a deploy key

Logs go to `../logs/`.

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
