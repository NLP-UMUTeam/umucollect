from __future__ import annotations

from collections import Counter
from pathlib import Path

from umucollect.config.paths import format_path
from umucollect.config.schema import SourceConfig, UMUCollectProjectConfig
from umucollect.credentials import CredentialError, CredentialResolver
from umucollect.io.http import ipv4_session
from umucollect.io.json import read_json
from umucollect.media import MediaRef, download_ref, extract_media_refs
from umucollect.media.merge import merge_tracks
from umucollect.pipeline.runs import list_raw_runs, raw_run_path, resolve_run_id
from umucollect.pipeline.sources import select_sources
from umucollect.store import SQLiteStore
from umucollect.progress import progress

DOWNLOAD_MODES = {"cache", "archive"}


def media_root_path(config: UMUCollectProjectConfig) -> Path:
    """Folder where media files are stored: `storage.media.path` ({base}/media by default).

    It can point outside the project base, e.g. to a bigger disk, while raw data, normalized
    data and the database stay in the base. Paths in the `media` table are relative to it, so
    the folder can be moved later by changing only the YAML.
    """
    return format_path(config.storage.media.path, config)


def _apify_token(config: UMUCollectProjectConfig, source: SourceConfig) -> str | None:
    """Token to read files the Actor stored in Apify storage (e.g. TikTok videos)."""
    if not source.credential:
        return None

    try:
        credential = CredentialResolver(config.credentials).get(source.credential)
    except CredentialError:
        return None

    return credential.value if credential.provider == "apify" else None


def _source_handle(source: SourceConfig) -> str | None:
    """Alias of the account a source is about, taken from its link (e.g. .../@bilbaobbklive)."""
    if not source.link:
        return None

    handle = source.link.split("?")[0].rstrip("/").split("/")[-1].lstrip("@")
    return handle.lower() or None


def is_own_account_media(ref: MediaRef, handle: str | None) -> bool:
    """Account media (avatar, banner) is only kept for the source's own account.

    Authors of replies and comments are third parties: their profile pictures are personal
    data and are not downloaded.
    """
    if ref.owner_type != "account" or handle is None or ref.owner_handle is None:
        return True

    return ref.owner_handle.lower() == handle


def download_source_media(
    config: UMUCollectProjectConfig,
    source: SourceConfig,
    store: SQLiteStore,
    *,
    run_id: str | None = None,
) -> Counter:
    """Download the media referenced in one raw run of a source (the latest one by default)."""
    run_id = resolve_run_id(list_raw_runs(config, source), run_id, source_id=source.id)
    raw_path = raw_run_path(config, source, run_id)
    raw_payload = read_json(raw_path)
    raw_payload["raw_dir"] = str(raw_path.parent)  # web pages: their HTML is in raw_dir/<run>/
    if source.kind == "web" and source.options:
        raw_payload["options"] = source.options  # the YAML of now, as when normalizing

    media_root = media_root_path(config)
    token = _apify_token(config, source)
    session = ipv4_session()
    statuses: Counter = Counter()

    handle = _source_handle(source)
    refs = extract_media_refs(raw_payload)

    for ref in progress(
        refs,
        desc=f"media {source.id}",
        unit="file",
        total=len(refs),
    ):
        if not is_own_account_media(ref, handle):
            statuses["third-party skipped"] += 1
            continue

        result = download_ref(
            ref,
            media_root=media_root,
            run_id=run_id,
            store=store,
            config=config.media,
            apify_token=token,
            session=session,
        )
        statuses[result.status] += 1

    return statuses


def download_all_media(
    config: UMUCollectProjectConfig,
    *,
    source_id: str | None = None,
    run_id: str | None = None,
) -> dict[str, Counter]:
    """Download media for all (or one) sources. Returns download statuses per source."""
    if config.media.mode not in DOWNLOAD_MODES:
        raise ValueError(
            f"media.mode is {config.media.mode!r}: set it to 'cache' or 'archive' "
            f"in the project YAML to download files"
        )

    store = SQLiteStore(format_path(config.storage.database.path, config))
    store.init()
    media_root_path(config).mkdir(parents=True, exist_ok=True)

    results: dict[str, Counter] = {}

    for source in select_sources(config, source_id):
        runs = list_raw_runs(config, source)
        if not runs or (run_id is not None and run_id not in runs):
            # Nothing collected for this source (skipped or failed in `collect`).
            results[source.id] = Counter({"no raw data": 1})
            continue
        results[source.id] = download_source_media(config, source, store, run_id=run_id)

    # Join separate video/audio tracks (Facebook) of this project into playable videos.
    merged = merge_tracks(media_root_path(config), store)
    if any(merged.values()):
        results["merge video+audio"] = Counter({k: v for k, v in merged.items() if v})

    return results
