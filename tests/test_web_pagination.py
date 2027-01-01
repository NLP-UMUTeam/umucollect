import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from umucollect.connectors.web.client import Page
from umucollect.connectors.web.crawler import collect_site
from umucollect.store import SQLiteStore

ROOT = "https://example.org/"
FIRST = ROOT + "news?delta=20&reset=false&_cur=1"
SECOND = ROOT + "news?reset=false&delta=20&_cur=2"
THIRD = ROOT + "news?reset=false&delta=20&_cur=3"


class Client:
    def __init__(self):
        self.calls = []

    def allowed(self, url):
        return True

    def get(self, url):
        self.calls.append(url)
        start = 0 if url == FIRST else 20
        links = [SECOND, THIRD] + [ROOT + str(i) for i in range(start, start + 20)]
        html = "".join(f'<a href="{link}">More</a>' for link in links)
        return Page(url, 200, html, content_type="text/html")


class PaginationTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = SQLiteStore(Path(tmp.name) / "db.sqlite")
        self.store.init()
        self.source = SimpleNamespace(account="press", id="press_web", options={
            "url": ROOT, "start_urls": [FIRST], "page_params": ["_cur"],
            "max_depth": 1, "follow_pages": 2, "max_pages": 2, "download": "links",
            "discovery": ["links"],
        })

    def run_crawl(self):
        client = Client()
        collect_site(self.source, self.store, "test", client)
        return client.calls

    def test_new_archive(self):
        self.assertEqual(self.run_crawl(), [FIRST, SECOND])
        with self.store.connect() as db:
            counts = dict(db.execute("SELECT status, count(*) FROM web_urls GROUP BY status"))
        self.assertEqual(counts, {"downloaded": 2, "listed": 40})

    def test_previous_listing_and_limit(self):
        self.store.web_add_urls("press", [
            {"url": url, "depth": 1, "status": "listed"} for url in (SECOND, THIRD)
        ], "previous")
        self.assertEqual(self.run_crawl(), [FIRST, SECOND])
        self.assertEqual(self.run_crawl(), [FIRST])
        with self.store.connect() as db:
            states = {r[0]: tuple(r[1:]) for r in db.execute(
                "SELECT url, status, depth FROM web_urls"
            )}
        self.assertEqual(states[SECOND], ("downloaded", 0))
        self.assertEqual(states[THIRD], ("listed", 1))

    def test_distinct_filters(self):
        for query in ("delta=10&reset=false", "delta=20&reset=true", "delta=20&reset=false&x="):
            start = ROOT + "news?" + query + "&_cur=1"
            self.source.options["start_urls"] = [start]
            self.assertEqual(self.run_crawl(), [start])
