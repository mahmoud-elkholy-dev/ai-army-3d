"""Live YouTube channel telemetry for the command room's big screen.

The numbers come from two public YouTube surfaces, so no API key or OAuth
consent is needed:

* the channel's `/about` page (subscribers, total views, video count)
* the channel's public videos feed (latest uploads with their view counts)

Every successful poll is stored as a snapshot in SQLite so the screen can show
real growth over time instead of a single frozen number.
"""
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import httpx

from app import db

CHANNEL_ID = os.getenv("YT_CHANNEL_ID", "UCKjtPjHD2577lhRNO5DkV5A")
CHANNEL_URL = f"https://www.youtube.com/channel/{CHANNEL_ID}"
ABOUT_URL = f"{CHANNEL_URL}/about"
FEED_URL = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"
CACHE_SECONDS = int(os.getenv("YT_CACHE_SECONDS", "300"))
SNAPSHOT_MIN_GAP_MINUTES = int(os.getenv("YT_SNAPSHOT_GAP_MINUTES", "20"))

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_cache = {"payload": None, "fetched_at": 0.0}
_lock = threading.Lock()


# ---------------------------------------------------------------- parsing ----
def _to_int(text):
    """'2,685 views' / '1.2K subscribers' / 'No views' -> int or None."""
    if not text:
        return None
    cleaned = str(text).replace(",", "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*([KMB])?", cleaned, re.IGNORECASE)
    if not m:
        return None
    value = float(m.group(1))
    mult = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}.get((m.group(2) or "").lower())
    if mult:
        value *= mult
    return int(round(value))


def _grab(pattern, html):
    m = re.search(pattern, html)
    return m.group(1) if m else None


def _fetch(url):
    with httpx.Client(
        timeout=15.0,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
    ) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp.text


def fetch_channel_meta():
    html = _fetch(ABOUT_URL)
    subs_text = _grab(r'"subscriberCountText":"([^"]+)"', html)
    views_text = _grab(r'"viewCountText":"([^"]+)"', html)
    videos_text = _grab(r'"videoCountText":"([^"]+)"', html)
    if subs_text is None and views_text is None:
        raise ValueError("channel about page did not contain channel stats")
    handle = _grab(r'"canonicalChannelUrl":"https?://[^/"]+/(@[\w.\-]+)"', html)
    return {
        "id": CHANNEL_ID,
        "title": _grab(r'<meta property="og:title" content="([^"]*)"', html) or "The Returning Almanac",
        "handle": handle,
        "url": CHANNEL_URL,
        "subscribers": _to_int(subs_text),
        "views": _to_int(views_text),
        "videos": _to_int(videos_text),
        "joined": (_grab(r'"joinedDateText":\{"content":"([^"]+)"', html) or "").replace("Joined ", ""),
        "country": _grab(r'"country":"([^"]+)"', html) or "",
        "raw": {"subscribers": subs_text, "views": views_text, "videos": videos_text},
    }


_views_cache = {}      # video_id -> (fetched_at_epoch, views_or_None)
_VIEWS_TTL = 15 * 60


def fetch_video_views(video_id):
    """Real view count from the public watch page (the feed reports 0 for Shorts)."""
    cached = _views_cache.get(video_id)
    if cached and time.time() - cached[0] < _VIEWS_TTL:
        return cached[1]
    views = None
    try:
        html = _fetch(f"https://www.youtube.com/watch?v={video_id}")
        m = re.search(r'"viewCount":\{"simpleText":"([^"]+)"', html) or re.search(r'"viewCount":\{"videoViewCountRenderer":\{"viewCount":\{"simpleText":"([^"]+)"', html)
        if m:
            views = _to_int(m.group(1))
    except Exception:
        views = None
    _views_cache[video_id] = (time.time(), views)
    return views


def enrich_views(videos, limit=8):
    todo = [v for v in videos[:limit] if v.get("id")]
    if not todo:
        return videos
    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(pool.map(lambda v: fetch_video_views(v["id"]), todo))
    for video, views in zip(todo, counts):
        video["views"] = views
        video["views_known"] = views is not None
    for v in videos:
        v.setdefault("views_known", v.get("views") is not None and v.get("views") != 0)
    return videos


NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}


def fetch_recent_videos(limit=15):
    xml_text = _fetch(FEED_URL)
    root = ET.fromstring(xml_text)
    now = datetime.now(timezone.utc)
    videos = []
    for entry in root.findall("atom:entry", NS):
        video_id = entry.findtext("yt:videoId", default="", namespaces=NS)
        title = entry.findtext("atom:title", default="", namespaces=NS)
        published = entry.findtext("atom:published", default="", namespaces=NS)
        stats = entry.find("media:group/media:statistics", NS)
        raw_views = stats.get("views") if stats is not None else None
        views = _to_int(raw_views) if raw_views else None
        age_hours = None
        if published:
            try:
                dt = datetime.fromisoformat(published.replace("Z", "+00:00"))
                age_hours = round((now - dt).total_seconds() / 3600.0, 1)
            except ValueError:
                dt = None
        videos.append(
            {
                "id": video_id,
                "title": title,
                "url": f"https://www.youtube.com/shorts/{video_id}",
                "published": published,
                "views": views,
                "age_hours": age_hours,
            }
        )
    return enrich_views(videos[:limit])


# --------------------------------------------------------------- assembly ----
def _deltas(history, live):
    """Growth since ~24h and ~7d ago, from stored snapshots."""
    def _since(hours):
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        older = [row for row in history if _parse_ts(row["ts"]) <= cutoff]
        if not older:
            return None
        ref = older[-1]
        out = {
            "views": None if live.get("views") is None else live["views"] - int(ref["views"] or 0),
            "subscribers": None if live.get("subscribers") is None else live["subscribers"] - int(ref["subscribers"] or 0),
            "videos": None if live.get("videos") is None else live["videos"] - int(ref["videos"] or 0),
        }
        return out

    return {"h24": _since(24), "d7": _since(24 * 7)}


def _parse_ts(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def _history_points(history, limit=48):
    return [
        {"ts": row["ts"], "views": row["views"], "subscribers": row["subscribers"], "videos": row["videos"]}
        for row in history[-limit:]
    ]


def _stale_payload(reason):
    """Last known numbers when YouTube cannot be reached."""
    latest = db.latest_channel_snapshot()
    history = db.channel_history(hours=24 * 7)
    return {
        "channel": {"id": CHANNEL_ID, "title": "The Returning Almanac", "handle": None, "url": CHANNEL_URL,
                    "joined": "", "country": ""},
        "live": {
            "subscribers": int(latest["subscribers"]) if latest else None,
            "views": int(latest["views"]) if latest else None,
            "videos": int(latest["videos"]) if latest else None,
        },
        "deltas": _deltas(history, {"subscribers": int(latest["subscribers"]) if latest else None,
                                    "views": int(latest["views"]) if latest else None,
                                    "videos": int(latest["videos"]) if latest else None}),
        "recent": [],
        "history": _history_points(history),
        "updated_at": latest["ts"] if latest else None,
        "stale": True,
        "error": reason,
        "source": "youtube-public",
    }


def build_payload():
    meta = fetch_channel_meta()
    try:
        recent = fetch_recent_videos()
    except Exception:  # feed failing should not blank the screen
        recent = []
    live = {k: meta.get(k) for k in ("subscribers", "views", "videos")}
    db.record_channel_snapshot(live.get("subscribers"), live.get("views"), live.get("videos"),
                               min_gap_minutes=SNAPSHOT_MIN_GAP_MINUTES)
    history = db.channel_history(hours=24 * 7)
    channel = {k: meta.get(k) for k in ("id", "title", "handle", "url", "joined", "country")}
    return {
        "channel": channel,
        "live": live,
        "raw": meta.get("raw", {}),
        "deltas": _deltas(history, live),
        "recent": recent,
        "history": _history_points(history),
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "stale": False,
        "source": "youtube-public",
    }


def get_channel_stats(force=False):
    """Cached channel telemetry; falls back to the last stored snapshot."""
    now = time.time()
    with _lock:
        cached = _cache["payload"]
        if not force and cached and now - _cache["fetched_at"] < CACHE_SECONDS:
            return cached
    try:
        payload = build_payload()
    except Exception as exc:  # network block, layout change, offline
        payload = _stale_payload(f"{type(exc).__name__}: {exc}")
    with _lock:
        _cache["payload"] = payload
        _cache["fetched_at"] = now
    return payload


def agent_brief(max_videos=8):
    """A compact, timestamped channel brief for the agents' system prompts.

    Only measured figures are listed; the instruction tells the agent to say so
    when something is not in here rather than guessing.
    """
    data = get_channel_stats()
    live = data.get("live") or {}
    recent = data.get("recent") or []
    if live.get("subscribers") is None and live.get("views") is None and not recent:
        return ""
    lines = []
    stamp = data.get("updated_at") or "unknown"
    state = "stale (last stored reading)" if data.get("stale") else "live"
    lines.append("LIVE CHANNEL DATA for The Returning Almanac (YouTube, public figures, "
                 f"fetched {stamp}, {state}):")
    lines.append(f"- Subscribers: {live.get('subscribers')}")
    lines.append(f"- Total channel views: {live.get('views')}")
    lines.append(f"- Published videos: {live.get('videos')}")
    d24 = (data.get("deltas") or {}).get("h24")
    if d24 and d24.get("views") is not None:
        lines.append(f"- Views gained in the last 24h: {d24['views']} (subscribers {d24.get('subscribers')})")
    else:
        lines.append("- 24h growth: not available yet (the office started tracking snapshots today)")
    if recent:
        lines.append("- Latest uploads (views now, age):")
        for v in recent[:max_videos]:
            age = v.get("age_hours")
            age_txt = f"{age}h old" if age is not None else "age unknown"
            views_txt = f"{v['views']} views" if v.get("views") is not None else "views not available"
            lines.append(f"  * {v.get('title')} — {views_txt}, {age_txt}, {v.get('url')}")
    lines.append(
        "Use only these numbers when you talk about the channel, and quote the fetch time. "
        "Watch time, average view duration, retention, traffic sources, revenue, impressions and "
        "real-time per-minute figures are NOT in the office data: if you are asked for one, say plainly "
        "that it is not available here and say what is, instead of estimating or inventing a number."
    )
    return "\n".join(lines)
