"""
Download full videos and subtitles with yt-dlp (YouTube).

The video is downloaded first (best quality up to `media.ytdlp.max_height`, video and audio merged
into mp4). Subtitles, including automatic captions, are downloaded in a second pass so that a
subtitle error (e.g. rate limiting) never loses the video. Every file gets its row in `media`:

    media/youtube/post/<video_id>/01_video.mp4
    media/youtube/post/<video_id>/01_subtitles.<lang>.vtt   (role subtitles, position 1..n)
"""

from __future__ import annotations

import hashlib
import mimetypes
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from umucollect.config.schema import MediaConfig
from umucollect.media.extract import MediaRef
from umucollect.store import SQLiteStore


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()

    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def _base_row(ref: MediaRef, run_id: str) -> dict:
    return {
        "media_id": ref.media_id,
        "platform": ref.platform,
        "owner_type": ref.owner_type,
        "owner_id": ref.owner_id,
        "role": ref.role,
        "position": ref.position,
        "source_url": ref.url,
        "alt_text": ref.alt_text,
        "run_id": run_id,
        "downloaded_at": datetime.now(UTC).isoformat(),
    }


def _store_file(
    source: Path,
    relative: Path,
    media_root: Path,
    row: dict,
    store: SQLiteStore,
) -> None:
    target = media_root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), target)

    store.record_media(
        {
            **row,
            "file_path": relative.as_posix(),
            "sha256": _sha256_file(target),
            "size_bytes": target.stat().st_size,
            "mime": mimetypes.guess_type(target.name)[0],
            "status": "ok",
            "error": None,
        }
    )


def _js_runtimes() -> dict:
    """Use the deno installed in the same environment, even if it is not on PATH (e.g. cron).

    YouTube requires a JavaScript runtime: without it some videos fail ("This video is not
    available", e.g. made-for-kids videos) and some formats are missing.
    """
    deno = Path(sys.executable).parent / "deno"
    return {"deno": {"path": str(deno)}} if deno.exists() else {"deno": {}}


def _video_format(max_height: int | None) -> str:
    if max_height is None:
        return "bv*+ba/b"

    return f"bv*[height<={max_height}]+ba/b[height<={max_height}]/bv*+ba/b"


def download_with_ytdlp(
    ref: MediaRef,
    *,
    media_root: Path,
    run_id: str,
    store: SQLiteStore,
    config: MediaConfig,
):
    """Download one video (and its subtitles) with yt-dlp. Never raises for download errors."""
    import yt_dlp

    from umucollect.media.download import DownloadResult

    directory = Path(ref.platform) / ref.owner_type / ref.owner_id
    row = _base_row(ref, run_id)
    max_bytes = (
        config.limits.max_file_size_mb * 1024 * 1024 if config.limits.max_file_size_mb else None
    )

    with tempfile.TemporaryDirectory(dir=media_root, prefix=".ytdlp-") as tmp:
        tmp_path = Path(tmp)

        common = {
            "outtmpl": str(tmp_path / "%(id)s.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "retries": 3,
            "js_runtimes": _js_runtimes(),
            # On servers with broken IPv6 every request waits for a timeout first.
            **({"source_address": "0.0.0.0"} if config.ytdlp.force_ipv4 else {}),
        }

        video_options = {
            **common,
            "format": _video_format(config.ytdlp.max_height),
            "merge_output_format": "mp4",
            "max_filesize": max_bytes,
        }

        try:
            with yt_dlp.YoutubeDL(video_options) as ydl:
                info = ydl.extract_info(ref.url, download=True)
        except yt_dlp.utils.DownloadError as error:
            message = str(error)[:500]
            store.record_media({**row, "status": "failed", "error": message})
            return DownloadResult(ref.media_id, "failed", error=message)

        downloads = info.get("requested_downloads") or []

        filepath = None
        for download in downloads:
            filepath = download.get("filepath") or download.get("_filename")
            if filepath:
                break

        video_file = Path(filepath) if filepath else None

        if video_file is None or not video_file.exists():
            filesize = info.get("filesize") or info.get("filesize_approx")

            if filesize:
                message = (
                    "no file downloaded "
                    f"(estimated size {filesize} bytes; "
                    f"limit {max_bytes} bytes)"
                )
            else:
                message = "no file downloaded (larger than the size limit?)"

            return DownloadResult(ref.media_id, "skipped", error=message)

        relative = directory / f"{ref.position:02d}_video{video_file.suffix}"
        _store_file(video_file, relative, media_root, row, store)

        if config.types.subtitles:
            _download_subtitles(
                ref,
                media_root=media_root,
                run_id=run_id,
                store=store,
                config=config,
                common=common,
                directory=directory,
            )

    return DownloadResult(ref.media_id, "downloaded", file_path=relative.as_posix())


def _download_subtitles(
    ref: MediaRef,
    *,
    media_root: Path,
    run_id: str,
    store: SQLiteStore,
    config: MediaConfig,
    common: dict,
    directory: Path,
) -> None:
    """Second pass: subtitles and automatic captions only. Errors are recorded, not raised."""
    import yt_dlp

    subtitle_ref = MediaRef(ref.platform, ref.owner_type, ref.owner_id, "subtitles", 1, ref.url)

    options = {
        **common,
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": config.ytdlp.subtitle_langs,
        "subtitlesformat": "vtt/best",
    }

    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(ref.url, download=True)
    except yt_dlp.utils.DownloadError as error:
        store.record_media(
            {**_base_row(subtitle_ref, run_id), "status": "failed", "error": str(error)[:500]}
        )
        return

    subtitles = info.get("requested_subtitles") or {}

    for position, (lang, subtitle) in enumerate(sorted(subtitles.items()), start=1):
        path = Path(subtitle.get("filepath") or "")
        if not path.is_file():
            continue

        sub_ref = MediaRef(
            ref.platform,
            ref.owner_type,
            ref.owner_id,
            "subtitles",
            position,
            ref.url,
            alt_text=lang,
        )
        relative = directory / f"{ref.position:02d}_subtitles.{lang}{path.suffix}"
        _store_file(path, relative, media_root, _base_row(sub_ref, run_id), store)
