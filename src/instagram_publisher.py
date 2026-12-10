"""
src/instagram_publisher.py
Publishes to Instagram via the Graph API.

Single image  → /media (image) → /media_publish
Carousel      → N × /media (carousel_item) → /media (CAROUSEL) → /media_publish

Progress is written to src.progress so the Streamlit UI can render
a live step-by-step indicator while this runs in a background thread.
"""

import json
import os
import time
import requests
from typing import Any

import src.progress as progress

NS            = "ig"   # progress namespace (matches ui/instagram_ui.py)
GRAPH_BASE    = "https://graph.instagram.com/v25.0"
POLL_INTERVAL = 3    # seconds between status-check polls
POLL_TIMEOUT  = 120  # seconds before giving up on a container


# ── Credentials ───────────────────────────────────────────────────────────────
def _creds() -> dict[str, str]:
    token   = os.getenv("INSTAGRAM_ACCESS_TOKEN", "")
    user_id = os.getenv("INSTAGRAM_USER_ID", "")
    if not token or not user_id:
        raise EnvironmentError(
            "INSTAGRAM_ACCESS_TOKEN and INSTAGRAM_USER_ID must be set in .env"
        )
    return {"access_token": token, "ig_user_id": user_id}


# ── HTTP helpers ──────────────────────────────────────────────────────────────
def _format_api_error(error: Any) -> str:
    """Extract a readable message from a Graph API error object."""
    if isinstance(error, dict):
        msg   = error.get("message", "")
        code  = error.get("code", "")
        trace = error.get("fbtrace_id", "")
        parts = [f"code {code}" if code else "", msg, f"(trace: {trace})" if trace else ""]
        return " — ".join(p for p in parts if p) or str(error)
    return str(error)


def _post(endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
    """POST to Graph API.
    Sends the access_token as a Bearer Authorization header and all other
    fields in the POST body (application/x-www-form-urlencoded).
    This avoids URL-encoding edge cases and matches Meta's preferred pattern
    for the v25.0 API.
    """
    token = params.pop("access_token", "")
    headers = {"Authorization": f"Bearer {token}"}
    resp = requests.post(endpoint, data=params, headers=headers, timeout=30,
                         allow_redirects=False)
    data = resp.json() if resp.content else {}
    err = data.get("error") if isinstance(data, dict) else None
    # Meta sometimes ignores form bodies ("parameter X is required" although it
    # was sent) or redirects (which drops POST bodies) — retry once with the
    # fields in the query string, the form Meta's own docs use.
    if resp.is_redirect or (err and err.get("code") == 100 and "is required" in str(err.get("message", ""))):
        print(f"  [ig] body not accepted ({_format_api_error(err) if err else resp.status_code}) — retrying as query params")
        resp = requests.post(endpoint, params=params, headers=headers, timeout=30)
        data = resp.json()
        err = data.get("error")
    if err:
        raise RuntimeError(f"Graph API error: {_format_api_error(err)}")
    resp.raise_for_status()
    return data


def _get(endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
    """GET from Graph API using Bearer Authorization header."""
    token = params.pop("access_token", "")
    headers = {"Authorization": f"Bearer {token}"}
    resp = requests.get(endpoint, params=params, headers=headers, timeout=30)
    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"Graph API error: {_format_api_error(data['error'])}")
    resp.raise_for_status()
    return data


def _poll_until_ready(
    container_id: str,
    access_token: str,
    step_index:   int,
    step_label:   str,
    timeout:      int = POLL_TIMEOUT,
    interval:     int = POLL_INTERVAL,
    base:         str = "",
) -> None:
    """
    Block until the container reports FINISHED.
    Updates the progress step with elapsed time while waiting.
    """
    deadline   = time.time() + timeout
    start_time = time.time()
    while time.time() < deadline:
        data   = _get(
            f"{base or GRAPH_BASE}/{container_id}",
            {"fields": "status_code,status", "access_token": access_token},
        )
        status = data.get("status_code", "IN_PROGRESS")
        if status == "FINISHED":
            return
        if status == "ERROR":
            raise RuntimeError(f"Instagram rejected the media: {data.get('status') or container_id}")
        elapsed = int(time.time() - start_time)
        progress.update(NS, step_index, "active", f"{step_label} — processing… ({elapsed}s)")
        time.sleep(interval)
    raise TimeoutError(f"Container {container_id} did not finish within {timeout}s.")


# ── Container creation ────────────────────────────────────────────────────────
def _create_image_container(
    ig_user_id:       str,
    access_token:     str,
    image_url:        str,
    caption:          str | None = None,
    alt_text:         str | None = None,
    is_carousel_item: bool       = False,
    extra:            dict | None = None,
) -> str:
    params: dict[str, Any] = {"image_url": image_url, "access_token": access_token, **(extra or {})}
    if is_carousel_item:
        params["is_carousel_item"] = "true"
    elif caption:
        params["caption"] = caption

    if alt_text:
        params["alt_text"] = alt_text[:1000]   # official field since Mar 2025 (max 1000 chars)

    data = _post(f"{GRAPH_BASE}/{ig_user_id}/media", params)
    return data["id"]


def _create_carousel_container(
    ig_user_id:   str,
    access_token: str,
    children:     list[str],
    caption:      str,
    extra:        dict | None = None,
) -> str:
    params = {
        "media_type":   "CAROUSEL",
        "children":     ",".join(children),
        "caption":      caption,
        "access_token": access_token,
        **(extra or {}),
    }
    data = _post(f"{GRAPH_BASE}/{ig_user_id}/media", params)
    return data["id"]


def _publish_container(ig_user_id: str, access_token: str, container_id: str) -> str:
    data = _post(
        f"{GRAPH_BASE}/{ig_user_id}/media_publish",
        {"creation_id": container_id, "access_token": access_token},
    )
    return data["id"]


# ── Post extras: collaborators, people tags, location, trial reels, first comment ──
def post_params(opts: dict | None, kind: str) -> dict[str, str]:
    """opts: {"collaborators": [..≤3], "user_tags": [{"username", "x", "y"}], "location_id",
    "trial": "MANUAL"|"SS_PERFORMANCE"|"", "first_comment"}.  kind: image|slide|carousel|reel|story"""
    o, p = opts or {}, {}
    tags = [t for t in o.get("user_tags") or [] if t.get("username")]
    if tags and kind in ("image", "slide", "reel", "story"):
        p["user_tags"] = json.dumps([{"username": t["username"].lstrip("@"),
                                      **({"x": float(t.get("x", .5)), "y": float(t.get("y", .5))}
                                         if kind in ("image", "slide") else {})} for t in tags])
    cols = [c.lstrip("@") for c in o.get("collaborators") or [] if c.strip()][:3]
    if cols and kind in ("image", "carousel", "reel"):
        p["collaborators"] = json.dumps(cols)
    if o.get("location_id") and kind in ("image", "carousel", "reel"):
        p["location_id"] = str(o["location_id"])
    if o.get("trial") and kind == "reel":
        p["trial_params"] = json.dumps({"graduation_strategy": o["trial"]})
    return p


def after_publish(post_id: str, opts: dict | None, base: str, token: str) -> str:
    """Post the first comment (never fails the publish). Returns a note for the schedule table."""
    msg = ((opts or {}).get("first_comment") or "").strip()
    if not msg or not post_id:
        return ""
    try:
        _post(f"{base}/{post_id}/comments", {"message": msg[:2200], "access_token": token})
        return "💬 first comment posted"
    except Exception as e:
        return f"⚠️ first comment failed: {str(e)[:120]}"


def publish_story(url: str, is_video: bool, opts: dict | None = None) -> dict[str, Any]:
    """Story (expires after 24 h). People mentions only — stickers aren't supported by the API."""
    progress.start(NS, ["Create story container", "Instagram processes it", "Publish story"])
    try:
        c = _creds()
        params: dict[str, Any] = {"media_type": "STORIES", "access_token": c["access_token"],
                                  ("video_url" if is_video else "image_url"): url,
                                  **post_params(opts, "story")}
        cid = _post(f"{GRAPH_BASE}/{c['ig_user_id']}/media", params)["id"]
        progress.update(NS, 0, "done", cid[:10])
        _poll_until_ready(cid, c["access_token"], 1, "Processing", timeout=600, interval=5)
        progress.update(NS, 1, "done", "Ready")
        post_id = _publish_container(c["ig_user_id"], c["access_token"], cid)
        progress.update(NS, 2, "done", f"Story {post_id}")
        res = {"success": True, "post_id": post_id, "type": "story"}
        progress.finish(NS, res)
        return res
    except Exception as exc:
        progress.fail(NS, str(exc))
        return {"success": False, "error": str(exc)}


# ── Reels ─────────────────────────────────────────────────────────────────────
def permalink(media_id: str) -> str:
    try:
        c = _creds()
        return _get(f"{GRAPH_BASE}/{media_id}", {"fields": "permalink",
                                                 "access_token": c["access_token"]}).get("permalink", "")
    except Exception:
        return ""


def publish_reel(video_url: str, caption: str, cover_url: str | None = None,
                 share_to_feed: bool = True, music: dict | None = None,
                 opts: dict | None = None) -> dict[str, Any]:
    """Reel: create REELS container → wait for video processing (can take minutes) → publish.
    music (Instagram library track) routes through the Facebook-Login API — see src/ig_music.py."""
    progress.start(NS, ["Create reel container", "Instagram processes the video", "Publish reel"])
    try:
        base = GRAPH_BASE
        if music and music.get("audio_id"):
            from src import ig_music
            c, base = ig_music.creds(), ig_music.FB_BASE
        else:
            c = _creds()
        if not str(video_url).startswith("https://"):
            raise ValueError("Video isn't uploaded yet (no public URL).")
        params: dict[str, Any] = {"media_type": "REELS", "video_url": video_url, "caption": caption,
                                  "share_to_feed": "true" if share_to_feed else "false",
                                  "access_token": c["access_token"]}
        if cover_url:
            params["cover_url"] = cover_url
        if base != GRAPH_BASE:
            params["audio_configuration"] = ig_music.audio_config(music)
        params.update(post_params(opts, "reel"))
        progress.update(NS, 0, "active", "Sending video URL to Instagram…")
        cid = _post(f"{base}/{c['ig_user_id']}/media", params)["id"]
        progress.update(NS, 0, "done", f"Container {cid[:10]}…")
        progress.update(NS, 1, "active", "Processing…")
        _poll_until_ready(cid, c["access_token"], 1, "Video processing", timeout=1200, interval=10,
                          base=base)
        progress.update(NS, 1, "done", "Ready")
        progress.update(NS, 2, "active", "Publishing…")
        post_id = _post(f"{base}/{c['ig_user_id']}/media_publish",
                        {"creation_id": cid, "access_token": c["access_token"]})["id"]
        try:
            link = _get(f"{base}/{post_id}", {"fields": "permalink",
                                              "access_token": c["access_token"]}).get("permalink", "")
        except Exception:
            link = ""
        progress.update(NS, 2, "done", link or f"Post ID: {post_id}")
        result = {"success": True, "post_id": post_id, "permalink": link, "type": "reel",
                  "note": after_publish(post_id, opts, base, c["access_token"])}
        progress.finish(NS, result)
        return result
    except Exception as exc:
        for idx, step in enumerate(progress.read(NS).get("steps", [])):
            if step["status"] in ("active", "pending"):
                progress.update(NS, idx, "error", str(exc)[:120])
        progress.fail(NS, str(exc))
        return {"success": False, "error": str(exc)}


# ── Past posts (read-only) ────────────────────────────────────────────────────
def fetch_recent_media(limit: int = 60) -> list[dict[str, Any]]:
    """Your latest posts with basic stats. ~1 call per 25 posts."""
    c = _creds()
    fields = ("id,caption,media_type,media_url,thumbnail_url,permalink,timestamp,"
              "like_count,comments_count")
    out: list[dict[str, Any]] = []
    url, params = f"{GRAPH_BASE}/{c['ig_user_id']}/media", {"fields": fields, "limit": 25}
    while url and len(out) < limit:
        data = _get(url, {**params, "access_token": c["access_token"]})
        out += data.get("data", [])
        url, params = data.get("paging", {}).get("next"), {}
    return out[:limit]


# ── Public API ────────────────────────────────────────────────────────────────
def publish_to_instagram(
    image_urls: list[str],
    caption:    str,
    alt_texts:  list[str] | None = None,
    opts:       dict | None = None,
) -> dict[str, Any]:
    """
    Upload and publish images to Instagram. opts: see post_params().
    alt_texts: list of strings matching image_urls length.
    """
    if not image_urls:
        raise ValueError("At least one image URL is required.")
    bad = [i + 1 for i, u in enumerate(image_urls) if not str(u).startswith("https://")]
    if bad:
        raise ValueError(f"Slide(s) {bad} have no uploaded image URL — click 'Upload images only' first.")
    if len(image_urls) > 10:
        raise ValueError("Instagram allows a maximum of 10 carousel items.")

    n       = len(image_urls)
    is_carousel = n > 1

    # ── Build step labels up front so the UI renders them immediately ─────────
    if is_carousel:
        step_labels = (
            [f"Upload image {i+1} of {n}"   for i in range(n)]
            + ["Create carousel container"]
            + ["Publish carousel"]
        )
    else:
        step_labels = ["Upload image", "Process image", "Publish"]

    progress.start(NS, step_labels)

    try:
        c            = _creds()
        ig_user_id   = c["ig_user_id"]
        access_token = c["access_token"]

        # ── Single image ──────────────────────────────────────────────────────
        if not is_carousel:
            # Step 0 — upload
            progress.update(NS, 0, "active", "Sending image to Instagram…")
            container_id = _create_image_container(
                ig_user_id, access_token, image_urls[0],
                caption=caption,
                alt_text=alt_texts[0] if alt_texts else None,
                extra=post_params(opts, "image"),
            )
            progress.update(NS, 0, "done", f"Container ID: {container_id[:12]}…")

            # Step 1 — process
            progress.update(NS, 1, "active", "Waiting for Instagram to process…")
            _poll_until_ready(container_id, access_token, 1, "Processing")
            progress.update(NS, 1, "done", "Ready to publish")

            # Step 2 — publish
            progress.update(NS, 2, "active", "Publishing…")
            post_id = _publish_container(ig_user_id, access_token, container_id)
            progress.update(NS, 2, "done", f"Post ID: {post_id}")

            result = {"success": True, "post_id": post_id, "type": "single",
                      "note": after_publish(post_id, opts, GRAPH_BASE, access_token)}
            progress.finish(NS, result)
            return result

        # ── Carousel ──────────────────────────────────────────────────────────
        child_ids: list[str] = []
        for i, url in enumerate(image_urls):
            step_i = i
            progress.update(NS, step_i, "active", f"Sending to Instagram API…")
            alt = alt_texts[i] if (alt_texts and i < len(alt_texts)) else None
            try:
                cid = _create_image_container(
                    ig_user_id, access_token, url,
                    alt_text=alt,
                    is_carousel_item=True,
                    extra=post_params(opts, "slide") if i == 0 else None,
                )
            except Exception as e:
                raise RuntimeError(f"Slide {i+1} container: {e}") from e
            progress.update(NS, step_i, "active", f"Processing container {cid[:10]}…")
            _poll_until_ready(cid, access_token, step_i, f"Image {i+1}")
            progress.update(NS, step_i, "done", f"Ready ✓  ({cid[:10]}…)")
            child_ids.append(cid)

        # Carousel container step
        carousel_step = n
        progress.update(NS, carousel_step, "active", "Assembling carousel…")
        try:
            carousel_id = _create_carousel_container(
                ig_user_id, access_token, child_ids, caption, extra=post_params(opts, "carousel")
            )
        except Exception as e:
            raise RuntimeError(f"Carousel container: {e}") from e
        _poll_until_ready(carousel_id, access_token, carousel_step, "Carousel container")
        progress.update(NS, carousel_step, "done", f"Container ready ({carousel_id[:10]}…)")

        # Publish step
        pub_step = n + 1
        progress.update(NS, pub_step, "active", "Publishing carousel to Instagram…")
        post_id = _publish_container(ig_user_id, access_token, carousel_id)
        progress.update(NS, pub_step, "done", f"Post ID: {post_id}")

        result = {"success": True, "post_id": post_id, "type": "carousel", "items": n,
                  "note": after_publish(post_id, opts, GRAPH_BASE, access_token)}
        progress.finish(NS, result)
        return result

    except Exception as exc:
        # Mark every still-active or pending step as error
        state = progress.read(NS)
        for idx, step in enumerate(state.get("steps", [])):
            if step["status"] in ("active", "pending"):
                progress.update(NS, idx, "error", str(exc)[:120])
        progress.fail(NS, str(exc))
        return {"success": False, "error": str(exc)}
