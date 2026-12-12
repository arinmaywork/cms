"""
src/ig_coach.py — 💡 caption & hashtag coach, learned from YOUR posts.

Data: 🏆 My results (reach per post) when available, else the posts archive (likes+comments).
• Hashtag lift = median score of posts using the tag ÷ median of all posts (tags used ≥ 3×).
• Hook / caption length / hashtag-count bands → which did best.
• Best openings → fed to the AI caption writer as style examples (ai_generator._history).
"""

import re
import statistics as stats
from pathlib import Path

from src.fsutil import load_json

ROOT = Path(__file__).resolve().parent.parent
TAG = re.compile(r"#(\w+)")


def _posts() -> tuple[list[dict], str]:
    """[{caption, score}] + metric name. Prefer reach (insights), fall back to likes+3×comments."""
    perf = load_json(ROOT / "history" / "ig_performance.json", {})
    rows = [r for r in perf.get("rows", []) if r.get("reach") and r.get("caption") is not None]
    if len(rows) >= 10:
        return [{"caption": r["caption"], "score": r["reach"]} for r in rows], "reach"
    arch = load_json(ROOT / "history" / "ig_archive.json", {})
    ps = [p for p in arch.get("posts", {}).values() if isinstance(p.get("likes"), int)]
    return [{"caption": p.get("caption") or "", "score": p["likes"] + 3 * (p.get("comments") or 0)}
            for p in ps], "likes+3×comments"


def _band(n, cuts, labels):
    for c, l in zip(cuts, labels):
        if n <= c:
            return l
    return labels[-1]


def insights() -> dict:
    posts, metric = _posts()
    if len(posts) < 8:
        return {}
    allmed = stats.median(p["score"] for p in posts) or 1
    by_tag: dict[str, list] = {}
    for p in posts:
        for t in {t.lower() for t in TAG.findall(p["caption"])}:
            by_tag.setdefault(t, []).append(p["score"])
    tags = sorted(((t, round(stats.median(v) / allmed, 2), len(v)) for t, v in by_tag.items() if len(v) >= 3),
                  key=lambda x: -x[1])

    def grp(fn):
        g = {}
        for p in posts:
            g.setdefault(fn(p["caption"]), []).append(p["score"])
        return sorted(((k, round(stats.median(v) / allmed, 2), len(v)) for k, v in g.items() if len(v) >= 3),
                      key=lambda x: -x[1])
    first = lambda c: c.strip().split("\n")[0]
    best = sorted(posts, key=lambda p: -p["score"])[:8]
    return {"metric": metric, "n": len(posts), "tags": tags,
            "hook": grp(lambda c: "question" if "?" in first(c)[:150] else "statement"),
            "length": grp(lambda c: _band(len(TAG.sub("", c).strip()), [60, 200], ["short (≤60)", "medium", "long (200+)"])),
            "count": grp(lambda c: _band(len(TAG.findall(c)), [5, 10, 15], ["0–5", "6–10", "11–15", "16+"])),
            "best_openings": [first(p["caption"])[:120] for p in best if first(p["caption"]).strip()]}


def coach(caption: str, hashtags: str) -> dict:
    """Tips for one draft + a suggested hashtag line."""
    ins = insights()
    if not ins:
        return {"tips": ["Not enough data yet — sync the posts archive or run 🏆 My results → Analyse now."],
                "suggested": hashtags}
    tips = []
    cur = [t.lower() for t in TAG.findall(f"{caption} {hashtags}")]
    lift = {t: l for t, l, _ in ins["tags"]}
    strong = [t for t, l, n in ins["tags"] if l >= 1.1]
    weak = [t for t in cur if lift.get(t, 1) < 0.85]
    if ins["hook"] and ins["hook"][0][0] == "question" and "?" not in caption.strip().split("\n")[0][:150]:
        q = dict((k, v) for k, v, _ in ins["hook"])
        tips.append(f"❓ Your posts that open with a question do {q['question']:.1f}× vs {q.get('statement', 1):.1f}× "
                    "— try turning the first line into a question.")
    if ins["length"]:
        bl = ins["length"][0][0]
        n = len(caption.strip())
        mine = _band(n, [60, 200], ["short (≤60)", "medium", "long (200+)"])
        if mine != bl:
            tips.append(f"✍️ {bl.capitalize()} captions do best for you ({ins['length'][0][1]:.1f}×); this one is {mine} ({n} chars).")
    if ins["count"]:
        bc = ins["count"][0][0]
        mine = _band(len(cur), [5, 10, 15], ["0–5", "6–10", "11–15", "16+"])
        if mine != bc:
            tips.append(f"#️⃣ {bc} hashtags perform best for you ({ins['count'][0][1]:.1f}×); you have {len(cur)}.")
    if weak:
        tips.append("📉 Below-average tags for you: " + ", ".join(f"#{t} ({lift[t]:.1f}×)" for t in weak[:6]))
    add = [t for t in strong if t not in cur][:6]
    if add:
        tips.append("📈 Tags that lift your posts and you're not using: " + ", ".join(f"#{t} ({lift[t]:.1f}×)" for t in add))
    target = {"0–5": 5, "6–10": 8, "11–15": 12, "16+": 15}.get(ins["count"][0][0] if ins["count"] else "6–10", 8)
    keep = [t for t in dict.fromkeys(TAG.findall(hashtags)) if lift.get(t.lower(), 1) >= 0.85]
    sugg = list(dict.fromkeys(keep + [t for t in strong if t not in {k.lower() for k in keep}]))[:target]
    return {"tips": tips or ["✅ This draft already matches what works on your account."],
            "suggested": " ".join("#" + t for t in sugg), "metric": ins["metric"], "n": ins["n"],
            "top_tags": ins["tags"][:12], "openings": ins["best_openings"]}


def ai_context() -> str:
    """Short 'what works' block for the AI caption writer."""
    ins = insights()
    if not ins:
        return ""
    lines = ["What performs on this account (learned from past posts):"]
    if ins["hook"]:
        lines.append(f"- Best opening style: {ins['hook'][0][0]} ({ins['hook'][0][1]:.1f}× median)")
    if ins["length"]:
        lines.append(f"- Best caption length: {ins['length'][0][0]}")
    strong = [f"#{t}" for t, l, _ in ins["tags"] if l >= 1.1][:10]
    if strong:
        lines.append("- Hashtags that lift reach: " + " ".join(strong))
    if ins["best_openings"]:
        lines.append("- Best-performing first lines: " + " | ".join(ins["best_openings"][:5]))
    return "\n".join(lines)
