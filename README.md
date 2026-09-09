<p align="center">
  <img src="docs/umucollect-logo.png" alt="UMUCollect logo" width="500"/>
</p>

# UMUCollect

Local-first data collection and normalization toolkit.

UMUCollect is designed to collect, normalize, store and export data from social media,
web sources, APIs and local datasets.

The project follows a local-first approach: raw responses are preserved as JSON,
normalized records are exported as JSONL, and a local SQLite database is used as
project memory for indexing and deduplication.

## Goals

* YAML-based project configuration.
* Local-first collection and storage.
* Explicit credential resolution through environment variables.
* Raw JSON preservation.
* Normalization to a common social item schema.
* SQLite-based indexing and deduplication.
* Source-level execution for safer testing and incremental collection.
* Future support for multimedia-aware storage policies.
* Future exports to JSONL, CSV and databases.

## Current scope

* YouTube Data API connector.
* Instagram collection through Apify.
* Twitter/X collection through Apify.
* Normalization to a common UMU social item schema.
* SQLite indexing of normalized items.
* Per-source execution with `--source`.

## Planned scope

* TikTok collection through Apify.
* Facebook collection through Apify.
* Run/snapshot tracking for scheduled collections.
* Structured collection statistics.
* CSV exports.
* Multimedia download/storage policies.

## Basic workflow

```bash
umucollect validate examples/project.example.yaml
umucollect prepare examples/project.example.yaml
umucollect collect examples/project.example.yaml
umucollect normalize examples/project.example.yaml
umucollect index examples/project.example.yaml
```

A single source can be executed with `--source`:

```bash
umucollect collect examples/project.example.yaml --source twitter_umu_posts
umucollect normalize examples/project.example.yaml --source twitter_umu_posts
umucollect index examples/project.example.yaml --source twitter_umu_posts
```

## Storage layout

A project stores data under its configured base path:

```text
{base}/raw/
{base}/normalized/
{base}/exports/
{base}/db.sqlite
```

Raw files preserve the original API or Apify responses. Normalized files contain
one JSON object per line using the common UMU social item schema. SQLite stores
deduplicated historical items and updates their `last_seen_at` and `seen_count`
when they are observed again.

## Credentials

Credentials are declared in the YAML configuration but resolved from environment
variables, usually loaded from `.env`.

Example:

```yaml
credentials:
  - id: yt_main
    provider: youtube
    type: api_key
    env: YOUTUBE_API_KEY

  - id: apify_main
    provider: apify
    type: api_token
    env: APIFY_TOKEN
```

Secrets should not be committed to the repository.



## Project configuration

UMUCollect projects are configured with YAML files.

Example:

```yaml
project:
  id: umu
  name: UMU Social Media Project
  timezone: Europe/Madrid

paths:
  base: /data/user/umucollect/umu

credentials:
  - id: yt_main
    provider: youtube
    type: api_key
    env: YOUTUBE_API_KEY

  - id: apify_main
    provider: apify
    type: api_token
    env: APIFY_TOKEN

sources:
  - id: twitter_umu_posts
    platform: twitter
    backend: apify
    link: "https://x.com/UMU"
    credential: apify_main
    options:
      actor_id: "apidojo/tweet-scraper"
      input:
        twitterHandles:
          - "UMU"
        maxItems: 10
        sort: "Latest + Top"
      timeout_seconds: 300
```
      
## Upcoming features

- Normalize dates consistently across platforms.
- Add a web dashboard to inspect sources, items, errors and collection status.
- Add a `stats` command for SQLite summaries and examples.
- Track collection runs in SQLite with per-source execution history.
- Report inserted vs updated items during indexing.
- Preserve daily raw/normalized snapshots.
- Improve error handling for Apify-based sources.
- Add safer collection controls: `--dry-run`, limits and recent-run skipping.
- Add TikTok and Facebook connectors through Apify.
- Add CSV export for normalized items.