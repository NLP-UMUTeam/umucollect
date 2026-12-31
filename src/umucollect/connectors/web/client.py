"""HTTP client for websites: own user agent, a delay between requests to the same site and
robots.txt respected (a URL it disallows for our user agent is never requested)."""

from __future__ import annotations

import time
import urllib.robotparser
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

import requests


@dataclass
class Page:
    url: str
    status: int | None
    text: str | None
    error: str | None = None
    content_type: str | None = None
    content: bytes | None = None  # the body as it came (e.g. a .xml.gz sitemap)

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.text is not None


class WebClient:
    def __init__(
        self,
        user_agent: str,
        *,
        delay: float = 1.0,
        timeout: float = 30,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.user_agent = user_agent
        self.delay = delay
        self.timeout = timeout
        self.session = session or requests.Session()
        self.sleep = sleep
        self.clock = clock
        self._last_request: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser] = {}

    def _wait(self, host: str) -> None:
        last = self._last_request.get(host)
        if last is not None:
            remaining = self.delay - (self.clock() - last)
            if remaining > 0:
                self.sleep(remaining)
        self._last_request[host] = self.clock()

    def _fetch(self, url: str) -> Page:
        self._wait(urlparse(url).netloc)
        try:
            response = self.session.get(
                url, headers={"User-Agent": self.user_agent}, timeout=self.timeout
            )
        except requests.RequestException as error:
            return Page(url, None, None, f"{type(error).__name__}: {error}"[:500])
        text = response.text if response.ok else None
        error = None if response.ok else f"HTTP {response.status_code}"
        content_type = (getattr(response, "headers", None) or {}).get("Content-Type")
        content = getattr(response, "content", None) if response.ok else None
        return Page(response.url or url, response.status_code, text, error, content_type, content)

    def robots(self, url: str) -> urllib.robotparser.RobotFileParser:
        """robots.txt of the site of `url` (fetched once). Without one, everything is allowed."""
        parts = urlparse(url)
        root = f"{parts.scheme}://{parts.netloc}"
        if root not in self._robots:
            parser = urllib.robotparser.RobotFileParser(f"{root}/robots.txt")
            page = self._fetch(f"{root}/robots.txt")
            parser.parse(page.text.splitlines() if page.ok else [])
            self._robots[root] = parser
        return self._robots[root]

    def allowed(self, url: str) -> bool:
        return self.robots(url).can_fetch(self.user_agent, url)

    def get(self, url: str) -> Page:
        """The page, unless robots.txt disallows it (then status None and an error)."""
        if not self.allowed(url):
            return Page(url, None, None, "disallowed by robots.txt")
        return self._fetch(url)
