"""
src/ig_discover.py — 🤝 find new collaborators (Facebook-Login token, Meta Graph API only).

1. Hashtag search → top + recent posts for local / niche tags (e.g. #bangalorephotographers).
2. Every @mention in those captions is a candidate (models, MUAs, studios, photographers credit
   each other there). Optional: extra usernames you type in.
3. Business Discovery reads each candidate's public profile: followers, bio, recent engagement.
4. Score = right size + engaged audience + local + a role that fits a portrait/street shoot + active.

Nothing is sent to anyone. Results + your status/notes live in history/ig_collab.json.
Limits: Meta allows 30 unique hashtags per 7 days per account; Business Discovery only sees
Business/Creator accounts.
"""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests

from src.fsutil import atomic_write_json, load_json

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "history" / "ig_collab.json"
DEFAULT_TAGS = ["bangalorephotographers", "bengalurumodels", "bangaloremakeupartist",
                "streetphotographyindia", "portraitphotographyindia", "bangalorestreets"]
ROLES = {"Model": r"\bmodel|modell?ing\b", "MUA / makeup": r"makeup|\bmua\b|hair ?stylist",
         "Photographer": r"photograph|\bshot by|📷|📸", "Studio": r"\bstudio\b",
         "Stylist / designer": r"stylist|designer|fashion|label|boutique", "Dancer / artist": r"dancer|actor|theatre|cosplay|visual artist|painter",
         "Community": r"community|society|club|collective|photowalk|walk"}
LOCAL = r"bengaluru|bangalore|\bblr\b|namma|karnataka"


def _tok():
    from src import ig_music
    if not ig_music.configured():
        raise EnvironmentError("Needs the Facebook-Login token (IG_FB_TOKEN) — see MUSIC_SETUP.md")
    return ig_music.FB_BASE, ig_music._token(), ig_music.user_id()


def _get(path: str, **params) -> dict:
    base, tok, _ = _tok()
    d = requests.get(f"{base}/{path}", params=params, headers={"Authorization": f"Bearer {tok}"},
                     timeout=30).json()
    if "error" in d:
        raise RuntimeError(d["error"].get("message", str(d["error"])))
    return d


def hashtag_mentions(tag: str) -> dict[str, int]:
    _, _, uid = _tok()
    hid = _get("ig_hashtag_search", user_id=uid, q=tag.lstrip("#"))["data"][0]["id"]
    out: dict[str, int] = {}
    for edge in ("top_media", "recent_media"):
        try:
            for m in _get(f"{hid}/{edge}", user_id=uid, fields="caption", limit=50).get("data", []):
                for u in re.findall(r"@([A-Za-z0-9_.]{3,30})", m.get("caption") or ""):
                    out[u.rstrip(".").lower()] = out.get(u.rstrip(".").lower(), 0) + 1
        except Exception:
            continue
    return out


def profile(username: str) -> dict | None:
    _, _, uid = _tok()
    f = ("business_discovery.username(%s){username,name,biography,website,followers_count,media_count,"
         "media.limit(12){like_count,comments_count,timestamp,media_product_type,permalink}}" % username)
    try:
        return _get(uid, fields=f)["business_discovery"]
    except Exception:
        return None                                      # personal account or not found


def _score(p: dict, hits: int) -> dict:
    bio = f"{p.get('name', '')} {p.get('biography', '')}".lower()
    media = p.get("media", {}).get("data", [])
    fol = p.get("followers_count") or 0
    eng = [(m.get("like_count") or 0) + (m.get("comments_count") or 0) for m in media]
    er = round(100 * (sum(eng) / len(eng)) / fol, 1) if eng and fol else 0.0
    last = max((m["timestamp"] for m in media), default="")
    days = (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("+0000", "+00:00"))).days if last else 999
    roles = [r for r, rx in ROLES.items() if re.search(rx, bio)]
    local = bool(re.search(LOCAL, bio))
    size = 3 if 500 <= fol <= 20000 else 2 if 200 <= fol <= 60000 else 0     # likely to say yes
    s = size + min(4, er / 1.5) + (2 if local else 0) + (1.5 if roles else 0) \
        + (1 if days <= 14 else 0 if days <= 45 else -2) + min(1.5, hits * 0.5)
    return {"username": p["username"], "name": p.get("name", ""), "bio": (p.get("biography") or "")[:160],
            "followers": fol, "posts": p.get("media_count"), "er": er, "last_post_days": days,
            "roles": ", ".join(roles) or "—", "local": local, "score": round(s, 1),
            "website": p.get("website", ""), "link": f"https://www.instagram.com/{p['username']}/"}


def discover(tags: list[str], extra_users: list[str] | None = None, max_profiles: int = 60, cb=None) -> list[dict]:
    db = load_json(STORE, {"people": {}})
    known = {u.lower() for u in db["people"]} | _own_network()
    hits: dict[str, int] = {}
    for i, t in enumerate(t for t in tags if t.strip()):
        cb and cb(f"#{t.strip('# ')}", i)
        try:
            for u, c in hashtag_mentions(t).items():
                hits[u] = hits.get(u, 0) + c
        except Exception as e:
            cb and cb(f"#{t}: {e}", i)
    for u in extra_users or []:
        hits[u.lstrip("@").lower()] = hits.get(u.lstrip("@").lower(), 0) + 2
    cands = [u for u, _ in sorted(hits.items(), key=lambda x: -x[1]) if u not in known][:max_profiles]
    with ThreadPoolExecutor(6) as ex:
        profs = list(ex.map(profile, cands))
    found = []
    for u, p in zip(cands, profs):
        if p and p.get("username"):
            r = _score(p, hits.get(u, 0))
            r.update(status="new", notes="", found=time.strftime("%Y-%m-%d"),
                     via=", ".join(sorted({t for t in tags}))[:80])
            db["people"][r["username"]] = r
            found.append(r)
    atomic_write_json(STORE, db)
    return sorted(found, key=lambda r: -r["score"])


def _own_network() -> set[str]:
    """Accounts you already work with (mentioned in your own captions) — not 'new' people."""
    try:
        from src.fsutil import load_json as lj
        arch = lj(ROOT / "history" / "ig_archive.json", {})
        return {u.lower() for p in arch.get("posts", {}).values()
                for u in re.findall(r"@([A-Za-z0-9_.]{3,30})", p.get("caption") or "")} | {"capture.adatta"}
    except Exception:
        return {"capture.adatta"}


def people() -> list[dict]:
    return sorted(load_json(STORE, {"people": {}})["people"].values(), key=lambda r: -r.get("score", 0))


def set_status(username: str, **kw) -> None:
    db = load_json(STORE, {"people": {}})
    if username in db["people"]:
        db["people"][username].update(kw)
        atomic_write_json(STORE, db)


def dm_draft(r: dict) -> str:
    role = r.get("roles", "")
    idea = ("a styled portrait shoot — you'd get the full edited set for your feed" if "Model" in role
            else "a themed shoot where your makeup is the hero — full edited set for your portfolio" if "MUA" in role
            else "a lighting / BTS shoot at your space — edited frames + a reel for both of us" if "Studio" in role
            else "a photowalk / joint series around Bengaluru, posted as a collab" if re.search("Photographer|Community", role)
            else "a portrait collab — edited frames for your feed and a joint reel")
    return (f"Hi {r.get('name') or r['username']}! I'm Arinmay (@capture.adatta), a Fujifilm portrait & street "
            f"photographer in Bengaluru. Really liked your recent work. I'm planning {idea}. "
            "Would you be up for it? We'd post it as an Instagram collab so it shows on both profiles. "
            "Happy to share my portfolio: capture.adatta.in 🙌")
