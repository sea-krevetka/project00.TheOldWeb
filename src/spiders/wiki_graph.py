import scrapy
from urllib.parse import urlparse
from wiki_parserBETA.items import NodeItem, EdgeItem


class WikiLinkGraphSpider(scrapy.Spider):
    name = "wiki_link_graph"

    def __init__(self, start_url=None, max_pages=100, max_depth=5, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not start_url:
            raise ValueError("start_url is required")
            
        clean_start_url = start_url.split("#")[0]
        self.start_urls = [clean_start_url]
        self.allowed_domains = [urlparse(clean_start_url).netloc]
        
        self.max_pages = int(max_pages)
        self.max_depth = int(max_depth)
        
        self.pages_crawled = 0
        self.seen_urls = {clean_start_url}

    def parse(self, response):
        if self.pages_crawled >= self.max_pages:
            self.crawler.engine.close_spider(self, reason="page_limit_reached")
            return

        self.pages_crawled += 1
        current_depth = response.meta.get("depth", 0)
        current_url = response.url.split("#")[0]

        # Сохраняем текущую страницу как узел
        yield NodeItem(url=current_url, site=urlparse(current_url).netloc)

        # Извлекаем все ссылки на странице
        for href in response.css("a::attr(href)").getall():
            # Убираем якоря
            absolute_url = response.urljoin(href).split("#")[0]
            parsed = urlparse(absolute_url)

            if parsed.scheme not in ("http", "https"):
                continue

            # Записываем ребро 
            if current_url != absolute_url:
                yield EdgeItem(source_url=current_url, target_url=absolute_url)

            if not self._should_follow(parsed, current_depth):
                continue

            # Пропускаем уже встреченные URL
            if absolute_url in self.seen_urls:
                continue
            self.seen_urls.add(absolute_url)

            yield scrapy.Request(
                absolute_url,
                callback=self.parse,
                meta={"depth": current_depth + 1},
            )

    def _should_follow(self, parsed, current_depth):
        if parsed.netloc not in self.allowed_domains:
            return False
        if current_depth >= self.max_depth:
            return False
        if self.pages_crawled >= self.max_pages:
            return False
        if not parsed.path.startswith("/wiki/"):
            return False
        if parsed.query:
            return False

        page_title = parsed.path.replace("/wiki/", "", 1)
        forbidden_prefixes = (
            "Wikipedia:", "Help:", "Talk:", "Special:",
            "File:", "Template:", "Category:", "Portal:",
            "Draft:", "Module:", "MediaWiki:",
        )
        if page_title.startswith(forbidden_prefixes):
            return False
        return True
