"""Websites (`sites:`, kind web): configuration, the general crawler (any kind of site: links,
HTML saved, state of every URL) and the `page` records taken from the saved HTML, with example
robots.txt, sitemaps and pages (no network)."""

from datetime import UTC, datetime

import pytest

from umucollect.config.schema import UMUCollectProjectConfig


def config(sites, **extra):
    return UMUCollectProjectConfig.model_validate(
        {"project": {"id": "t"}, "paths": {"base": "/tmp/t"}, "sites": sites, **extra}
    )


def test_a_site_becomes_one_web_source():
    [source] = config(
        [
            {
                "id": "abc",
                "name": "ABC",
                "url": "https://www.abc.es",
                "sections": ["economia", "internacional"],
                "max_pages": 20,
            }
        ]
    ).sources

    assert source.id == "abc_web"
    assert (source.platform, source.backend, source.kind) == ("web", "crawler", "web")
    assert source.account == "abc"
    options = source.options
    assert options["url"] == "https://www.abc.es" and options["name"] == "ABC"
    assert options["sections"] == ["economia", "internacional"]
    assert options["max_pages"] == 20  # the site's own value
    assert options["max_new_urls"] == 500  # from site_defaults
    assert options["discovery"] == ["links"]  # general; sitemaps are optional
    assert options["max_depth"] == 1
    assert options["user_agent"].startswith("UMUCollect/")


def test_social_sources_are_social_and_sites_mix_with_accounts():
    sources = config(
        [{"id": "abc", "url": "https://www.abc.es"}],
        credentials=[{"id": "yt", "provider": "youtube"}],
        accounts=[{"id": "bbk", "platforms": {"youtube": "@bbk"}}],
        site_defaults={"delay": 2.5},
    ).sources

    assert [(s.id, s.kind) for s in sources] == [
        ("bbk_youtube_channel", "social"),
        ("abc_web", "web"),
    ]
    assert sources[1].options["delay"] == 2.5


def test_site_errors():
    with pytest.raises(ValueError):
        config([{"id": "abc", "url": "www.abc.es"}])  # needs http(s)://
    with pytest.raises(ValueError, match="repeated id abc"):
        config([{"id": "abc", "url": "https://a.es"}, {"id": "abc", "url": "https://b.es"}])


# --- Crawler (fake site, no network) -----------------------------------------------------

SITE = "https://www.sitio.es"


def links(*hrefs):
    return "".join(f'<a href="{href}">x</a>' for href in hrefs)


def page(*objects, head="", body="..."):
    blocks = "".join(
        f'<script type="application/ld+json">{__import__("json").dumps(obj)}</script>'
        for obj in objects
    )
    return f'<html lang="es"><head>{head}{blocks}</head><body>{body}</body></html>'


NEWS = {
    "@context": "https://schema.org",
    "@type": "NewsArticle",
    "headline": "Sube el paro",
    "articleBody": "Texto entero",
    "datePublished": "2026-10-26T07:00:00+01:00",
}
OPINION = {"@type": "OpinionNewsArticle", "headline": "Mi opinión"}


def site_pages():
    """A site with a bit of everything: a forum (URLs with ?), news, a recipe, a section, a PDF
    without extension, links to files, other sites, robots.txt and tracking parameters."""
    return {
        f"{SITE}/robots.txt": (200, "User-agent: *\nDisallow: /privado/"),
        f"{SITE}/": (
            200,
            '<html lang="es"><head><link rel="next" href="/?page=2">'
            '<link rel="alternate" type="application/rss+xml" href="/rss"></head><body>'
            + links(
                "/seccion/",
                "foro/forumdisplay.php?f=2",  # relative, with a query: a forum
                "/noticias/sube-el-paro-20261026.html",
                "/recetas/tortilla",
                "/item?id=5&utm_source=portada",  # tracking parameter dropped
                "/documento",
                "/privado/x",  # robots.txt
                "/logo.png",  # a file
                "mailto:a@sitio.es",
                "https://otro.es/a",  # another site
                "/noticias/de-hace-anos-20190101.html",  # old by the date in its URL
                "/roto",
                "#arriba",
            )
            + "</body></html>",
        ),
        f"{SITE}/?page=2": (200, page()),
        f"{SITE}/seccion/": (200, page() + links("/seccion/mas/")),  # depth 2: not followed
        f"{SITE}/foro/forumdisplay.php?f=2": (200, page() + links("showthread.php?t=9")),
        f"{SITE}/noticias/sube-el-paro-20261026.html": (200, page(NEWS)),
        f"{SITE}/recetas/tortilla": (200, page({"@type": "Recipe", "name": "Tortilla"})),
        f"{SITE}/item?id=5": (200, page(OPINION)),
        f"{SITE}/documento": (200, "%PDF-1.4", "application/pdf"),
    }


class FakeResponse:
    def __init__(self, url, status, text, content_type="text/html; charset=utf-8"):
        self.content = text if isinstance(text, bytes) else text.encode("utf-8")
        self.text = text.decode("latin-1") if isinstance(text, bytes) else text
        self.url, self.status_code = url, status
        self.ok = status < 400
        self.headers = {"Content-Type": content_type}


class FakeSession:
    def __init__(self, pages=None):
        self.requested = []
        self.pages = site_pages() if pages is None else pages

    def get(self, url, headers=None, timeout=None):
        self.requested.append(url)
        assert headers["User-Agent"].startswith("UMUCollect/")
        return FakeResponse(url, *self.pages.get(url, (404, "not found")))


def site_source(**options):
    return config(
        [{"id": "sitio", "url": SITE + "/", **options}], site_defaults={"delay": 0}
    ).sources[0]


def crawl(tmp_path, source, session=None, run_id="R1", html=True):
    from umucollect.connectors.web.client import WebClient
    from umucollect.connectors.web.crawler import collect_site
    from umucollect.store import SQLiteStore

    store = SQLiteStore(tmp_path / "db.sqlite")
    store.init()
    session = session or FakeSession()
    client = WebClient(source.options["user_agent"], delay=0, session=session)
    now = datetime(2026, 10, 27, tzinfo=UTC)
    html_dir = tmp_path / "raw" / source.id / run_id if html else None
    payload = collect_site(source, store, run_id, client=client, now=now, html_dir=html_dir)
    return payload, store, session


def test_crawl_any_kind_of_page_and_save_its_html(tmp_path):
    import gzip

    payload, _store, session = crawl(tmp_path, site_source())
    pages = {p["url"].removeprefix(SITE): p for p in payload["pages"]}

    assert list(pages) == [  # start page, then its links (depth 1): dated first, then in order
        "/",
        "/noticias/sube-el-paro-20261026.html",
        "/seccion/",
        "/foro/forumdisplay.php?f=2",
        "/recetas/tortilla",
        "/item?id=5",
        "/documento",
        "/roto",
    ]  # not /?page=2: the next page of the home page (follow_pages 1 by default)
    assert pages["/"]["depth"] == 0 and pages["/item?id=5"]["depth"] == 1
    assert pages["/item?id=5"]["found_via"] == SITE + "/"
    assert pages["/foro/forumdisplay.php?f=2"]["section"] == "foro"
    assert {u: p["status"] for u, p in pages.items() if p["status"] != "downloaded"} == {
        "/documento": "not_html",
        "/roto": "failed",
    }
    # Never requested: robots.txt, files, other sites, old by URL date, feeds, depth 2.
    for left_out in ("/privado/", ".png", "otro.es", "20190101", "/rss", "/seccion/mas/", "t=9"):
        assert not any(left_out in url for url in session.requested), left_out

    # The whole HTML of every downloaded page, compressed, next to the raw file of the run.
    news = pages["/noticias/sube-el-paro-20261026.html"]
    assert news["html_file"] == f"R1/{news['page_id']}.html.gz"
    saved = tmp_path / "raw" / "sitio_web" / news["html_file"]
    with gzip.open(saved, "rt", encoding="utf-8") as handle:
        assert handle.read() == site_pages()[SITE + "/noticias/sube-el-paro-20261026.html"][1]
    assert news["language"] == "es" and news["bytes"] > 0
    assert pages["/"]["links"] == 12 and pages["/"]["new_links"] == 7  # 11 <a> + rel=next

    # Second run: the start page again, a new link on it; the rest is not downloaded again,
    # the failed page is retried.
    new_pages = site_pages()
    new_pages[f"{SITE}/"] = (200, new_pages[f"{SITE}/"][1] + links("/noticias/nueva-20261027.html"))
    new_pages[f"{SITE}/noticias/nueva-20261027.html"] = (200, page(NEWS))
    again, _, session = crawl(tmp_path, site_source(), FakeSession(new_pages), run_id="R2")
    assert [p["url"].removeprefix(SITE) for p in again["pages"]] == [
        "/",
        "/noticias/nueva-20261027.html",
        "/roto",
    ]
    assert [u["url"].removeprefix(SITE) for u in again["new_urls"]] == [
        "/noticias/nueva-20261027.html"
    ]


def test_limits_depth_and_rules_of_the_yaml(tmp_path):
    # max_pages: pages downloaded per run (the rest stay pending); max_new_urls.
    capped, store, _ = crawl(tmp_path / "a", site_source(max_pages=3, max_new_urls=4), html=False)
    assert len(capped["pages"]) == 3 and len(capped["new_urls"]) == 4
    assert len(store.web_pending_urls("sitio", 10)) == 2

    # max_depth 2: the links of the depth-1 pages too (after all of depth 1).
    deep, _, _ = crawl(tmp_path / "b", site_source(max_depth=2), html=False)
    urls = [p["url"].removeprefix(SITE) for p in deep["pages"]]
    assert urls[-2:] == ["/seccion/mas/", "/foro/showthread.php?t=9"]

    # sections, exclude_sections, include_urls, exclude_urls, start_urls.
    def crawled(**options):
        payload, _, _ = crawl(
            tmp_path / str(len(options)) / str(sorted(options)), site_source(**options), html=False
        )
        return [p["url"].removeprefix(SITE) for p in payload["pages"]][1:]

    assert crawled(exclude_sections=["foro", "noticias"], exclude_urls=[r"\?"]) == [
        "/seccion/",
        "/recetas/tortilla",
        "/documento",
        "/roto",
    ]
    assert crawled(include_urls=[r"/noticias/", r"forumdisplay"]) == [
        "/noticias/sube-el-paro-20261026.html",
        "/foro/forumdisplay.php?f=2",
    ]
    payload, _, _ = crawl(tmp_path / "s", site_source(start_urls=["/seccion/"]), html=False)
    assert [p["url"].removeprefix(SITE) for p in payload["pages"]] == ["/seccion/", "/seccion/mas/"]


def test_pending_urls_left_out_by_a_new_rule(tmp_path):
    crawl(tmp_path, site_source(max_pages=1), html=False)  # only the start page
    later, _, session = crawl(
        tmp_path,
        site_source(exclude_urls=[r"\\?"], exclude_sections=["foro"]),
        run_id="R2",
        html=False,
    )
    assert not any(
        "?" in url.removeprefix(SITE + "/") or "/foro/" in url for url in session.requested[1:]
    )
    assert all("?" not in p["url"].removeprefix(SITE + "/") for p in later["pages"])


def test_pending_order_dated_newest_first_then_undated(tmp_path):
    from umucollect.store import SQLiteStore

    store = SQLiteStore(tmp_path / "db.sqlite")
    store.init()
    rows = [
        {"url": "https://a.es/x/catalogo-de-peliculas-123", "section": "x"},  # no date
        {"url": "https://a.es/x/ayer-20261025-nt.html", "lastmod": "2026-10-25"},
        {"url": "https://a.es/x/hoy-20261026-nt.html", "lastmod": "2026-10-26"},
    ]
    store.web_add_urls("a", rows, "R1")
    assert [row["url"].rsplit("/", 1)[-1] for row in store.web_pending_urls("a", 10)] == [
        "hoy-20261026-nt.html",
        "ayer-20261025-nt.html",
        "catalogo-de-peliculas-123",
    ]


def test_language_and_sitemaps(tmp_path):
    pages = site_pages()
    pages[f"{SITE}/recetas/tortilla"] = (200, '<html lang="en-GB"><body>Omelette</body></html>')
    pages[f"{SITE}/sitemap.xml"] = (
        200,
        (
            '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"<sitemap><loc>{SITE}/recientes.xml.gz</loc></sitemap></sitemapindex>"
        ),
    )
    pages[f"{SITE}/recientes.xml.gz"] = (  # compressed, as the standard allows
        200,
        __import__("gzip").compress(
            (
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                f"<url><loc>{SITE}/de-ayer</loc><lastmod>2026-10-26</lastmod></url>"
                f"<url><loc>{SITE}/de-hace-un-mes</loc><lastmod>2026-09-20</lastmod></url>"
                "</urlset>"
            ).encode(),
        ),
        "application/x-gzip",
    )
    pages[f"{SITE}/de-ayer"] = (200, page())
    source = site_source(languages=["es"], discovery=["links", "sitemap"], since_days=2)
    payload, _, _ = crawl(tmp_path, source, FakeSession(pages), html=False)
    states = {p["url"].removeprefix(SITE): p["status"] for p in payload["pages"]}
    assert states["/recetas/tortilla"] == "other_language"
    assert payload["sitemaps"] == [f"{SITE}/sitemap.xml", f"{SITE}/recientes.xml.gz"]
    assert "/de-ayer" in states and "/de-hace-un-mes" not in states


def test_template_links_and_no_date_limit(tmp_path):
    from umucollect.connectors.web.discover import clean_url

    for href in ("/${'link'}", "/chef/{{ id }}", "/login?p=%24%7Bx%7D"):
        assert clean_url(href, "https://s.es/") is None  # JavaScript templates, not addresses

    # since_days 0: no date limit (the page of 2019 is crawled too).
    _, _, session = crawl(tmp_path, site_source(since_days=0, max_pages=50), html=False)
    assert any("20190101" in url for url in session.requested)


def test_links_and_rules():
    from umucollect.connectors.web.discover import clean_url, in_crawl, links_of, section_of

    html = (
        '<base href="https://www.sitio.es/foro/">'
        '<a class="x" href="showthread.php?t=1&amp;page=2#post5">a</a>'
        "<A HREF='/Noticia'>b</A>"
        '<a href="javascript:void(0)">c</a><a href="tel:600">d</a>'
        '<link rel="next" href="?page=3"><link rel="stylesheet" href="/a.css">'
    )
    assert links_of(html, "https://www.sitio.es/") == [
        "https://www.sitio.es/foro/showthread.php?t=1&page=2",
        "https://www.sitio.es/Noticia",
        "https://www.sitio.es/foro/?page=3",
    ]
    assert clean_url("/a?utm_medium=x&b=1&fbclid=2", "https://s.es/") == "https://s.es/a?b=1"
    assert clean_url("https://s.es", "https://s.es/") == "https://s.es/"
    options = {"url": "https://www.bbc.com/mundo"}
    assert in_crawl("https://bbc.com/mundo/articles/c1", options)  # with or without www
    assert not in_crawl("https://www.bbc.com/news/world-1", options)  # outside the site's path
    assert section_of("https://www.bbc.com/mundo/articles/c1", options["url"]) == "articles"
    assert section_of("https://www.sitio.es/", "https://www.sitio.es") is None


def test_date_in_url():
    from umucollect.connectors.web.discover import date_in_url

    assert date_in_url("https://www.abc.es/x/camion-20261019132522-nt.html") == "2026-10-19"
    assert date_in_url("https://www.lavanguardia.com/vida/20261020/11662889/a.html") == (
        "2026-10-20"
    )
    assert date_in_url("https://elpais.com/espana/2026-10-26/titulo.html") == "2026-10-26"
    assert date_in_url("https://x.es/2026/10/26/titulo") == "2026-10-26"
    assert date_in_url("https://x.es/noticia-12345678") is None
    assert date_in_url("https://x.es/noticia-20261399") is None  # not a date


def test_which_sitemaps_are_read():
    from umucollect.connectors.web.client import WebClient
    from umucollect.connectors.web.discover import sitemap_urls

    robots = "".join(
        f"Sitemap: https://www.bbc.com/{name}\n"
        for name in (
            "arabic/sitemap.xml",
            "mundo/sitemap.xml",
            "sitemaps/https-index-com-mundo-news.xml",
        )
    )
    client = WebClient(
        "UMUCollect/test",
        delay=0,
        session=FakeSession({"https://www.bbc.com/robots.txt": (200, robots)}),
    )
    assert sitemap_urls(client, "https://www.bbc.com/mundo", None) == [
        "https://www.bbc.com/mundo/sitemap.xml",
        "https://www.bbc.com/sitemaps/https-index-com-mundo-news.xml",
    ]  # only the ones of the site's path
    assert sitemap_urls(client, "https://www.diario.es", None) == [
        "https://www.diario.es/sitemap_index.xml",
        "https://www.diario.es/sitemap.xml",
    ]  # no robots.txt: the usual places
    assert sitemap_urls(client, "https://www.diario.es", ["https://x.es/s.xml"]) == [
        "https://x.es/s.xml"
    ]


def test_sites_are_collected_at_the_same_time(tmp_path, monkeypatch):
    """Each site in its own thread (with its own delay); social sources one after the other;
    results in YAML order."""
    import threading
    import time

    from umucollect.pipeline import collect

    project = UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "t"},
            "paths": {"base": str(tmp_path)},
            "credentials": [{"id": "yt", "provider": "youtube"}],
            "accounts": [{"id": "bbk", "platforms": {"youtube": "@bbk"}}],
            "sites": [{"id": f"s{n}", "url": f"https://s{n}.es"} for n in range(3)],
        }
    )
    inside, most = [], []
    lock = threading.Lock()

    def fake(config, source, *, run_id=None):
        with lock:
            inside.append(source.id)
            most.append(len(inside))
        time.sleep(0.2)
        with lock:
            inside.remove(source.id)
        if source.id == "s1_web":
            raise RuntimeError("site down")
        return tmp_path / f"{source.id}.json"

    monkeypatch.setattr(collect, "collect_source_raw", fake)
    monkeypatch.setattr(collect, "read_json", lambda path: {})
    started = time.monotonic()
    results = collect.collect_all_raw(project, run_id="R")

    assert time.monotonic() - started < 0.5  # not 4 x 0.2 s
    assert max(most) == 4
    assert [r.source_id for r in results] == [
        "bbk_youtube_channel",
        "s0_web",
        "s1_web",
        "s2_web",
    ]
    assert "site down" in results[2].error and results[3].path


# --- Pages (normalize/web.py, normalize/html.py, media) ------------------------------------

ABC_ARTICLE = {  # shape of a real ABC article (2026-10-26)
    "@context": "https://schema.org",
    "@type": "NewsArticle",
    "headline": "Maldini, convencido sobre qué jugador va a ganar el Balón de Oro",
    "articleSection": "recreo",
    "description": "El periodista da sus porcentajes",
    "articleBody": "Este lunes se celebra la gala del Balón de Oro.",
    "wordCount": "391",
    "datePublished": "2026-10-26T13:05:25+01:00",
    "dateModified": "2026-10-26T13:15:00+01:00",
    "inLanguage": "es",
    "author": [{"@type": "Person", "name": "Ana Pérez", "url": "https://www.abc.es/autor/x/"}],
    "keywords": ["Balón de Oro", "Kylian Mbappé"],
    "image": {"@type": "ImageObject", "url": "https://s1.abcstatics.com/a.jpg"},
    "publisher": {"@type": "Organization", "name": "ABC.es"},
    "mainEntityOfPage": {"@type": "WebPage", "@id": "https://www.abc.es/recreo/maldini-nt.html"},
    "isAccessibleForFree": True,
    "speakable": {"@type": "SpeakableSpecification"},
}


def test_jsonld_helpers():
    from umucollect.connectors.web.jsonld import jsonld_objects, types_of

    html = (
        '<script type="application/ld+json">[{"@type": "schema:NewsArticle", "headline": "a"}]'
        "</script>"
        '<script type="application/ld+json">{"broken": </script>'  # invalid: skipped
        '<script type=\'application/ld+json\'>{"@graph": [{"@type": ["Article", "Recipe"]}]}'
        "</script>"
    )
    objects = jsonld_objects(html)
    assert [types_of(obj) for obj in objects] == [["NewsArticle"], ["Article", "Recipe"]]


def test_extract_parts_of_any_page():
    from umucollect.normalize.html import chosen, extract

    html = """<!doctype html><html lang="es-ES"><head>
      <title> Hilo:  ¿Qué coche me compro? </title>
      <base href="https://foro.es/foro/">
      <meta name="description" content="Dudas de compra">
      <meta name="author" content="pepe">
      <meta property="og:type" content="article"><meta property="og:image" content="/a.jpg">
      <meta property="article:published_time" content="2026-10-26T10:00:00Z">
      <meta name="twitter:card" content="summary">
      <link rel="canonical" href="showthread.php?t=1">
      <link rel="alternate" type="application/rss+xml" title="RSS" href="/rss.xml">
      <script type="application/ld+json">{"@type": "DiscussionForumPosting", "headline": "x"}</script>
      </head><body><h1>¿Qué coche <b>me compro</b>?</h1>
      <a href="member.php?u=2">pepe <span>(ver)</span></a>
      <img src="/coche.jpg" alt="Un coche"><img src="data:image/png;base64,AAA">
      <time datetime="2026-10-26">ayer</time><script>var a = "<a href='/x'>";</script>
      </body></html>"""
    parts = extract(html, "https://foro.es/")
    assert parts["meta"] == {
        "description": "Dudas de compra",
        "author": "pepe",
        "title": "Hilo: ¿Qué coche me compro?",
        "lang": "es-ES",
        "canonical": "https://foro.es/foro/showthread.php?t=1",
    }
    assert parts["opengraph"] == {
        "type": "article",
        "image": "https://foro.es/a.jpg",  # made absolute
        "article:published_time": "2026-10-26T10:00:00Z",
    }
    assert parts["twitter"] == {"card": "summary"}
    assert parts["jsonld"] == [{"@type": "DiscussionForumPosting", "headline": "x"}]
    assert parts["links"] == [{"url": "https://foro.es/foro/member.php?u=2", "text": "pepe (ver)"}]
    assert parts["images"] == [{"url": "https://foro.es/coche.jpg", "alt": "Un coche"}]
    assert parts["headings"] == [{"level": 1, "text": "¿Qué coche me compro?"}]
    assert parts["dates"] == ["2026-10-26"]
    assert parts["feeds"] == [{"url": "https://foro.es/rss.xml", "title": "RSS"}]
    assert list(chosen(parts, ["meta", "jsonld"], None)) == ["meta", "jsonld"]
    assert "links" not in chosen(parts, None, ["links"])
    assert len(chosen(parts, None, None)) == 9


def test_main_text_without_menus():
    """The main text of a page without JSON-LD (trafilatura): not the menu nor the footer."""
    from umucollect.normalize.html import extract, main_text
    from umucollect.normalize.web import normalize_page

    paragraph = "El hilo trata de cómo elegir coche nuevo con poco presupuesto este año. " * 4
    html = (
        '<html lang="es"><head><title>Hilo</title></head><body>'
        "<nav><a href='/'>Inicio</a> <a href='/foro'>Foro</a> <a href='/login'>Entrar</a></nav>"
        f"<article><h1>¿Qué coche me compro?</h1><p>{paragraph}</p>"
        f"<p>Otra respuesta con más detalle sobre el seguro y el consumo. {paragraph}</p></article>"
        "<footer>Aviso legal · Contacto · © Foro</footer></body></html>"
    )
    text = main_text(html, "https://foro.es/hilo")
    assert "elegir coche nuevo" in text and "el seguro y el consumo" in text
    assert "Aviso legal" not in text and "Entrar" not in text
    assert extract(html, "https://foro.es/hilo", text=False)["text"] is None

    page = {"url": "https://foro.es/hilo", "page_id": "foro_1", "status": "downloaded"}
    record = normalize_page(page, html, {"site": "foro", "options": {}})
    assert record["text_raw"] == text
    record = normalize_page(
        page, html, {"site": "foro", "options": {"extract": {"exclude": ["text"]}}}
    )
    assert record["text_raw"] is None


def test_css_selectors_of_the_yaml():
    from umucollect.normalize.html import select
    from umucollect.normalize.web import normalize_page

    html = """<html><head><script type="application/ld+json">{"@type": "Thing"}</script></head>
      <body><div id="post_message_1">Hola, <b>¿qué coche</b> me compro?</div>
      <div id="post_message_2">Uno eléctrico.</div><div id="post_message_3"> </div>
      <a class="user" href="member.php?u=7">pepe</a></body></html>"""
    selectors = {
        "mensajes": 'div[id^="post_message_"]',
        "autores": {"css": "a.user", "attr": "href"},
        "primero": {"css": "#post_message_1", "html": True},
        "jsonld": 'script[type="application/ld+json"]',
        "nada": "table.no-existe",
    }
    assert select(html, "https://foro.es/foro/", selectors) == {
        "mensajes": ["Hola, ¿qué coche me compro?", "Uno eléctrico."],  # the empty one left out
        "autores": ["https://foro.es/foro/member.php?u=7"],
        "primero": ['<div id="post_message_1">Hola, <b>¿qué coche</b> me compro?</div>'],
        "jsonld": ['{"@type": "Thing"}'],
        "nada": [],
    }

    source = site_source(
        extract={"include": ["meta"], "selectors": {"mensajes": selectors["mensajes"]}}
    )
    page = {"url": "https://foro.es/hilo", "page_id": "foro_1", "status": "downloaded"}
    record = normalize_page(page, html, {"site": "foro", "options": source.options})
    assert list(record["extracted"]) == ["meta"]  # selectors not in include: left out
    source = site_source(extract={"selectors": {"mensajes": selectors["mensajes"]}})
    record = normalize_page(page, html, {"site": "foro", "options": source.options})
    assert record["extracted"]["selectors"]["mensajes"][1] == "Uno eléctrico."

    with pytest.raises(ValueError, match="invalid CSS selector"):
        site_source(extract={"selectors": {"roto": "div[id^="}})


def test_main_object_of_a_page():
    from umucollect.normalize.web import main_object

    site = {"@type": "WebSite", "name": "Sitio"}
    org = {"@type": "NewsMediaOrganization", "name": "Diario"}
    other = {"@type": "NewsArticle", "headline": "Otra", "url": "https://s.es/otra"}
    this = {
        "@type": "NewsArticle",
        "headline": "Esta",
        "mainEntityOfPage": {"@id": "https://s.es/esta"},
    }
    assert main_object([site, org, other, this], ["https://s.es/esta"]) == this
    assert main_object([site, org, other], ["https://s.es/esta"]) == other  # first of content
    assert main_object([site, org], ["https://s.es/"]) is None


def test_page_record_from_a_real_shaped_news_page():
    """Common fields of a page with a full JSON-LD (shape of a real ABC article, 2026-10-26)."""
    from umucollect.normalize.web import normalize_page

    url = "https://www.abc.es/recreo/maldini-nt.html"
    html = page(
        {"@type": "WebSite", "name": "ABC"},
        ABC_ARTICLE,
        head='<meta property="og:type" content="article">'
        '<meta property="og:title" content="Maldini, convencido sobre el Balón de Oro">',
    )
    page_info = {
        "url": url,
        "page_id": "abc_1",
        "section": "recreo",
        "depth": 1,
        "status": "downloaded",
    }
    record = normalize_page(page_info, html, {"site": "abc", "site_name": "ABC", "options": {}})
    assert record["id"] == "web:page:abc_1"
    assert (record["record_type"], record["platform"], record["site"]) == ("page", "web", "abc")
    assert (record["page_type"], record["types"]) == ("NewsArticle", ["WebSite", "NewsArticle"])
    assert record["title"] == "Maldini, convencido sobre el Balón de Oro"  # og:title first
    assert record["text_raw"] == "Este lunes se celebra la gala del Balón de Oro."  # articleBody
    assert record["authors"] == ["Ana Pérez"]
    assert record["created_at"] == "2026-10-26T12:05:25+00:00"  # UTC
    assert record["modified_at"] == "2026-10-26T12:15:00+00:00"
    assert (record["lang"], record["section"], record["depth"]) == ("es", "recreo", 1)
    assert record["keywords"] == ["Balón de Oro", "Kylian Mbappé"]
    assert record["image"] == "https://s1.abcstatics.com/a.jpg"
    assert record["extracted"]["jsonld"][1] == ABC_ARTICLE


def test_pages_from_the_saved_html(tmp_path):
    """From the crawl (HTML in raw/) to the `pages` table and export: one `page` per downloaded
    page of any kind (news, opinion, recipe, forum, section), with what it says it is."""
    import json

    from umucollect.config.schema import ExportConfig
    from umucollect.export import run_export
    from umucollect.pipeline.index import index_all
    from umucollect.pipeline.normalize import normalize_all

    run = "20261027T120000Z"
    project = UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "t"},
            "paths": {"base": str(tmp_path)},
            "sites": [{"id": "sitio", "url": SITE + "/"}],
            "site_defaults": {"delay": 0, "extract": {"exclude": ["links"]}},
        }
    )
    source = project.sources[0]
    payload, _, _ = crawl(tmp_path, source, run_id=run)
    raw = tmp_path / "raw" / source.id / f"{run}.json"
    raw.write_text(  # options of the day of the download: none; the YAML of now applies
        json.dumps({"source_id": source.id, "kind": "web", "options": {}, **payload})
    )

    assert normalize_all(project)[f"web/{run}"] == {"page": 6}
    assert index_all(project)[f"web/{run}"] == {"inserted": 6}
    result = run_export(project, ExportConfig(id="p", format="csv", dataset="pages"), run_id=run)
    header, *lines = result.path.read_text(encoding="utf-8").splitlines()
    assert header.startswith("id,platform,page_id,url,site,section,depth,page_type,title")
    assert len(lines) == 6
    rows = {
        json.loads(line)["url"].removeprefix(SITE): json.loads(line)
        for line in (tmp_path / "normalized" / "web" / run / "pages.jsonl").open()
    }
    assert {url: row["page_type"] for url, row in rows.items()} == {
        "/": None,
        "/noticias/sube-el-paro-20261026.html": "NewsArticle",
        "/seccion/": None,
        "/foro/forumdisplay.php?f=2": None,
        "/recetas/tortilla": "Recipe",
        "/item?id=5": "OpinionNewsArticle",
    }
    news = rows["/noticias/sube-el-paro-20261026.html"]
    assert (news["title"], news["text_raw"], news["section"], news["lang"]) == (
        "Sube el paro",
        "Texto entero",
        "noticias",
        "es",
    )
    assert news["created_at"] == "2026-10-26T06:00:00+00:00"
    assert news["collection"]["kind"] == "web"
    assert sorted(news["extracted"]) == [  # all parts but links (extract.exclude)
        "dates",
        "feeds",
        "headings",
        "images",
        "jsonld",
        "meta",
        "opengraph",
        "twitter",
    ]
    assert rows["/recetas/tortilla"]["title"] == "Tortilla"


def test_media_of_the_main_jsonld_object(tmp_path):
    """Images and video (thumbnail and file) of the page's main object, owned by the page; not
    the author's photo; an empty contentUrl (seen in ABC) is not a file."""
    from umucollect.media import extract_media_refs
    from umucollect.normalize import normalize_payload
    from umucollect.pipeline.normalize import _attach_media_refs

    news = ABC_ARTICLE | {
        "image": [
            {"@type": "ImageObject", "url": "https://img.es/1.jpg"},
            "https://img.es/2.jpg",
            "https://img.es/1.jpg",  # repeated
        ],
        "video": [
            {"@type": "VideoObject", "thumbnailUrl": ["https://img.es/v.jpg"], "contentUrl": ""},
            {"@type": "VideoObject", "contentUrl": "https://video.es/v.mp4"},
        ],
        "author": [{"name": "Ana", "image": {"url": "https://img.es/autora.jpg"}}],
    }
    pages = site_pages()
    pages[f"{SITE}/noticias/sube-el-paro-20261026.html"] = (200, page(news))
    payload, _, _ = crawl(tmp_path, site_source(), FakeSession(pages))
    payload["raw_dir"] = str(tmp_path / "raw" / "sitio_web")
    refs = extract_media_refs(payload)
    news_id = next(p["page_id"] for p in payload["pages"] if "sube-el-paro" in p["url"])
    assert [(r.owner_type, r.owner_id, r.role, r.position, r.url) for r in refs] == [
        ("page", news_id, "image", 1, "https://img.es/1.jpg"),
        ("page", news_id, "image", 2, "https://img.es/2.jpg"),
        ("page", news_id, "thumbnail", 1, "https://img.es/v.jpg"),
        ("page", news_id, "video", 2, "https://video.es/v.mp4"),
    ]

    records = normalize_payload(payload)
    _attach_media_refs(records, payload)
    news_record = next(r for r in records if r["page_id"] == news_id)
    assert news_record["media_refs"] == [ref.media_id for ref in refs]


def test_media_of_saved_pages_only_the_main_content(tmp_path):
    """Images of the page's own content: those of its main JSON-LD object, else its og:image
    unless the page is the site itself (og:type website: home, sections)."""
    from umucollect.media import extract_media_refs

    og = '<meta property="og:type" content="{}"><meta property="og:image" content="{}">'
    pages = site_pages()
    pages[f"{SITE}/"] = (
        200,
        page(head=og.format("website", "https://img.es/logo.jpg"))
        + links("/noticias/sube-el-paro-20261026.html", "/blog/entrada-sin-jsonld"),
    )
    pages[f"{SITE}/noticias/sube-el-paro-20261026.html"] = (
        200,
        page(
            NEWS | {"image": "https://img.es/paro.jpg"},
            head=og.format("article", "https://img.es/og.jpg"),
        ),
    )
    pages[f"{SITE}/blog/entrada-sin-jsonld"] = (
        200,
        page(head=og.format("article", "https://img.es/entrada.jpg")),
    )
    payload, _, _ = crawl(tmp_path, site_source(), FakeSession(pages))
    payload["raw_dir"] = str(tmp_path / "raw" / "sitio_web")
    refs = extract_media_refs(payload)
    assert [(r.owner_type, r.role, r.url) for r in refs] == [
        ("page", "image", "https://img.es/paro.jpg"),  # its JSON-LD, before its og:image
        ("page", "image", "https://img.es/entrada.jpg"),  # og:image of an article
    ]  # not the logo of the home page (og:type website)


def test_stats_of_websites(tmp_path):
    """`umucollect stats` for websites: state of the URLs, what the pages have, types, sections."""
    import json

    from umucollect.pipeline.index import index_all
    from umucollect.pipeline.normalize import normalize_all
    from umucollect.stats import compute_stats
    from umucollect.stats_view import print_stats

    run = "20261027T120000Z"
    project = UMUCollectProjectConfig.model_validate(
        {
            "project": {"id": "t"},
            "paths": {"base": str(tmp_path)},
            "sites": [{"id": "sitio", "url": SITE + "/"}],
            "site_defaults": {"delay": 0},
        }
    )
    source = project.sources[0]
    payload, _, _ = crawl(tmp_path, source, run_id=run)
    raw = tmp_path / "raw" / source.id / f"{run}.json"
    raw.write_text(json.dumps({"source_id": source.id, "kind": "web", **payload}))
    normalize_all(project)
    index_all(project)

    result = compute_stats(project, since="2026-01-01")
    [site] = result["sites"]
    assert (site["site"], site["found"], site["downloaded"], site["failed"]) == ("sitio", 8, 6, 1)
    assert (site["other"], site["pending"], site["downloaded_pct"]) == (1, 0, 75.0)  # not_html
    assert site["pages"] == 6 and site["with_date"] == 1  # the news (JSON-LD and URL date)
    assert (site["last_run_pages"], site["runs"]) == (8, 1)
    types = {row["page_type"]: row["pages"] for row in result["site_types"]}
    assert types == {None: 3, "NewsArticle": 1, "OpinionNewsArticle": 1, "Recipe": 1}
    assert {row["section"] for row in result["site_sections"]} == {
        None,
        "seccion",
        "foro",
        "noticias",
        "recetas",
        "item",
    }
    assert "sitio" in json.dumps(compute_stats(project, platforms=["web"])["sites"])
    assert "sites" not in compute_stats(project, platforms=["instagram"])

    from rich.console import Console

    console = Console(record=True, width=200)
    print_stats(result, console)
    text = console.export_text()
    assert "Websites" in text and "Pages by type" in text and "Accounts" not in text


def test_section_is_what_the_page_says():
    """articleSection of the main object, else the breadcrumb, else the first part of the URL
    (kept in url_section). A forum thread has no section in its URL but says its subforum."""
    from umucollect.normalize.web import normalize_page

    def section(url, *objects):
        info = {"url": url, "page_id": "x_1", "section": "foro", "status": "downloaded"}
        record = normalize_page(info, page(*objects), {"site": "x", "options": {}})
        return record["section"], record["url_section"]

    thread = {"@type": "DiscussionForumPosting", "articleSection": "General", "headline": "Hilo"}
    assert section("https://foro.es/foro/showthread.php?t=1", thread) == ("General", "foro")
    breadcrumb = {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": 2,
                "name": "Madrid",
                "item": "https://s.es/espana/madrid/",
            },
            {"@type": "ListItem", "position": 1, "name": "España", "item": "https://s.es/espana/"},
            {
                "@type": "ListItem",
                "position": 3,
                "name": "Esta noticia",
                "item": "https://s.es/espana/madrid/n-1",
            },
        ],
    }
    news = {"@type": "NewsArticle", "headline": "N"}
    assert section("https://s.es/espana/madrid/n-1", breadcrumb, news) == ("Madrid", "foro")
    assert section("https://s.es/foro/listado", news) == ("foro", "foro")  # nothing said: URL


# --- Forums: messages as records, whole threads, registered-only threads ---------------------

FORUM = "https://foro.es"


def message(number, author, text, extra=""):
    return (
        f'<div class="post" id="post{number}">'
        f'<a class="user" href="member.php?u={number}">{author}</a>'
        f'<span class="date">Ayer 20:19</span>'
        f'<div class="body">{extra}{text}</div></div>'
    )


def forum_pages():
    thread = f"{FORUM}/showthread.php?t=7"
    pagination = "".join(f'<a href="showthread.php?t=7&amp;page={n}">{n}</a>' for n in range(2, 10))
    quote = (
        '<div class="quote">Cita de <b>ana</b> <a href="showthread.php?p=101">ver</a>'
        '<div>Mi coche hace un ruido raro <img src="https://img.es/citada.jpg"></div></div>'
    )
    return {
        f"{FORUM}/robots.txt": (200, ""),
        f"{FORUM}/": (
            200,
            page(
                body='<a href="/showthread.php?t=7">Hilo</a><a href="/showthread.php?t=8">Otro</a>'
            ),
        ),
        thread: (
            200,
            page(
                {
                    "@type": "DiscussionForumPosting",
                    "headline": "Ruido",
                    "articleSection": "Coches",
                },
                body=message(101, "ana", "Mi coche hace un ruido raro")
                + message(
                    102,
                    "bea",
                    'Mirad esto <img src="/smilies/goofy.gif" class="emoticon">'
                    '<img src="https://i.imgur.com/foto.jpeg"> <img src="https://i.imgur.com/risa.gif">',
                    extra=quote,
                )
                + pagination,
            ),
        ),
        f"{thread}&page=2": (200, page(body=message(103, "carla", "Será la correa") + pagination)),
        f"{thread}&page=3": (200, page(body=message(104, "dani", "Llévalo al taller"))),
        # t=8 is a registered-only thread: RedirectingSession answers with a notice.
    }


class RedirectingSession(FakeSession):
    """Like the forum: a registered-only thread answers with a notice at another URL."""

    def get(self, url, headers=None, timeout=None):
        if url.endswith("t=8"):
            self.requested.append(url)
            notice = f"{FORUM}/misc.php?do=page&template=Info&tid=8"
            return FakeResponse(notice, 200, page() + "<p>Solo para usuarios registrados</p>")
        return super().get(url, headers, timeout)


def forum_source(**options):
    items = {
        "selector": "div.post",
        "id": {"attr": "id", "pattern": r"(\d+)"},
        "author": "a.user",
        "date": "span.date",
        "text": "div.body",
        "quote": "div.quote",
        "quote_author": "b",
        "quote_id": {"css": "a", "attr": "href", "pattern": r"p=(\d+)"},
        "exclude_media": "img.emoticon",
        "date_languages": ["es"],
        "timezone": "Europe/Madrid",
    }
    return config(
        [
            {
                "id": "foro",
                "url": FORUM + "/",
                "since_days": 0,
                "extract": {"items": items},
                **options,
            }
        ],
        site_defaults={"delay": 0},
    ).sources[0]


def test_whole_threads_up_to_follow_pages(tmp_path):
    payload, _, session = crawl(
        tmp_path, forum_source(follow_pages=3), RedirectingSession(forum_pages())
    )
    pages = {p["url"].removeprefix(FORUM): p for p in payload["pages"]}
    # Pages 2 and 3 of the thread at the depth of its first page (1); not page 4 and on.
    assert pages["/showthread.php?t=7&page=2"]["depth"] == 1
    assert pages["/showthread.php?t=7&page=3"]["depth"] == 1
    assert not any("page=4" in url for url in session.requested)

    # Without follow_pages, only the first page of each thread.
    _, _, session = crawl(tmp_path / "b", forum_source(), RedirectingSession(forum_pages()))
    assert not any("page=" in url for url in session.requested)


def test_forum_messages_as_records_with_their_images(tmp_path):
    from umucollect.media import extract_media_refs
    from umucollect.normalize import normalize_payload
    from umucollect.normalize.web import continuation

    payload, _, _ = crawl(tmp_path, forum_source(follow_pages=3), RedirectingSession(forum_pages()))
    payload["raw_dir"] = str(tmp_path / "raw" / "foro_web")
    payload["options"] = forum_source(follow_pages=3).options
    records = normalize_payload(payload)
    pages = {r["url"].removeprefix(FORUM): r for r in records if r["record_type"] == "page"}
    comments = {r["comment_id"]: r for r in records if r["record_type"] == "comment"}

    thread = pages["/showthread.php?t=7"]
    assert (thread["section"], thread["part_of"], thread["page_number"]) == ("Coches", None, None)
    second = pages["/showthread.php?t=7&page=2"]
    assert (second["part_of"], second["page_number"]) == (f"{FORUM}/showthread.php?t=7", 2)
    notice = pages["/showthread.php?t=8"]
    assert notice["redirected"] is True and thread["redirected"] is False

    # Four messages of the thread (pages 1-3), all in it; none from the notice.
    assert sorted(comments) == ["foro_101", "foro_102", "foro_103", "foro_104"]
    thread_id = thread["page_id"]
    assert {c["post_id"] for c in comments.values()} == {thread_id}
    bea = comments["foro_102"]
    assert bea["author_handle"] == "bea" and bea["text_raw"] == "Mirad esto"  # without the quote
    assert (bea["parent_comment_id"], bea["reply_to_handle"], bea["depth"]) == (
        "foro_101",
        "ana",
        1,
    )
    assert bea["extra"]["quotes"][0]["text"].startswith("Cita de ana")
    assert bea["created_at"].endswith("+00:00") and bea["extra"]["date_text"] == "Ayer 20:19"
    assert comments["foro_103"]["extra"]["page_number"] == 2
    assert continuation(f"{FORUM}/showthread.php?t=7&page=2", ["page"])[1] == 2

    # The images of each message are its own: not the emoticon, not the one of the quote.
    refs = [r for r in extract_media_refs(payload) if r.owner_type == "comment"]
    assert [(r.owner_id, r.role, r.url) for r in refs] == [
        ("foro_102", "image", "https://i.imgur.com/foto.jpeg"),
        ("foro_102", "gif", "https://i.imgur.com/risa.gif"),
    ]


def test_highlighted_boxes_kept_by_run_and_downloaded_first(tmp_path):
    """highlights: the links of a box (e.g. the trending threads of a forum) with their
    position, every run; they are downloaded before the other pending URLs."""
    import sqlite3

    def home(*threads):
        trending = "".join(f'<p><a href="/showthread.php?t={t}">Hilo {t}</a></p>' for t in threads)
        others = "".join(f'<a href="/showthread.php?t={t}">x</a>' for t in range(20, 25))
        return page(body=f'{others}<div id="trending">{trending}</div>')

    pages = forum_pages()
    pages[f"{FORUM}/"] = (200, home(9, 7))
    source = forum_source(highlights={"tendencias": "#trending a"}, max_pages=2)
    payload, _, session = crawl(tmp_path, source, RedirectingSession(pages))
    # The home page, then the first trending thread (not the links before it in the page).
    assert session.requested[1:3] == [f"{FORUM}/", f"{FORUM}/showthread.php?t=9"]
    assert payload["pages"][0]["highlights"] == {
        "tendencias": [f"{FORUM}/showthread.php?t=9", f"{FORUM}/showthread.php?t=7"]
    }

    pages[f"{FORUM}/"] = (200, home(7))
    crawl(tmp_path, source, RedirectingSession(pages), run_id="R2")
    rows = (
        sqlite3.connect(tmp_path / "db.sqlite")
        .execute("SELECT run_id, name, rank, url FROM web_highlights ORDER BY run_id, rank")
        .fetchall()
    )
    assert [(run, name, rank, url.removeprefix(FORUM)) for run, name, rank, url in rows] == [
        ("R1", "tendencias", 1, "/showthread.php?t=9"),
        ("R1", "tendencias", 2, "/showthread.php?t=7"),
        ("R2", "tendencias", 1, "/showthread.php?t=7"),
    ]


# --- Phase 1 for the news of the projects: link texts and `download: links` -----------------


def test_link_texts_of_a_page():
    from umucollect.connectors.web.discover import link_texts

    html = (
        '<html><body><a href="/a">  Sube   el <b>paro</b> </a><a href="/a">otra vez</a>'
        '<a href="/b" title="Título de b"><img src="x.png"></a><a href="/c"></a>'
        '<a href="/d?utm_source=x">D</a></body></html>'
    )
    assert link_texts(html, SITE + "/") == {
        SITE + "/a": "Sube el paro",  # the first link with text wins
        SITE + "/b": "Título de b",  # no text: its title
        SITE + "/d": "D",  # the same clean URL as links_of
    }


def test_urls_keep_the_text_of_their_link(tmp_path):
    pages = site_pages()
    pages[f"{SITE}/"] = (200, page(body='<a href="/noticias/x-20261026.html">Sube el paro</a>'))
    pages[f"{SITE}/noticias/x-20261026.html"] = (200, page(NEWS))
    _, store, _ = crawl(tmp_path, site_source(), FakeSession(pages), html=False)
    with store.connect() as connection:
        row = connection.execute(
            "SELECT link_text, status FROM web_urls WHERE url LIKE '%x-20261026%'"
        ).fetchone()
    assert dict(row) == {"link_text": "Sube el paro", "status": "downloaded"}


def test_download_links_lists_the_last_level_without_downloading_it(tmp_path):
    payload, store, _ = crawl(tmp_path, site_source(download="links"), html=False)

    assert [p["url"].removeprefix(SITE) for p in payload["pages"]] == ["/"]  # only the start
    assert len(payload["new_urls"]) == 7  # its links are registered...
    with store.connect() as connection:
        states = {r["status"] for r in connection.execute("SELECT status FROM web_urls WHERE depth = 1")}
    assert states == {"listed"}  # ...as listed, not pending
    assert store.web_pending_urls("sitio", 10, max_depth=1) == []

    # URLs left pending by an older crawl (`download: all`) of the last level are listed too.
    crawl(tmp_path / "old", site_source(max_pages=1), html=False)
    _, store, _ = crawl(tmp_path / "old", site_source(download="links"), run_id="R2", html=False)
    with store.connect() as connection:
        left = connection.execute("SELECT COUNT(*) FROM web_urls WHERE status = 'pending'")
        assert left.fetchone()[0] == 0

    # max_depth 2: the pages of depth 1 are downloaded (their links are followed), depth 2 listed.
    deep, store, _ = crawl(tmp_path / "deep", site_source(download="links", max_depth=2), html=False)
    downloaded = [p["url"].removeprefix(SITE) for p in deep["pages"]]
    assert "/seccion/" in downloaded and "/seccion/mas/" not in downloaded
    with store.connect() as connection:
        row = connection.execute(
            "SELECT status, depth FROM web_urls WHERE url = ?", (SITE + "/seccion/mas/",)
        ).fetchone()
    assert dict(row) == {"status": "listed", "depth": 2}


def test_old_database_gets_the_new_columns(tmp_path):
    import sqlite3

    from umucollect.store import SQLiteStore

    path = tmp_path / "db.sqlite"
    with sqlite3.connect(path) as connection:  # web_urls as it was before link_text and title
        connection.execute(
            "CREATE TABLE web_urls (url TEXT PRIMARY KEY, site TEXT NOT NULL, section TEXT, "
            "found_at TEXT NOT NULL, found_run_id TEXT, found_via TEXT, depth INTEGER, "
            "lastmod TEXT, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, "
            "last_attempt_at TEXT, downloaded_at TEXT, download_run_id TEXT, "
            "http_status INTEGER, error TEXT)"
        )
        connection.execute(
            "INSERT INTO web_urls (url, site, found_at, status) VALUES ('u', 's', 'now', 'downloaded')"
        )
    store = SQLiteStore(path)
    store.init()
    store.init()  # twice: nothing to add the second time
    store.web_fill_texts([{"url": "u", "link_text": "Titular"}])
    with store.connect() as connection:
        row = connection.execute("SELECT status, link_text, title FROM web_urls").fetchone()
    assert dict(row) == {"status": "downloaded", "link_text": "Titular", "title": None}


def test_sitemap_headline_is_kept_as_title(tmp_path):
    sitemap = (
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"><url>'
        f"<loc>{SITE}/noticias/bbk-20261026.html</loc><news:news><news:publication_date>"
        "2026-10-26</news:publication_date><news:title>Cartel del BBK Live</news:title>"
        "</news:news></url></urlset>"
    )
    pages = {
        f"{SITE}/robots.txt": (200, f"Sitemap: {SITE}/news.xml"),
        f"{SITE}/": (200, page()),
        f"{SITE}/news.xml": (200, sitemap, "application/xml"),
    }
    source = site_source(discovery=["links", "sitemap"], download="links")
    _, store, _ = crawl(tmp_path, source, FakeSession(pages), html=False)
    with store.connect() as connection:
        row = connection.execute("SELECT title, status FROM web_urls WHERE depth = 1").fetchone()
    assert dict(row) == {"title": "Cartel del BBK Live", "status": "listed"}


def test_rss_and_atom_feeds_give_urls_with_headline_and_date(tmp_path):
    from umucollect.connectors.web.discover import feeds_of, parse_feed

    rss = (
        '<?xml version="1.0" encoding="ISO-8859-1"?><rss version="2.0"><channel><title>Portada'
        "</title><item><title>  Sube   el paro </title>"
        f"<link>{SITE}/noticias/paro.html?utm_source=rss</link>"
        "<pubDate>Thu, 12 Nov 2026 10:00:00 +0100</pubDate></item>"
        f"<item><title>Fiscal\xeda</title><guid>{SITE}/noticias/fiscalia.html</guid></item>"
        "</channel></rss>"
    ).encode("latin-1")
    atom = (
        '<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Atom</title>'
        f'<link rel="alternate" href="{SITE}/a/atom.html"/><updated>2026-11-12T09:00:00Z</updated>'
        "</entry></feed>"
    )
    assert parse_feed(rss) == [
        {"url": f"{SITE}/noticias/paro.html?utm_source=rss", "title": "Sube el paro",
         "lastmod": "2026-11-12T10:00:00+01:00"},
        {"url": f"{SITE}/noticias/fiscalia.html", "title": "Fiscalía", "lastmod": None},
    ]
    assert parse_feed(atom)[0]["url"] == f"{SITE}/a/atom.html"
    assert parse_feed("not xml") == []
    head = '<link rel="alternate" type="application/rss+xml" href="/rss/">'
    assert feeds_of(f"<html><head>{head}</head></html>", SITE + "/") == [SITE + "/rss/"]

    # discovery: [links, rss]: the feeds the start page announces, entries with their headline.
    pages = {
        f"{SITE}/robots.txt": (200, ""),
        f"{SITE}/": (200, f"<html><head>{head}</head><body></body></html>"),
        f"{SITE}/rss/": (200, rss, "application/rss+xml"),
        "https://otro.es/rss": (200, rss, "application/rss+xml"),
    }
    source = site_source(discovery=["links", "rss"], download="links", since_days=0)
    payload, store, session = crawl(tmp_path, source, FakeSession(pages), html=False)
    assert payload["feeds"] == [SITE + "/rss/"]
    with store.connect() as connection:
        rows = dict(connection.execute("SELECT url, title FROM web_urls WHERE depth = 1"))
    assert rows == {  # without tracking parameters
        f"{SITE}/noticias/paro.html": "Sube el paro",
        f"{SITE}/noticias/fiscalia.html": "Fiscalía",
    }
    # Feeds of the YAML instead (relative); those of other sites are not read.
    source = site_source(discovery=["links", "rss"], feeds=["/rss/", "https://otro.es/rss"])
    payload, _, session = crawl(tmp_path / "b", source, FakeSession(pages), html=False)
    assert payload["feeds"] == [SITE + "/rss/"] and "https://otro.es/rss" not in session.requested
