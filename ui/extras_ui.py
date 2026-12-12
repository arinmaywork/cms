"""ui/extras_ui.py — ➕ post extras: collaborators, people tags, location, first comment, trial reel;
plus 📱 schedule-as-Story helper."""

import re
from datetime import timedelta
from pathlib import Path

import requests
import streamlit as st

TRIALS = {"": "Off — share to followers normally",
          "SS_PERFORMANCE": "Trial → auto-share to followers if it performs well",
          "MANUAL": "Trial → I'll share it to followers myself (in the app)"}


def _users(text: str) -> list[str]:
    return [u.lstrip("@") for u in re.split(r"[,\s]+", text or "") if u.strip("@ ")]


@st.cache_data(ttl=86400, show_spinner="Looking up location…")
def _location(q: str) -> list[dict]:
    """Facebook location Pages. Accepts a Page URL / username / ID, or a search phrase."""
    from src import ig_music
    if not ig_music.configured():
        raise RuntimeError("Location lookup needs the Facebook-Login token (IG_FB_TOKEN)")
    h = {"Authorization": f"Bearer {ig_music._token()}"}
    m = re.search(r"facebook\.com/(?:profile\.php\?id=)?([^/?&#]+)", q)
    ident = m.group(1) if m else q.strip()
    if re.fullmatch(r"[\w.\-]+", ident) and " " not in q.strip():
        d = requests.get(f"{ig_music.FB_BASE}/{ident}", params={"fields": "id,name,location"},
                         headers=h, timeout=20).json()
        if d.get("id"):
            return [d]
    d = requests.get(f"{ig_music.FB_BASE}/pages/search", params={"q": q, "fields": "id,name,location"},
                     headers=h, timeout=20).json()
    if "error" in d:
        raise RuntimeError("Search isn't available for this app — paste the place's Facebook Page "
                           "link instead (e.g. facebook.com/IndiaGateDelhi)")
    return [p for p in d.get("data", []) if p.get("location")][:8]


def post_extras(state: dict, key: str, kind: str, on_change=None) -> dict:
    """Edits state["opts"]. kind: image | carousel | reel. Returns the opts dict."""
    o = state.setdefault("opts", {})
    bits = [f"🤝 {len(o['collaborators'])}" if o.get("collaborators") else "",
            f"👤 {len(o['user_tags'])}" if o.get("user_tags") else "",
            f"📍 {o.get('location_name', '')}" if o.get("location_id") else "",
            "💬" if o.get("first_comment") else "", "🧪 trial" if o.get("trial") else ""]
    label = "➕ Collaborators, tags, location, first comment" + (" · " + " ".join(b for b in bits if b)
                                                                if any(bits) else "")
    before = dict(o)
    with st.expander(label):
        c1, c2 = st.columns(2)
        cols = _users(c1.text_input("🤝 Collaborators (max 3 usernames)", " ".join(
            "@" + c for c in o.get("collaborators", [])), key=f"{key}_col",
            help="They get an invite; once accepted the post shows on both profiles"))
        if len(cols) > 3:
            c1.caption("⛔ Only the first 3 are used")
        o["collaborators"] = cols[:3]
        tags = _users(c2.text_input("👤 Tag people (usernames)", " ".join(
            "@" + t["username"] for t in o.get("user_tags", [])), key=f"{key}_tags",
            help="Public accounts only. On photos they're tagged on the first slide"))
        n = max(1, len(tags))
        o["user_tags"] = [{"username": t, "x": round((i + 1) / (n + 1), 2), "y": 0.85}
                          for i, t in enumerate(tags[:20])]
        l1, l2 = st.columns([3, 1])
        q = l1.text_input("📍 Location — Facebook Page link of the place, or search",
                          key=f"{key}_locq", placeholder="facebook.com/IndiaGateDelhi or 'India Gate'")
        if o.get("location_id"):
            l2.markdown(f"📍 **{o.get('location_name', o['location_id'])}**")
            if l2.button("✕ Clear", key=f"{key}_locx"):
                o.pop("location_id", None); o.pop("location_name", None)
        if q:
            try:
                for i, p in enumerate(_location(q)):
                    loc = p.get("location") or {}
                    where = ", ".join(x for x in [loc.get("city"), loc.get("country")] if x)
                    if st.button(f"Use 📍 {p['name']}" + (f" — {where}" if where else ""),
                                 key=f"{key}_loc_{i}"):
                        o.update(location_id=p["id"], location_name=p["name"])
                        st.session_state.pop(f"{key}_locq", None)
                        on_change and on_change(); st.rerun()
            except Exception as e:
                st.caption(f"⚠️ {e}")
        fc = st.text_area("💬 First comment (posted right after publishing)", o.get("first_comment", ""),
                          height=70, key=f"{key}_fc", placeholder="e.g. your hashtags, or a question")
        o["first_comment"] = fc
        if kind == "reel":
            o["trial"] = st.selectbox("🧪 Trial reel (shown to non-followers first)", list(TRIALS),
                                      list(TRIALS).index(o.get("trial", "")), format_func=TRIALS.get,
                                      key=f"{key}_trial")
        st.caption("Story mentions, collaborators and tags notify those people. Links in captions "
                   "stay unclickable (Meta One links are app-only).")
    if o != before and on_change:
        on_change()
    return o


def story_image(src: Path, out: Path) -> Path:
    """Photo → 1080×1920 JPEG (photo floating on its own blurred copy)."""
    from PIL import Image, ImageOps
    import src.ig_slideshow as ss
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    im.thumbnail((2400, 2400))
    if im.height >= im.width * 1.6:
        frame = ImageOps.fit(im, (1080, 1920))
    else:
        frame = ss._frame(ss._scene([im], "blur", 1080, 1920, "#101010", 0), "still", 0, 1080, 1920)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.save(out, quality=92)
    return out


def schedule_stories(project: Path, images: list[Path], when, opts: dict | None = None) -> int:
    """One story per photo, 1 minute apart (keeps the order)."""
    import src.ig_schedule as igs
    from src.uploader import upload_image
    for i, img in enumerate(images):
        f = story_image(img, project / ".ig_ready" / f"story_{i + 1:02d}.jpg")
        url = upload_image(f, project.name)
        igs.add(project, [url], "", [], when + timedelta(minutes=i),
                extra={"type": "story", "opts": {"user_tags": (opts or {}).get("user_tags", [])}})
    return len(images)


def story_box(project: Path, images: list[Path], key: str, opts: dict | None = None) -> None:
    """📱 Also/instead share as Story (photos → 9:16, scheduled)."""
    import datetime as _dt
    import src.ig_schedule as igs
    with st.expander(f"📱 Share {'these photos' if len(images) > 1 else 'this photo'} as Story"):
        slot = igs.next_free_slot()
        a, b, c = st.columns(3)
        day = a.date_input("Date", slot.date(), key=f"{key}_sd")
        tm = b.time_input("Time", slot.time(), key=f"{key}_st", step=300)
        if c.button(f"📱 Schedule {len(images)} story frame(s)", key=f"{key}_sgo", width="stretch",
                    type="primary", disabled=not images):
            with st.spinner("Making 9:16 frames & uploading…"):
                try:
                    k = schedule_stories(project, images, _dt.datetime.combine(day, tm).replace(
                        tzinfo=igs.tz()), opts)
                    st.success(f"📱 {k} story frame(s) scheduled")
                except Exception as e:
                    st.error(f"Story scheduling failed: {e}")
        st.caption("Each photo becomes a 9:16 frame on its own blurred background. People tagged "
                   "above are mentioned. Link/poll stickers aren't possible via the API.")


def coach_box(caption: str, hashtags: str, apply, key: str) -> None:
    """💡 Tips from your own past posts + one-click better hashtag line. apply(new_hashtags)."""
    from src import ig_coach
    with st.expander("💡 Caption & hashtag coach (learned from your posts)"):
        c = ig_coach.coach(caption, hashtags)
        for t in c["tips"]:
            st.markdown(f"- {t}")
        if c.get("suggested") and c["suggested"] != hashtags.strip():
            st.code(c["suggested"], language=None)
            if st.button("Use these hashtags", key=f"{key}_coach_use"):
                apply(c["suggested"]); st.rerun()
        if c.get("top_tags"):
            st.caption("Your tags by lift (" + c.get("metric", "") + f", {c.get('n')} posts): "
                       + " · ".join(f"#{t} {l:.1f}× ({n})" for t, l, n in c["top_tags"]))
        if c.get("openings"):
            st.caption("Your best first lines: " + " | ".join(c["openings"][:5]))
