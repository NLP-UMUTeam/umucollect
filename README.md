<p align="center">
  <img src="docs/umucollect-logo.png" alt="UMUCollect logo" width="500"/>
</p>

# UMUCollect

Local-first data collection and normalization toolkit for social media.

UMUCollect collects accounts, posts, comments and media from social media platforms, keeps every
raw response, normalizes everything to a common format and stores it in a local SQLite database.
A project is described in a YAML file and run with a single command.

## Features

* YAML-based project configuration; secrets are read from environment variables (`.env`).
* Accounts written once (`accounts:`), with a category, expanded into the sources of each
  platform; daily collection of the last days' posts (new ones and updated recent ones).
* Search by terms or hashtags (`queries:`) on X, TikTok, Instagram and YouTube, newest first.
* Scheduling from the YAML (`schedules:`), per project, platform or query, installed in the
  crontab with `umucollect cron install`.
* Platforms: Instagram, X/Twitter, TikTok and Facebook through [Apify](https://apify.com) Actors,
  and YouTube through the official YouTube Data API (by channel or by keyword search).
* Raw data is never overwritten: every collection run has its own run id and raw file.
* Chained sources: a source can take its input from another one collected earlier in the same run
  (e.g. comments of the posts just collected).
* Media download: avatars, banners, images, videos, audio, thumbnails and subtitles, each file
  registered in the database and linked to its account or post. Full YouTube videos are
  downloaded with `yt-dlp`; separate Facebook video and audio tracks are merged with ffmpeg.
* Common format for accounts, posts and comments of every platform, with comment threads
  (replies linked to their parent). Which fields are kept is configurable in the YAML (profiles,
  whitelist / blacklist of fields); the raw data always keeps everything.
* Metric history: every run stores a snapshot of followers, likes, views, etc.
* Statistics from the console (`umucollect stats`): totals, what is new, coverage of comments and
  media, Apify cost per platform/source, evolution over time and top content.
* Exports to CSV or JSON Lines (`umucollect export`), defined in the YAML: dataset, fields and
  filters (platforms, accounts, dates).
* Provenance and cost: Apify Actors run asynchronously (no 5-minute limit); the Actor build and
  the real cost of every run are stored with the raw data, and every `run` writes a manifest.

## Requirements

* Python 3.11+
* ffmpeg (to merge Facebook video and audio tracks)
* An Apify API token and/or a YouTube Data API key

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env   # then fill in APIFY_TOKEN and YOUTUBE_API_KEY
```

`yt-dlp` and `deno` (the JavaScript runtime YouTube requires for `yt-dlp`) are installed as
Python dependencies.

## Usage

```bash
umucollect validate examples/project.example.bbk.yaml   # check the YAML
umucollect prepare examples/project.example.bbk.yaml    # create the project folders
umucollect run examples/project.example.bbk.yaml        # run the whole pipeline
```

`run` executes the steps listed in `pipeline.steps` of the YAML, in order. If a source fails in
`collect` (e.g. the account does not exist on that platform), it is reported and the run goes on
with the other sources; the run then ends as "finished with problems" (exit code 1). An
unexpected error in any other step stops the run. Each step can also be run on its own:

| Command | What it does |
|---|---|
| `umucollect collect <yaml>` | Calls the Actors/APIs of every source and writes the raw responses. All sources of one call share the same run id. `--source` runs a single source. |
| `umucollect media <yaml>` | Downloads the media referenced in the latest raw run of each source. |
| `umucollect normalize <yaml>` | Converts the latest raw run of each source to accounts, posts and comments. `--run` picks a run; `--all-sources` also normalizes the raw data of sources no longer in the YAML (renamed, or of a disabled platform). |
| `umucollect index <yaml>` | Loads the normalized records into SQLite. `--platform` and `--run` restrict it. |
| `umucollect export <yaml>` | Writes the `exports:` of the YAML to CSV or JSON Lines (optional pipeline step `export`). |

Every `run` writes a manifest, `{base}/manifests/<run_id>.json`, whatever its outcome: steps,
durations, problems and, per source, what was collected and its Apify cost.

## Statistics

```bash
umucollect stats <yaml>                         # summary table, accounts and last run
umucollect stats <yaml> --by source             # group by platform (default), source or account
umucollect stats <yaml> --since 7d --top 10     # what is new in the last 7 days, top 10 posts/comments
umucollect stats <yaml> --history               # followers and post metrics in every run
umucollect stats <yaml> --fields                # % of records that have each field
umucollect stats <yaml> --format json           # everything as JSON (csv: the main table)
```

`stats` only reads the project (database, raw files and manifests). The main table has one row
per platform, source or account and a totals row: accounts, posts and comments (with how many
are new since `--since`, by default the last 24 hours), % of declared comments actually collected,
downloaded files, % of successful downloads, size, number of runs, Apify cost in USD and last
collection date. The cost comes from the Apify run metadata stored in the raw files
(`apify_run.usageTotalUsd`); sources that do not use Apify (the YouTube API) cost 0, and runs
collected before costs were recorded show `?`.

## Exports

Exports are defined in the `exports:` block of the YAML and written with `umucollect export <yaml>`
(all of them, or one with `--id`), or as a step of `run` by adding `export` to `pipeline.steps`:

```yaml
exports:
  - id: posts_csv
    format: csv                 # csv | jsonl
    dataset: posts              # accounts | posts | comments | media | snapshots | interactions | users
    fields: [platform, author_handle, created_at, text_raw, metrics.likes, metrics.views]
    filters:
      platforms: [instagram, tiktok]
      accounts: [bilbaobbklive]      # account handle, or author of posts/comments
      since: 7d                      # collected since: yesterday, today, 7d or a date
      published_since: 2026-09-01    # published since (posts and comments)
    path: "{base}/exports/{id}_{date}.csv"   # {base}, {id}, {run_id}, {date}
```

- `fields` are dotted paths into each record (`metrics.likes`, `extra.isPinned`, `media_refs.0`).
  Without `fields`, JSON Lines gets the whole record and CSV the main columns of the table.
- Records also carry `first_seen_at`, `last_seen_at` and `seen_count`. In CSV, lists and dicts are
  written as JSON and missing values as empty cells (a real 0 stays 0).
- Default path: `{base}/exports/{id}_{run_id}.<format>`. Exports only read the database.

Ad-hoc exports, without touching the YAML:

```bash
umucollect export <yaml> --dataset comments --format jsonl \
  --fields platform,author_handle,likes,text_raw --platform instagram --since 7d --out comments.jsonl
```

## Scheduled runs

When a project collects is set in its YAML, and `umucollect cron install` writes it to the
user's crontab; no need to edit the crontab by hand:

```yaml
schedules:                      # name -> cron expression (minute hour day month weekday, server time)
  twice_daily: "0 8,20 * * *"
  noon: "0 12 * * *"
schedule: twice_daily           # default schedule of every source
account_defaults:
  schedule_by_platform: {youtube: noon}   # optional: another schedule for some platforms
queries:
  - {id: q29n, terms: ["29N"], schedule: noon}   # optional: per query (or per source)
```

```bash
umucollect cron show projects/<p>.yaml      # the lines that would be installed
umucollect cron install projects/<p>.yaml   # install or update them (run again after editing)
umucollect cron remove projects/<p>.yaml    # remove them
```

Each schedule used by some source becomes one crontab line that runs
`scripts/umucollect-cronjob.sh <yaml> --schedule <name>`. The project's lines live between two marker
comments (`# >>> umucollect <project>` ... `# <<< umucollect <project>`); `install` replaces only
that block and keeps the rest of the crontab. `umucollect run <yaml> --schedule <name>` collects
only the sources of that schedule (media, normalize and index work as always). A chained source
must have the same schedule as the source it takes its input from (checked by `validate`).

`scripts/umucollect-cronjob.sh <project.yaml> [--schedule <name>]` (formerly
`daily_collect.sh`) runs `umucollect run` with the
repo's `.venv` and `.env`, writes a dated log to `<paths.base>/logs/` ending with the
`umucollect stats` summary, also saves that summary to `<paths.base>/stats/` (`stats.txt`,
`stats.json`, `stats.csv`, overwritten every run, so a web page can link to the folder), waits
(up to 2 hours) if another run of the same project is in progress, and returns the exit code of
`run`. Errors before the log starts go to `<paths.base>/logs/cron.log`.

## Project configuration

See [`examples/project.example.bbk.yaml`](examples/project.example.bbk.yaml) for a complete
project with the five platforms. The main blocks are:

```yaml
project:
  id: bbklive
  name: BBK Live

paths:
  base: /data/umucollect-projects/bbklive   # everything is stored under this folder...

storage:
  media:
    path: "{base}/media"   # ...except media, which can go elsewhere (e.g. /data/big-disk/media)

media:
  mode: archive          # none | metadata | cache | archive (cache/archive download files)
  types: {thumbnails: true, images: true, videos: true, audio: true, subtitles: true}
  limits: {max_file_size_mb: 4000}
  ytdlp: {max_height: 1080, subtitle_langs: ["es", "en", ".*-orig"]}

pipeline:
  steps: [collect, media, normalize, index]

credentials:
  - id: apify_main
    provider: apify
    type: api_token
    env: APIFY_TOKEN

account_defaults:
  posts: 5                 # at most 5 posts per platform on every run
  comments_per_post: 50
  since_days: 7            # only posts of the last 7 days (new ones + recent ones again)

accounts:
  - id: bbk
    category: event
    platforms:
      instagram: bilbaobbklive
      x: bilbaobbklive
      tiktok: bilbaobbklive
      facebook: bilbaobbkliveoficial
      youtube: https://www.youtube.com/user/BilbaoBBKLiveOficial
```

### Accounts

Each account is written once in `accounts:`, with a `category` (a free label kept in every
record as `collection.category`, e.g. university, party, event) and its handle or URL on each
platform. It is expanded into the usual sources: profile, posts and comments on Instagram, X,
TikTok and Facebook (the profile always, even on days without new posts), and the channel on
YouTube, with ids `<account>_<platform>_<kind>`
(`bbk_instagram_posts`, `bbk_x_comments`...). Platforms where the account is not are left out.

`account_defaults` sets, for every account (and `posts`, `comments_per_post`, `replies` can be
changed per account):

| Option | Meaning |
|---|---|
| `posts` | Posts per platform on every run (default 5). |
| `comments_per_post` | Comments per post (default 30), newest first (Instagram through `apify/instagram-scraper`, without replies; Facebook with `RECENT_ACTIVITY`; X `Latest`; YouTube by time; TikTok has no order option). Comment sources also get a total limit enforced by Apify (`max_results`): posts × comments, × 2 on Facebook with replies, which come as extra results without limit. |
| `replies` | Collect replies to comments (default true). |
| `replies_per_post`, `replies_since_days` | Instagram replies (see «Comment threads»); default 0 (off) and 2 days. |
| `since_days` | Only posts published in the last N days, still at most `posts` (date filter of each Actor; `published_after` on YouTube). Run every day, it collects the new posts and revisits the recent ones. Without it, the latest `posts` whatever their date. |
| `credentials` | Credential per provider (`apify`, `youtube`), only if there are several. |
| `sources` | Changes per `<platform>_<kind>`: another `actor_id`, `input` keys merged into the Actor input, `max_results`, `max_charge_usd`, `timeout_seconds`, or YouTube options. |

The Actors and their inputs are the templates in `src/umucollect/config/accounts.py`.
`umucollect validate <yaml> --show-sources` prints every source as it will run. Hand-written
`sources:` can be used too, alone or together with `accounts:` (they run first).

To collect another account, add it to `accounts:` (or copy the example to
`projects/<name>.yaml` for a new project), then `umucollect validate` and `umucollect run`.

### Interactions between users

Two more export datasets, computed from posts and comments (nothing new is collected), for a graph
of users (drawing and analysing it is left to other tools such as Gephi or networkx):

- `interactions`: one row per edge `source_user` → `target_user` with its `type`: `comment` (to
  the author of the post), `reply` (to `reply_to_handle`) or `mention` (to each mention, except
  who the comment answers), plus `record_id`, `post_id`, `created_at`, `account` and `category`.
- `users`: one row per user and platform with posts, comments, comments received, replies and
  mentions given and received, first and last time seen, and whether it is an account of the
  project.

```bash
umucollect export projects/<p>.yaml --dataset interactions --format jsonl
umucollect export projects/<p>.yaml --dataset users --format csv
```

Users are compared without "@" and in lowercase; Facebook gives no username, so its display name
is used. Platforms do not say who likes what (only how many), so there are no like edges.

### Comment threads

Every comment keeps its place in the thread (post → top-level comment → replies), so each text
can be read with what it answers: `parent_comment_id`, `depth`, `root_comment_id` (top-level
comment of the thread), `parent_missing` (the parent was not collected), `reply_to_handle` (who it
answers: given by X; elsewhere the "@handle" at the start of the text or the parent's author),
`is_creator` (written by the post's author) and `context_id` (id of the text it answers: the
parent, or the post at depth 0). Exports of `comments` can add that text with
`context.<field>`, `parent.<field>` and `post.<field>` (e.g. `context.text_raw`).

Instagram: the comments source (newest first) gives no replies. `account_defaults.replies_per_post`
(default 0, off) adds `<account>_instagram_replies` (`apify/instagram-comment-scraper`: the most
relevant comments of each post with their replies, capped by Apify) for the posts of the last
`replies_since_days` days (default 2).

### Queries

`queries:` collects posts found by search terms or hashtags, newest first, on X, TikTok,
Instagram and YouTube (Facebook cannot be searched with the Actors used). Terms can be written
with or without `#`; each platform uses what works best for it (checked with #29N):

| Platform | Search |
|---|---|
| X | Advanced search as written (`since:` and `lang:` added), `Latest`. Without `#` it also finds the word in text. |
| TikTok | Video search, `LATEST`, terms without `#` (with `#` it returns nothing). |
| Instagram | The hashtag page of each term (`29N` → `/explore/tags/29n/`); the Actor has no keyword search. |
| YouTube | Search `order: date`, plus statistics and comments of every video found. |

```yaml
queries:
  - id: q29n
    terms: ["29N", "elecciones generales"]
    category: elections
    platforms: [x, tiktok, instagram, youtube]   # default: all four
    posts: 20                # per platform on every run (default 20)
    comments_per_post: 0     # comments of each post found (default 0)
    since_days: 1            # only posts of the last N days (default 1)
    language: es             # optional: X and YouTube
```

Sources are `<query>_<platform>_search` (and `_comments`); every record keeps the terms in
`collection.query`. See `src/umucollect/config/queries.py`.

### Sources

| `platform` / `backend` | Use |
|---|---|
| `instagram` / `apify` | Instagram Actors (`apify/instagram-scraper`, `apify/instagram-comment-scraper`). |
| `twitter` / `apify` | X/Twitter tweet Actor. |
| `apify` / `actor` | Any Apify Actor: `options.actor_id` and `options.input` are sent as is. Extra datasets linked by the Actor (fields ending in `DatasetUrl`, e.g. TikTok comments) are also saved. |
| `youtube` / `api` with `connector: channel` | A channel (`link` to `/@handle`, `/user/name` or `/channel/id`): channel data, latest `max_videos` videos (or `video_ids`; `published_after` keeps only videos from a date), all comments and replies. |
| `youtube` / `api` | Keyword search (`options.query` or `options.queries`). |

`options.max_results` and `options.max_charge_usd` limit any Apify source: Apify stops the Actor
and charges nothing beyond them (run options `maxItems` and `maxTotalChargeUsd`).

`options.inputs_from` fills an Actor input field from the items of another source collected
earlier in the same run: `source`, `field` (item field to take), `input_key` (Actor input field)
and optionally `as_object` (wrap each value, e.g. `{"url": value}`). Sources run in YAML order.

### Supported Actors

Normalization and media extraction depend on the Actor's output format. Supported:
`apify/instagram-scraper`, `apify/instagram-comment-scraper`, `apidojo/tweet-scraper`,
`clockworks/tiktok-scraper`, `apify/facebook-pages-scraper`, `apify/facebook-posts-scraper` and
`apify/facebook-comments-scraper`.

## Storage layout

```text
{base}/raw/<source_id>/<run_id>.json                  raw response of each source and run
{base}/normalized/<platform>/<run_id>/accounts.jsonl  normalized records, one folder per platform
{base}/normalized/<platform>/<run_id>/posts.jsonl
{base}/normalized/<platform>/<run_id>/comments.jsonl
{media}/<platform>/<account|post>/<id>/...            downloaded files ({media} = storage.media.path)
{base}/db.sqlite                                      project database
{base}/manifests/<run_id>.json                        what each run did, its problems and its cost
{base}/logs/
```

`storage.raw.path`, `storage.normalized.path`, `storage.database.path` and `storage.media.path`
default to folders under `paths.base` and can each point somewhere else. A typical case is keeping
the text data where an application needs it and sending the media, which grows much faster, to a
bigger disk or to a network folder mounted on the server. Paths in the `media` table are relative
to `storage.media.path`, so the media folder can be moved later by changing only the YAML.

The run id is the UTC time of the collection (e.g. `20261006T085757Z`). Raw files from older
versions (`raw/<source_id>/<platform>_raw.json`) are read as the run `legacy`.

## Database

| Table | Content |
|---|---|
| `accounts` | Latest version of each account (profile, followers, counters...). |
| `posts` | Latest version of each post (text, type, metrics...). |
| `comments` | Comments and replies, with `post_id`, `parent_comment_id` and `depth`. |
| `snapshots` | Values seen in each run (followers, likes, views...): the history. |
| `media` | Downloaded files: owner, role, path (relative to `storage.media.path`), sha256, run id, status. |

Records have ids like `instagram:post:<id>`, a `platform` column, the main fields as columns and
the whole record in `data_json` (the fields kept by the `normalization:` block, see below). Rules: dates in UTC ISO 8601; `null` only when the platform does not provide a
value (a real 0 stays 0); counters given as text are converted to numbers.

```bash
sqlite3 -header -column /data/umucollect-projects/bbklive/db.sqlite \
  "select platform, handle, followers from accounts order by followers desc"
```

## Normalization

`normalize` turns the raw data into accounts, posts and comments with common fields. The
`normalization:` block of the YAML decides which fields are kept in `normalized/` and in the
database; the raw files always keep everything, so a field can be brought back by changing the
YAML and normalizing again.

```yaml
normalization:
  profile: standard        # minimal | standard (default) | full
  keep_raw: false          # optional, overrides the profile
  keep_extra: true         # optional, overrides the profile
  fields:                  # optional, per record type: account, post, comment
    post:    {add: [hashtags, location], exclude: [metrics.saves]}   # profile + these - these
    comment: {include: [text_raw, created_at, author_handle, likes]} # only these
```

| Profile | Keeps |
|---|---|
| `full` | Every common field, `extra` (platform-specific fields) and `raw` (the original item). |
| `standard` | Every common field and `extra`, without `raw` (it is already in `raw/`). Default. |
| `minimal` | What statistics and exports use: text, dates, author, main metrics and media links. |

- Per record type, choose fields by name:
  - `include` (whitelist): keep **only** these fields, ignoring the profile;
  - `add`: the profile **plus** these fields (e.g. `minimal` plus `hashtags`);
  - `exclude` (blacklist): the profile (or the whitelist) **minus** these fields.

  `include` and `add` cannot be used together. All accept dotted paths inside dict fields
  (`metrics.likes`, `extra.isPinned`).
- Ids and links between records (`id`, `platform`, native ids, `post_id`, `post_url`,
  `parent_comment_id`, `depth`, `collection`, and `url` of posts) are always kept: deduplication,
  indexing and linking comments to their posts need them. `umucollect validate` rejects unknown
  fields and attempts to exclude these.

On the BBK Live example, normalized files take 588 KB with `full`, 268 KB with `standard` and
120 KB with `minimal` (raw data: 484 KB).

## Credentials

Credentials are declared in the YAML and resolved from environment variables, usually loaded from
`.env`. Secrets must not be committed.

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

## Development

```bash
python -m pytest
ruff check src tests
```
