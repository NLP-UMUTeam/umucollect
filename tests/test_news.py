"""News of a project (`news:`, pipeline/news.py): phase 2 on the URLs of a shared crawler, with
an example site (no network)."""

import json
import sqlite3
from typing import ClassVar

import pytest
import yaml

from umucollect.config.loader import load_project_config
from umucollect.pipeline.news import keyword_in, plain, run_news

SITE = "https://www.diario.es"


def article(title, text):
    return (
        f'<html lang="es"><head><title>{title}</title>'
        f'<meta property="og:type" content="article"></head>'
        f"<body><article><h1>{title}</h1><p>{text}</p></article></body></html>"
    )


def link(href, text):
    return f'<a href="{href}">{text}</a>'


PAGES = {
    f"{SITE}/robots.txt": (200, "User-agent: *\nDisallow: /privado/"),
    f"{SITE}/": (
        200,
        "<html><body>"
        + link("/musica/bbk-live-cartel-20261110.html", "El cartel")  # keyword in the URL
        + link("/musica/sorteo-20261110.html", "Sorteo BBK")  # in the link, not in the page
        + link("/deportes/futbol-20261110.html", "Gol")  # nothing about the project
        + link("/cultura/cronica-20261110.html", "Crónica")  # only its text says it
        + link("/privado/bbk-20261110.html", "BBK privado")  # robots.txt
        + "</body></html>",
    ),
    f"{SITE}/musica/bbk-live-cartel-20261110.html": (200, article("Cartel", "Llega el festival")),
    f"{SITE}/musica/sorteo-20261110.html": (200, article("Sorteo", "Entradas de un concierto")),
    f"{SITE}/cultura/cronica-20261110.html": (200, article("Crónica", "Lo mejor del BBK Live")),
    f"{SITE}/temas/bbk%22live/": (404, "no"),
    f"{SITE}/temas/BBK+Live/": (
        200,
        "<html><body>"
        + link("/cultura/entrevista-20261109.html", "La entrevista del Bilbao BBK Live")
        + link("https://otro.es/x", "BBK en otro sitio")  # not of the site: not registered
        + "</body></html>",
    ),
    f"{SITE}/cultura/entrevista-20261109.html": (
        200,
        article("Entrevista", "Hablamos con la organización del BBK Live."),
    ),
    "https://otro.es/robots.txt": (404, ""),
    "https://otro.es/noticia": (200, article("Otra", "Sin palabra clave")),
}


class FakeResponse:
    def __init__(self, url, status, text):
        self.url, self.status_code, self.ok = url, status, status < 400
        self.text, self.content = text, text.encode("utf-8")
        self.headers = {"Content-Type": "text/html; charset=utf-8"}


class FakeSession:
    requested: ClassVar[list] = []

    def get(self, url, headers=None, timeout=None):
        FakeSession.requested.append(url)
        return FakeResponse(url, *PAGES.get(url, (404, "not found")))


@pytest.fixture
def projects(tmp_path, monkeypatch):
    """A shared crawler YAML (phase 1, `download: links`) and a project with `news:`."""
    from umucollect.connectors.web import client as client_module

    original = client_module.WebClient.__init__

    def fake_init(self, *args, **kwargs):
        kwargs["session"] = FakeSession()
        kwargs["sleep"] = lambda seconds: None
        original(self, *args, **kwargs)

    monkeypatch.setattr(client_module.WebClient, "__init__", fake_init)
    FakeSession.requested = []

    crawler = {
        "project": {"id": "crawler"},
        "paths": {"base": str(tmp_path / "crawler")},
        "site_defaults": {"delay": 0, "since_days": 0, "download": "links"},
        "sites": [{"id": "diario", "url": SITE + "/"}],
    }
    project = {
        "project": {"id": "bbk"},
        "paths": {"base": str(tmp_path / "bbk"), "rrss": "{base}/rrss"},
        "pipeline": {"steps": ["news"]},
        "news": {
            "web": "crawler.yaml",
            "keywords": ["BBK Live", "bbk"],
            "seeds": {"diario": ["/temas/{keyword}/"]},
            "include_urls": ["https://otro.es/noticia"],
            "delay": 0,
        },
    }
    (tmp_path / "crawler.yaml").write_text(yaml.safe_dump(crawler), encoding="utf-8")
    (tmp_path / "bbk.yaml").write_text(yaml.safe_dump(project), encoding="utf-8")
    return tmp_path


def crawl(base):
    from umucollect.pipeline.collect import collect_source_raw

    config = load_project_config(base / "crawler.yaml")
    collect_source_raw(config, config.sources[0], run_id="20261110T080000Z")


def test_plain_and_keywords():
    assert plain("Núcleo  Nacional-Madrid") == "nucleo nacional madrid"
    assert keyword_in(["Núcleo Nacional"], "El NUCLEO nacional convoca") == "Núcleo Nacional"
    assert keyword_in(["bbk live"], "/musica/bbk-live-cartel") == "bbk live"
    assert keyword_in(["LOS40"], "Gala de LOS40 Music Awards") == "LOS40"
    # Whole words: not inside other words nor numbers that happen to follow.
    assert keyword_in(["LOS40"], "Los 40 años de la democracia") is None
    assert keyword_in(["bbk"], "bbkfundazioa") is None
    # URLs: also without spaces.
    assert keyword_in(["bbk live"], "/bbklive-2027/", compact=True) == "bbk live"
    assert keyword_in(["LOS40"], "/musica/los40-music-awards", compact=True) == "LOS40"
    assert keyword_in(["LOS40"], "/sergio-ramos-a-los-40-anos", compact=True) is None
    assert keyword_in(["LOS40"], "/canas-a-los-40-la-razon", compact=True) is None
    assert keyword_in(["nucleo nacional"], None, "Nada que ver") is None


def test_news_of_a_project_from_the_shared_crawler(projects):
    crawl(projects)
    shared = projects / "crawler" / "db.sqlite"
    with sqlite3.connect(shared) as connection:  # phase 1 listed the news, did not download them
        states = dict(connection.execute("SELECT url, status FROM web_urls WHERE depth = 1"))
    assert set(states.values()) == {"listed"}

    config = load_project_config(projects / "bbk.yaml")
    result = run_news(config, "20261112T080000Z")

    assert result["seeds"]["pages"] == 1  # one keyword gives a page, the other a 404
    assert result["pages"] == {"downloaded": 3, "discarded": 1}
    news = projects / "bbk" / "news"
    with sqlite3.connect(news / "db.sqlite") as connection:
        connection.row_factory = sqlite3.Row
        matches = {
            row["url"].removeprefix(SITE): (row["status"], row["matched_on"], row["keyword"])
            for row in connection.execute("SELECT * FROM news_matches")
        }
        pages = {row["url"].removeprefix(SITE) for row in connection.execute("SELECT url FROM pages")}
    assert matches == {
        "/musica/bbk-live-cartel-20261110.html": ("matched", "url", "BBK Live"),
        "/musica/sorteo-20261110.html": ("discarded", "link_text", "bbk"),  # not in the page
        "/cultura/entrevista-20261109.html": ("matched", "link_text", "BBK Live"),  # a seed
        "https://otro.es/noticia": ("matched", "include", None),
    }
    assert pages == {
        "/musica/bbk-live-cartel-20261110.html",
        "/cultura/entrevista-20261109.html",
        "https://otro.es/noticia",
    }
    # Raw data as the crawler's: one file per site and run, the HTML of every page next to it.
    raw = json.loads((news / "raw" / "diario_web" / "20261112T080000Z.json").read_text(encoding="utf-8"))
    assert raw["project"] == "bbk" and len(raw["pages"]) == 3
    assert (news / "raw" / "otro_es_web" / "20261112T080000Z.json").exists()
    assert not any("/privado/" in url for url in FakeSession.requested)  # robots.txt
    assert not any("futbol" in url for url in FakeSession.requested)

    # The links of the seed are in the shared web_urls, for every project.
    with sqlite3.connect(shared) as connection:
        row = connection.execute(
            "SELECT found_via, link_text, status FROM web_urls WHERE url LIKE '%entrevista%'"
        ).fetchone()
    assert row == ("project:bbk", "La entrevista del Bilbao BBK Live", "listed")

    # Next run: nothing new is downloaded again.
    FakeSession.requested = []
    again = run_news(config, "20261112T200000Z")
    assert again["pages"] == {}
    assert not any("cartel" in url or "noticia" in url for url in FakeSession.requested)


def test_pages_the_crawler_already_downloaded_are_taken_from_it(projects):
    crawler = yaml.safe_load((projects / "crawler.yaml").read_text(encoding="utf-8"))
    crawler["site_defaults"]["download"] = "all"  # phase 1 downloads every page
    (projects / "crawler.yaml").write_text(yaml.safe_dump(crawler), encoding="utf-8")
    crawl(projects)
    from umucollect.pipeline.index import index_all
    from umucollect.pipeline.normalize import normalize_all

    web = load_project_config(projects / "crawler.yaml")
    normalize_all(web)
    index_all(web)

    project = yaml.safe_load((projects / "bbk.yaml").read_text(encoding="utf-8"))
    project["news"].update(seeds={}, include_urls=[], match_on=["title", "text"])
    (projects / "bbk.yaml").write_text(yaml.safe_dump(project), encoding="utf-8")
    FakeSession.requested = []
    result = run_news(load_project_config(projects / "bbk.yaml"), "20261112T080000Z")

    # By the text of the pages the crawler has (not the home page, which links everything),
    # and their HTML is taken from the crawler: nothing is requested.
    assert result["matched_on"] == {"text": 1} and result["pages"] == {"downloaded": 1}
    assert FakeSession.requested == []
    news = projects / "bbk" / "news" / "db.sqlite"
    with sqlite3.connect(news) as connection:
        assert connection.execute("SELECT url FROM pages").fetchall() == [
            (f"{SITE}/cultura/cronica-20261110.html",)
        ]


def test_news_step_without_block_or_crawler(tmp_path):
    from umucollect.config.schema import UMUCollectProjectConfig
    from umucollect.pipeline.news import NewsError

    config = UMUCollectProjectConfig.model_validate({"project": {"id": "x"}})
    with pytest.raises(NewsError, match="no `news:`"):
        run_news(config, "20261112T080000Z")
    config = UMUCollectProjectConfig.model_validate(
        {"project": {"id": "x"}, "news": {"web": str(tmp_path / "nope.yaml"), "keywords": ["a"]}}
    )
    with pytest.raises(NewsError, match="not found"):
        run_news(config, "20261112T080000Z")


def test_one_yaml_with_everything_crawls_its_sites_as_phase_1(projects):
    """A project with accounts, sites and news in one YAML: `collect` does the networks only;
    the `news` step crawls its sites into paths.web (shared) and then picks its news."""
    from umucollect.pipeline.run import run_pipeline
    from umucollect.pipeline.sources import social_part

    shared = projects / "shared-web"
    project = {
        "project": {"id": "bbk"},
        "paths": {"base": str(projects / "bbk"), "rrss": "{base}/rrss", "web": str(shared)},
        "pipeline": {"steps": ["news"]},
        "credentials": [{"id": "apify_main", "provider": "apify", "env": "APIFY_TOKEN"}],
        "accounts": [{"id": "bbk", "platforms": {"x": "bilbaobbklive"}}],
        "site_defaults": {"delay": 0, "since_days": 0, "download": "links"},
        "sites": [{"id": "diario", "url": SITE + "/"}],
        "news": {"keywords": ["BBK Live"]},
    }
    (projects / "all.yaml").write_text(yaml.safe_dump(project), encoding="utf-8")
    config = load_project_config(projects / "all.yaml")

    assert {s.kind for s in config.sources} == {"social", "web"}
    assert {s.kind for s in social_part(config).sources} == {"social"}  # what collect gets

    problems = run_pipeline(config, echo=lambda line: None, run_id="20261112T080000Z")

    assert problems == []
    with sqlite3.connect(shared / "db.sqlite") as connection:  # phase 1, in the shared folder
        listed = connection.execute("SELECT COUNT(*) FROM web_urls WHERE status = 'listed'")
        assert listed.fetchone()[0] == 4
    assert (shared / "raw" / "diario_web" / "20261112T080000Z.json").exists()
    # Its manifest is in the shared folder too, with the outcome of every site.
    phase1 = json.loads((shared / "manifests" / "20261112T080000Z.json").read_text())
    assert [s["source_id"] for s in phase1["steps"][0]["details"]["sources"]] == ["diario_web"]
    with sqlite3.connect(projects / "bbk" / "news" / "db.sqlite") as connection:
        assert connection.execute("SELECT url FROM pages").fetchall() == [
            (f"{SITE}/musica/bbk-live-cartel-20261110.html",)
        ]
    assert not (projects / "bbk" / "rrss" / "raw" / "diario_web").exists()  # not in rrss
    manifest = json.loads(
        (projects / "bbk" / "rrss" / "manifests" / "20261112T080000Z.json").read_text()
    )
    assert manifest["steps"][0]["summary"][0] == "phase 1 (sites into paths.web): diario_web"

    # Another project with the same paths.web sees the URLs found by the first one.
    other = {**project, "project": {"id": "otro"}, "paths": {**project["paths"], "base": str(projects / "otro")}}
    other["news"] = {"keywords": ["sorteo"], "confirm": False}
    (projects / "otro.yaml").write_text(yaml.safe_dump(other), encoding="utf-8")
    result = run_news(load_project_config(projects / "otro.yaml"), "20261112T090000Z")
    assert result["pages"] == {"downloaded": 1}


def test_rules_of_the_site_apply_to_listed_urls(projects):
    crawl(projects)  # lists /musica/... before the rule below exists
    crawler = yaml.safe_load((projects / "crawler.yaml").read_text(encoding="utf-8"))
    crawler["sites"][0]["exclude_sections"] = ["musica"]
    (projects / "crawler.yaml").write_text(yaml.safe_dump(crawler), encoding="utf-8")
    project = yaml.safe_load((projects / "bbk.yaml").read_text(encoding="utf-8"))
    project["news"].update(seeds={}, include_urls=[])
    (projects / "bbk.yaml").write_text(yaml.safe_dump(project), encoding="utf-8")

    result = run_news(load_project_config(projects / "bbk.yaml"), "20261112T080000Z")

    assert result["candidates"] == 0  # bbk-live-cartel and sorteo are in /musica/


def test_whole_sites_take_every_page(projects):
    crawl(projects)
    project = yaml.safe_load((projects / "bbk.yaml").read_text(encoding="utf-8"))
    project["news"].update(keywords=["nada"], seeds={}, include_urls=[], whole_sites=["diario"])
    (projects / "bbk.yaml").write_text(yaml.safe_dump(project), encoding="utf-8")

    result = run_news(load_project_config(projects / "bbk.yaml"), "20261112T080000Z")

    # Every listed page of the site, without a keyword (robots.txt ones were never listed).
    assert result["matched_on"] == {"site": 4}
    assert result["pages"] == {"downloaded": 3, "failed": 1}  # /deportes/futbol: a 404
