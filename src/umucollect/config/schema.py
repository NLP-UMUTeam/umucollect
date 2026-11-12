"""
Configuration schema for UMUCollect projects.

This module defines the Pydantic models used to load, validate, and normalize
UMUCollect project configuration files. The schema is intentionally declarative:
it describes project metadata, storage paths, media handling, credentials,
collection sources, normalization, deduplication, and export targets.

Secrets must not be stored directly in project YAML files. Credentials are
declared by stable project-level identifiers and resolved at runtime from
environment variables or, in the future, user-level profiles. This keeps project
configuration shareable and version-control friendly while still allowing each
project to define multiple credentials for the same provider.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class ProjectConfig(BaseModel):
    id: str
    name: str | None = None
    description: str | None = None
    timezone: str = "Europe/Madrid"


class PathConfig(BaseModel):
    """Folders of a project. `rrss` holds what is collected from social networks (database, raw,
    normalized, media, manifests, stats, exports) and `news` the pages of the project's news;
    `logs/` stays in `base`. By default `rrss` is `base` itself: the layout of every project
    before the rrss/ + news/ parts."""

    base: str = "."
    rrss: str = "{base}"
    news: str = "{base}/news"
    # Phase 1 of the news (the `sites:` of a project with `news:`): database with the URLs of
    # the sites and the HTML of their start pages. Projects with the same `web` share it: a URL
    # found by one is seen by all (e.g. /data/umucollect-projects/crawler).
    web: str = "{base}/web"


class DatabaseStorageConfig(BaseModel):
    backend: Literal["sqlite"] = "sqlite"
    path: str = "{rrss}/db.sqlite"


class FileStorageConfig(BaseModel):
    backend: Literal["filesystem"] = "filesystem"
    path: str
    layout: str | None = None


class StorageConfig(BaseModel):
    database: DatabaseStorageConfig = Field(default_factory=DatabaseStorageConfig)
    raw: FileStorageConfig = Field(default_factory=lambda: FileStorageConfig(path="{rrss}/raw"))
    normalized: FileStorageConfig = Field(
        default_factory=lambda: FileStorageConfig(path="{rrss}/normalized")
    )
    media: FileStorageConfig = Field(default_factory=lambda: FileStorageConfig(path="{rrss}/media"))


class MediaTypesConfig(BaseModel):
    thumbnails: bool = True
    images: bool = True
    videos: bool = False
    audio: bool = False
    subtitles: bool = True


class MediaLimitsConfig(BaseModel):
    max_file_size_mb: int | None = None
    max_total_size_gb: int | None = None


class YtDlpConfig(BaseModel):
    # Highest video resolution to download (None = best available).
    max_height: int | None = 1080
    # Subtitle languages (regular expressions); ".*-orig" is the original-language auto caption.
    subtitle_langs: list[str] = Field(default_factory=lambda: ["es", "eu", "en", ".*-orig"])
    # Connect over IPv4 only (avoids long IPv6 timeouts on some servers).
    force_ipv4: bool = True


class MediaConfig(BaseModel):
    mode: Literal["none", "metadata", "cache", "archive"] = "metadata"
    types: MediaTypesConfig = Field(default_factory=MediaTypesConfig)
    limits: MediaLimitsConfig = Field(default_factory=MediaLimitsConfig)
    ytdlp: YtDlpConfig = Field(default_factory=YtDlpConfig)


class CredentialConfig(BaseModel):
    id: str
    provider: Literal["youtube", "apify"]
    type: str = "api_key"
    env: str | None = None
    profile: str | None = None


# A cron expression: minute, hour, day of month, month and day of week (5 fields).
CRON_FIELD = r"(\*|\d+(-\d+)?)(/\d+)?(,(\*|\d+(-\d+)?)(/\d+)?)*"
CRON_PATTERN = re.compile(rf"^{CRON_FIELD}( {CRON_FIELD}){{4}}$")


class SourceConfig(BaseModel):
    id: str
    platform: str
    backend: str | None = None
    connector: str | None = None
    link: str | None = None
    credential: str | None = None
    # Name of a schedule of `schedules:` (when it is collected by cron); default: the project's.
    schedule: str | None = None
    options: dict = Field(default_factory=dict)
    params: dict = Field(default_factory=dict)
    # Account and category the source belongs to (set for sources generated from `accounts:`,
    # optional for the others). Kept in the raw data and in `collection` of every record.
    account: str | None = None
    category: str | None = None
    # Search terms of the source (set for sources generated from `queries:`).
    query: str | None = None
    # Super-category: social networks (`social`) or websites (`web`, from `sites:`).
    kind: Literal["social", "web"] = "social"

    @field_validator("schedule", mode="before")
    @classmethod
    def _old_schedule_block(cls, value: Any) -> Any:
        # Old unused form `{type: manual|cron, expression: ...}`: ignored.
        return None if isinstance(value, dict) else value


ACCOUNT_PLATFORMS = Literal["instagram", "x", "tiktok", "facebook", "youtube"]


class AccountDefaults(BaseModel):
    # Latest posts per account and platform, and comments per post (see config/accounts.py).
    posts: int = Field(default=5, ge=1)
    comments_per_post: int = Field(default=30, ge=0)
    replies: bool = True
    # Instagram: the comments source (newest first) gives no replies. With replies_per_post > 0,
    # another source (`instagram_replies`) asks for that many relevant comments per post, with
    # their replies, for the posts of the last `replies_since_days` days. 0: off.
    replies_per_post: int = Field(default=0, ge=0)
    replies_since_days: int | None = Field(default=2, ge=1)
    # Only posts published in the last N days (date filter of each Actor, `published_after` in
    # YouTube), still at most `posts`. Run every day, it collects the new posts and revisits the
    # recent ones (updated metrics and new comments). None: the latest `posts`, whatever their date.
    since_days: int | None = Field(default=None, ge=1)
    # Credential id per provider (apify, youtube); only needed if there are several of one.
    credentials: dict[Literal["apify", "youtube"], str] = Field(default_factory=dict)
    # Another schedule (of `schedules:`) for the sources of some platforms, e.g. {youtube: noon}.
    schedule_by_platform: dict[ACCOUNT_PLATFORMS, str] = Field(default_factory=dict)
    # Platforms not collected for any account (their handles stay in `accounts:`), e.g. to save
    # Apify credit: [instagram]. Removing it from the list turns them on again.
    disabled_platforms: list[ACCOUNT_PLATFORMS] = Field(default_factory=list)
    # Changes to the generated sources, by `<platform>_<kind>` (e.g. instagram_posts): another
    # `actor_id`, `timeout_seconds`, or `input` keys merged into the Actor input. Without them,
    # the defaults of config/accounts.py (the BBK Live pilot sources) are used.
    sources: dict[str, dict] = Field(default_factory=dict)

    @field_validator("sources")
    @classmethod
    def _known_sources(cls, value: dict[str, dict]) -> dict[str, dict]:
        from umucollect.config.accounts import SOURCE_KINDS

        for key in value:
            if key not in SOURCE_KINDS:
                raise ValueError(
                    f"account_defaults.sources: unknown {key!r}. "
                    f"Use one of: {', '.join(SOURCE_KINDS)}"
                )
        return value


EXTRACT_PARTS = Literal[
    "text",
    "meta",
    "opengraph",
    "twitter",
    "jsonld",
    "links",
    "images",
    "headings",
    "dates",
    "feeds",
    "selectors",
]


class SelectorRule(BaseModel):
    """A CSS selector of `extract.selectors`: the text of each element found, or an attribute
    (`attr: href`), or its HTML (`html: true`)."""

    css: str
    attr: str | None = None
    html: bool = False

    @field_validator("css")
    @classmethod
    def _valid_css(cls, value: str) -> str:
        from cssselect import GenericTranslator, SelectorError

        try:
            GenericTranslator().css_to_xpath(value)
        except SelectorError as error:
            raise ValueError(f"invalid CSS selector {value!r}: {error}") from error
        return value


def _check_css(value: str | None) -> str | None:
    if value is not None:
        SelectorRule(css=value)
    return value


class ValueRule(BaseModel):
    """A value inside an item: the element found with `css` (None: the item itself), its text or
    its attribute `attr`, and, with `pattern`, the first group of that regular expression (e.g.
    `post521248235` with `(\\d+)` -> 521248235). A plain string is the CSS of its text."""

    css: str | None = None
    attr: str | None = None
    pattern: str | None = None

    _css = field_validator("css")(classmethod(lambda cls, value: _check_css(value)))


class ItemsConfig(BaseModel):
    """Repeated blocks of a page that are records of their own: the messages of a forum thread,
    the comments of a blog... (normalize/html.py). Each item becomes a `comment` record of the
    page, with its author, date, text (without the quotes of other items), whom it quotes and
    its images."""

    selector: str  # CSS of every item
    id: str | ValueRule = ValueRule(attr="id")  # unique id of the item in the site
    author: str | ValueRule | None = None
    date: str | ValueRule | None = None
    text: str | None = None  # CSS of the text inside the item (default: the whole item)
    quote: str | None = None  # CSS of quoted items inside the text (kept apart)
    quote_author: str | ValueRule | None = None  # inside each quote
    quote_id: str | ValueRule | None = None  # inside each quote: id of the quoted item
    exclude_media: str | None = None  # CSS of images that are not content (e.g. emoticons)
    date_languages: list[str] = Field(default_factory=list)  # e.g. [es]: "Ayer 20:19"
    timezone: str | None = None  # of the dates written in the page (default: UTC)

    _css = field_validator("selector", "text", "quote", "exclude_media")(
        classmethod(lambda cls, value: _check_css(value))
    )


class ExtractConfig(BaseModel):
    """Parts of the HTML of every page kept in its `page` record (`extracted`), as with
    `sections` / `exclude_sections`: all by default; only `include` if given; minus `exclude`
    (normalize/html.py). The whole HTML is always kept in raw/. `selectors`: own parts, by
    name, with CSS selectors (e.g. mensajes: 'div[id^="post_message_"]'). `items`: repeated
    blocks that become records of their own (forum messages)."""

    include: list[EXTRACT_PARTS] | None = None
    exclude: list[EXTRACT_PARTS] | None = None
    selectors: dict[str, str | SelectorRule] | None = None
    items: ItemsConfig | None = None

    @field_validator("selectors")
    @classmethod
    def _rules(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        for rule in (value or {}).values():
            if isinstance(rule, str):
                SelectorRule(css=rule)
        return value


class SiteDefaults(BaseModel):
    """Settings of every site of `sites:` (config/sites.py); each site can change them."""

    # links: from the start pages, follow the links of the site (any site); sitemap: also the
    # site's sitemaps (optional, for sites that publish them); rss: also its RSS/Atom feeds
    # (the headline and date of every entry).
    discovery: list[Literal["links", "sitemap", "sections", "rss"]] = Field(
        default_factory=lambda: ["links"]
    )
    max_depth: int = Field(default=1, ge=0)  # link levels followed from the start pages
    # all: download every page found; links: only the pages whose links are followed (the start
    # pages and those above max_depth), the last level is listed with the text of its link, for
    # the news of each project (`news:`) to choose what to download.
    download: Literal["all", "links"] = "all"
    max_pages: int = Field(default=50, ge=1)  # pages downloaded per run and site
    max_new_urls: int = Field(default=500, ge=1)  # new URLs registered per run and site
    # Pages of the same item (a forum thread, a listing) followed after the first one: a link
    # that is the same URL changing only one of `page_params` (or /page/N/) keeps the depth of
    # its first page. 1: only the first page.
    follow_pages: int = Field(default=1, ge=1)
    page_params: list[str] = Field(default_factory=lambda: ["page", "pagina", "p"])
    delay: float = Field(default=1.0, ge=0)
    timeout_seconds: int = Field(default=30, ge=1)
    user_agent: str = "UMUCollect/1.0 (research; Universidad de Murcia)"
    # Leave out pages dated before the last `since_days` days (date in the URL or in the
    # sitemap; pages without a date are kept), so a site's whole archive is not pulled. 0: no
    # limit (e.g. recipes, forums).
    since_days: int = Field(default=7, ge=0)
    # Languages to keep (e.g. [es]), by the sitemap language or the page's <html lang>; a page
    # with no language given is kept. Empty: any language.
    languages: list[str] = Field(default_factory=list)
    extract: ExtractConfig = Field(default_factory=ExtractConfig)


class SiteConfig(BaseModel):
    """A website of any kind (config/sites.py)."""

    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    name: str | None = None
    url: str = Field(pattern=r"^https?://")
    category: str | None = None
    # Sections of the URL to keep (abc.es/economia/... -> "economia"); also the topic.
    sections: list[str] | None = None
    # Sections to leave out (e.g. lottery results, shopping, horoscope).
    exclude_sections: list[str] | None = None
    # Pages where every run starts (default: the front pages of `sections`, or `url`).
    start_urls: list[str] | None = None
    # Regular expressions on the URL: only URLs matching one of `include_urls` (if given), and
    # none of `exclude_urls`, are crawled.
    include_urls: list[str] | None = None
    exclude_urls: list[str] | None = None
    sitemaps: list[str] | None = None
    # RSS/Atom feeds read with `discovery: [links, rss]` (default: those its start pages announce).
    feeds: list[str] | None = None
    schedule: str | None = None
    discovery: list[Literal["links", "sitemap", "sections", "rss"]] | None = None
    max_depth: int | None = Field(default=None, ge=0)
    download: Literal["all", "links"] | None = None
    max_pages: int | None = Field(default=None, ge=1)
    max_new_urls: int | None = Field(default=None, ge=1)
    follow_pages: int | None = Field(default=None, ge=1)
    page_params: list[str] | None = None
    # Highlighted boxes of the site's pages, by name: the CSS selector of their links (e.g.
    # tendencias: '#sidebar p.ellipse > a'). Each time a downloaded page has them, they are kept
    # with their position in `web_highlights` and downloaded first.
    highlights: dict[str, str] | None = None

    @field_validator("highlights")
    @classmethod
    def _highlight_css(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        for css in (value or {}).values():
            SelectorRule(css=css)
        return value
    delay: float | None = Field(default=None, ge=0)
    timeout_seconds: int | None = Field(default=None, ge=1)
    user_agent: str | None = None
    since_days: int | None = Field(default=None, ge=0)
    languages: list[str] | None = None
    extract: ExtractConfig | None = None


class QueryConfig(BaseModel):
    """Posts found by search terms or hashtags (see config/queries.py)."""

    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    terms: list[str] = Field(min_length=1)
    category: str | None = None
    # Default: x, tiktok, instagram, youtube (Facebook cannot search with our Actors yet).
    platforms: list[Literal["x", "tiktok", "instagram", "youtube"]] | None = None
    posts: int = Field(default=20, ge=1)
    comments_per_post: int = Field(default=0, ge=0)
    since_days: int | None = Field(default=1, ge=1)
    language: str | None = None
    schedule: str | None = None

    @field_validator("platforms", mode="before")
    @classmethod
    def _searchable(cls, value: Any) -> Any:
        if isinstance(value, list) and "facebook" in value:
            raise ValueError(
                "queries: facebook cannot be searched yet (use x, tiktok, instagram, youtube)"
            )
        return value


class AccountConfig(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    category: str | None = None
    # Handle (or full URL) on each platform; platforms where the account is not are left out.
    platforms: dict[ACCOUNT_PLATFORMS, str]
    posts: int | None = Field(default=None, ge=1)
    comments_per_post: int | None = Field(default=None, ge=0)
    replies: bool | None = None

    @field_validator("platforms")
    @classmethod
    def _some_platform(cls, value: dict[str, str]) -> dict[str, str]:
        if not any(value.values()):
            raise ValueError("an account needs its handle on at least one platform")
        return value


class FieldRule(BaseModel):
    # Whitelist: keep only these fields (plus the core ids and links), ignoring the profile.
    include: list[str] | None = None
    # Add these fields to the profile (e.g. profile minimal + hashtags). Dotted paths allowed.
    add: list[str] | None = None
    # Blacklist: remove these fields. Dotted paths allowed (e.g. metrics.saves).
    exclude: list[str] | None = None


class NormalizationConfig(BaseModel):
    """Which fields of the normalized records are kept (see umucollect/normalize/fields.py)."""

    enabled: bool = True
    schema_name: str = Field(default="umu_social_item", alias="schema")
    # minimal: fields for stats and exports; standard: all common fields + extra, no raw;
    # full: also the original raw item.
    profile: Literal["minimal", "standard", "full"] = "standard"
    # Override the profile for the raw item and the platform-specific fields (None: profile).
    keep_raw: bool | None = None
    keep_extra: bool | None = None
    fields: dict[Literal["account", "post", "comment", "page"], FieldRule] = Field(
        default_factory=dict
    )
    export_schemaorg_blogposting: bool = False

    @model_validator(mode="after")
    def _known_fields(self) -> NormalizationConfig:
        from umucollect.normalize.fields import check_field, check_not_core

        for record_type, rule in self.fields.items():
            if rule.include and rule.add:
                raise ValueError(
                    f"normalization.fields.{record_type}: use either include (only these fields) "
                    f"or add (profile plus these fields), not both"
                )
            for path in [*(rule.include or []), *(rule.add or [])]:
                check_field(record_type, path)
            for path in rule.exclude or []:
                check_field(record_type, path)
                check_not_core(record_type, path)
        return self


class DeduplicationConfig(BaseModel):
    enabled: bool = True
    keys: list[str] = Field(default_factory=lambda: ["url"])


# `interactions` and `users` are computed from posts and comments (umucollect/interactions.py).
EXPORT_DATASETS = (
    "accounts",
    "posts",
    "comments",
    "pages",
    "media",
    "snapshots",
    "interactions",
    "users",
)
EXPORT_DATASET_ALIASES = {"normalized_items": "posts"}


class ExportFilters(BaseModel):
    platforms: list[str] | None = None
    # Collected since (first time the record was seen): yesterday, today, 7d or an ISO date.
    since: str | None = None
    # Published since (created_at of the post or comment); same formats.
    published_since: str | None = None
    # Only these accounts: handle of the account, or author of the post or comment.
    accounts: list[str] | None = None


class ExportConfig(BaseModel):
    id: str
    format: Literal["jsonl", "csv", "sqlite", "database"]
    dataset: str = "posts"
    # Placeholders: {base}, {id}, {run_id}, {date}. Default: {base}/exports/{id}_{run_id}.<format>
    path: str | None = None
    # Dotted paths into each record (e.g. metrics.likes, extra.isPinned, media_refs.0).
    # None: the whole record (jsonl) or the main columns of the table (csv).
    fields: list[str] | None = None
    filters: ExportFilters = Field(default_factory=ExportFilters)
    target: dict | None = None

    @field_validator("dataset")
    @classmethod
    def _known_dataset(cls, value: str) -> str:
        value = EXPORT_DATASET_ALIASES.get(value, value)
        if value not in EXPORT_DATASETS:
            raise ValueError(f"dataset must be one of {', '.join(EXPORT_DATASETS)}")
        return value


PipelineStep = Literal["collect", "media", "normalize", "index", "export", "news"]


class NewsConfig(BaseModel):
    """News of the project (pipeline/news.py), in two phases. Phase 1: the `sites:` of the YAML
    are crawled into `paths.web` (shared by the projects with the same folder): their URLs, with
    the text of their links and the headlines of their feeds, in its `web_urls` table. Phase 2:
    the project picks the ones that talk about it (its `keywords`), downloads them and keeps them
    in `paths.news`. With `web` (another YAML, e.g. a crawler of its own in cron), phase 1 is
    that YAML's and the project only does phase 2."""

    # Optional: YAML of a crawler that does phase 1 (relative to this YAML's folder or absolute);
    # then the `sites:` of this YAML are not crawled.
    web: str | None = None
    keywords: list[str] = Field(min_length=1)
    # Where a keyword is looked for: the URL, the text of its link, the headline its sitemap
    # gives, and the title/text of the pages the crawler already downloaded.
    match_on: list[Literal["url", "link_text", "title", "text"]] = Field(
        default_factory=lambda: ["url", "link_text", "title", "text"]
    )
    sites: list[str] | None = None  # ids of sites of the crawler YAML; None: all
    # Pages of the project on the sites of the crawler, downloaded every run to find its news:
    # tag pages, the site's search ({keyword} is replaced by every keyword). Site id -> URLs or
    # paths. Their links are registered in the shared web_urls (found_via project:<id>).
    seeds: dict[str, list[str]] = Field(default_factory=dict)
    include_urls: list[str] = Field(default_factory=list)  # pages always taken (whole URLs)
    # Sites of `sites:` whose every page is taken, with or without a keyword (e.g. the website of
    # the project itself).
    whole_sites: list[str] = Field(default_factory=list)
    exclude_urls: list[str] = Field(default_factory=list)  # regular expressions left out
    since_days: int = Field(default=0, ge=0)  # only URLs found in the last N days; 0: all
    max_pages: int = Field(default=100, ge=1)  # pages downloaded per run
    # After downloading, keep only pages whose URL, title, description or text has a keyword
    # (the link text can be misleading); the others stay in news_matches as discarded.
    confirm: bool = True
    delay: float = Field(default=2.0, ge=0)  # between requests to sites not in the crawler YAML
    user_agent: str = "UMUCollect/1.0 (research; Universidad de Murcia)"
    # Files of the news pages (the images of their own content...), in paths.news/media. Default:
    # images and thumbnails, no videos (those of the social networks are in `media:`). With
    # `news.web`, the media of that crawler YAML.
    media: MediaConfig | None = None


class PipelineConfig(BaseModel):
    # Steps run in order by `umucollect run`; the run stops at the first failing step.
    steps: list[PipelineStep] = Field(
        default_factory=lambda: ["collect", "media", "normalize", "index"]
    )


class UMUCollectProjectConfig(BaseModel):
    project: ProjectConfig
    paths: PathConfig = Field(default_factory=PathConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    media: MediaConfig = Field(default_factory=MediaConfig)
    credentials: list[CredentialConfig] = Field(default_factory=list)
    sources: list[SourceConfig] = Field(default_factory=list)
    account_defaults: AccountDefaults = Field(default_factory=AccountDefaults)
    accounts: list[AccountConfig] = Field(default_factory=list)
    queries: list[QueryConfig] = Field(default_factory=list)
    site_defaults: SiteDefaults = Field(default_factory=SiteDefaults)
    sites: list[SiteConfig] = Field(default_factory=list)
    # When the project is collected by cron (`umucollect cron install`): name -> cron expression
    # (server time), and the default schedule of its sources. See scheduler/cron.py.
    schedules: dict[str, str] = Field(default_factory=dict)
    schedule: str | None = None
    normalization: NormalizationConfig = Field(default_factory=NormalizationConfig)
    deduplication: DeduplicationConfig = Field(default_factory=DeduplicationConfig)
    exports: list[ExportConfig] = Field(default_factory=list)
    pipeline: PipelineConfig = Field(default_factory=PipelineConfig)
    news: NewsConfig | None = None
    # Folder of the YAML the config was read from (config/loader.py), for relative paths.
    config_dir: str | None = None

    @model_validator(mode="after")
    def _expand_accounts(self) -> UMUCollectProjectConfig:
        """Add the sources of `accounts:` and `queries:` after the `sources:` of the YAML
        (config/accounts.py, config/queries.py)."""
        from umucollect.config.accounts import credential_for, expand_accounts
        from umucollect.config.queries import expand_queries
        from umucollect.config.sites import expand_sites

        for block, items in (
            ("accounts", self.accounts),
            ("queries", self.queries),
            ("sites", self.sites),
        ):
            ids = [item.id for item in items]
            repeated = sorted({value for value in ids if ids.count(value) > 1})
            if repeated:
                raise ValueError(f"{block}: repeated id {', '.join(repeated)}")

        def credential(provider: str) -> str | None:
            return credential_for(
                provider, self.credentials, self.account_defaults.credentials.get(provider)
            )

        existing = {
            source.id
            for source in self.sources
            if source.account or source.query or source.kind == "web"
        }
        generated = [
            SourceConfig.model_validate(source)
            for source in [
                *expand_accounts(self.accounts, self.account_defaults, self.credentials),
                *(expand_queries(self.queries, credential) if self.queries else []),
                *expand_sites(self.sites, self.site_defaults),
            ]
            if source["id"] not in existing  # already expanded (config validated twice)
        ]
        self.sources = [*self.sources, *generated]

        ids = [source.id for source in self.sources]
        repeated = sorted({value for value in ids if ids.count(value) > 1})
        if repeated:
            raise ValueError(f"sources: repeated id {', '.join(repeated)}")
        self._check_schedules()
        return self

    def _check_schedules(self) -> None:
        """Every source gets a schedule (its own or the project's) that exists in `schedules:`,
        and a chained source has the same one as the source it takes its input from."""
        for name, expression in self.schedules.items():
            if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
                raise ValueError(f"schedules: invalid name {name!r} (letters, digits, _ and -)")
            if not CRON_PATTERN.match(" ".join(str(expression).split())):
                raise ValueError(
                    f"schedules.{name}: {expression!r} is not a cron expression "
                    f'(minute hour day-of-month month day-of-week, e.g. "0 8,20 * * *")'
                )

        used = [("schedule", self.schedule)]
        used += [
            (f"account_defaults.schedule_by_platform.{platform}", name)
            for platform, name in self.account_defaults.schedule_by_platform.items()
        ]
        used += [(f"queries.{query.id}.schedule", query.schedule) for query in self.queries]
        used += [(f"sites.{site.id}.schedule", site.schedule) for site in self.sites]
        used += [(f"sources.{source.id}.schedule", source.schedule) for source in self.sources]
        for where, name in used:
            if name is not None and name not in self.schedules:
                known = ", ".join(self.schedules) or "none: add a schedules: block"
                raise ValueError(f"{where}: unknown schedule {name!r}. Schedules: {known}")

        for source in self.sources:
            if source.schedule is None:
                source.schedule = self.schedule
        by_id = {source.id: source for source in self.sources}
        for source in self.sources:
            origin = by_id.get((source.options.get("inputs_from") or {}).get("source"))
            if origin is not None and origin.schedule != source.schedule:
                raise ValueError(
                    f"sources.{source.id}: schedule {source.schedule!r} differs from "
                    f"{origin.id!r} ({origin.schedule!r}), whose items it takes as input"
                )

    def sources_of_schedule(self, schedule: str | None) -> list[SourceConfig]:
        """Sources collected by a schedule (all of them for None)."""
        if schedule is not None and schedule not in self.schedules:
            raise ValueError(
                f"Unknown schedule {schedule!r}. Schedules: {', '.join(self.schedules)}"
            )
        return [s for s in self.sources if schedule is None or s.schedule == schedule]
