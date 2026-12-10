"""
src/ig_inspire.py — 🔭 what's working for OTHER photographers/creators (inspiration).

• Peers: accounts you pick (Business/Creator). Business Discovery gives their last ~30 posts with
  likes/comments/format/caption/time. A post that does far better than that account's own median
  is an "outlier" — the thing that worked for them. Outliers across all peers → patterns.
• Hashtag top posts: Meta's current top posts for niche tags (thumbnails + likes), as a mood board.
Public numbers only (views/reach of other accounts aren't available). Cached in history/ig_peers.json.
"""

import re
import statistics as stats
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from src.fsutil import atomic_write_json, load_json
from src.ig_discover import _get, _tok
from src.ig_performance import _hook

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "history" / "ig_peers.json"
MEDIA = "caption,like_count,comments_count,media_product_type,media_type,timestamp,permalink,media_url,thumbnail_url"


def _db() -> dict:
    return load_json(STORE, {"peers": [], "analysis": {}, "tags": {}})


def peers() -> list[str]:
    return _db()["peers"]


def set_peers(names: list[str]) -> None:
    db = _db()
    db["peers"] = list(dict.fromkeys(n.lstrip("@").strip().lower() for n in names if n.strip()))
    atomic_write_json(STORE, db)


def _fmt(m):
    return "Reel" if m.get("media_product_type") == "REELS" else \
        {"CAROUSEL_ALBUM": "Carousel", "VIDEO": "Video"}.get(m.get("media_type"), "Photo")


def peer(username: str) -> dict | None:
    _, _, uid = _tok()
    f = (f"business_discovery.username({username}){{username,name,followers_count,media_count,"
         f"media.limit(30){{{MEDIA}}}}}")
    try:
        p = _get(uid, fields=f)["business_discovery"]
    except Exception as e:
        return {"username": username, "error": str(e)[:160]}
    fol = max(1, p.get("followers_count") or 1)
    posts = []
    for m in p.get("media", {}).get("data", []):
        eng = (m.get("like_count") or 0) + 3 * (m.get("comments_count") or 0)   # comments count more
        cap = m.get("caption") or ""
        ts = datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00")).astimezone()
        posts.append({"user": p["username"], "followers": fol, "format": _fmt(m), "hook": _hook(cap),
                      "first_line": cap.strip().split("\n")[0][:100], "caption_len": len(cap),
                      "hashtags": len(re.findall(r"#\w+", cap)), "mentions": len(re.findall(r"@[\w.]+", cap)),
                      "likes": m.get("like_count"), "comments": m.get("comments_count"),
                      "er": round(100 * eng / fol, 2), "date": ts.strftime("%Y-%m-%d"), "weekday": ts.strftime("%a"),
                      "hour": ts.hour, "permalink": m.get("permalink", ""),
                      "thumb": m.get("thumbnail_url") or m.get("media_url") or ""})
    med = stats.median([x["er"] for x in posts]) if posts else 0
    for x in posts:
        x["x_median"] = round(x["er"] / med, 1) if med else 0
    days = (datetime.fromisoformat(posts[0]["date"]) - datetime.fromisoformat(posts[-1]["date"])).days if len(posts) > 1 else 0
    return {"username": p["username"], "name": p.get("name", ""), "followers": fol, "posts": posts,
            "median_er": round(med, 2), "per_week": round(7 * len(posts) / max(1, days), 1),
            "mix": {f: sum(1 for x in posts if x["format"] == f) for f in ("Reel", "Carousel", "Photo")}}


def analyse(cb=None) -> dict:
    db = _db()
    with ThreadPoolExecutor(5) as ex:
        res = list(ex.map(peer, db["peers"]))
    ok = [r for r in res if r and "posts" in r]
    allp = [x for r in ok for x in r["posts"]]
    out = {"updated": time.strftime("%Y-%m-%d %H:%M"), "accounts": [{k: r.get(k) for k in
           ("username", "name", "followers", "median_er", "per_week", "mix", "error")} for r in res if r],
           "outliers": sorted([x for x in allp if x["x_median"] >= 1.8], key=lambda x: -x["x_median"])[:40],
           "patterns": _patterns(allp)}
    db["analysis"] = out
    atomic_write_json(STORE, db)
    return out


def _lift(posts, key) -> list[tuple[str, float, int]]:
    """Median 'times that account's median' per group — fair across big & small accounts."""
    g = {}
    for x in posts:
        g.setdefault(x[key], []).append(x["x_median"])
    return sorted(((k, round(stats.median(v), 2), len(v)) for k, v in g.items() if len(v) >= 3), key=lambda t: -t[1])


def _patterns(posts: list[dict]) -> dict:
    if not posts:
        return {}
    for x in posts:
        x["cap_band"] = "short (<120)" if x["caption_len"] < 120 else "medium" if x["caption_len"] < 500 else "long (500+)"
        x["tag_band"] = "0–5" if x["hashtags"] <= 5 else "6–12" if x["hashtags"] <= 12 else "13+"
        x["people"] = "tags/credits people" if x["mentions"] else "no mentions"
    p = {k: _lift(posts, f) for k, f in (("format", "format"), ("hook", "hook"), ("caption", "cap_band"),
                                         ("hashtags", "tag_band"), ("people", "people"), ("weekday", "weekday"))}
    notes = []
    for k, label in (("format", "Format"), ("hook", "Caption opening"), ("caption", "Caption length"),
                     ("hashtags", "Hashtags"), ("people", "Crediting people"), ("weekday", "Day")):
        if len(p[k]) >= 2 and p[k][0][1] >= 1.15 * p[k][-1][1]:
            notes.append(f"**{label}:** *{p[k][0][0]}* performs {p[k][0][1]:.1f}× the account's usual vs "
                         f"*{p[k][-1][0]}* at {p[k][-1][1]:.1f}× ({p[k][0][2]} vs {p[k][-1][2]} posts).")
    p["notes"] = notes
    words = {}
    for x in sorted(posts, key=lambda x: -x["x_median"])[:max(5, len(posts) // 5)]:
        for w in re.findall(r"[a-z]{4,}", x["first_line"].lower()):
            words[w] = words.get(w, 0) + 1
    p["hook_words"] = [w for w, c in sorted(words.items(), key=lambda t: -t[1])
                       if c >= 2 and w not in {"more", "images", "explore", "with", "this", "that", "from", "your"}][:15]
    return p


def hashtag_top(tag: str) -> list[dict]:
    _, _, uid = _tok()
    hid = _get("ig_hashtag_search", user_id=uid, q=tag.lstrip("#"))["data"][0]["id"]
    d = _get(f"{hid}/top_media", user_id=uid, limit=30,
             fields="caption,like_count,comments_count,media_type,permalink,media_url,timestamp")
    out = [{"tag": tag, "likes": m.get("like_count"), "comments": m.get("comments_count"),
            "format": {"CAROUSEL_ALBUM": "Carousel", "VIDEO": "Reel/Video"}.get(m.get("media_type"), "Photo"),
            "first_line": (m.get("caption") or "").strip().split("\n")[0][:100],
            "permalink": m.get("permalink", ""), "thumb": m.get("media_url", "")} for m in d.get("data", [])]
    db = _db()
    db["tags"][tag] = {"updated": time.strftime("%Y-%m-%d %H:%M"), "posts": out}
    atomic_write_json(STORE, db)
    return out


def analysis() -> dict:
    return _db().get("analysis", {})


def tag_boards() -> dict:
    return _db().get("tags", {})


def _cell(x) -> str:
    return str(x if x not in (None, "") else "—").replace("|", "/").replace("\n", " ")


def export_md() -> Path:
    """One markdown brief (no secrets) to upload to Claude for content strategy."""
    from src import ig_performance as perf
    a, boards, me = analysis(), tag_boards(), perf.load()
    L = [f"# Content strategy brief · @capture.adatta · exported {time.strftime('%Y-%m-%d %H:%M')}", "",
         "## Ask", "You are my Instagram content strategist. I'm a Fujifilm portrait & street photographer in "
         "Bengaluru (edits in Capture One). Using the data below:",
         "1. Tell me what works for comparable creators that I'm NOT doing (formats, hooks, caption style, "
         "series, cadence, collabs).",
         "2. Compare with my own results and name my 3 biggest gaps.",
         "3. Give me a 4-week content plan (format, idea, hook line, caption opening, day/time) I can shoot "
         "from my existing style.",
         "4. Write 10 hook lines and 5 reel concepts adapted from the breakout posts (inspired, not copied).",
         "Numbers: 'x usual' = that post's engagement ÷ the account's own median (fair across account sizes). "
         "eng % = (likes + 3×comments) ÷ followers. Other accounts' views/reach aren't public.", ""]
    s = (me.get("summary") or {})
    if me.get("rows"):
        L += ["## My account (insights)", f"Updated {me.get('updated')} · {len(me['rows'])} posts · median reach "
              f"{s.get('median_reach')}", ""]
        for k, lbl in (("by_format", "format"), ("by_hook", "caption opening"), ("by_slot", "time"),
                       ("by_weekday", "weekday"), ("by_tags", "hashtags")):
            if s.get(k):
                L.append(f"- Median reach by {lbl}: " + "; ".join(f"{g} {v} ({n})" for g, v, n in s[k]))
        L += ["", "| date | format | opening | views | reach | likes | comments | saves | shares | eng % |",
              "|---|---|---|---|---|---|---|---|---|---|"]
        for r in me["rows"][:40]:
            L.append("| " + " | ".join(_cell(r.get(c)) for c in ("date", "format", "first_line", "views", "reach",
                                                                  "likes", "comments", "saves", "shares", "er")) + " |")
        L.append("")
    if a.get("accounts"):
        L += ["## Comparable creators", f"Analysed {a.get('updated')}", "",
              "| account | followers | posts/week | usual eng % | reels | carousels | photos |",
              "|---|---|---|---|---|---|---|"]
        for x in a["accounts"]:
            if not x.get("error"):
                m = x.get("mix") or {}
                L.append(f"| @{x['username']} | {x['followers']} | {x['per_week']} | {x['median_er']} | "
                         f"{m.get('Reel', 0)} | {m.get('Carousel', 0)} | {m.get('Photo', 0)} |")
        p = a.get("patterns", {})
        if p.get("notes"):
            L += ["", "### Patterns across their posts"] + [f"- {n.replace('*', '')}" for n in p["notes"]]
        for k, lbl in (("format", "format"), ("hook", "caption opening"), ("caption", "caption length"),
                       ("hashtags", "hashtags"), ("people", "crediting people"), ("weekday", "weekday")):
            if p.get(k):
                L.append(f"- Lift by {lbl}: " + "; ".join(f"{g} {v}× ({n})" for g, v, n in p[k]))
        if p.get("hook_words"):
            L.append("- Frequent words in breakout openings: " + ", ".join(p["hook_words"]))
        L += ["", "### Breakout posts (≥1.8× the account's usual)", "",
              "| account | format | date | day | x usual | eng % | likes | comments | caption chars | hashtags | opening | link |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for x in a.get("outliers", []):
            L.append("| " + " | ".join(_cell(v) for v in ("@" + x["user"], x["format"], x["date"], x["weekday"],
                     x["x_median"], x["er"], x["likes"], x["comments"], x["caption_len"], x["hashtags"],
                     x["first_line"], x["permalink"])) + " |")
        L.append("")
    for t, b in boards.items():
        L += [f"## Top posts now in #{t} ({b['updated']})", "", "| format | likes | comments | opening | link |",
              "|---|---|---|---|---|"]
        for x in sorted(b["posts"], key=lambda x: -(x.get("likes") or 0))[:15]:
            L.append("| " + " | ".join(_cell(x.get(c)) for c in ("format", "likes", "comments", "first_line",
                                                                   "permalink")) + " |")
        L.append("")
    out = ROOT / "history" / "insights" / f"strategy-brief-{time.strftime('%Y-%m-%d')}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L), encoding="utf-8")
    return out
