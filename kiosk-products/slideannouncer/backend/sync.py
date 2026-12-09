"""Slide sync daemon — polls `GET /api/slide-announcers/shows` on a 60s
baseline (see MULTI_SHOW_IMPLEMENTATION.md and SLIDE_ANNOUNCER.md, "Slide
sync daemon") and maintains the on-disk multi-show cache the kiosk frontend
(frontend/src/views/Slideshow.vue and MenuOverlay.vue, served via
`GET /api/local/slideshow` in main.py) renders from.

Runs as a background asyncio task inside this backend, alongside
heartbeat.py (same lifespan-task pattern in main.py, same "a bug here must
never take the backend down" rule) — not a separate systemd timer, for the
same reasons heartbeat.py gives.

Every entity now has one or more named, orderable "shows" instead of one
flat slide list. The `/shows` endpoint returns every show belonging to the
device's paired entity, each already server-resolved for order (every
language is included; the device filters, see main.py) — **no `sort_order` field is provided**, on either the show list
or a show's `slides` array: array order is display order, period.

"New/changed" for a given slide is detected the same way it always was —
by comparing `file_url` (and, separately, `overlay_url`) against the
last-known value for that slide id, flattened across all shows so a slide
that appears in more than one show is only downloaded once per cycle
(`_flatten`/`downloaded_this_cycle` below) — the app never mutates a
slide's stored file in place without changing its storage path, so a URL
change is a reliable proxy for "content changed" without a real version
field.

A slide may have no image at all (`file_url` null: overlay and/or widgets
only, or just an invisible placeholder). It has no cached base file
(`local_filename` None), and the playlist keeps it only if it has an overlay
or widgets to show.

`overlay_url` is a slide's optional 'slide-overlay' media (made in the
overlay editor or uploaded from the Media Manager), cached as
`<id>-overlay.<ext>` and drawn over the slide by Slideshow.vue. A slide's
`widgets` (live overlay widgets placed in the editor) ride along in its
manifest entry; the bundles they need are mirrored by widgets.py, and
the playlist only lists placements whose bundle is on disk.

A show's optional `frame` (a background image/video under every slide, and
an overlay image + widgets over every slide) rides along in the show's
manifest entry: its two files are cached as `show-<id>-base.<ext>` and
`show-<id>-overlay.<ext>` (a YouTube background is only a URL, nothing to
cache), and the playlist's `frame` is what Slideshow.vue
mounts once, outside the per-slide fade. With a background *video* the
server sends no video slides at all (never two videos at once); the
playlist builder drops any that linger from an older sync as well.

Failure handling mirrors heartbeat.py: a network/timeout error leaves the
last-synced manifest, media, and settings on disk untouched (the kiosk
keeps showing cached slides) and only updates sync-status.json's
last_error. A 401 means the server explicitly rejected this device's
token (revoked/unpaired from the website) and triggers the same
wipe-and-reboot path as heartbeat.py's 401 handling.

Local `expires_at` is re-checked on every cycle — including ones where the
fetch itself failed or the device is unpaired — so a slide that expires
while the device is offline still drops out of the active playlist on
schedule ("so expiry still works offline" in SLIDE_ANNOUNCER.md).

active-playlist.json's media_url paths (`/media/<file>`) match
system/nginx-slide-announcer.conf's `location /media/ { alias
/data/slides/media/; }`, already provisioned ahead of this daemon existing.
"""
import asyncio
import json
import mimetypes
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

import pairing
import system_control

from . import pinning, srt_sink, widgets

INTERVAL_SECONDS = 60

SLIDES_DIR = Path("/data/slides")
MEDIA_DIR = SLIDES_DIR / "media"
MANIFEST_FILE = SLIDES_DIR / "manifest.json"
SETTINGS_FILE = SLIDES_DIR / "settings.json"
PLAYLIST_FILE = SLIDES_DIR / "active-playlist.json"
# This screen's location for overlay widgets' api.location — its church's,
# else the server's site-wide default, else null (App\Support\WidgetLocation
# on the server). Kept from the last good sync, so it works offline.
LOCATION_FILE = SLIDES_DIR / "location.json"
STATUS_FILE = Path("/data/status/sync-status.json")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, data) -> None:
    """Atomic write (temp file + os.replace) — same rationale as
    pairing.py's device-token write and heartbeat.py's status file: a
    reader (nginx serving media, the kiosk frontend, GET /api/local/status)
    must never observe a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data))
    tmp.chmod(0o644)
    os.replace(tmp, path)


def _read_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError:
        return default


def _write_status(data: dict) -> None:
    _write_json(STATUS_FILE, data)


def read_status() -> dict:
    return _read_json(STATUS_FILE, {
        "implemented": True,
        "last_attempt_at": None,
        "last_success_at": None,
        "last_error": None,
    })


def read_shows() -> list:
    return _read_json(PLAYLIST_FILE, {"shows": []}).get("shows", [])


def read_settings() -> dict:
    return _read_json(SETTINGS_FILE, {})


def read_location():
    return _read_json(LOCATION_FILE, None)


def _flatten(manifest: dict) -> dict:
    """All slide entries across every show, keyed by slide id — used to
    look up a slide's last-known state for diffing/reuse regardless of
    which show(s) it currently belongs to."""
    flat = {}
    for show in manifest.values():
        flat.update(show.get("slides", {}))
    return flat


def _local_filename(slide: dict, suffix: str = "", url_key: str = "file_url", mime_key: str = "mime_type") -> str:
    """<id><suffix>.<ext> — id-keyed so a changed URL for the same slide id
    overwrites the same on-disk file instead of accumulating orphans.
    `suffix` distinguishes a slide's base file (e.g. "3.jpg") from its
    optional overlay (e.g. "3-overlay.png")."""
    ext = Path(urlparse(slide[url_key]).path).suffix
    if not ext:
        ext = mimetypes.guess_extension(slide.get(mime_key) or "") or ""
    return f"{slide['id']}{suffix}{ext}"


async def _sync_thumbnail(client: httpx.AsyncClient, slide: dict, entry: dict, previous) -> None:
    """A video slide's still, cached as <id>-thumb.<ext> for the menu grid
    (an image slide is its own thumbnail, so it costs nothing). Best-effort:
    without it the menu just shows a plain tile."""
    url = slide.get("thumbnail_url")
    if not url or not (slide.get("mime_type") or "").startswith("video/"):
        if previous and previous.get("thumb_local_filename"):
            (MEDIA_DIR / previous["thumb_local_filename"]).unlink(missing_ok=True)
        return
    name = _local_filename({"id": slide["id"], "thumbnail_url": url}, suffix="-thumb", url_key="thumbnail_url") or f"{slide['id']}-thumb.jpg"
    cached = previous.get("thumb_local_filename") if previous else None
    if cached and previous.get("thumbnail_url") == url and (MEDIA_DIR / cached).exists():
        entry["thumb_local_filename"] = cached
        return
    try:
        await _download(client, url, MEDIA_DIR / name)
        entry["thumb_local_filename"] = name
    except httpx.HTTPError:
        if cached:
            entry["thumb_local_filename"] = cached
            # Keep the URL the cached still came from, so the next cycle sees a
            # mismatch and retries rather than trusting a stale file.
            entry["thumbnail_url"] = previous.get("thumbnail_url")


async def _sync_frame_file(client: httpx.AsyncClient, url, previous: dict, key: str, filename: str):
    """One of a frame's two files: returns its local filename (or None if the
    frame no longer has it). `previous` is the last manifest frame, whose
    `<key>_url` / `<key>_local_filename` say what's already cached; a failed
    download keeps the old file and retries next cycle."""
    old_name = previous.get(f"{key}_local_filename")
    if not url:
        if old_name:
            (MEDIA_DIR / old_name).unlink(missing_ok=True)
        return None
    if old_name == filename and previous.get(f"{key}_url") == url and (MEDIA_DIR / filename).exists():
        return filename
    try:
        await _download(client, url, MEDIA_DIR / filename)
    except httpx.HTTPError:
        return old_name if old_name and (MEDIA_DIR / old_name).exists() else None
    if old_name and old_name != filename:
        (MEDIA_DIR / old_name).unlink(missing_ok=True)
    return filename


async def _sync_frame_audio(client: httpx.AsyncClient, show_id: str, audio, previous) -> dict | None:
    """The show's background-music playlist, each track cached under a name
    keyed by its library item id (so reordering or swapping tracks never
    reuses a stale file). Tracks the server dropped lose their cached file."""
    old = {t["id"]: t for t in (previous or {}).get("tracks", []) if t.get("id") is not None}
    tracks = []
    for track in (audio or {}).get("tracks", []):
        ext = Path(urlparse(track["url"]).path).suffix or mimetypes.guess_extension(track.get("mime_type") or "") or ""
        name = f"show-{show_id}-audio-{track['id']}{ext}"
        prev = old.get(track["id"]) or {}
        local = await _sync_frame_file(
            client, track["url"],
            {"audio_url": prev.get("url"), "audio_local_filename": prev.get("local_filename")},
            "audio", name,
        )
        tracks.append({"id": track["id"], "url": track["url"], "local_filename": local})
    keep = {t["local_filename"] for t in tracks if t["local_filename"]}
    for prev in old.values():
        if prev.get("local_filename") and prev["local_filename"] not in keep:
            (MEDIA_DIR / prev["local_filename"]).unlink(missing_ok=True)
    if not tracks:
        return None
    return {"volume": int(audio.get("volume", 100)), "shuffle": bool(audio.get("shuffle")), "tracks": tracks}


async def _sync_frame(client: httpx.AsyncClient, show_id: str, frame, previous) -> dict | None:
    """The show's frame as a manifest entry, with its files cached, or None."""
    previous = previous or {}
    frame = frame or {}
    ident = {"id": f"show-{show_id}", **frame}
    base_name = _local_filename(ident, suffix="-base") if frame.get("file_url") else None
    overlay_name = _local_filename(ident, suffix="-overlay", url_key="overlay_url", mime_key="overlay_mime_type") if frame.get("overlay_url") else None

    base = await _sync_frame_file(client, frame.get("file_url"), previous, "base", base_name)
    overlay = await _sync_frame_file(client, frame.get("overlay_url"), previous, "overlay", overlay_name)
    audio = await _sync_frame_audio(client, show_id, frame.get("audio"), previous.get("audio"))
    if not frame:
        return None

    return {
        "audio": audio,
        "base_url": frame.get("file_url"),
        "base_local_filename": base,
        "mime_type": frame.get("mime_type"),
        # A YouTube background is just a server-built embed URL (nothing to
        # cache); the kiosk checks it before mounting an iframe.
        "youtube_url": frame.get("youtube_url"),
        # A live channel ({kind: iframe|hls, url, muted}) likewise streams
        # straight from the broadcaster; ShowFrameLayer.vue checks its URL.
        "channel": frame.get("channel"),
        "overlay_url": frame.get("overlay_url"),
        "overlay_local_filename": overlay,
        "overlay_media_id": frame.get("overlay_media_id"),
        "widgets": frame.get("widgets") or [],
    }


def _frame_files(frame) -> list:
    frame = frame or {}
    audio = [t.get("local_filename") for t in (frame.get("audio") or {}).get("tracks", [])]
    return [name for name in (frame.get("base_local_filename"), frame.get("overlay_local_filename"), *audio) if name]


def _playlist_frame(frame, widget_index: dict):
    """A show's frame for the kiosk: only the parts whose file is on disk
    (widgets: whose bundle is mirrored), or None if nothing is left."""
    if not frame:
        return None
    base = frame.get("base_local_filename")
    overlay = frame.get("overlay_local_filename")
    base_ok = bool(base) and (MEDIA_DIR / base).exists()
    overlay_ok = bool(overlay) and (MEDIA_DIR / overlay).exists()
    placements = widgets.placements_for_playlist(frame, widget_index)
    youtube = frame.get("youtube_url")
    channel = frame.get("channel") or None
    # Background music: only the tracks whose file is on disk.
    audio = frame.get("audio") or {}
    tracks = [{"url": f"/media/{t['local_filename']}"} for t in audio.get("tracks", [])
              if t.get("local_filename") and (MEDIA_DIR / t["local_filename"]).exists()]
    if not (base_ok or overlay_ok or placements or youtube or channel or tracks):
        return None
    return {
        "audio": {"tracks": tracks, "volume": audio.get("volume", 100), "shuffle": bool(audio.get("shuffle"))} if tracks else None,
        "youtube_url": youtube,
        "channel": channel,
        "media_url": f"/media/{base}" if base_ok else None,
        "mime_type": frame.get("mime_type") if base_ok else None,
        "overlay_media_url": f"/media/{overlay}" if overlay_ok else None,
        "widgets": placements,
    }


def _is_expired(entry: dict, now: datetime) -> bool:
    expires_at = entry.get("expires_at")
    if not expires_at:
        return False
    return datetime.fromisoformat(expires_at.replace("Z", "+00:00")) <= now


async def _download(client: httpx.AsyncClient, url: str, dest: Path) -> None:
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    async with client.stream("GET", url, timeout=30) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as f:
            async for chunk in resp.aiter_bytes():
                f.write(chunk)
    os.replace(tmp, dest)


def _build_active_playlist(manifest: dict) -> list:
    now = datetime.now(timezone.utc)
    # Mirrored widget bundles — read from disk, so an offline rebuild
    # keeps every widget whose code is already here.
    widget_index = widgets.read_index()
    shows = []
    for show_id, show in manifest.items():
        frame = _playlist_frame(show.get("frame"), widget_index)
        # A background video plays alone — never two videos at once.
        skip_video = bool(frame and ((frame["mime_type"] or "").startswith("video/") or frame["youtube_url"] or frame["channel"]))
        slides = []
        # dict insertion order (preserved through json dump/load) is the
        # server's display order for this show — no sort key to apply.
        for entry in show.get("slides", {}).values():
            if _is_expired(entry, now):
                continue
            if skip_video and (entry.get("mime_type") or "").startswith("video/"):
                continue
            base = entry.get("local_filename")
            base_ok = bool(base) and (MEDIA_DIR / base).exists()
            overlay = entry.get("overlay_local_filename")
            overlay_ok = bool(overlay) and (MEDIA_DIR / overlay).exists()
            placements = widgets.placements_for_playlist(entry, widget_index)
            # A slide with no image still plays if it has an overlay or
            # widgets; one with nothing to show is left out (an invisible
            # placeholder on the server).
            if not (base_ok or overlay_ok or placements):
                continue
            thumb = entry.get("thumb_local_filename")
            slides.append({
                "id": entry["id"],
                "title": entry.get("title"),
                # A video's still, for the menu grid (an image slide is its own).
                "thumb_url": f"/media/{thumb}" if thumb and (MEDIA_DIR / thumb).exists() else None,
                # Language code (None = untagged, shows for everyone). Every
                # language is synced; main.py's slideshow() filters by the
                # device's current language at read time.
                "language": entry.get("language"),
                "media_url": f"/media/{base}" if base_ok else None,
                "mime_type": entry.get("mime_type") if base_ok else None,
                "video_playback_mode": entry.get("video_playback_mode"),
                # This slide's own time in this show (None = the show's delay).
                "delay_seconds": entry.get("delay_seconds"),
                # A silent library backdrop: played muted, and the show's music keeps going.
                "video_muted": bool(entry.get("video_muted")),
                "overlay_media_url": f"/media/{overlay}" if overlay_ok else None,
                "widgets": placements,
            })
        shows.append({
            "id": show_id,
            "name": show.get("name"),
            "is_main": bool(show.get("is_main")),
            "is_channel": bool(show.get("is_channel")),
            # 'menu' = a grid to pick a slide from, played once (see Slideshow.vue).
            "play_mode": show.get("play_mode") or "sequence",
            "delay_seconds": show.get("delay_seconds"),
            "slides": slides,
            "frame": frame,
        })
    return shows


async def sync_once() -> None:
    """Runs one sync cycle. If unpaired, still rebuilds the active
    playlist from whatever manifest is on disk so local expiry keeps
    working even without a server round trip."""
    manifest = _read_json(MANIFEST_FILE, {})

    token = pairing.read_device_token()
    if not token:
        _write_json(PLAYLIST_FILE, {"shows": _build_active_playlist(manifest)})
        return

    server_url = pairing.read_server_url()  # widget bundle URLs are validated against it

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                pairing.api_url("shows"),
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.RequestError as exc:
        _write_status({"last_attempt_at": _now_iso(), "last_error": str(exc)})
        _write_json(PLAYLIST_FILE, {"shows": _build_active_playlist(manifest)})
        return

    if resp.status_code == 401:
        pairing.unpair_and_wipe()
        _write_status({"last_attempt_at": _now_iso(), "last_error": "revoked"})
        await system_control.reboot()
        return

    if resp.status_code >= 400:
        _write_status({"last_attempt_at": _now_iso(), "last_error": f"HTTP {resp.status_code}"})
        _write_json(PLAYLIST_FILE, {"shows": _build_active_playlist(manifest)})
        return

    body = resp.json()
    shows_resp = body.get("shows", [])
    settings = body.get("settings", {})
    # Web-edited LAN Video Receiver settings ride along here too, so they
    # land within one sync interval instead of waiting for the 5-minute
    # heartbeat — see srt_sink.py's SERVER_EDITABLE_FIELDS.
    srt_sink.apply_server_config(body.get("srt_sink_config"))

    old_flat = _flatten(manifest)
    seen_slide_ids = set()
    downloaded_this_cycle = {}
    new_manifest = {}

    async with httpx.AsyncClient(timeout=30) as client:
        for show in shows_resp:
            show_id = str(show["id"])
            slides_manifest = {}

            for slide in show.get("slides", []):
                slide_id = str(slide["id"])
                seen_slide_ids.add(slide_id)

                if slide_id in downloaded_this_cycle:
                    slides_manifest[slide_id] = downloaded_this_cycle[slide_id]
                    continue

                # A slide with no image (overlay/widgets only) has no file_url.
                file_url = slide.get("file_url")
                local_filename = _local_filename(slide) if file_url else None
                previous = old_flat.get(slide_id)
                changed = bool(file_url) and (previous is None or previous.get("file_url") != file_url)
                if not file_url and previous and previous.get("local_filename"):
                    # The image was removed from this slide server-side.
                    (MEDIA_DIR / previous["local_filename"]).unlink(missing_ok=True)

                if changed:
                    try:
                        await _download(client, file_url, MEDIA_DIR / local_filename)
                    except httpx.HTTPError:
                        # Keep whatever was already cached for this id rather
                        # than dropping the slide over one bad download — it'll
                        # retry next cycle since `changed` will still be true.
                        if previous:
                            slides_manifest[slide_id] = previous
                            downloaded_this_cycle[slide_id] = previous
                        continue

                entry = {**slide, "id": slide_id, "local_filename": local_filename}

                # Optional 'slide-overlay' media — cached alongside the base
                # file and drawn over it by Slideshow.vue.
                overlay_url = slide.get("overlay_url")
                if overlay_url:
                    overlay_filename = _local_filename(slide, suffix="-overlay", url_key="overlay_url", mime_key="overlay_mime_type")
                    overlay_changed = previous is None or previous.get("overlay_url") != overlay_url
                    if overlay_changed:
                        try:
                            await _download(client, overlay_url, MEDIA_DIR / overlay_filename)
                            entry["overlay_local_filename"] = overlay_filename
                        except httpx.HTTPError:
                            # Same "keep the cached one, retry next cycle" rule
                            # as the base file above.
                            if previous and previous.get("overlay_local_filename"):
                                entry["overlay_local_filename"] = previous["overlay_local_filename"]
                    else:
                        entry["overlay_local_filename"] = previous.get("overlay_local_filename")
                elif previous and previous.get("overlay_local_filename"):
                    # Overlay was removed from this slide server-side — drop the
                    # now-orphaned cached file.
                    (MEDIA_DIR / previous["overlay_local_filename"]).unlink(missing_ok=True)

                await _sync_thumbnail(client, slide, entry, previous)

                slides_manifest[slide_id] = entry
                downloaded_this_cycle[slide_id] = entry

            # A slide in several shows is downloaded once and its entry reused,
            # but its time is per show: re-apply this show's own value (on a
            # copy, so the shared entry isn't altered for the other shows).
            for slide in show.get("slides", []):
                slide_id = str(slide["id"])
                if slide_id in slides_manifest:
                    slides_manifest[slide_id] = {**slides_manifest[slide_id], "delay_seconds": slide.get("delay_seconds")}

            new_manifest[show_id] = {
                "name": show.get("name"),
                "is_main": bool(show.get("is_main")),
                # A live channel from the catalog, offered as a slide-less
                # show (the remote menu groups these under "Live Channels").
                "is_channel": bool(show.get("is_channel")),
                "play_mode": show.get("play_mode") or "sequence",
                # Seconds each slide holds; a slide's own delay_seconds overrides it.
                "delay_seconds": show.get("delay_seconds"),
                "slides": slides_manifest,
                "frame": await _sync_frame(client, show_id, show.get("frame"), manifest.get(show_id, {}).get("frame")),
            }

        # Widget bundles the synced slides place (see widgets.py).
        await widgets.mirror(client, body.get("widgets", []), server_url)

    # Slides no longer present in any current show — deleted, expired,
    # reassigned, or belonging only to a show that disappeared entirely
    # (deleted server-side, or swept by shows:prune-empty) — lose their
    # cached media, same as the old flat-list behavior.
    for slide_id, entry in old_flat.items():
        if slide_id not in seen_slide_ids:
            if entry.get("local_filename"):
                (MEDIA_DIR / entry["local_filename"]).unlink(missing_ok=True)
            if entry.get("overlay_local_filename"):
                (MEDIA_DIR / entry["overlay_local_filename"]).unlink(missing_ok=True)
            if entry.get("thumb_local_filename"):
                (MEDIA_DIR / entry["thumb_local_filename"]).unlink(missing_ok=True)

    # A show that disappeared entirely takes its frame files with it.
    for show_id, show in manifest.items():
        if show_id not in new_manifest:
            for name in _frame_files(show.get("frame")):
                (MEDIA_DIR / name).unlink(missing_ok=True)

    _write_json(MANIFEST_FILE, new_manifest)
    _write_json(SETTINGS_FILE, settings)
    _write_json(LOCATION_FILE, body.get("location"))
    _write_json(PLAYLIST_FILE, {"shows": _build_active_playlist(new_manifest)})
    _write_status({"last_attempt_at": _now_iso(), "last_success_at": _now_iso(), "last_error": None})

    # Only clear a stale pin after a *successful* sync — an offline kiosk
    # must keep playing whatever it last had, including a pinned one-off
    # show, rather than reverting to Main just because it couldn't reach
    # the server to confirm the show still exists.
    pinned = pinning.read_pinned_show_id()
    if pinned and pinned not in new_manifest:
        pinning.write_pinned_show_id(None)


async def run_forever() -> None:
    while True:
        try:
            await sync_once()
        except Exception as exc:  # a bug here must never take the backend down
            _write_status({"last_attempt_at": _now_iso(), "last_error": f"unexpected: {exc}"})
        await asyncio.sleep(INTERVAL_SECONDS)
