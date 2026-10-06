import hashlib
from pathlib import Path

import requests

from umucollect.config.schema import MediaConfig
from umucollect.media.download import download_ref
from umucollect.media.extract import MediaRef, extract_media_refs
from umucollect.store import SQLiteStore

# --- Extractors -------------------------------------------------------------------------


def test_instagram_profile_and_carousel():
    payload = {
        "runs": [
            {
                "actor_id": "apify/instagram-scraper",
                "items": [
                    {
                        "id": "286",
                        "username": "bilbaobbklive",
                        "followersCount": 1,
                        "profilePicUrlHD": "https://cdn/avatar.jpg",
                    }
                ],
            },
            {
                "actor_id": "apify/instagram-scraper",
                "items": [
                    {
                        "id": "p1",
                        "type": "Sidecar",
                        "displayUrl": "https://cdn/main.jpg",
                        "childPosts": [
                            {"type": "Image", "displayUrl": "https://cdn/1.jpg", "alt": "a"},
                            {
                                "type": "Video",
                                "displayUrl": "https://cdn/2.jpg",
                                "videoUrl": "https://cdn/2.mp4",
                            },
                        ],
                    }
                ],
            },
        ]
    }

    refs = {ref.media_id: ref for ref in extract_media_refs(payload)}

    assert set(refs) == {
        "instagram:account:286:avatar:0",
        "instagram:post:p1:image:1",
        "instagram:post:p1:thumbnail:2",
        "instagram:post:p1:video:2",
    }
    assert refs["instagram:post:p1:image:1"].alt_text == "a"


def test_tweet_scraper_photo_video_and_author():
    payload = {
        "actor_id": "apidojo/tweet-scraper",
        "items": [
            {
                "id": "t1",
                "author": {
                    "id": "26",
                    "profilePicture": "https://pbs/x_normal.jpg",
                    "coverPicture": "https://pbs/banner",
                },
                "extendedEntities": {
                    "media": [
                        {"type": "photo", "media_url_https": "https://pbs/p.jpg"},
                        {
                            "type": "video",
                            "media_url_https": "https://pbs/thumb.jpg",
                            "video_info": {
                                "variants": [
                                    {"content_type": "video/mp4", "bitrate": 100, "url": "low"},
                                    {"content_type": "video/mp4", "bitrate": 900, "url": "high"},
                                    {"content_type": "application/x-mpegURL", "url": "m3u8"},
                                ]
                            },
                        },
                    ]
                },
            }
        ],
    }

    refs = {ref.media_id: ref.url for ref in extract_media_refs(payload)}

    assert refs == {
        "twitter:account:26:avatar:0": "https://pbs/x.jpg",
        "twitter:account:26:banner:0": "https://pbs/banner",
        "twitter:post:t1:image:1": "https://pbs/p.jpg",
        "twitter:post:t1:video:2": "high",
        "twitter:post:t1:thumbnail:2": "https://pbs/thumb.jpg",
    }


def test_facebook_video_dash_manifest():
    manifest = (
        '<MPD xmlns="urn:mpeg:dash:schema:mpd:2011"><Period>'
        '<AdaptationSet mimeType="video/mp4">'
        '<Representation bandwidth="100"><BaseURL>v-low</BaseURL></Representation>'
        '<Representation bandwidth="500"><BaseURL>v-high</BaseURL></Representation>'
        "</AdaptationSet>"
        '<AdaptationSet mimeType="audio/mp4">'
        '<Representation bandwidth="64"><BaseURL>a</BaseURL></Representation>'
        "</AdaptationSet></Period></MPD>"
    )
    payload = {
        "actor_id": "apify/facebook-posts-scraper",
        "items": [
            {
                "postId": "f1",
                "media": [
                    {"url": "album link without typename"},
                    {
                        "__typename": "Video",
                        "image": {"uri": "thumb"},
                        "videoDeliveryLegacyFields": {"dash_manifest_xml_string": manifest},
                        "captions_url": "srt",
                    },
                ],
            }
        ],
    }

    refs = {ref.media_id: ref.url for ref in extract_media_refs(payload)}

    assert refs == {
        "facebook:post:f1:thumbnail:1": "thumb",
        "facebook:post:f1:video_track:1": "v-high",
        "facebook:post:f1:audio_track:1": "a",
        "facebook:post:f1:subtitles:1": "srt",
    }


def test_unknown_actor_has_no_media():
    assert extract_media_refs({"actor_id": "someone/else", "items": [{"id": "1"}]}) == []


# --- Download ---------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, content, status=200, mime="image/jpeg"):
        self.content = content
        self.status_code = status
        self.headers = {"Content-Type": mime}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")

    def iter_content(self, chunk_size):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeSession:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses[url]


def make_store(tmp_path):
    store = SQLiteStore(tmp_path / "db.sqlite")
    store.init()
    return store


def media_rows(store):
    with store.connect() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM media ORDER BY id")]


def test_post_media_downloaded_once_and_registered(tmp_path):
    store = make_store(tmp_path)
    ref = MediaRef("instagram", "post", "p1", "image", 1, "https://cdn/1.jpg")
    session = FakeSession({"https://cdn/1.jpg": FakeResponse(b"jpeg-bytes")})

    first = download_ref(
        ref, media_root=tmp_path, run_id="R1", store=store, config=MediaConfig(), session=session
    )
    second = download_ref(
        ref, media_root=tmp_path, run_id="R2", store=store, config=MediaConfig(), session=session
    )

    assert first.status == "downloaded"
    assert first.file_path == "instagram/post/p1/01_image.jpg"
    assert (tmp_path / first.file_path).read_bytes() == b"jpeg-bytes"
    assert second.status == "exists"
    assert len(session.calls) == 1

    [row] = media_rows(store)
    assert row["media_id"] == "instagram:post:p1:image:1"
    assert row["owner_type"] == "post" and row["owner_id"] == "p1"
    assert row["sha256"] == hashlib.sha256(b"jpeg-bytes").hexdigest()
    assert row["status"] == "ok" and row["run_id"] == "R1"


def test_avatar_keeps_history_without_duplicates(tmp_path):
    store = make_store(tmp_path)
    ref = MediaRef("instagram", "account", "286", "avatar", 0, "https://cdn/a.jpg")

    def run(run_id, content):
        session = FakeSession({"https://cdn/a.jpg": FakeResponse(content)})
        return download_ref(
            ref,
            media_root=tmp_path,
            run_id=run_id,
            store=store,
            config=MediaConfig(),
            session=session,
        )

    assert run("R1", b"old").status == "downloaded"
    assert run("R2", b"old").status == "unchanged"
    assert run("R3", b"new").status == "downloaded"

    files = sorted(p.name for p in (tmp_path / "instagram/account/286").iterdir())
    assert files == ["avatar_R1.jpg", "avatar_R3.jpg"]
    assert [row["run_id"] for row in media_rows(store)] == ["R1", "R3"]


def test_failed_download_is_recorded_and_retried(tmp_path):
    store = make_store(tmp_path)
    ref = MediaRef("tiktok", "post", "v1", "video", 1, "https://cdn/v.mp4")

    failed = download_ref(
        ref,
        media_root=tmp_path,
        run_id="R1",
        store=store,
        config=MediaConfig(types={"videos": True}),
        session=FakeSession({"https://cdn/v.mp4": FakeResponse(b"", status=403)}),
    )
    ok = download_ref(
        ref,
        media_root=tmp_path,
        run_id="R2",
        store=store,
        config=MediaConfig(types={"videos": True}),
        session=FakeSession({"https://cdn/v.mp4": FakeResponse(b"mp4", mime="video/mp4")}),
    )

    assert failed.status == "failed" and "403" in failed.error
    assert ok.status == "downloaded" and ok.file_path.endswith("01_video.mp4")
    assert [row["status"] for row in media_rows(store)] == ["ok"]
    assert not list((tmp_path / "tiktok/post/v1").glob("*.part"))


def test_disabled_type_and_size_limit(tmp_path):
    store = make_store(tmp_path)
    video = MediaRef("tiktok", "post", "v1", "video", 1, "https://cdn/v.mp4")
    image = MediaRef("tiktok", "post", "v1", "image", 1, "https://cdn/i.jpg")
    session = FakeSession({"https://cdn/i.jpg": FakeResponse(b"x" * (2 * 1024 * 1024))})

    disabled = download_ref(
        video, media_root=tmp_path, run_id="R1", store=store, config=MediaConfig(), session=session
    )
    too_large = download_ref(
        image,
        media_root=tmp_path,
        run_id="R1",
        store=store,
        config=MediaConfig(limits={"max_file_size_mb": 1}),
        session=session,
    )

    assert disabled.status == "skipped"  # videos are off by default
    assert too_large.status == "skipped"
    assert [row["status"] for row in media_rows(store)] == ["skipped"]


def test_apify_storage_urls_get_the_token(tmp_path):
    store = make_store(tmp_path)
    url = "https://api.apify.com/v2/key-value-stores/x/records/video.mp4"
    ref = MediaRef("tiktok", "post", "v1", "video", 1, url)
    session = FakeSession({url: FakeResponse(b"mp4", mime="video/mp4")})

    download_ref(
        ref,
        media_root=tmp_path,
        run_id="R1",
        store=store,
        config=MediaConfig(types={"videos": True}),
        apify_token="secret",
        session=session,
    )

    assert session.calls[0][1]["headers"]["Authorization"] == "Bearer secret"


def test_merge_video_and_audio_tracks(tmp_path):
    import shutil
    import subprocess

    import pytest

    from umucollect.media.merge import merge_tracks

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")

    store = make_store(tmp_path)
    directory = tmp_path / "facebook/post/f1"
    directory.mkdir(parents=True)

    def make(args, name):
        subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", *args, str(directory / name)], check=True
        )

    make(
        ["-f", "lavfi", "-i", "color=c=black:s=64x64:d=1", "-c:v", "libx264", "-an"],
        "01_video_track.mp4",
    )
    make(["-f", "lavfi", "-i", "sine=d=1", "-c:a", "aac", "-vn"], "01_audio_track.m4a")

    for role, name in [
        ("video_track", "01_video_track.mp4"),
        ("audio_track", "01_audio_track.m4a"),
    ]:
        store.record_media(
            {
                "media_id": f"facebook:post:f1:{role}:1",
                "platform": "facebook",
                "owner_type": "post",
                "owner_id": "f1",
                "role": role,
                "position": 1,
                "file_path": f"facebook/post/f1/{name}",
                "run_id": "R1",
                "downloaded_at": "t",
                "status": "ok",
            }
        )

    assert merge_tracks(tmp_path, store)["merged"] == 1
    assert merge_tracks(tmp_path, store)["merged"] == 0  # already merged

    merged = directory / "01_video.mp4"
    streams = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "csv=p=0",
            str(merged),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert sorted(streams) == ["audio", "video"]
    assert store.has_media_file("facebook:post:f1:video:1")


def test_only_own_account_media_is_kept():
    from umucollect.config.schema import SourceConfig
    from umucollect.pipeline.media import _source_handle, is_own_account_media

    source = SourceConfig(id="s", platform="apify", link="https://x.com/BilbaoBBKLive/")
    handle = _source_handle(source)

    own = MediaRef("twitter", "account", "26", "avatar", 0, "u", owner_handle="bilbaobbklive")
    other = MediaRef("twitter", "account", "99", "avatar", 0, "u", owner_handle="someone")
    post = MediaRef("twitter", "post", "t1", "image", 1, "u")

    assert handle == "bilbaobbklive"
    assert is_own_account_media(own, handle)
    assert not is_own_account_media(other, handle)
    assert is_own_account_media(post, handle)
    assert (
        _source_handle(
            SourceConfig(id="s", platform="p", link="https://www.tiktok.com/@bilbaobbklive")
        )
        == "bilbaobbklive"
    )


def test_media_skips_sources_without_raw_data(tmp_path):
    from umucollect.config.schema import UMUCollectProjectConfig
    from umucollect.pipeline.media import download_all_media

    config = UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "t"},
            "paths": {"base": str(tmp_path)},
            "media": {"mode": "archive"},
            "sources": [{"id": "never_collected", "platform": "apify", "backend": "actor"}],
        }
    )

    assert download_all_media(config) == {"never_collected": {"no raw data": 1}}


def test_media_root_can_live_outside_the_project_base(tmp_path):
    from umucollect.config.schema import UMUCollectProjectConfig
    from umucollect.pipeline.media import media_root_path

    def config(**storage):
        return UMUCollectProjectConfig.model_validate(
            {"project": {"id": "t"}, "paths": {"base": "/srv/project"}, "storage": storage}
        )

    assert media_root_path(config()) == Path("/srv/project/media")  # default
    assert media_root_path(config(media={"path": "/data/big-disk/media"})) == Path(
        "/data/big-disk/media"
    )

    # Files go under the media root and the database keeps paths relative to it.
    store = make_store(tmp_path)
    media_root = tmp_path / "other-disk"
    ref = MediaRef("instagram", "post", "p1", "image", 1, "https://cdn/1.jpg")
    result = download_ref(
        ref,
        media_root=media_root,
        run_id="R1",
        store=store,
        config=MediaConfig(),
        session=FakeSession({"https://cdn/1.jpg": FakeResponse(b"jpg")}),
    )

    assert result.file_path == "instagram/post/p1/01_image.jpg"
    assert (media_root / result.file_path).read_bytes() == b"jpg"
