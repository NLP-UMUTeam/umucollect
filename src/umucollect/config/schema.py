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

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class ProjectConfig(BaseModel):
    id: str
    name: str | None = None
    description: str | None = None
    timezone: str = "Europe/Madrid"


class PathConfig(BaseModel):
    base: str = "."


class DatabaseStorageConfig(BaseModel):
    backend: Literal["sqlite"] = "sqlite"
    path: str = "{base}/db.sqlite"


class FileStorageConfig(BaseModel):
    backend: Literal["filesystem"] = "filesystem"
    path: str
    layout: str | None = None


class StorageConfig(BaseModel):
    database: DatabaseStorageConfig = Field(default_factory=DatabaseStorageConfig)
    raw: FileStorageConfig = Field(
        default_factory=lambda: FileStorageConfig(path="{base}/raw")
    )
    normalized: FileStorageConfig = Field(
        default_factory=lambda: FileStorageConfig(path="{base}/normalized")
    )
    media: FileStorageConfig = Field(
        default_factory=lambda: FileStorageConfig(path="{base}/media")
    )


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


class SourceScheduleConfig(BaseModel):
    type: Literal["manual", "cron"] = "manual"
    expression: str | None = None


class SourceConfig(BaseModel):
    id: str
    platform: str
    backend: str | None = None
    connector: str | None = None
    link: str | None = None
    credential: str | None = None
    schedule: SourceScheduleConfig = Field(default_factory=SourceScheduleConfig)
    options: dict = Field(default_factory=dict)
    params: dict = Field(default_factory=dict)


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
    fields: dict[Literal["account", "post", "comment"], FieldRule] = Field(default_factory=dict)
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


EXPORT_DATASETS = ("accounts", "posts", "comments", "media", "snapshots")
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


PipelineStep = Literal["collect", "media", "normalize", "index", "export"]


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
    normalization: NormalizationConfig = Field(default_factory=NormalizationConfig)
    deduplication: DeduplicationConfig = Field(default_factory=DeduplicationConfig)
    exports: list[ExportConfig] = Field(default_factory=list)
    pipeline: PipelineConfig = Field(default_factory=PipelineConfig)