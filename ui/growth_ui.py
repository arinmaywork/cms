"""ui/growth_ui.py — 🏆 What's working (insights → recommendations) and 🤝 Find collaborators."""

import pandas as pd
import streamlit as st


def _bar(rows: list, label: str, metric: str = "median reach"):
    if rows:
        df = pd.DataFrame([{label: k, metric: v, "posts": n} for k, v, n in rows])
        st.bar_chart(df, x=label, y=metric, height=180)


def working_tab():
    from src import ig_performance as perf
    import src.ig_schedule as igs
    data = perf.load()
    c1, c2, c3 = st.columns([1, 1, 2])
    n = c1.number_input("Posts to analyse", 10, 200, 60, 10, key="perf_n")
    if c2.button("🔄 Analyse now", type="primary", width="stretch", key="perf_go"):
        with st.spinner("Fetching insights for every post…"):
            try:
                data = perf.refresh(int(n))
            except Exception as e:
                st.error(str(e))
    if not data.get("rows"):
        st.caption("Click **Analyse now**. Afterwards it refreshes by itself once a day.")
        return
    s = data["summary"]
    c3.caption(f"Updated {data['updated']} · {len(data['rows'])} posts · median reach {s.get('median_reach')} "
               f"· via {data.get('via', '')}")
    st.markdown("#### What to do next")
    for r in s.get("recommendations", []):
        st.markdown(f"- {r}")
    if s.get("by_slot"):
        best = s["by_slot"][0][0].split("–")[0]
        if st.button(f"✅ Make {best} my default posting time", key="perf_time"):
            igs.set_default_time(best)
            st.toast(f"Default time set to {best}")
    a, b = st.columns(2)
    with a:
        st.markdown("**Reach by format**"); _bar(s.get("by_format"), "format")
        st.markdown("**Reach by caption opening**"); _bar(s.get("by_hook"), "hook")
        st.markdown("**Interactions: solo vs with people**"); _bar(s.get("by_collab"), "type", "median interactions")
    with b:
        st.markdown("**Reach by time of day**"); _bar(s.get("by_slot"), "time")
        st.markdown("**Reach by weekday**"); _bar(s.get("by_weekday"), "day")
        st.markdown("**Reach by hashtag count**"); _bar(s.get("by_tags"), "hashtags")
    df = pd.DataFrame(data["rows"])
    cols = ["date", "format", "hook", "first_line", "views", "reach", "likes", "comments", "saves",
            "shares", "er", "hashtags", "permalink"]
    st.markdown("**All posts** (sort by any column)")
    st.dataframe(df[[c for c in cols if c in df]], hide_index=True, width="stretch",
                 column_config={"permalink": st.column_config.LinkColumn("open", display_text="↗"),
                                "er": st.column_config.NumberColumn("eng. %", help="interactions ÷ reach")})


STATUSES = ["new", "shortlisted", "messaged", "said yes", "shot done", "not now"]


def collab_tab():
    from src import ig_discover as disc
    st.caption("Finds people around your niche via hashtags → the accounts they credit (@models, MUAs, "
               "studios, photographers) → reads their public profile → ranks who's a good fit and likely to "
               "say yes. **Nothing is sent** — you message people yourself.")
    tags = st.text_input("Hashtags to scan (comma separated; Meta allows 30 different tags per week)",
                         ", ".join(disc.DEFAULT_TAGS), key="disc_tags")
    extra = st.text_input("Also check these usernames (optional)", key="disc_extra",
                          placeholder="@someone, @another")
    if st.button("🔎 Find collaborators", type="primary", key="disc_go"):
        box = st.empty()
        try:
            res = disc.discover([t.strip("# ") for t in tags.split(",")],
                                [u.strip() for u in extra.split(",") if u.strip()],
                                cb=lambda m, i: box.caption(f"Scanning {m}…"))
            box.success(f"{len(res)} new profile(s) scored")
        except Exception as e:
            box.error(str(e))
    ppl = disc.people()
    if not ppl:
        return
    f1, f2, f3 = st.columns(3)
    show = f1.multiselect("Status", STATUSES, ["new", "shortlisted", "messaged", "said yes"], key="disc_st")
    local = f2.toggle("Bengaluru only", False, key="disc_loc")
    role = f3.selectbox("Role", ["Any"] + list(disc.ROLES), key="disc_role")
    rows = [p for p in ppl if p.get("status", "new") in show and (not local or p.get("local"))
            and (role == "Any" or role in p.get("roles", ""))]
    st.dataframe(pd.DataFrame([{k: p.get(k) for k in ("score", "username", "roles", "followers", "er",
                                                      "last_post_days", "local", "status", "bio", "link")}
                               for p in rows]),
                 hide_index=True, width="stretch",
                 column_config={"link": st.column_config.LinkColumn("profile", display_text="open ↗"),
                                "er": st.column_config.NumberColumn("eng. %"),
                                "last_post_days": st.column_config.NumberColumn("last post (days)")})
    if not rows:
        return
    who = st.selectbox("Work on", [p["username"] for p in rows], key="disc_who")
    p = next(x for x in rows if x["username"] == who)
    a, b = st.columns([1, 2])
    stt = a.selectbox("Status", STATUSES, STATUSES.index(p.get("status", "new")), key=f"disc_s_{who}")
    notes = a.text_area("Notes", p.get("notes", ""), key=f"disc_n_{who}", height=100)
    if a.button("💾 Save", key=f"disc_save_{who}"):
        disc.set_status(who, status=stt, notes=notes)
        st.toast("Saved"); st.rerun()
    b.markdown(f"[Open @{who} on Instagram ↗]({p['link']}) — check their recent posts first.")
    b.text_area("DM draft (copy, personalise, send from the app)", disc.dm_draft(p), height=150,
                key=f"disc_dm_{who}")
    b.caption("When they say yes: add them under **🤝 Collaborators** on the post — Instagram sends the "
              "invite when it goes live.")
