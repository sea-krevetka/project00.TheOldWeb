import scrapy
import re
from urllib.parse import urlparse, unquote
from src.items import NodeItem, EdgeItem

class WikiLinkGraphSpider(scrapy.Spider):
    name = "wiki_link_graph"

    IGNORED_EXTENSIONS = (
        '.jpg', '.jpeg', '.png', '.gif', '.svg', '.webp', '.bmp', '.ico',
        '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',
        '.zip', '.rar', '.tar', '.gz', '.7z',
        '.mp3', '.mp4', '.avi', '.mov', '.wmv', '.flv', '.wav', '.ogg',
        '.exe', '.msi', '.dmg', '.bin',
        '.css', '.js', '.xml', '.json', '.rss', '.atom', '.txt', '.md'
    )

    FORBIDDEN_PATH_SUBSTRINGS = (
        '/login', '/logout', '/register', '/signup', '/signin',
        '/admin', '/wp-admin', '/wp-login', '/modcp', '/ucp', '/memberlist',
        '/search', '/find', '/query', '/feed', '/rss', '/sitemap', '/atom',
        '/cart', '/checkout', '/basket', '/api/', '/rest/', '/graphql',
        '/print', '/printthread', '/pdf', '/track', '/analytics', '/pixel',
        '/special:', '/talk:', '/file:', '/template:', '/help:', '/wikipedia:',
        '/about', '/contact', '/privacy', '/terms', '/rules', '/faq',
        '/translate', '/lang/', '/i18n/' 
    )

    def __init__(self, start_url=None, max_pages=100, max_depth=5, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not start_url:
            raise ValueError("start_url is required")

        clean_start_url = self._normalize_url(start_url)
        self.start_urls = [clean_start_url]

        parsed_start = urlparse(clean_start_url)
        netloc = parsed_start.netloc.lower()
        if netloc.startswith('www.'):
            netloc = netloc[4:]

        self.allowed_domains = [netloc]
        self.max_pages = int(max_pages)
        self.max_depth = int(max_depth)
        self.pages_crawled = 0
        self.seen_urls = {clean_start_url}

    def _normalize_url(self, url):
        if not url:
            return ""
        url = url.split('#')[0]
        url = unquote(url)
        if url.endswith('/') and url.count('/') > 2: 
            url = url.rstrip('/')
        return url

    def _extract_text_snippet(self, response, max_length=100):
        texts = response.xpath('//body//text()[not(ancestor::script) and not(ancestor::style)]').getall()
        
        if not texts:
            return None

        raw_text = " ".join(texts)
        clean_text = re.sub(r'\s+', ' ', raw_text).strip()

        if not clean_text:
            return None

        # Обрезаем до лимита
        return clean_text[:max_length]

    def parse(self, response):
        if self.pages_crawled >= self.max_pages:
            self.crawler.engine.close_spider(self, reason="page_limit_reached")
            return

        self.pages_crawled += 1
        current_depth = response.meta.get("depth", 0)
        current_url = self._normalize_url(response.url)

        text_snippet = None
        if current_depth <= 5:
            text_snippet = self._extract_text_snippet(response, max_length=100)

        yield NodeItem(
            url=current_url, 
            site=urlparse(current_url).netloc, 
            text_snippet=text_snippet
        )

        for href in response.css("a::attr(href)").getall():
            if not href or href.lower().startswith(('javascript:', 'mailto:', 'tel:', 'ftp:', 'data:')):
                continue

            absolute_url = response.urljoin(href)
            absolute_url = self._normalize_url(absolute_url)

            if not absolute_url:
                continue

            parsed = urlparse(absolute_url)

            if not self._is_valid_content_url(parsed):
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

    def _is_valid_content_url(self, parsed):
        netloc = parsed.netloc.lower()
        if netloc.startswith('www.'):
            netloc = netloc[4:]
        if netloc not in self.allowed_domains:
            return False

        path_lower = parsed.path.lower()
        if any(path_lower.endswith(ext) for ext in self.IGNORED_EXTENSIONS):
            return False

        if any(sub in path_lower for sub in self.FORBIDDEN_PATH_SUBSTRINGS):
            return False

        if parsed.query:
            return False

        return True

    def _should_follow(self, parsed, current_depth):
        if current_depth >= self.max_depth:
            return False
        if self.pages_crawled >= self.max_pages:
            return False
        return True