import scrapy
import re
from urllib.parse import urlparse, unquote
from datetime import datetime
from src.items import NodeItem, EdgeItem

class WikiLinkGraphSpider(scrapy.Spider):
    name = "wiki_link_graph"
    MAX_TEXT_SNIPPET_LENGTH = 1000

    CONTENT_SELECTORS = [
        '#mw-content-text', '.mw-parser-output',
        '#abs', '.abstract',
        'article', 'main', '[role="main"]',
        '.entry-content', '.post-content', '.article-body', '.post-body',
        '#content .inner',
        '.postbody', '.post_content', '.message-body', '.topic-body', '#posts .page',
        '#content', '.content', '.main-content',
    ]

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

    def __init__(
        self,
        start_url=None,
        max_pages=100,
        max_depth=5,
        *args, **kwargs
    ):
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

    def _extract_title(self, response):
        """Извлекает заголовок страницы"""
        # Пробуем разные селекторы в порядке приоритета
        title = response.css('title::text').get()
        if title:
            return title.strip()
        
        title = response.css('h1::text').get()
        if title:
            return title.strip()
        
        # Для Wikipedia
        title = response.css('#firstHeading::text').get()
        if title:
            return title.strip()
        
        # Для OpenGraph
        title = response.css('meta[property="og:title"]::attr(content)').get()
        if title:
            return title.strip()
        
        return None

    def _extract_last_modified(self, response):
        last_modified_header = response.headers.get('Last-Modified')
        if last_modified_header:
            try:
                dt = datetime.strptime(
                    last_modified_header.decode('utf-8'),
                    '%a, %d %b %Y %H:%M:%S %Z'
                )
                return dt.isoformat()
            except (ValueError, AttributeError):
                pass

        meta_selectors = [
            'meta[property="article:modified_time"]::attr(content)',
            'meta[name="last-modified"]::attr(content)',
            'meta[name="date"]::attr(content)',
            'meta[name="DC.date.modified"]::attr(content)',
            'meta[itemprop="dateModified"]::attr(content)',
        ]
        for selector in meta_selectors:
            value = response.css(selector).get()
            if value:
                return self._parse_date_string(value)

        schema_date = response.css('time[itemprop="dateModified"]::attr(datetime)').get()
        if schema_date:
            return self._parse_date_string(schema_date)

        wiki_date = response.css('#footer-info-lastmodified::text').get()
        if wiki_date:
            match = re.search(r'(\d{1,2}\s+\w+\s+\d{4},?\s+\d{1,2}:\d{2})', wiki_date)
            if match:
                return self._parse_date_string(match.group(1))

        text_patterns = [
            r'(?:Last modified|Updated|Modified|Изменено|Обновлено)[:\s]+(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})',
            r'(?:Last modified|Updated|Modified|Изменено|Обновлено)[:\s]+(\d{4}[./-]\d{1,2}[./-]\d{1,2})',
        ]
        body_text = response.css('body::text').getall()
        full_text = ' '.join(body_text)
        for pattern in text_patterns:
            match = re.search(pattern, full_text, re.IGNORECASE)
            if match:
                return self._parse_date_string(match.group(1))

        return None

    def _parse_date_string(self, date_str):
        formats = [
            '%Y-%m-%dT%H:%M:%S%z',
            '%Y-%m-%dT%H:%M:%SZ',
            '%Y-%m-%dT%H:%M:%S',
            '%Y-%m-%d %H:%M:%S',
            '%Y-%m-%d',
            '%d/%m/%Y',
            '%m/%d/%Y',
            '%d.%m.%Y',
            '%d-%m-%Y',
            '%d %B %Y, %H:%M',
            '%d %B %Y',
        ]
        for fmt in formats:
            try:
                dt = datetime.strptime(date_str.strip(), fmt)
                return dt.isoformat()
            except ValueError:
                continue
        return date_str.strip()

    def _extract_text_snippet(self, response):
        container = None
        for selector in self.CONTENT_SELECTORS:
            nodes = response.css(selector)
            if nodes:
                best = max(nodes, key=lambda n: len("".join(n.xpath('.//text()').getall())))
                if best:
                    container = best
                    break

        if container is None:
            texts = response.xpath(
                '//body//*[not(self::header or self::nav or self::aside or self::footer '
                'or self::script or self::style or self::noscript or self::iframe)]'
                '//*[not(contains(@class, "mw-navigation") or contains(@class, "noprint") '
                'or contains(@class, "interlanguage") or contains(@class, "mw-editsection") '
                'or contains(@class, "skip-link") or contains(@class, "toc") or @id="toc" '
                'or contains(@class, "table-of-contents") or @id="p-lang")]'
                '//text()'
            ).getall()
        else:
            texts = container.xpath(
                './/text()[not(ancestor::script) and not(ancestor::style)]'
            ).getall()

        if not texts:
            return None

        raw_text = " ".join(texts)
        clean_text = re.sub(r'\s+', ' ', raw_text).strip()
        clean_text = self._strip_navigation_junk(clean_text)

        if not clean_text:
            return None

        return clean_text[:self.MAX_TEXT_SNIPPET_LENGTH]

    @staticmethod
    def _strip_navigation_junk(text):
        nav_phrases = [
            r'^(Перейти к содержанию|Jump to content|Skip to content|Skip to main content)\s*',
            r'^(Главное меню|Main menu|Navigation|Навигация)\s*',
        ]
        for pattern in nav_phrases:
            text = re.sub(pattern, '', text, flags=re.IGNORECASE).strip()
        return text

    def parse(self, response):
        if self.pages_crawled >= self.max_pages:
            self.crawler.engine.close_spider(self, reason="page_limit_reached")
            return

        self.pages_crawled += 1
        current_depth = response.meta.get("depth", 0)
        current_url = self._normalize_url(response.url)

        # ВСЕГДА извлекаем текст, дату и заголовок для каждой страницы
        title = self._extract_title(response)
        text_snippet = self._extract_text_snippet(response)
        last_modified = self._extract_last_modified(response)

        yield NodeItem(
            url=current_url,
            site=urlparse(current_url).netloc,
            title=title,
            text_snippet=text_snippet,
            last_modified=last_modified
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