import scrapy
from urllib.parse import urlparse, unquote
from src.items import NodeItem, EdgeItem


class WikiLinkGraphSpider(scrapy.Spider):
    name = "wiki_link_graph"

    def __init__(self, start_url=None, max_pages=100, max_depth=5, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not start_url:
            raise ValueError("start_url is required")

        clean_start_url = unquote(start_url.split("#")[0])
        self.start_urls = [clean_start_url]
        self.allowed_domains = [urlparse(clean_start_url).netloc]

        self.max_pages = int(max_pages)
        self.max_depth = int(max_depth)

        self.pages_crawled = 0
        self.seen_urls = {clean_start_url}

        self.ignored_domains = {
            "donate.wikimedia.org",
            "foundation.wikimedia.org",
            "shop.wikimedia.org",
            "login.wikimedia.org",
            "meta.wikimedia.org",
            "commons.wikimedia.org",
            "www.wikidata.org",
            "www.mediawiki.org",
        }

    def parse(self, response):
        if self.pages_crawled >= self.max_pages:
            self.crawler.engine.close_spider(self, reason="page_limit_reached")
            return

        self.pages_crawled += 1
        current_depth = response.meta.get("depth", 0)
        current_url = unquote(response.url.split("#")[0])

        yield NodeItem(url=current_url, site=urlparse(current_url).netloc)

        content_area = response.css("#mw-content-text .mw-parser-output")
        
        links = content_area.xpath(
            ".//a[not(ancestor::*[contains(@class, 'mw-editsection') or contains(@class, 'navbox') or contains(@class, 'sistersitebox')])]/@href"
        ).getall()

        for href in links:
            absolute_url = unquote(response.urljoin(href).split("#")[0])
            parsed = urlparse(absolute_url)

            if parsed.scheme not in ("http", "https"):
                continue

            if self._is_junk_url(parsed):
                continue

            if current_url != absolute_url:
                yield EdgeItem(source_url=current_url, target_url=absolute_url)

            if not self._should_follow(parsed, current_depth):
                continue

            if absolute_url in self.seen_urls:
                continue
            self.seen_urls.add(absolute_url)

            yield scrapy.Request(
                absolute_url,
                callback=self.parse,
                meta={"depth": current_depth + 1},
            )

    def _is_junk_url(self, parsed):
        if parsed.netloc in self.ignored_domains:
            return True

        if parsed.path.lower().endswith((".jpg", ".jpeg", ".png", ".svg", ".gif", ".pdf", ".ogg", ".webm")):
            return True

        if "wikipedia.org" in parsed.netloc or "wikimedia.org" in parsed.netloc:
            if parsed.query:
                return True
            if parsed.path.startswith("/wiki/"):
                page_title = parsed.path.replace("/wiki/", "", 1)
                if ":" in page_title and ":_" not in page_title:
                    return True

        return False

    def _should_follow(self, parsed, current_depth):
        if parsed.netloc not in self.allowed_domains:
            return False
        if current_depth >= self.max_depth:
            return False
        if self.pages_crawled >= self.max_pages:
            return False
        if not parsed.path.startswith("/wiki/"):
            return False
        return True
