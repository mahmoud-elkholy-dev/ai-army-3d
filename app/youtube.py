"""YouTube channel link: OAuth (offline access), video upload, and analytics.

The refresh token, the OAuth client secret and the admin token live in one JSON
file outside the repository (default ``~/.aiarmy/youtube_oauth.json``, mode 600),
so that no API response, log line or git commit can leak them. Point
``YOUTUBE_OAUTH_FILE`` elsewhere to move the file.

Nothing in this module ever returns the refresh token, the access token or the
client secret: :func:`status` reports only presence flags and non-secret facts.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

import httpx

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
DATA_API = "https://www.googleapis.com/youtube/v3"
UPLOAD_API = "https://www.googleapis.com/upload/youtube/v3"
ANALYTICS_API = "https://youtubeanalytics.googleapis.com/v2"

DEFAULT_ANALYTICS_METRICS = (
    "views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
    "subscribersGained,subscribersLost,likes,comments,shares"
)

_lock = threading.Lock()


class YouTubeError(RuntimeError):
    """Raised for a missing link, a rejected grant or an API error."""


# ---------------------------------------------------------------- secret file
def token_path() -> Path:
    raw = os.environ.get("YOUTUBE_OAUTH_FILE")
    return Path(raw).expanduser() if raw else Path.home() / ".aiarmy" / "youtube_oauth.json"


def load() -> dict:
    path = token_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(data: dict) -> None:
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    os.chmod(path, 0o600)


def configure(client_id: str, client_secret: str, redirect_uri: str, admin_token: str = "") -> None:
    """Store the OAuth client (and optionally the admin token) for this app."""
    data = load()
    data["client_id"] = client_id.strip()
    data["client_secret"] = client_secret.strip()
    data["redirect_uri"] = redirect_uri.strip()
    if admin_token:
        data["admin_token"] = admin_token.strip()
    save(data)


def admin_token() -> str:
    """One admin token for the office's write actions (uploads, deletes)."""
    return (
        os.environ.get("OFFICE_ADMIN_TOKEN")
        or load().get("admin_token")
        or ""
    ).strip()


def _client() -> tuple[str, str]:
    data = load()
    client_id = (os.environ.get("YOUTUBE_CLIENT_ID") or data.get("client_id") or "").strip()
    client_secret = (os.environ.get("YOUTUBE_CLIENT_SECRET") or data.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise YouTubeError("OAuth client is not configured on this server")
    return client_id, client_secret


# ------------------------------------------------------------------- consent
def auth_url(redirect_uri: str, state: str = "office") -> str:
    client_id, _ = _client()
    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    }
    return httpx.URL(AUTH_ENDPOINT, params=query).__str__()


def exchange_code(code: str, redirect_uri: str) -> dict:
    client_id, client_secret = _client()
    with httpx.Client(timeout=30) as client:
        res = client.post(
            TOKEN_ENDPOINT,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
    if res.status_code != 200:
        raise YouTubeError(f"Token exchange failed ({res.status_code}): {_brief(res)}")
    payload = res.json()
    if not payload.get("refresh_token"):
        raise YouTubeError("Google did not return a refresh token; revoke the app's access and consent again")
    data = load()
    data.update(
        {
            "refresh_token": payload["refresh_token"],
            "access_token": payload.get("access_token", ""),
            "access_expires_at": time.time() + int(payload.get("expires_in", 0) or 0),
            "scopes": (payload.get("scope") or " ".join(SCOPES)).split(),
            "redirect_uri": redirect_uri,
            "connected_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        }
    )
    save(data)
    # Record which channel the grant belongs to, so status can show it.
    try:
        info = channel_info()
        data = load()
        data["channel"] = {
            "id": info.get("id", ""),
            "title": info.get("title", ""),
            "subscribers": info.get("subscribers"),
            "views": info.get("views"),
            "videos": info.get("videos"),
        }
        save(data)
    except YouTubeError:
        pass
    return {"connected": True, "scopes": data.get("scopes", [])}


def access_token(force: bool = False) -> str:
    data = load()
    token = data.get("access_token") or ""
    expires_at = float(data.get("access_expires_at") or 0)
    if token and not force and expires_at - 60 > time.time():
        return token
    refresh_token = data.get("refresh_token")
    if not refresh_token:
        raise YouTubeError("The channel is not connected yet")
    client_id, client_secret = _client()
    with httpx.Client(timeout=30) as client:
        res = client.post(
            TOKEN_ENDPOINT,
            data={
                "refresh_token": refresh_token,
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "refresh_token",
            },
        )
    if res.status_code != 200:
        raise YouTubeError(f"Refresh failed ({res.status_code}): {_brief(res)}")
    payload = res.json()
    with _lock:
        data = load()
        data["access_token"] = payload.get("access_token", "")
        data["access_expires_at"] = time.time() + int(payload.get("expires_in", 0) or 0)
        data["last_refresh_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        if payload.get("refresh_token"):
            data["refresh_token"] = payload["refresh_token"]
        if payload.get("scope"):
            data["scopes"] = payload["scope"].split()
        save(data)
    return data["access_token"]


def _headers() -> dict:
    return {"Authorization": f"Bearer {access_token()}"}


def _brief(res: httpx.Response) -> str:
    try:
        body = res.json()
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("status") or "")[:300]
        if isinstance(err, str):
            return err[:300]
        return json.dumps(body)[:300]
    except ValueError:
        return (res.text or "")[:300]


def _get(path: str, params: dict) -> dict:
    with httpx.Client(timeout=30) as client:
        res = client.get(f"{DATA_API}/{path}", params=params, headers=_headers())
    if res.status_code != 200:
        raise YouTubeError(f"{path} failed ({res.status_code}): {_brief(res)}")
    return res.json()


# -------------------------------------------------------------------- status
def status() -> dict:
    data = load()
    channel = data.get("channel") or {}
    return {
        "connected": bool(data.get("refresh_token")),
        "client_configured": bool(data.get("client_id") and data.get("client_secret")),
        "admin_token_set": bool(admin_token()),
        "scopes": data.get("scopes", []),
        "channel": channel or None,
        "connected_at": data.get("connected_at"),
        "last_refresh_at": data.get("last_refresh_at"),
        "redirect_uri": data.get("redirect_uri", ""),
        "token_file": str(token_path()),
    }


# ------------------------------------------------------------- channel stats
def channel_info() -> dict:
    body = _get("channels", {"part": "snippet,statistics", "mine": "true"})
    items = body.get("items") or []
    if not items:
        raise YouTubeError("No channel is attached to the connected Google account")
    item = items[0]
    stats = item.get("statistics", {})
    return {
        "id": item.get("id", ""),
        "title": item.get("snippet", {}).get("title", ""),
        "subscribers": _int(stats.get("subscriberCount")),
        "views": _int(stats.get("viewCount")),
        "videos": _int(stats.get("videoCount")),
    }


def recent_videos(limit: int = 5) -> list:
    body = _get(
        "search",
        {"part": "snippet", "forMine": "true", "type": "video", "order": "date", "maxResults": str(limit)},
    )
    out = []
    for item in body.get("items") or []:
        out.append(
            {
                "id": (item.get("id") or {}).get("videoId", ""),
                "title": item.get("snippet", {}).get("title", ""),
                "published_at": item.get("snippet", {}).get("publishedAt", ""),
            }
        )
    return out


def video_stats(ids: list) -> list:
    if not ids:
        return []
    body = _get("videos", {"part": "snippet,statistics,status", "id": ",".join(ids)})
    out = []
    for item in body.get("items") or []:
        stats = item.get("statistics", {})
        out.append(
            {
                "id": item.get("id", ""),
                "title": item.get("snippet", {}).get("title", ""),
                "published_at": item.get("snippet", {}).get("publishedAt", ""),
                "privacy": item.get("status", {}).get("privacyStatus", ""),
                "views": _int(stats.get("viewCount")),
                "likes": _int(stats.get("likeCount")),
                "comments": _int(stats.get("commentCount")),
            }
        )
    return out


def _int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------- analytics
def analytics(days: int = 28, metrics: str = DEFAULT_ANALYTICS_METRICS, dimensions: str = "") -> dict:
    """Channel analytics for the last ``days`` days, from the YouTube Analytics API."""
    days = max(1, min(int(days or 28), 365))
    end = _dt.date.today()
    start = end - _dt.timedelta(days=days)
    params = {
        "ids": "channel==MINE",
        "startDate": start.isoformat(),
        "endDate": end.isoformat(),
        "metrics": metrics,
    }
    if dimensions:
        params["dimensions"] = dimensions
        params["sort"] = f"-{metrics.split(',')[0]}"
        params["maxResults"] = "25"
    with httpx.Client(timeout=30) as client:
        res = client.get(f"{ANALYTICS_API}/reports", params=params, headers=_headers())
    if res.status_code != 200:
        raise YouTubeError(f"Analytics query failed ({res.status_code}): {_brief(res)}")
    body = res.json()
    headers = [h.get("name", "") for h in body.get("columnHeaders", [])]
    rows = [dict(zip(headers, row)) for row in body.get("rows") or []]
    return {
        "range": {"start": start.isoformat(), "end": end.isoformat()},
        "columns": headers,
        "rows": rows,
        "totals": rows[0] if (rows and not dimensions) else None,
    }


# -------------------------------------------------------------------- upload
def upload_video(
    file_path: str,
    title: str,
    description: str = "",
    privacy: str = "private",
    tags: Optional[list] = None,
    category_id: str = "24",
    publish_at: str = "",
    default_language: str = "",
    made_for_kids: bool = False,
) -> dict:
    """Upload one video with the resumable protocol and return its id and status."""
    path = Path(file_path)
    if not path.is_file():
        raise YouTubeError(f"Video file not found: {file_path}")
    privacy = privacy if privacy in {"private", "unlisted", "public"} else "private"
    size = path.stat().st_size
    snippet = {
        "title": (title or path.stem)[:100],
        "description": description or "",
        "categoryId": category_id or "24",
        "tags": tags or [],
    }
    if default_language:
        snippet["defaultLanguage"] = default_language
        snippet["defaultAudioLanguage"] = default_language
    status = {
        "privacyStatus": privacy,
        "selfDeclaredMadeForKids": bool(made_for_kids),
        "embeddable": True,
    }
    if publish_at:
        # A scheduled publish has to sit behind a private video.
        status["privacyStatus"] = "private"
        status["publishAt"] = publish_at
    metadata = {"snippet": snippet, "status": status}
    with httpx.Client(timeout=120) as client:
        start = client.post(
            f"{UPLOAD_API}/videos",
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers={
                **_headers(),
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(size),
                "X-Upload-Content-Type": "video/*",
            },
            content=json.dumps(metadata).encode(),
        )
        if start.status_code not in (200, 201):
            raise YouTubeError(f"Upload start failed ({start.status_code}): {_brief(start)}")
        upload_url = start.headers.get("location") or start.headers.get("Location")
        if not upload_url:
            raise YouTubeError("Upload start returned no resumable URL")
        with path.open("rb") as handle:
            done = client.put(
                upload_url,
                headers={"Content-Type": "video/*", "Content-Length": str(size)},
                content=handle.read(),
            )
    if done.status_code not in (200, 201):
        raise YouTubeError(f"Upload failed ({done.status_code}): {_brief(done)}")
    body = done.json()
    return {
        "video_id": body.get("id", ""),
        "title": body.get("snippet", {}).get("title", ""),
        "privacy": body.get("status", {}).get("privacyStatus", ""),
        "publish_at": body.get("status", {}).get("publishAt", ""),
        "tags": body.get("snippet", {}).get("tags", []),
        "category_id": body.get("snippet", {}).get("categoryId", ""),
        "made_for_kids": body.get("status", {}).get("madeForKids"),
        "upload_status": body.get("status", {}).get("uploadStatus", ""),
    }


def delete_video(video_id: str) -> dict:
    with httpx.Client(timeout=30) as client:
        res = client.delete(f"{DATA_API}/videos", params={"id": video_id}, headers=_headers())
    if res.status_code not in (200, 204):
        raise YouTubeError(f"Delete failed ({res.status_code}): {_brief(res)}")
    return {"deleted": video_id}


def video_row(video_id: str) -> dict:
    """Read one video back: the fields that decide whether it is really scheduled."""
    params = {
        "id": video_id,
        "part": "snippet,status,contentDetails,processingDetails,statistics",
    }
    with httpx.Client(timeout=30) as client:
        res = client.get(f"{DATA_API}/videos", params=params, headers=_headers())
    if res.status_code != 200:
        raise YouTubeError(f"Read failed ({res.status_code}): {_brief(res)}")
    items = res.json().get("items") or []
    if not items:
        return {"found": False, "video_id": video_id}
    item = items[0]
    sn = item.get("snippet", {})
    st = item.get("status", {})
    cd = item.get("contentDetails", {})
    pd = item.get("processingDetails", {})
    return {
        "found": True,
        "video_id": item.get("id", ""),
        "title": sn.get("title", ""),
        "description": sn.get("description", ""),
        "tags": sn.get("tags", []),
        "category_id": sn.get("categoryId", ""),
        "default_language": sn.get("defaultLanguage", ""),
        "published_at": sn.get("publishedAt", ""),
        "privacy": st.get("privacyStatus", ""),
        "publish_at": st.get("publishAt", ""),
        "upload_status": st.get("uploadStatus", ""),
        "failure_reason": st.get("failureReason", ""),
        "rejection_reason": st.get("rejectionReason", ""),
        "made_for_kids": st.get("madeForKids"),
        "embeddable": st.get("embeddable"),
        "processing": pd.get("processingStatus", ""),
        "duration": cd.get("duration", ""),
        "definition": cd.get("definition", ""),
        "views": item.get("statistics", {}).get("viewCount", "0"),
        "url": f"https://www.youtube.com/watch?v={item.get('id', '')}",
    }


def set_thumbnail(video_id: str, image_path: str, mime: str = "image/jpeg") -> dict:
    """Set a custom thumbnail from an image file (JPEG or PNG, under 2 MB)."""
    path = Path(image_path)
    if not path.is_file():
        raise YouTubeError(f"Image file not found: {image_path}")
    with httpx.Client(timeout=120) as client:
        with path.open("rb") as handle:
            res = client.post(
                f"{UPLOAD_API}/thumbnails/set",
                params={"videoId": video_id},
                headers=_headers(),
                files={"file": (path.name, handle, mime)},
            )
    if res.status_code not in (200, 201):
        raise YouTubeError(f"Thumbnail set failed ({res.status_code}): {_brief(res)}")
    items = res.json().get("items") or []
    thumb = items[0] if items else {}
    return {
        "video_id": video_id,
        "thumbnail": (thumb.get("high") or thumb.get("default") or {}),
        "sizes": sorted((thumb or {}).keys()),
    }


def schedule_video(video_id: str, publish_at: str) -> dict:
    """Set publishAt on an already uploaded private video."""
    # A status update replaces the whole status resource, so send every field we
    # mean to keep: without embeddable here a scheduled video silently becomes
    # non-embeddable.
    body = {
        "id": video_id,
        "status": {
            "privacyStatus": "private",
            "publishAt": publish_at,
            "embeddable": True,
            "selfDeclaredMadeForKids": False,
        },
    }
    with httpx.Client(timeout=30) as client:
        res = client.put(
            f"{DATA_API}/videos",
            params={"part": "status"},
            headers={**_headers(), "Content-Type": "application/json; charset=UTF-8"},
            content=json.dumps(body).encode(),
        )
    if res.status_code not in (200, 201):
        raise YouTubeError(f"Schedule failed ({res.status_code}): {_brief(res)}")
    out = res.json()
    return {
        "video_id": out.get("id", video_id),
        "privacy": out.get("status", {}).get("privacyStatus", ""),
        "publish_at": out.get("status", {}).get("publishAt", ""),
        "upload_status": out.get("status", {}).get("uploadStatus", ""),
    }
