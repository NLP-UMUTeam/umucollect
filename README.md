<p align="center">
  <img src="docs/umucollect-logo.png" alt="UMUCollect logo" width="500"/>
</p>

# UMUCollect

Local-first data collection and normalization toolkit for social media and websites.

UMUCollect collects accounts, posts, comments and media from social media platforms, and the pages
of any website (news, forums, recipes...) by following their links. It keeps every raw response,
normalizes everything to a common format and stores it in a local SQLite database. A project is
described in a YAML file and run with a single command.

## Features

* YAML-based project configuration; secrets are read from environment variables (`.env`).
* Accounts written once (`accounts:`), with a category, expanded into the sources of each
  platform; daily collection of the last days' posts (new ones and updated recent ones).
* Search by terms or hashtags (`queries:`) on X, TikTok, Instagram and YouTube, newest first.
* Scheduling from the YAML (`schedules:`), per project, platform or query, installed in the
  crontab with `umucollect cron install`.
* Platforms: Instagram, X/Twitter, TikTok and Facebook through [Apify](https://apify.com) Actors,
  and YouTube through the official YouTube Data API (by channel or by keyword search).
* Websites of any kind (`sites:`): a crawler that follows the links of each site (like
  spatie/crawler or Crawlee), with its own user agent, a delay between requests and robots.txt;
  it keeps the whole HTML of every page and the state of every URL (incremental, with retries),
  and the sites are crawled at the same time. Every page becomes a `page` record with the same
  fields whatever the site (title, description, main text, authors, dates, language, what the
  page says it is), plus the parts of its HTML asked for in the YAML (metadata, Open Graph,
  JSON-LD, links, images, CSS selectors...). Sitemaps are optional.
* Two super-categories of sources, `social` (networks) and `web` (websites), kept in every record
  (`collection.kind`).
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
| `umucollect collect <yaml>` | Calls the Actors/APIs of every source (and crawls the websites) and writes the raw responses. All sources of one call share the same run id. `--source` runs a single source. |
| `umucollect media <yaml>` | Downloads the media referenced in the latest raw run of each source. |
| `umucollect normalize <yaml>` | Converts the latest raw run of each source to accounts, posts and comments (pages for websites, from their saved HTML). `--run` picks a run; `--all-sources` also normalizes the raw data of sources no longer in the YAML (renamed, or of a disabled platform). |
| `umucollect index <yaml>` | Loads the normalized records into SQLite. `--platform` and `--run` restrict it. |
| `umucollect export <yaml>` | Writes the `exports:` of the YAML to CSV or JSON Lines (optional pipeline step `export`). |
| `umucollect news <yaml>` | News of the project (`news:`): picks from the URLs of the shared crawler the ones that talk about it, downloads them into `paths.news` and indexes them (optional pipeline step `news`). `--summary` only shows what it has. |

Every `run` writes a manifest, `{rrss}/manifests/<run_id>.json`, whatever its outcome: steps,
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

Projects with websites (`sites:`) also get:

- **Websites**: one row per site with the URLs found and downloaded (+new), % downloaded, pending,
  failed and other states (`not_html`, `other_language`, `excluded`); the % of pages with text
  (at least 200 characters), date and image; listed URLs (`download: links`); pages served from
  another URL (redirected, e.g. a
  login notice); pages and seconds of its last run; last download.
- **Pages by type** (`page_type`: what each page says it is) and **by section** (first part of the
  URL path; the 10 most frequent of each site).

## Exports

Exports are defined in the `exports:` block of the YAML and written with `umucollect export <yaml>`
(all of them, or one with `--id`), or as a step of `run` by adding `export` to `pipeline.steps`:

```yaml
exports:
  - id: posts_csv
    format: csv                 # csv | jsonl
    dataset: posts              # accounts | posts | comments | pages | media | snapshots
                                # | interactions | users
    fields: [platform, author_handle, created_at, text_raw, metrics.likes, metrics.views]
    filters:
      platforms: [instagram, tiktok]
      accounts: [bilbaobbklive]      # account handle, or author of posts/comments (site of pages)
      since: 7d                      # collected since: yesterday, today, 7d or a date
      published_since: 2026-09-01    # published since (posts, comments and pages)
    path: "{base}/exports/{id}_{date}.csv"   # {base}, {rrss}, {news}, {id}, {run_id}, {date}
```

- `fields` are dotted paths into each record (`metrics.likes`, `extra.isPinned`, `media_refs.0`).
  Without `fields`, JSON Lines gets the whole record and CSV the main columns of the table.
- Records also carry `first_seen_at`, `last_seen_at` and `seen_count`. In CSV, lists and dicts are
  written as JSON and missing values as empty cells (a real 0 stays 0).
- Default path: `{rrss}/exports/{id}_{run_id}.<format>` (`{rrss}` is `paths.base` unless
  `paths.rrss` says otherwise). Exports only read the database.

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
`umucollect stats` summary, also saves that summary to `<paths.rrss>/stats/` (`stats.txt`,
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

### Websites

`sites:` crawls websites of any kind (news, forums, recipes, institutions...). See
[`examples/project.example.web.yaml`](examples/project.example.web.yaml) for a complete project.

```yaml
site_defaults:               # every site can change any of them
  discovery: [links]         # links: follow the links of the site; add `sitemap` to read its
                             # sitemaps and `rss` its RSS/Atom feeds (`feeds:` of a site, else
                             # the ones its start pages announce): headline and date of every entry
  max_depth: 1               # link levels followed from the start pages
  download: all              # all | links: only the pages whose links are followed (see News)
  max_pages: 50              # pages downloaded per run and site (the rest stay pending)
  max_new_urls: 500          # new URLs registered per run and site
  delay: 2.0                 # seconds between requests to the same site
  since_days: 7              # leave out pages with an older date in their URL or sitemap (0: no limit)
  languages: [es]            # only pages in these languages (<html lang>); empty: any
  extract:                   # parts of the HTML kept in every page record (default: all)
    exclude: [links]         # or include: [meta, jsonld]

sites:
  - id: abc
    url: https://www.abc.es
    exclude_sections: [autor]                  # first part of the path to leave out
  - id: forocoches
    url: https://forocoches.com
    start_urls: [/foro/, /foro/forumdisplay.php?f=2]   # downloaded again on every run
    since_days: 0
    exclude_urls: ["/member\\.php"]             # regular expressions (also include_urls)
    follow_pages: 5                            # next pages of each thread (same URL, page=N)
    extract:
      selectors:                               # own parts, by name, with CSS selectors
        title_bar: 'div.navbar'
      items:                                   # repeated blocks: every message, a comment record
        selector: div.postbit_wrapper
        id: {attr: id, pattern: '(\d+)'}
        author: 'div[id^="postmenu_"] > a'
        date: span.postdate                    # "Ayer 20:19" (dateparser, date_languages)
        text: 'div[id^="post_message_"]'
        quote: div.quote                       # quoted messages, kept apart (whom it answers)
        quote_author: b
        quote_id: {css: 'a[href*="showthread.php?p="]', attr: href, pattern: 'p=(\d+)'}
        exclude_media: img.inlineimg           # emoticons
        date_languages: [es]
        timezone: Europe/Madrid
```

Every site is a source `<id>_web` (`kind: web`) and goes through the same steps as the networks:

1. **collect** (`connectors/web/`): on every run, the start pages (`start_urls`, else the front
   pages of `sections`, else `url`) are downloaded again; then the pending URLs of the site,
   nearest first (depth), newest first (date in the URL or sitemap), up to `max_pages`. The whole
   HTML of every page is kept, and its links that belong to the crawl are registered as pending
   one level deeper, up to `max_depth`. Every page of the site that is not a file can be crawled
   (also URLs with `?`), except what the rules of the YAML leave out (`sections`,
   `exclude_sections`, `include_urls`, `exclude_urls`, `since_days`, `languages`). A page is
   downloaded once, except the start pages; failed ones are retried in later runs. Links are
   cleaned (no `#fragment`, no tracking parameters, no unfilled JavaScript templates).
2. **media**: the images of each page's own content (those of its main JSON-LD object, else its
   `og:image` unless the page says it is the site itself, `og:type: website`), not logos or menus;
   videos only if `media.types.videos` is on.
3. **normalize**: a `page` record per downloaded page, from the saved HTML and the YAML of now: a
   change of `extract:` takes effect by normalizing again, without downloading anything. With
   `extract.items`, every repeated block of a page (the messages of a forum thread) is also a
   `comment` record of the thread (`post_id` = its first page): author, date, text without the
   quotes of other messages, whom it answers (the first quote), and its own images and gifs
   (media step, `owner_type: comment`; not the ones in `exclude_media`, e.g. emoticons, nor those
   of the quotes). Their videos and embedded players are kept as links, not downloaded.

Highlighted boxes (`highlights:` of a site: a name and the CSS selector of the links of a box,
e.g. the trending threads of a forum or the most read news of a newspaper): every time a
downloaded page has the box, its links are kept with their position in the table
`web_highlights` (one row per run), and they are downloaded before the other pending URLs.

Next pages of the same item (a forum thread): a link that is the same URL changing only one of
`page_params` (`page`, `pagina`, `p` by default) or ending in `/page/N/` keeps the depth of its
first page, up to `follow_pages` pages (default 1: only the first). Every page has `part_of` (its
first page) and `page_number`. Pages served from another URL (e.g. a "registered users only"
notice) are marked `redirected` and give no items.

| Part of the HTML (`extract`) | What |
|---|---|
| `text` | Main text without menus, headers, footers or ads (and comments of forums and blogs), with [trafilatura](https://trafilatura.readthedocs.io); goes to `text_raw`. |
| `meta` | `<title>`, `<html lang>`, `<meta name=...>` (description, author, keywords), canonical URL. |
| `opengraph` / `twitter` | `og:*` and `article:*` / `twitter:*` tags. |
| `jsonld` | Schema.org objects of `<script type="application/ld+json">`. |
| `links` / `images` | Links with their text / images with their alternative text. |
| `headings` / `dates` / `feeds` | `<h1>`...`<h6>` / `<time datetime>` / RSS and Atom feeds announced. |
| `selectors` | What the CSS selectors of the YAML find, by name (text, an attribute or the HTML of each element). |

The common fields of a page come from its main JSON-LD object (the one that says it is the main
entity of the page, else the first one that is not about the site: `WebSite`, `Organization`,
`BreadcrumbList`...), its Open Graph tags or its `<meta>` tags, the first one that gives them.
Pages built with JavaScript only give what their HTML has (no browser is run).

Every URL keeps the text of the link where it was found (`link_text`: the headline of a news
item, the title of a thread) and the headline its sitemap gives (`title`).

### News of a project (`news:`)

One YAML per project with everything: its accounts and queries, its `sites:` and its `news:`
(see [`examples/project.example.full.yaml`](examples/project.example.full.yaml)). With a `news:`
block, the sites are the news of the project, in two phases, both run by the `news` step (last in
`pipeline.steps`, or `umucollect news <yaml>`); `collect`, `media`, `normalize` and `index` do the
social networks only.

**Phase 1**: the sites are crawled into `paths.web` (default `{base}/web`; projects with the same
folder share it: a URL found by one is seen by all), usually with `download: links` and
`discovery: [links, rss]`: only the pages whose links are followed are downloaded (the start
pages, and those above `max_depth`); the pages of the last level are registered in its `web_urls`
as `listed`, with their link text and the headline of their feed entry, not downloaded.
**Phase 2**: the project picks the ones that talk about it and downloads them into `paths.news`.

```yaml
paths:
  base: /data/umucollect-projects/los40
  rrss: "{base}/rrss"
  news: "{base}/news"          # where the news of the project go
  web: /data/umucollect-projects/crawler   # phase 1, shared

pipeline:
  steps: [collect, media, normalize, index, news]

site_defaults: {discovery: [links, rss], download: links}
sites:
  - {id: abc, url: "https://www.abc.es"}
  - {id: eldiario, url: "https://www.eldiario.es"}

news:
  keywords: ["LOS40", "40 Principales"]
  match_on: [url, link_text, title, text]   # default: all
  sites: [abc, lavanguardia]   # ids of the crawler's sites; default: all
  seeds:                       # pages of the project on those sites (tags, searches): their
    abc: ["/temas/{keyword}/"] #   links go to the shared web_urls ({keyword}: every keyword)
  include_urls: []             # pages always taken (any site)
  exclude_urls: []             # regular expressions left out
  since_days: 0                # only URLs found in the last N days (0: all)
  max_pages: 30                # pages downloaded per run (the rest in the next runs)
  confirm: true                # keep only pages that say a keyword (URL, title, text...)
  whole_sites: []              # sites whose every page is taken (e.g. the project's website)
  media: {mode: archive, types: {images: true, thumbnails: true, videos: false}}  # default
  # web: crawler.yaml          # optional: phase 1 is another YAML's (a crawler with its own
                               # cron); then the sites of this YAML are not crawled
```

On every run: the seeds are downloaded and their links registered in the shared `web_urls`
(`found_via: project:<id>`); the candidates are the URLs of `web_urls` whose URL, link text or
headline has a keyword, and the pages the crawler already downloaded whose title or text has one
(not its start pages, which link everything), plus `include_urls`. Keywords are matched as whole
words, without case or accents (`Núcleo Nacional` finds "NUCLEO nacional"; `LOS40` does not find
"los 40 años"); in URLs also without spaces (`BBK Live` finds `/bbklive-2027/`). Each candidate
is downloaded (or its HTML taken from the crawler, if it has it) into `paths.news`, like the
crawler does (`raw/<site>_web/<run_id>.json` and the HTML of every page), then normalized, its
media downloaded and indexed in `{news}/db.sqlite` (`pages`, `media`...). Its table
`news_matches` says, for every URL looked at, the keyword, where it matched (`url`,
`link_text`, `title`, `text`, `include`) and its status: `matched`, `discarded` (with `confirm`,
the page does not say any keyword: its HTML is kept, it is not normalized), `failed` (retried
up to 3 times) or `not_html`. robots.txt is respected as in the crawler.

### Sources

| `platform` / `backend` | Use |
|---|---|
| `instagram` / `apify` | Instagram Actors (`apify/instagram-scraper`, `apify/instagram-comment-scraper`). |
| `twitter` / `apify` | X/Twitter tweet Actor. |
| `apify` / `actor` | Any Apify Actor: `options.actor_id` and `options.input` are sent as is. Extra datasets linked by the Actor (fields ending in `DatasetUrl`, e.g. TikTok comments) are also saved. |
| `youtube` / `api` with `connector: channel` | A channel (`link` to `/@handle`, `/user/name` or `/channel/id`): channel data, latest `max_videos` videos (or `video_ids`; `published_after` keeps only videos from a date), all comments and replies. |
| `youtube` / `api` | Keyword search (`options.query` or `options.queries`). |
| `web` / `crawler` | A website; written in `sites:` (see Websites). |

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
{rrss}/raw/<source_id>/<run_id>.json                  raw response of each source and run
{rrss}/normalized/<platform>/<run_id>/accounts.jsonl  normalized records, one folder per platform
{rrss}/normalized/<platform>/<run_id>/posts.jsonl
{rrss}/normalized/<platform>/<run_id>/comments.jsonl
{rrss}/raw/<site>_web/<run_id>.json                   websites: index of the run (one entry per page)
{rrss}/raw/<site>_web/<run_id>/<page_id>.html.gz      websites: the whole HTML of every page
{rrss}/normalized/web/<run_id>/pages.jsonl            websites: one record per downloaded page
{media}/<platform>/<account|post|page>/<id>/...       downloaded files ({media} = storage.media.path)
{rrss}/db.sqlite                                      project database
{rrss}/manifests/<run_id>.json                        what each run did, its problems and its cost
{base}/logs/
```

`{rrss}` is `paths.rrss`, the folder of what is collected from social networks; by default it is
`paths.base` itself. With `rrss: "{base}/rrss"` everything above except `logs/` goes to
`{base}/rrss/`, and `paths.news` (default `{base}/news`) holds the project's news:

```yaml
paths:
  base: /data/umucollect-projects/los40
  rrss: "{base}/rrss"        # database, raw, normalized, media, manifests, stats and exports
  news: "{base}/news"        # the default
```

`storage.raw.path`, `storage.normalized.path`, `storage.database.path` and `storage.media.path`
default to folders under `paths.rrss` and can each point somewhere else (path templates can use
`{base}`, `{rrss}` and `{news}`). A typical case is keeping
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
| `pages` | Latest version of each web page (site, section, depth, type, title, dates, text...). |
| `web_urls` | Every URL of every website and its state: `pending`, `downloaded`, `failed` (retried up to 3 times), `not_html`, `other_language` or `excluded`; where it was found, depth, date, attempts, HTTP status, error. |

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
  fields:                  # optional, per record type: account, post, comment, page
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
