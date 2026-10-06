"""
Download media files and register them in the project database.

Files are stored under <media root>/<platform>/<owner_type>/<owner_id>/, where the media root is
`storage.media.path` of the project (by default {base}/media, but it can be another disk). Every
file has a row
in the `media` table (see store/sqlite.py) with its owner, role, sha256 and run id. A file is
never kept on disk without its database row.

- Post and comment media are downloaded once: if the media id already has a file, it is skipped.
- Account media (avatar, banner) are checked on every run; a new file is kept only when the
  content (sha256) changed, so the history of avatars is preserved without duplicates.
"""

from __future__ import annotations

import hashlib
import mimetypes
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import requests

from umucollect.config.schema import MediaConfig
from umucollect.media.extract import MediaRef
from umucollect.store import SQLiteStore

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) UMUCollect/0.1"
CHUNK_SIZE = 1024 * 1024

ROLE_TYPES = {
    "avatar": "images",
    "banner": "images",
    "image": "images",
    "gif": "images",
    "thumbnail": "thumbnails",
    "cover": "thumbnails",
    "video": "videos",
    "video_track": "videos",
    "audio": "audio",
    "audio_track": "videos",
    "subtitles": "subtitles",
}

EXTENSION_FIXES = {".jpe": ".jpg", ".jpeg": ".jpg", ".mpga": ".mp3", ".bin": ""}


@dataclass
class DownloadResult:
    media_id: str
    status: str  # downloaded | unchanged | exists | skipped | failed
    file_path: str | None = None
    error: str | None = None


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _extension(url: str, mime: str | None) -> str:
    extension = mimetypes.guess_extension(mime.split(";")[0].strip()) if mime else None

    if not extension:
        extension = Path(urlparse(url).path).suffix.lower()

    extension = EXTENSION_FIXES.get(extension or "", extension or "")
    return extension if extension and len(extension) <= 6 else ""


def _relative_path(ref: MediaRef, run_id: str) -> Path:
    directory = Path(ref.platform) / ref.owner_type / ref.owner_id

    if ref.owner_type == "account":
        # One file per distinct version; the run id tells when it was first seen.
        return directory / f"{ref.role}_{run_id}"

    return directory / f"{ref.position:02d}_{ref.role}"


def is_type_enabled(ref: MediaRef, config: MediaConfig) -> bool:
    media_type = ROLE_TYPES.get(ref.role, "images")
    return bool(getattr(config.types, media_type, True))


def download_ref(
    ref: MediaRef,
    *,
    media_root: Path,
    run_id: str,
    store: SQLiteStore,
    config: MediaConfig,
    apify_token: str | None = None,
    session: requests.Session | None = None,
) -> DownloadResult:
    """Download one media file, store it and register it. Never raises for HTTP problems."""
    if ref.owner_type != "account" and store.has_media_file(ref.media_id):
        return DownloadResult(ref.media_id, "exists")

    if not is_type_enabled(ref, config):
        return DownloadResult(ref.media_id, "skipped", error="type disabled in config")

    if ref.downloader == "yt-dlp":
        from umucollect.media.ytdlp import download_with_ytdlp

        return download_with_ytdlp(
            ref, media_root=media_root, run_id=run_id, store=store, config=config
        )

    session = session or requests.Session()
    headers = {"User-Agent": USER_AGENT}

    if apify_token and urlparse(ref.url).hostname == "api.apify.com":
        headers["Authorization"] = f"Bearer {apify_token}"

    max_bytes = (
        config.limits.max_file_size_mb * 1024 * 1024 if config.limits.max_file_size_mb else None
    )

    relative = _relative_path(ref, run_id)
    temporary = media_root / relative.with_name(relative.name + ".part")
    temporary.parent.mkdir(parents=True, exist_ok=True)

    row = {
        "media_id": ref.media_id,
        "platform": ref.platform,
        "owner_type": ref.owner_type,
        "owner_id": ref.owner_id,
        "role": ref.role,
        "position": ref.position,
        "source_url": ref.url,
        "alt_text": ref.alt_text,
        "run_id": run_id,
        "downloaded_at": _utc_now_iso(),
    }

    digest = hashlib.sha256()
    size = 0

    try:
        with session.get(ref.url, headers=headers, stream=True, timeout=(15, 120)) as response:
            response.raise_for_status()
            mime = response.headers.get("Content-Type")

            with temporary.open("wb") as handle:
                for chunk in response.iter_content(CHUNK_SIZE):
                    size += len(chunk)

                    if max_bytes is not None and size > max_bytes:
                        raise _TooLarge(f"larger than {config.limits.max_file_size_mb} MB")

                    digest.update(chunk)
                    handle.write(chunk)

    except _TooLarge as error:
        temporary.unlink(missing_ok=True)
        store.record_media({**row, "status": "skipped", "error": str(error)})
        return DownloadResult(ref.media_id, "skipped", error=str(error))

    except (requests.RequestException, OSError) as error:
        temporary.unlink(missing_ok=True)
        message = f"{type(error).__name__}: {error}"[:500]
        store.record_media({**row, "status": "failed", "error": message})
        return DownloadResult(ref.media_id, "failed", error=message)

    sha256 = digest.hexdigest()
    previous = store.find_media_file(ref.media_id, sha256)

    if previous is not None:
        temporary.unlink(missing_ok=True)
        return DownloadResult(ref.media_id, "unchanged", file_path=previous)

    relative = relative.with_name(relative.name + _extension(ref.url, mime))
    temporary.replace(media_root / relative)

    store.record_media(
        {
            **row,
            "file_path": relative.as_posix(),
            "sha256": sha256,
            "size_bytes": size,
            "mime": mime,
            "status": "ok",
            "error": None,
        }
    )

    return DownloadResult(ref.media_id, "downloaded", file_path=relative.as_posix())


class _TooLarge(Exception):
    pass
