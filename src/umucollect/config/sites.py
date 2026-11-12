"""
Sites block of the project YAML: websites of any kind (news, forums, recipes...) crawled by
following their links, the second kind of source next to social networks (`kind: web`).

    site_defaults:
      discovery: [links]               # links: follow the links of the site; add `sitemap` to
                                       # also read its sitemaps (context/NOTICIAS.md, section 6)
      max_depth: 1                     # link levels followed from the start pages
      download: all                    # all | links: only the pages whose links are followed;
                                       # the last level is listed (URL + link text) for `news:`
      max_pages: 50                    # pages downloaded per run and site
      max_new_urls: 500                # new URLs registered per run and site
      delay: 1.0                       # seconds between requests to the same site
      user_agent: "UMUCollect/1.0 (research; Universidad de Murcia)"
      since_days: 7                    # leave out pages with an older date in their URL
      languages: [es]                  # only pages in these languages (empty: any)
      extract:                         # parts of the HTML kept in every `page` record
        include: [meta, jsonld]        # only these (default: all, see normalize/html.py)
        exclude: [links]               # all but these
    sites:
      - id: abc
        name: ABC
        url: https://www.abc.es        # a path is kept: https://www.bbc.com/mundo
        start_urls: [/, /ultima-hora/] # optional: where every run starts (default: `url`)
        sections: [economia, espana]   # optional: only these sections (first part of the path)
        exclude_sections: [autor]      # optional: sections to leave out
        include_urls: ["-nt\\.html$"]  # optional: regular expressions the URL must match
        exclude_urls: ["/buscar"]      # optional: regular expressions to leave out
        sitemaps: [https://www.abc.es/sitemap.xml]   # optional; else found in robots.txt
        feeds: [/rss/2.0/portada/]     # optional, with discovery: [links, rss]; else the feeds
                                       # its start pages announce

Each site becomes one source `<site>_web` (platform `web`, backend `crawler`, `kind: web`), with
the settings in its `options`; the crawler is in connectors/web/. No Apify: plain requests to
the public website, respecting its robots.txt.
"""

from __future__ import annotations

from typing import Any

SITE_OPTIONS = (
    "discovery",
    "max_depth",
    "download",
    "max_pages",
    "sections",
    "exclude_sections",
    "start_urls",
    "include_urls",
    "exclude_urls",
    "sitemaps",
    "feeds",
    "max_new_urls",
    "follow_pages",
    "page_params",
    "highlights",
    "delay",
    "timeout_seconds",
    "user_agent",
    "since_days",
    "languages",
    "extract",
)


def expand_sites(sites: list[Any], defaults: Any) -> list[dict]:
    """Source definitions (dicts for SourceConfig) of every site, in order."""
    sources = []
    for site in sites:
        options: dict[str, Any] = {"name": site.name or site.id, "url": site.url}
        for key in SITE_OPTIONS:
            value = getattr(site, key, None)
            value = value if value is not None else getattr(defaults, key, None)
            options[key] = value.model_dump() if hasattr(value, "model_dump") else value
        sources.append(
            {
                "id": f"{site.id}_web",
                "platform": "web",
                "backend": "crawler",
                "kind": "web",
                "link": site.url,
                "account": site.id,
                "category": site.category,
                "schedule": site.schedule,
                "options": options,
            }
        )
    return sources
