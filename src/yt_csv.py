"""
src/yt_csv.py — YouTube bulk helpers:
  • youtube-upload.csv → per-video metadata (title, description, tags, week, order)
  • zip import (flattens the youtube/ folder)
  • "one per day" publish dates
  • status check: scheduled videos still private after publishAt (unverified API project)
CSV header: file,week,order,title,description,tags,music  (UTF-8, quoted multiline ok)
"""

import csv
import datetime as dt
import zipfile
from pathlib import Path

from src.natsort import natkey

CSV_NAME = "youtube-upload.csv"


def read_csv(folder: Path) -> list[dict]:
    p = folder / CSV_NAME
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8-sig") as f:
        return [{k.strip().lower(): (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]


def apply(meta: dict, videos: list[Path], overwrite: bool = False) -> dict:
    """Fill meta from the CSV. Returns {filled, rows, unmatched_rows, videos_without_row}."""
    rows = read_csv(videos[0].parent) if videos else []
    names = {v.name: v for v in videos}
    filled, seen = 0, set()
    for r in rows:
        fn = Path(r.get("file", "")).name
        if fn not in names:
            continue
        seen.add(fn)
        m = meta.setdefault(fn, {})
        try:
            m["week"], m["order"] = int(r.get("week") or 0), int(r.get("order") or 0)
        except ValueError:
            m["week"], m["order"] = r.get("week"), r.get("order")
        if r.get("music"):
            m["music"] = r["music"]
        if overwrite or not (m.get("title") or "").strip():
            m.update(title=r.get("title", ""), description=r.get("description", ""),
                     tags_str=", ".join(t.strip() for t in r.get("tags", "").split(",") if t.strip()),
                     csv=True)
            filled += 1
    return {"filled": filled, "rows": len(rows),
            "unmatched_rows": [Path(r.get("file", "")).name for r in rows
                               if Path(r.get("file", "")).name not in names],
            "videos_without_row": [v.name for v in videos if v.name not in seen]}


def ordered(videos: list[Path], meta: dict) -> list[Path]:
    """CSV week → order, then natural filename order."""
    def key(v):
        m = meta.get(v.name, {})
        has = isinstance(m.get("week"), int) and isinstance(m.get("order"), int)
        return (0 if has else 1, m.get("week", 0) if has else 0, m.get("order", 0) if has else 0, natkey(v.name))
    return sorted(videos, key=key)


def one_per_day(n: int, start: dt.date, at: dt.time, per_day: int = 1,
                weekdays: set[int] | None = None) -> list[dt.datetime]:
    """n local datetimes: per_day posts per allowed weekday (Mon=0), extra posts 3 h apart."""
    weekdays = weekdays if weekdays else set(range(7))
    out, day = [], start
    while len(out) < n:
        if day.weekday() in weekdays:
            for k in range(per_day):
                if len(out) < n:
                    out.append(dt.datetime.combine(day, at).astimezone() + dt.timedelta(hours=3 * k))
        day += dt.timedelta(days=1)
    return out


def to_utc(local: dt.datetime) -> str:
    return local.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def import_zip(src, name: str, dest_root: Path, dest: Path | None = None) -> Path:
    """Unzip (path or bytes) into `dest` (default input_youtube/<zip name>/), flattening folders.
    Existing files are kept."""
    import io
    dest = dest or dest_root / Path(name).stem
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(src) if isinstance(src, bytes) else src) as z:
        for info in z.infolist():
            fn = Path(info.filename).name
            if info.is_dir() or not fn or fn.startswith(".") or "__MACOSX" in info.filename:
                continue
            target = dest / fn
            if target.exists() and target.stat().st_size == info.file_size:
                continue                                  # re-import: keep what's there
            import shutil
            with z.open(info) as fin, open(target, "wb") as out:
                shutil.copyfileobj(fin, out, 1 << 20)
    return dest


def still_private(items: list[dict]) -> list[dict]:
    """Done items whose publishAt has passed but YouTube still shows them private (1 unit/50 videos)."""
    from src.youtube_publisher import get_service
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    due = [it for it in items if it["status"] == "done" and it["url"]
           and (it["meta"].get("publish_at") or "9") < now]
    out = []
    by_acct: dict[str, list] = {}
    for it in due:
        by_acct.setdefault(it["meta"].get("account") or "default", []).append(it)
    for acct, its in by_acct.items():
        yt = get_service(acct)
        ids = {it["url"].rstrip("/").split("/")[-1].split("=")[-1]: it for it in its}
        keys = list(ids)
        for i in range(0, len(keys), 50):
            resp = yt.videos().list(part="status", id=",".join(keys[i:i + 50])).execute()
            for v in resp.get("items", []):
                if v["status"].get("privacyStatus") == "private":
                    out.append(ids[v["id"]])
    return out
