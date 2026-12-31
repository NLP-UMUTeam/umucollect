"""
Find the media files referenced in a raw payload.

Each extractor reads the raw output of one Actor (or API) and returns MediaRef objects saying,
for every file: which platform, which owner (account, post or comment) and which role (avatar,
image, video...). The extractor is chosen by the Actor id stored in the raw payload, because the
location of media URLs depends on the Actor, not on the platform.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from umucollect.normalize import PAYLOAD_ITEM_FILTERS

@dataclass(frozen=True)
class MediaRef:
    platform: str
    owner_type: str  # account | post | comment | page
    owner_id: str
    role: str  # avatar | banner | image | video | thumbnail | cover | gif | audio | subtitles
    #            video_track | audio_track (separate streams, merged into `video`)
    position: int
    url: str
    alt_text: str | None = None
    owner_handle: str | None = None  # alias of the account, for account media only
    downloader: str = "http"  # http | yt-dlp

    @property
    def media_id(self) -> str:
        return f"{self.platform}:{self.owner_type}:{self.owner_id}:{self.role}:{self.position}"


# --- Instagram: apify/instagram-scraper ----------------------------------------------------


def _instagram_profile(item: dict[str, Any]) -> Iterator[MediaRef]:
    url = item.get("profilePicUrlHD") or item.get("profilePicUrl")
    if item.get("id") and url:
        yield MediaRef(
            "instagram",
            "account",
            str(item["id"]),
            "avatar",
            0,
            url,
            owner_handle=item.get("username"),
        )


def _instagram_post_entry(
    post_id: str,
    entry: dict[str, Any],
    position: int,
) -> Iterator[MediaRef]:
    is_video = entry.get("type") == "Video" or bool(entry.get("videoUrl"))
    alt = entry.get("alt")

    if entry.get("displayUrl"):
        role = "thumbnail" if is_video else "image"
        yield MediaRef("instagram", "post", post_id, role, position, entry["displayUrl"], alt)

    if entry.get("videoUrl"):
        yield MediaRef("instagram", "post", post_id, "video", position, entry["videoUrl"], alt)

    if entry.get("audioUrl"):
        yield MediaRef("instagram", "post", post_id, "audio", position, entry["audioUrl"])


def _instagram_post(item: dict[str, Any]) -> Iterator[MediaRef]:
    post_id = item.get("id")
    if not post_id:
        return

    children = item.get("childPosts") or []

    if children:
        for position, child in enumerate(children, start=1):
            yield from _instagram_post_entry(str(post_id), child, position)
    else:
        yield from _instagram_post_entry(str(post_id), item, 1)


def extract_instagram_scraper(item: dict[str, Any]) -> Iterator[MediaRef]:
    if item.get("error"):
        return

    if "username" in item and "followersCount" in item:
        yield from _instagram_profile(item)
    else:
        yield from _instagram_post(item)


# --- X: apidojo/tweet-scraper --------------------------------------------------------------


def _x_account(author: dict[str, Any]) -> Iterator[MediaRef]:
    author_id = author.get("id")
    if not author_id:
        return

    handle = author.get("userName")

    avatar = author.get("profilePicture")
    if avatar:
        # "_normal" is the 48x48 version; without it X serves the original size.
        yield MediaRef(
            "twitter",
            "account",
            str(author_id),
            "avatar",
            0,
            avatar.replace("_normal.", "."),
            owner_handle=handle,
        )

    if author.get("coverPicture"):
        yield MediaRef(
            "twitter",
            "account",
            str(author_id),
            "banner",
            0,
            author["coverPicture"],
            owner_handle=handle,
        )


def extract_tweet_scraper(item: dict[str, Any]) -> Iterator[MediaRef]:
    yield from _x_account(item.get("author") or {})

    tweet_id = item.get("id")
    if not tweet_id:
        return

    media = (item.get("extendedEntities") or {}).get("media") or []

    for position, entry in enumerate(media, start=1):
        kind = entry.get("type")
        alt = entry.get("ext_alt_text")
        image_url = entry.get("media_url_https")

        if kind == "photo" and image_url:
            yield MediaRef("twitter", "post", str(tweet_id), "image", position, image_url, alt)
            continue

        variants = (entry.get("video_info") or {}).get("variants") or []
        mp4 = [v for v in variants if v.get("content_type") == "video/mp4" and v.get("url")]

        if mp4:
            best = max(mp4, key=lambda v: v.get("bitrate") or 0)
            role = "gif" if kind == "animated_gif" else "video"
            yield MediaRef("twitter", "post", str(tweet_id), role, position, best["url"], alt)

        if image_url:
            yield MediaRef("twitter", "post", str(tweet_id), "thumbnail", position, image_url, alt)


# --- TikTok: clockworks/tiktok-scraper -----------------------------------------------------


def extract_tiktok_scraper(item: dict[str, Any]) -> Iterator[MediaRef]:
    author = item.get("authorMeta") or {}
    avatar = author.get("originalAvatarUrl") or author.get("avatar")
    if author.get("id") and avatar:
        yield MediaRef(
            "tiktok",
            "account",
            str(author["id"]),
            "avatar",
            0,
            avatar,
            owner_handle=author.get("name"),
        )

    post_id = item.get("id")
    if not post_id:
        return

    post_id = str(post_id)
    video_meta = item.get("videoMeta") or {}

    # mediaUrls points to the copy the Actor downloaded into Apify storage.
    for position, url in enumerate(item.get("mediaUrls") or [], start=1):
        yield MediaRef("tiktok", "post", post_id, "video", position, url)

    cover = video_meta.get("coverUrl") or video_meta.get("originalCoverUrl")
    if cover:
        yield MediaRef("tiktok", "post", post_id, "cover", 1, cover)

    for position, image in enumerate(item.get("slideshowImageLinks") or [], start=1):
        url = image.get("downloadLink") or image.get("tiktokLink")
        if url:
            yield MediaRef("tiktok", "post", post_id, "image", position, url)

    music_url = (item.get("musicMeta") or {}).get("playUrl")
    if music_url:
        yield MediaRef("tiktok", "post", post_id, "audio", 1, music_url)

    for position, subtitle in enumerate(video_meta.get("subtitleLinks") or [], start=1):
        url = subtitle.get("downloadLink") or subtitle.get("tiktokLink")
        if url:
            yield MediaRef("tiktok", "post", post_id, "subtitles", position, url)


# --- Facebook: apify/facebook-pages-scraper and apify/facebook-posts-scraper -------------


def extract_facebook_pages_scraper(item: dict[str, Any]) -> Iterator[MediaRef]:
    page_id = item.get("pageId") or item.get("facebookId")
    if not page_id:
        return

    handle = item.get("pageName")

    if item.get("profilePictureUrl"):
        yield MediaRef(
            "facebook",
            "account",
            str(page_id),
            "avatar",
            0,
            item["profilePictureUrl"],
            owner_handle=handle,
        )

    if item.get("coverPhotoUrl"):
        yield MediaRef(
            "facebook",
            "account",
            str(page_id),
            "banner",
            0,
            item["coverPhotoUrl"],
            owner_handle=handle,
        )


def _dash_best_urls(manifest: str) -> dict[str, str]:
    """Return the highest-bandwidth video and audio URLs of a DASH manifest.

    Facebook serves video and audio as separate tracks; they are saved as separate files.
    """
    namespace = {"mpd": "urn:mpeg:dash:schema:mpd:2011"}
    best: dict[str, tuple[int, str]] = {}

    try:
        root = ET.fromstring(manifest)
    except ET.ParseError:
        return {}

    for adaptation in root.iterfind(".//mpd:AdaptationSet", namespace):
        for representation in adaptation.iterfind("mpd:Representation", namespace):
            mime = representation.get("mimeType") or adaptation.get("mimeType") or ""
            kind = (
                "video"
                if mime.startswith("video")
                else "audio"
                if mime.startswith("audio")
                else None
            )
            base_url = representation.findtext("mpd:BaseURL", namespaces=namespace)

            if kind is None or not base_url:
                continue

            bandwidth = int(representation.get("bandwidth") or 0)
            if kind not in best or bandwidth > best[kind][0]:
                best[kind] = (bandwidth, base_url.strip())

    return {kind: url for kind, (_, url) in best.items()}


def extract_facebook_posts_scraper(item: dict[str, Any]) -> Iterator[MediaRef]:
    post_id = item.get("postId")
    if not post_id:
        return

    post_id = str(post_id)
    entries = [entry for entry in item.get("media") or [] if entry.get("__typename")]

    for position, entry in enumerate(entries, start=1):
        kind = entry.get("__typename")
        image_url = (entry.get("image") or {}).get("uri") or entry.get("thumbnail")

        if kind == "Photo" and image_url:
            yield MediaRef("facebook", "post", post_id, "image", position, image_url)
            continue

        if kind != "Video":
            continue

        if image_url:
            yield MediaRef("facebook", "post", post_id, "thumbnail", position, image_url)

        # Separate video-only and audio-only tracks; media/merge.py joins them into `video`.
        manifest = (entry.get("videoDeliveryLegacyFields") or {}).get("dash_manifest_xml_string")
        for kind, url in _dash_best_urls(manifest or "").items():
            yield MediaRef("facebook", "post", post_id, f"{kind}_track", position, url)

        if entry.get("captions_url"):
            yield MediaRef(
                "facebook", "post", post_id, "subtitles", position, entry["captions_url"]
            )


# --- YouTube: connectors/youtube/channel.py (Data API v3) ---------------------------------


def _largest_thumbnail(thumbnails: dict[str, Any]) -> str | None:
    for size in ("maxres", "fhd", "standard", "high", "medium", "default"):
        url = (thumbnails.get(size) or {}).get("url")
        if url:
            return url

    return None


def extract_youtube_channel(raw_payload: dict[str, Any]) -> Iterator[MediaRef]:
    for channel in (raw_payload.get("channel") or {}).get("items") or []:
        channel_id = channel.get("id")
        if not channel_id:
            continue

        avatar = _largest_thumbnail((channel.get("snippet") or {}).get("thumbnails") or {})
        if avatar:
            yield MediaRef("youtube", "account", channel_id, "avatar", 0, avatar)

        banner = ((channel.get("brandingSettings") or {}).get("image") or {}).get(
            "bannerExternalUrl"
        )
        if banner:
            yield MediaRef("youtube", "account", channel_id, "banner", 0, banner)

    for page in raw_payload.get("video_pages") or []:
        for video in page.get("items") or []:
            video_id = video.get("id")
            if not video_id:
                continue

            thumbnail = _largest_thumbnail((video.get("snippet") or {}).get("thumbnails") or {})
            if thumbnail:
                yield MediaRef("youtube", "post", video_id, "thumbnail", 1, thumbnail)

            # The full video (and its subtitles) is downloaded with yt-dlp.
            yield MediaRef(
                "youtube",
                "post",
                video_id,
                "video",
                1,
                f"https://www.youtube.com/watch?v={video_id}",
                downloader="yt-dlp",
            )


def _youtube_search_items(raw_payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Yield YouTube Data API searchResult items from search raw payloads."""
    for response in raw_payload.get("responses") or []:
        payload = response.get("response") or response
        for item in payload.get("items") or []:
            if item.get("kind") == "youtube#searchResult":
                yield item

    for item in raw_payload.get("items") or []:
        if item.get("kind") == "youtube#searchResult":
            yield item


def extract_youtube_search(raw_payload: dict[str, Any]) -> Iterator[MediaRef]:
    """Extract media references from YouTube Data API search results."""
    for item in _youtube_search_items(raw_payload):
        item_id = item.get("id") or {}
        if not isinstance(item_id, dict):
            continue

        if item_id.get("kind") != "youtube#video":
            continue

        video_id = item_id.get("videoId")
        if not video_id:
            continue

        snippet = item.get("snippet") or {}
        thumbnail = _largest_thumbnail(snippet.get("thumbnails") or {})

        if thumbnail:
            yield MediaRef(
                "youtube",
                "post",
                video_id,
                "thumbnail",
                1,
                thumbnail,
            )

        yield MediaRef(
            "youtube",
            "post",
            video_id,
            "video",
            1,
            f"https://www.youtube.com/watch?v={video_id}",
            downloader="yt-dlp",
        )


# --- Websites: crawler web/html (connectors/web/) ---------------------------------------------


def _videos(value: Any) -> list[dict[str, Any]]:
    items = value if isinstance(value, list) else [value]
    return [item for item in items if isinstance(item, dict)]


def extract_web_pages(raw_payload: dict[str, Any]) -> Iterator[MediaRef]:
    """Media of the page's own content, not every image of the page (logos, menus, other pages):
    the images of its main JSON-LD object, else its og:image unless the page is the site itself
    (og:type website: home pages, sections); and the videos of the main object (thumbnail, and
    the file when there is a direct `contentUrl`). Photos of the authors are not downloaded
    (personal data, as the avatars of third parties in social networks)."""
    from umucollect.normalize.html import extract
    from umucollect.normalize.web import (
        images_of,
        main_images,
        main_object,
        page_items,
        saved_pages,
    )

    for page, html in saved_pages(raw_payload):
        owner = page["page_id"]
        base_url = page.get("final_url") or page["url"]
        parts = extract(html, base_url, text=False)
        main = main_object(parts["jsonld"], [page["url"], base_url, parts["meta"].get("canonical")])
        for position, url in enumerate(main_images(parts, main, base_url), start=1):
            yield MediaRef("web", "page", owner, "image", position, url)
        for position, video in enumerate(_videos((main or {}).get("video")), start=1):
            for url in images_of(video.get("thumbnailUrl")):
                yield MediaRef("web", "page", owner, "thumbnail", position, url)
                break
            for url in images_of(video.get("contentUrl")):  # some sites give it empty
                yield MediaRef("web", "page", owner, "video", position, url)
                break
        # Images and gifs of every item (forum message), owned by it: "look at this" + its
        # image. Their videos and embedded players are kept as links in the item, not
        # downloaded (context/NOTICIAS.md).
        for item in page_items(page, html, raw_payload):
            for position, url in enumerate(item["images"], start=1):
                role = "gif" if urlparse(url).path.lower().endswith(".gif") else "image"
                yield MediaRef("web", "comment", item["comment_id"], role, position, url)


PAYLOAD_EXTRACTORS: dict[str, Callable[[dict[str, Any]], Iterator[MediaRef]]] = {
    "youtube/channel": extract_youtube_channel,
    # Search with `details`: the videos found (thumbnail and full video), as in a channel.
    "youtube/search": extract_youtube_channel,
    "web/html": extract_web_pages,
}


# --- Registry --------------------------------------------------------------------------------


ITEM_EXTRACTORS: dict[str, Callable[[dict[str, Any]], Iterator[MediaRef]]] = {
    "apify/instagram-scraper": extract_instagram_scraper,
    "apidojo/tweet-scraper": extract_tweet_scraper,
    "clockworks/tiktok-scraper": extract_tiktok_scraper,
    "apify/facebook-pages-scraper": extract_facebook_pages_scraper,
    "apify/facebook-posts-scraper": extract_facebook_posts_scraper,
}


def _payload_batches(raw_payload: dict[str, Any]) -> Iterator[tuple[str | None, list[dict]]]:
    """Yield (actor_id, items) for both raw layouts: Instagram `runs` and generic `items`."""
    if "runs" in raw_payload:
        for run in raw_payload.get("runs") or []:
            yield run.get("actor_id") or raw_payload.get("actor_id"), run.get("items") or []
    else:
        yield raw_payload.get("actor_id"), raw_payload.get("items") or []


def extract_media_refs(raw_payload: dict[str, Any]) -> list[MediaRef]:
    """Return the unique media references of a raw payload, in order."""
    refs: dict[str, MediaRef] = {}

    payload_extractor = PAYLOAD_EXTRACTORS.get(raw_payload.get("connector") or "")
    if payload_extractor is not None:
        for ref in payload_extractor(raw_payload):
            refs.setdefault(ref.media_id, ref)

    # YouTube search payloads are produced by the YouTube Data API search endpoint.
    # They usually contain responses[*].response.items[*] with kind=youtube#searchResult.
    for ref in extract_youtube_search(raw_payload):
        refs.setdefault(ref.media_id, ref)

    for actor_id, items in _payload_batches(raw_payload):
        extractor = ITEM_EXTRACTORS.get(actor_id or "")
        if extractor is None:
            continue

        # Only what was asked for (e.g. no media of ads among the replies of X conversations).
        item_filter = PAYLOAD_ITEM_FILTERS.get(actor_id or "")
        if item_filter is not None:
            items = item_filter(raw_payload, items)

        for item in items:
            for ref in extractor(item):
                refs.setdefault(ref.media_id, ref)

    return list(refs.values())