"""
Join separate video and audio tracks into one playable video.

Some platforms (Facebook) deliver video and audio as separate DASH tracks. After downloading
them as `video_track` and `audio_track`, this step muxes each pair with ffmpeg (stream copy, no
re-encoding) into a `video` file next to them. The original tracks are kept.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from umucollect.store import SQLiteStore


def _pending_pairs(store: SQLiteStore) -> list[tuple[dict, dict]]:
    """Return (video_track, audio_track) rows whose merged `video` does not exist yet."""
    with store.connect() as connection:
        rows = connection.execute(
            """
            SELECT v.*, a.media_id AS audio_media_id, a.file_path AS audio_file_path
            FROM media v
            JOIN media a
              ON a.platform = v.platform
             AND a.owner_type = v.owner_type
             AND a.owner_id = v.owner_id
             AND a.position = v.position
             AND a.role = 'audio_track'
             AND a.status = 'ok'
            WHERE v.role = 'video_track'
              AND v.status = 'ok'
              AND NOT EXISTS (
                  SELECT 1 FROM media m
                  WHERE m.platform = v.platform
                    AND m.owner_type = v.owner_type
                    AND m.owner_id = v.owner_id
                    AND m.position = v.position
                    AND m.role = 'video'
                    AND m.status = 'ok'
              )
            """
        ).fetchall()

    return [
        (
            dict(row),
            {"media_id": row["audio_media_id"], "file_path": row["audio_file_path"]},
        )
        for row in rows
    ]


def merge_tracks(media_root: Path, store: SQLiteStore) -> dict[str, int]:
    """Merge every pending video/audio track pair. Returns counts by status.

    The merged video gets the run id of the video track it comes from.
    """
    pairs = _pending_pairs(store)
    counts = {"merged": 0, "failed": 0, "skipped": 0}

    if not pairs:
        return counts

    ffmpeg = shutil.which("ffmpeg")

    for video, audio in pairs:
        owner = f"{video['platform']}:{video['owner_type']}:{video['owner_id']}"
        media_id = f"{owner}:video:{video['position']}"
        relative = Path(video["file_path"]).with_name(f"{video['position']:02d}_video.mp4")
        temporary = media_root / relative.with_name(relative.stem + ".part.mp4")

        row = {
            "media_id": media_id,
            "platform": video["platform"],
            "owner_type": video["owner_type"],
            "owner_id": video["owner_id"],
            "role": "video",
            "position": video["position"],
            "source_url": f"merged:{video['media_id']}+{audio['media_id']}",
            "alt_text": video.get("alt_text"),
            "run_id": video["run_id"],
            "downloaded_at": datetime.now(UTC).isoformat(),
        }

        if ffmpeg is None:
            store.record_media({**row, "status": "skipped", "error": "ffmpeg not installed"})
            counts["skipped"] += 1
            continue

        command = [
            ffmpeg,
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(media_root / video["file_path"]),
            "-i",
            str(media_root / audio["file_path"]),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c",
            "copy",
            str(temporary),
        ]

        # check=False: a failure is recorded in the `media` table instead of raising.
        result = subprocess.run(command, capture_output=True, text=True, check=False)

        if result.returncode != 0:
            temporary.unlink(missing_ok=True)
            error = f"ffmpeg exit {result.returncode}: {result.stderr.strip()}"[:500]
            store.record_media({**row, "status": "failed", "error": error})
            counts["failed"] += 1
            continue

        content = temporary.read_bytes()
        temporary.replace(media_root / relative)

        store.record_media(
            {
                **row,
                "file_path": relative.as_posix(),
                "sha256": hashlib.sha256(content).hexdigest(),
                "size_bytes": len(content),
                "mime": "video/mp4",
                "status": "ok",
                "error": None,
            }
        )
        counts["merged"] += 1

    return counts
