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

from pydantic import BaseModel, Field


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


class NormalizationConfig(BaseModel):
    enabled: bool = True
    schema_name: str = Field(default="umu_social_item", alias="schema")
    keep_raw: bool = True
    export_schemaorg_blogposting: bool = False


class DeduplicationConfig(BaseModel):
    enabled: bool = True
    keys: list[str] = Field(default_factory=lambda: ["url"])


class ExportConfig(BaseModel):
    id: str
    format: Literal["jsonl", "csv", "sqlite", "database"]
    dataset: str = "normalized_items"
    path: str | None = None
    fields: list[str] | None = None
    target: dict | None = None


PipelineStep = Literal["collect", "media", "normalize", "index"]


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