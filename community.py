#!/usr/bin/env python3
"""Answers comments and collects post results through Buffer. Runs on GitHub Actions
(.github/workflows/community.yml) every two hours, with the BUFFER_API_KEY secret.

COMMENTS (TikTok, Instagram, YouTube). Only the kinds below get an answer, always from the fixed
sentences in this file, in English or Spanish, filled with facts from state/tracked.json:
  guess    "2000", "$2k"            the current bid
  where    "where is it"            the location
  price    "how much"               the current bid and closing day
  how      "how do I bid"           gsaauctions.gov and the how-it-works page
  real     "is this real / a lie"   what the number on screen is
  ship     "do you ship"            GSA doesn't; pickup location
Everything else (complaints, condition questions, chat, anything unclear) is left alone and counted, so
the owner can look in Buffer. In one run, nobody gets the same kind of answer twice on a post. config.json "auto_reply": false
turns answers off.

BUFFER'S ALLOWANCE. The free plan gives 3,000 API calls per 30 days, shared with publishing (about 11 a day).
Checking comments takes 2 calls. Results take several more, so they are collected only every RESULTS_EVERY_HOURS.
state/community.json "calls_last_run" shows what a run used. Keep the total well under 100 a day.

RESULTS. Views, reactions and comments of posts from the last 30 days go to state/metrics.json for
manager.py, with posts that failed to publish.

This repo and its Actions logs are public: never print or save comment text or people's names here.

    python community.py --dry-run     read everything, answer nothing
    python community.py --results     collect results now, however recent the last ones are
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import publish
from publish import Q_ORGS

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state" / "community.json"
METRICS = ROOT / "state" / "metrics.json"
MAX_REPLIES = 20               # per run
MAX_AGE_DAYS = 7               # older comments are left alone
RESULTS_EVERY_HOURS = 11       # about twice a day
MAX_LENGTH = 150               # TikTok's limit for a comment

Q_INBOX = """query($input: EngagementInboxByChannelIdsInput!, $after: String) {
  engagementInboxByChannelIds(first: 50, after: $after, input: $input) {
    edges { node { __typename ... on Comment {
      id text postId parentId isOwnEngagement isHidden isDeleted status publishedAt author { username }
    } } }
    pageInfo { hasNextPage endCursor }
  }
}"""
M_REPLY = """mutation($input: ReplyToEngagementInput!) {
  replyToEngagement(input: $input) {
    __typename
    ... on LimitReachedError { message }
    ... on VoidMutationError { message }
  }
}"""
Q_POSTS = """query($input: PostsInput!, $after: String) {
  posts(first: 50, after: $after, input: $input) {
    edges { node { id status metrics { type value } } }
    pageInfo { hasNextPage endCursor }
  }
}"""

SPANISH = re.compile(r"[¿¡ñáéíóú]|\b(donde|cuanto|cuanta|como|esta|es|el|la|los|precio|presio|tienes|puedo|envio|envian|"
                     r"mentira|mientes|verdad|quiero|comprar|subasta|cuando|por|que)\b", re.I)
AMOUNT = re.compile(r"^[^\w$]*(?:i(?:'d| would)? (?:say|bid|guess|go)\s*|my (?:guess|bid|max)(?: is)?\s*)?\$?\s*"
                    r"(?:\d{1,3}(?:[,.]\d{3})+(?:[.,]\d{1,2})?|\d{2,7}(?:[.,]\d{1,2})?|\d{1,3}(?:\.\d)?\s*k)\s*(?:\$|dollars|bucks|usd|dolares|dólares|pesos)?[^\w]*$", re.I)
KINDS = [
    ("real", re.compile(r"\b(is (this|it) (real|legit|true)|real\?|legit\??$|fake|scam|why (do you )?lie|lying|clickbait|mentira|"
                        r"mientes|mienten|es verdad|es real|estafa|falso)\b", re.I)),
    ("ship", re.compile(r"\b(do (you|they) (ship|deliver)|can (you|they) (ship|deliver)|shipping|delivery|hacen env[ií]os?|env[ií]an|env[ií]o)\b", re.I)),
    ("how", re.compile(r"\b(how (do|can|would|to) (i|you|we|one)?\s*(bid|buy|register|sign|get|purchase)|how to (bid|buy|register)|"
                       r"where (do|can) (i|you|we) (bid|buy|register|sign)|link\??$|c[oó]mo (puedo |se |lo |la )*(compr|ofert|puj|registr)\w*|"
                       r"d[oó]nde (puedo |se |lo |la )*(compr|ofert|puj|registr)\w*)", re.I)),
    ("where", re.compile(r"\b(where (is|are|'?s|at)|where\??$|what (state|city|location)|location\??$|d[oó]nde (la|lo|est[aá]|queda|tienes)\w*|"
                         r"d[oó]nde\??$|qu[eé] estado|ubicaci[oó]n)", re.I)),
    ("price", re.compile(r"\b(how much|price\??$|what'?s (the )?(price|bid)|what is (the )?(price|bid)|current bid|cu[aá]nto\w*|"
                         r"qu[eé] precio|precio\??$|presio\??$)", re.I)),
]
# Questions these fixed answers can't handle honestly, and anything heated.
LEAVE = re.compile(r"\b(deposits?|fees?|tax(es)?|premium|transport\w*|haul\w*|tow(ing)?|dep[oó]sito|comisi[oó]n|tarifas?|impuestos?|flete|grúa|title|titulo|título|run|runs|miles|mileage|hours|engine|motor|rust|condition|work|works|funciona|scammers?|weigh|weighs|weight|police|"
                   r"lawyer|sue|report(ed|ing)?|stolen|robado|fuck\w*|shit\w*|bitch|idiot|puta|mierda|pendejo)\b", re.I)


# Someone upset, or a claim about money, law or safety: never a standard answer.
COMPLAINT = re.compile(r"\b(refund\w*|money back|(over)?charg(e|es|ed|ing)|double[ -]charg\w*|cobr(ar|o|a|an|aron|ado|ados|aste|[oó])|unauthori[sz]ed|without (my )?permission|sin (mi )?permiso|my (card|money|bank)|mi (tarjeta|dinero|banco)|scammed|stole|steal\w*|thie(f|ves)|rip(ped)?[ -]?off|fraud\w*|complain\w*|cheat\w*|liars?|misleading|"
                       r"never (got|received|arrived|came|answered)|illegal|attorney|disgust\w*|terrible|worst|shame|hacked|unsubscribe|"
                       r"reembols\w*|devu[eé]lv\w*|devoluci[oó]n|denunci\w*|roban|robaron|robo|ladr[oó]n\w*|queja\w*|abogad\w*|fraude|estafaron|estafador\w*|"
                       r"mentiros\w*|nunca (lleg|recib|respond|contest)\w*|ilegal|verg[uü]enza)\b", re.I)


def needs_person(text):
    """A question or complaint we didn't answer. Praise, emoji and chat don't need the owner."""
    return bool(re.search(r"[?¿]|\b(who|what|when|where|why|how|can|does|is there|qui[eé]n|qu[eé]|cu[aá]ndo|d[oó]nde|c[oó]mo|puedo)\b", text or "", re.I)
                or LEAVE.search(text or "") or COMPLAINT.search(text or ""))


calls = 0


def gql(*args):
    global calls
    calls += 1
    return publish.gql(*args)


def results_due(now):
    last = load(METRICS, {}).get("collected")
    return not last or now - datetime.fromisoformat(last) >= timedelta(hours=RESULTS_EVERY_HOURS)


def money(n):
    return f"${n:,.0f}"


# "How much" about something other than the lot: the bid would be the wrong answer.
NOT_THE_LOT = re.compile(r"\b(regist\w*|sign(ing)?[ -]?up|accounts?|member\w*|cuentas?|inscri\w*|do you make|you guys|followers|ganan?|advertis\w*|sponsor\w*|promo\w*)\b", re.I)
LINK = re.compile(r"^\W*((where|what)('?s| is| are)?\s+(the |a |your )?|(d[oó]nde|cu[aá]l) (est[aá] |queda |es )?(el |la |su )?)?(link|enlace)\W*(please|pls|por favor)?\W*$", re.I)


def classify(text):
    t = (text or "").strip()
    if not t or len(t) > 140 or LEAVE.search(t) or COMPLAINT.search(t):
        return None
    if AMOUNT.match(t) and not re.fullmatch(r"(19[5-9]\d|200[1-9]|201\d|202\d)", t):    # a bare year isn't a guess
        return "guess"
    if LINK.match(t):
        return "how"
    kinds = [kind for kind, pattern in KINDS if pattern.search(t)]
    if kinds == ["price"] and NOT_THE_LOT.search(t):
        return None
    return kinds[0] if len(kinds) == 1 else None          # two questions in one: a single fixed sentence would dodge one of them


def answer(kind, text, lot, now):
    """The reply, or None when we don't have the facts for it. `now` is Eastern time."""
    es = bool(SPANISH.search(text or ""))
    if kind == "how":
        return ("Regístrate y oferta en gsaauctions.gov. Paso a paso: unclesamsgaragesale.com/como-funciona" if es else
                "You register and bid on gsaauctions.gov. Step by step: unclesamsgaragesale.com/how-it-works")
    if not lot:
        return None
    # what GSA showed last, which can be lower than the highest we saw
    bid, start, place, closes = lot.get("latest_bid", lot.get("bid")) or 0, lot.get("start_bid") or 0, lot.get("place"), lot.get("closes")
    day = datetime.fromisoformat(closes).date() if closes else None
    over = day is not None and day < now.date()
    when_en = "" if not day else (" Bidding closes today." if day == now.date() else f" Bidding closes {day.strftime('%b')} {day.day}.")
    when_es = "" if not day else (" La subasta cierra hoy." if day == now.date() else f" La subasta cierra el {day.day}/{day.month}.")
    if kind == "where":
        if not place:
            return None
        return (f"Está en {place}. Lo vende el gobierno en gsaauctions.gov, no nosotros." if es else
                f"It's in {place}. The government sells it on gsaauctions.gov, not us.")
    if kind == "ship":
        if not place:
            return None
        return (f"GSA no hace envíos. Hay que recogerlo en {place}, o mandar un transportista." if es else
                f"GSA doesn't ship. The buyer picks it up in {place} or sends a hauler.")
    if not bid:
        return None
    if kind == "price":
        if over:
            return (f"Ya cerró. Las ofertas llegaron al menos a {money(bid)}." if es else
                    f"Bidding has closed. It reached at least {money(bid)}.")
        return (f"Iba en {money(bid)} en nuestra última revisión.{when_es}" if es else
                f"It was at {money(bid)} when we last checked.{when_en}")
    if kind == "guess":
        if over:
            return (f"¡Gracias por participar! Las ofertas llegaron al menos a {money(bid)}." if es else
                    f"Thanks for guessing! Bidding reached at least {money(bid)}.")
        return (f"¡Gracias por participar! Iba en {money(bid)} en nuestra última revisión.{when_es}" if es else
                f"Thanks for guessing! It was at {money(bid)} when we last checked.{when_en}")
    if kind == "real":
        first = start or bid
        return (f"Es real: {money(first)} era la oferta actual cuando publicamos. Sube hasta el cierre. Está en gsaauctions.gov." if es else
                f"It's real: {money(first)} was the current bid when we posted. It can go up until closing. See gsaauctions.gov.")
    return None


def pages(key, query, field, variables):
    after, out = None, []
    for _ in range(10):
        data = gql(key, query, {**variables, "after": after})[field]
        out += [edge["node"] for edge in data.get("edges") or []]
        if not data["pageInfo"]["hasNextPage"]:
            break
        after = data["pageInfo"]["endCursor"]
    return out


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def save(state, dry):
    if not dry:
        STATE.write_text(json.dumps(state, indent=2, sort_keys=True))


def answer_comments(key, org, channels, lots_by_post, cfg, dry):
    state = load(STATE, {"answered": {}, "waiting": 0})
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=MAX_AGE_DAYS)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    variables = {"input": {"organizationId": org, "engagementType": "comment",
                           "filters": {"status": "unreplied"}}}
    comments = pages(key, Q_INBOX, "engagementInboxByChannelIds", variables)
    tracked = load(ROOT / "state" / "tracked.json", {})
    kinds, waiting, sent, seen = {}, 0, 0, set()
    for c in comments:
        if (c.get("__typename") != "Comment" or c["isOwnEngagement"] or c["isHidden"] or c["isDeleted"]
                or (c.get("publishedAt") or "") < since or c["id"] in state["answered"] or c["id"] in state.get("repeats", {})):
            continue
        lot = tracked.get(re.sub(r"-closed$", "", lots_by_post.get(c["postId"], "")))
        kind = classify(c["text"])
        reply = answer(kind, c["text"], lot, now.astimezone(ZoneInfo("America/New_York"))) if kind else None
        if not reply or len(reply) > MAX_LENGTH:
            waiting += needs_person(c["text"])
            continue
        who = (c.get("author") or {}).get("username")
        asked = (c["postId"], who, kind)     # in memory only, never saved
        if who and asked in seen:            # without a name, two people could look like one
            state.setdefault("repeats", {})[c["id"]] = now.strftime("%Y-%m-%d")     # leave it for good
            continue
        if sent >= MAX_REPLIES:
            continue
        seen.add(asked)
        kinds[kind] = kinds.get(kind, 0) + 1
        if dry or not cfg.get("auto_reply", False):
            continue
        res = gql(key, M_REPLY, {"input": {"engagementId": c["id"], "engagementType": "comment", "text": reply}})["replyToEngagement"]
        if res["__typename"] != "ReplyToEngagementSuccess":
            print(f"reply not accepted: {res.get('message', res['__typename'])[:160]}")
            kinds[kind] -= 1
            break
        state["answered"][c["id"]] = {"kind": kind, "on": now.strftime("%Y-%m-%d")}
        save(state, dry)                     # at once, so a crash later can't answer it twice
        sent += 1
    state.pop("answered_in_buffer", None)
    old = (now - timedelta(days=60)).strftime("%Y-%m-%d")
    state["answered"] = {k: v for k, v in state["answered"].items() if v["on"] >= old}
    state["repeats"] = {k: v for k, v in state.get("repeats", {}).items() if v >= old}
    state["waiting"] = waiting
    state["calls_last_run"] = calls
    print(f"comments: {len(comments)} open, {sent} answered {kinds}, {waiting} left for the owner"
          + (" (nothing sent: dry run or auto_reply off)" if dry or not cfg.get("auto_reply", False) else ""))
    save(state, dry)


def collect_results(key, org, tags_by_post, dry=False):
    since = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    status = ["sent", "error"]
    posts = pages(key, Q_POSTS, "posts", {"input": {"organizationId": org, "filter": {"status": status, "dueAt": {"start": since}}}})
    if not posts:                             # Buffer's date filters are fussy; fall back to everything
        posts = pages(key, Q_POSTS, "posts", {"input": {"organizationId": org, "filter": {"status": status}}})
    counts = {"returned": len(posts), "matched": sum(p["id"] in tags_by_post for p in posts)}
    keep = {"views", "reactions", "comments", "shares", "saves", "reach", "follows", "averageTimeWatched"}
    results, failed = {}, []
    for p in posts:
        tag = tags_by_post.get(p["id"])
        if not tag:
            continue
        if p["status"] == "error":
            failed.append(tag)
        else:
            results[tag] = {m["type"]: m["value"] for m in p.get("metrics") or [] if m["type"] in keep}
    if not dry:
        METRICS.write_text(json.dumps({"posts": results, "failed": sorted(failed), "counts": counts,
                                       "collected": datetime.now(timezone.utc).isoformat(timespec="seconds")}, indent=1, sort_keys=True))
    print(f"results: {len(results)} posts, {sum('views' in r for r in results.values())} with views, {len(failed)} failed")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--results", action="store_true")
    args = ap.parse_args()
    key = os.environ.get("BUFFER_API_KEY")
    if not key:
        sys.exit("BUFFER_API_KEY is required")
    cfg = json.loads((ROOT / "config.json").read_text())
    published = load(ROOT / "state" / "published.json", {})
    tags_by_post = {v["buffer_post"]: tag for tag, v in published.items() if v.get("buffer_post")}
    lots_by_post = {post: tag.split("@")[0] for post, tag in tags_by_post.items()}
    org = gql(key, Q_ORGS)["account"]["organizations"][0]["id"]
    problems = []
    jobs = [("results", lambda: collect_results(key, org, tags_by_post, args.dry_run))] if args.results or results_due(datetime.now(timezone.utc)) else []
    for name, job in (*jobs,
                      ("comments", lambda: answer_comments(key, org, None, lots_by_post, cfg, args.dry_run))):
        try:
            job()
        except Exception as err:                # one half failing must not stop the other
            problems.append(name)
            print(f"{name} failed: {type(err).__name__}: {str(err)[:400]}")
    print(f"Buffer calls used: {calls}")
    if problems:
        sys.exit("failed: " + ", ".join(problems))


if __name__ == "__main__":
    main()
