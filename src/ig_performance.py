"""
src/ig_performance.py — 🏆 "What's working": per-post insights → patterns → recommendations.

Pulls the last N feed posts/reels (+ insights: views, reach, saves, shares, interactions),
groups them by format, hook style, posting time, hashtag count, collaboration/tags, and turns
the differences into plain-language recommendations. Cached in history/ig_performance.json;
the server refreshes it daily.
"""

import re
import statistics as stats
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from src.fsutil import atomic_write_json, load_json

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "history" / "ig_performance.json"
METRICS = ["views", "reach", "saved", "shares", "total_interactions"]
FIELDS = ("id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count,"
          "thumbnail_url,media_url")


def _posts(n: int) -> tuple[list[dict], str]:
    from src import ig_insights as ins
    errs = []
    for base, token, uid in ins._accounts():
        out, d = [], ins._get(base, token, f"{uid}/media", fields=FIELDS, limit=50)
        while True:
            if "error" in d:
                errs.append(d["error"]); break
            out += d.get("data", [])
            nxt = d.get("paging", {}).get("next")
            if not nxt or len(out) >= n:
                break
            try:
                import requests
                d = requests.get(nxt, headers={"Authorization": f"Bearer {token}"}, timeout=30).json()
            except Exception as e:
                errs.append(str(e)); break
        if not out:
            continue
        out = out[:n]
        jobs = [(m["id"], k) for m in out for k in METRICS]
        with ThreadPoolExecutor(8) as ex:
            vals = list(ex.map(lambda j: ins._metric(base, token, *j), jobs))
        got = dict(zip(jobs, vals))
        if all(v == "—" for v in vals):
            errs.append(f"{base.split('/')[2]}: no insight values (insights permission missing?)")
            continue
        for m in out:
            for k in METRICS:
                m[k] = got[(m["id"], k)]
        return out, base.split("/")[2]
    raise RuntimeError("Instagram said: " + " · ".join(errs or ["no posts"]))


def _fmt(m: dict) -> str:
    if m.get("media_product_type") == "REELS":
        return "Reel"
    return {"CAROUSEL_ALBUM": "Carousel", "VIDEO": "Video"}.get(m.get("media_type"), "Photo")


def _hook(cap: str) -> str:
    first = (cap or "").strip().split("\n")[0]
    if "?" in first[:120]:
        return "Question hook"
    if re.match(r"^[A-Z][a-z]+ \w*\.\.\.", first) or len(first.split("...")[0].split()) <= 3:
        return "Short title (\"The X…\")"
    return "Story / statement"


def _num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) else None


def refresh(n: int = 60) -> dict:
    posts, via = _posts(n)
    rows = []
    for m in posts:
        cap = m.get("caption") or ""
        ts = datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00")).astimezone()
        reach = _num(m.get("reach"))
        inter = _num(m.get("total_interactions")) or float((m.get("like_count") or 0) + (m.get("comments_count") or 0))
        rows.append({
            "id": m["id"], "date": ts.strftime("%Y-%m-%d %H:%M"), "weekday": ts.strftime("%a"), "hour": ts.hour,
            "format": _fmt(m), "hook": _hook(cap), "first_line": cap.split("\n")[0][:80], "caption": cap,
            "hashtags": len(re.findall(r"#\w+", cap)), "mentions": len(re.findall(r"@[\w.]+", cap)),
            "views": _num(m.get("views")), "reach": reach, "likes": m.get("like_count"),
            "comments": m.get("comments_count"), "saves": _num(m.get("saved")), "shares": _num(m.get("shares")),
            "interactions": inter, "er": round(100 * inter / reach, 1) if reach else None,
            "permalink": m.get("permalink", ""), "thumb": m.get("thumbnail_url") or m.get("media_url", "")})
    data = {"updated": time.strftime("%Y-%m-%d %H:%M"), "via": via, "rows": rows}
    data["summary"] = summarise(rows)
    atomic_write_json(CACHE, data)
    return data


def load() -> dict:
    return load_json(CACHE, {})


def _group(rows, key, metric="reach", min_n=2):
    g = {}
    for r in rows:
        if r.get(metric) is not None:
            g.setdefault(r[key], []).append(r[metric])
    return sorted(((k, round(stats.median(v)), len(v)) for k, v in g.items() if len(v) >= min_n),
                  key=lambda x: -x[1])


def summarise(rows: list[dict]) -> dict:
    """Medians per group + recommendations. Median, not mean: one viral reel shouldn't skew it."""
    if not rows:
        return {}
    for r in rows:
        r["slot"] = f"{r['hour']:02d}:00–{(r['hour'] + 2) % 24:02d}:00" if r["hour"] % 2 == 0 \
            else f"{r['hour'] - 1:02d}:00–{(r['hour'] + 1) % 24:02d}:00"
        r["tags_band"] = "0–5" if r["hashtags"] <= 5 else "6–12" if r["hashtags"] <= 12 else "13+"
        r["collab"] = "With @mentions/people" if r["mentions"] else "Solo"
    s = {"by_format": _group(rows, "format"), "by_hook": _group(rows, "hook"),
         "by_slot": _group(rows, "slot"), "by_weekday": _group(rows, "weekday"),
         "by_tags": _group(rows, "tags_band"), "by_collab": _group(rows, "collab", "interactions"),
         "saves_by_format": _group(rows, "format", "saves", 1)}
    rec = []
    reach_all = [r["reach"] for r in rows if r["reach"]]
    med = stats.median(reach_all) if reach_all else 0
    fmt = dict((k, v) for k, v, _ in s["by_format"])
    if fmt.get("Reel") and fmt.get("Photo") and fmt["Reel"] > 1.5 * fmt["Photo"]:
        rec.append(f"🎬 Reels reach {fmt['Reel'] / fmt['Photo']:.1f}× more people than single photos "
                   f"(median {fmt['Reel']} vs {fmt['Photo']}). Make at least half your posts reels — turn photo "
                   "sets into reels with the reel maker.")
    hook = dict((k, v) for k, v, _ in s["by_hook"])
    if hook.get("Question hook") and max(hook.values()) == hook["Question hook"]:
        rec.append(f"❓ Captions that open with a question reach the most (median {hook['Question hook']}). "
                   "Start every caption (and reel text) with one.")
    if s["by_slot"]:
        best = s["by_slot"][0]
        rec.append(f"🕖 Best time window so far: **{best[0]}** (median reach {best[1]}, {best[2]} posts). "
                   "Set it as the default time.")
    if s["by_weekday"] and len(s["by_weekday"]) > 2:
        rec.append(f"📅 Strongest day: **{s['by_weekday'][0][0]}**; weakest: {s['by_weekday'][-1][0]}. "
                   "Put your best post on the strong day.")
    col = dict((k, v) for k, v, _ in s["by_collab"])
    if col.get("With @mentions/people") and col.get("Solo") and col["With @mentions/people"] > 1.3 * col["Solo"]:
        rec.append(f"🤝 Posts that mention/tag people get {col['With @mentions/people'] / max(1, col['Solo']):.1f}× "
                   "the interactions. Tag subjects, MUAs, studios — or add them as collaborators.")
    saves = sum(r["saves"] or 0 for r in rows)
    if saves < len(rows) * 0.5:
        rec.append("🔖 Almost nobody saves your posts. Add one 'saveable' carousel a week: settings, "
                   "film-sim recipe, before→after edit, location guide. End it with 'Save for your next shoot'.")
    tags = dict((k, v) for k, v, _ in s["by_tags"])
    if tags and max(tags, key=tags.get) != "13+" and tags.get("13+"):
        rec.append(f"#️⃣ Fewer hashtags did better ({max(tags, key=tags.get)} tags). Use 5–8 specific ones.")
    weak = [r for r in rows if r["format"] == "Photo" and r["reach"] and r["reach"] < 0.6 * med]
    if len(weak) >= 3:
        rec.append(f"📉 {len(weak)} single photos reached under 60 % of your usual. Group singles into "
                   "carousels or reels instead of posting them alone daily.")
    s["recommendations"] = rec
    s["median_reach"] = round(med)
    return s
