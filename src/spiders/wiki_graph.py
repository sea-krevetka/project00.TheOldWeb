import scrapy
import re
import json
from collections import Counter
from urllib.parse import urlparse, unquote, parse_qs, urlencode, urlunparse
from datetime import datetime

# Лёгкие импорты — они не вызывают сетевых запросов
import nltk
from nltk.tokenize import word_tokenize
from nltk.corpus import stopwords
from nltk.stem import WordNetLemmatizer, SnowballStemmer

from src.items import NodeItem, EdgeItem


class UniversalLinkGraphSpider(scrapy.Spider):
    name = "universal_link_graph"
    MAX_TEXT_SNIPPET_LENGTH = 1500
    MAX_KEYWORDS_TO_SAVE = 40

    custom_settings = {
        'DOWNLOAD_DELAY': 1.5,
        'AUTOTHROTTLE_ENABLED': True,
        'AUTOTHROTTLE_START_DELAY': 1.0,
        'AUTOTHROTTLE_MAX_DELAY': 10.0,
        'CONCURRENT_REQUESTS_PER_DOMAIN': 2,
        'ROBOTSTXT_OBEY': True,
        'DOWNLOAD_TIMEOUT': 30,
    }

    CONTENT_SELECTORS = [
        'article', 'main', '[role="main"]', '#main-content',
        '.mw-parser-output', '#mw-content-text',
        '.entry-content', '.post-content', '.article-body', '.post-body',
        '.content', '.main-content', '#content',
        '.postbody', '.post_content', '.message-body', '.topic-body'
    ]

    ALLOWED_QUERY_KEYS = {
        'id', 'p', 'page', 'post', 'article', 'cat', 'category', 'tag', 'topic', 'thread', 'doc', 'view'
    }

    FORBIDDEN_PATH_SUBSTRINGS = (
        '/login', '/logout', '/register', '/signup', '/signin',
        '/admin', '/wp-admin', '/wp-login', '/modcp', '/ucp', '/memberlist',
        '/search', '/find', '/query', '/feed', '/rss', '/sitemap', '/atom',
        '/cart', '/checkout', '/basket', '/api/', '/rest/', '/graphql',
        '/print', '/printthread', '/pdf', '/track', '/analytics', '/pixel',
        '/special:', '/talk:', '/file:', '/template:', '/help:', '/wikipedia:',
        '/about', '/contact', '/privacy', '/terms', '/rules', '/faq', '/cdn-cgi/'
    )

    IGNORED_EXTENSIONS = (
        '.jpg', '.jpeg', '.png', '.gif', '.svg', '.webp', '.bmp', '.ico',
        '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',
        '.zip', '.rar', '.tar', '.gz', '.7z', '.mp3', '.mp4', '.avi', '.mov',
        '.exe', '.msi', '.dmg', '.css', '.js', '.xml', '.json', '.rss'
    )

    # Кастомные стоп-слова (добавляются к NLTK-словарю в _init_nltk)
    CUSTOM_STOP_WORDS = {
        'этот', 'такой', 'свой', 'весь', 'быть', 'мочь', 'тот', 'что', 'как', 'так',
        'this', 'that', 'these', 'those', 'also', 'using', 'make', 'get', 'one', 'two'
    }

    def __init__(self, start_url=None, max_pages=500, max_depth=10, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        # ✅ Инициализация NLTK только при создании экземпляра паука
        self._init_nltk()
        
        if not start_url:
            raise ValueError("start_url is required")
        
        self.start_urls = [self._normalize_url(start_url)]
        self.max_pages = int(max_pages)
        self.max_depth = int(max_depth)
        self.pages_crawled = 0
        self.seen_urls = set()

    def _init_nltk(self):
        """Безопасная инициализация NLTK с обработкой ошибок"""
        # Список ресурсов для скачивания (punkt_tab — новая версия для NLTK 3.9+)
        resources = [
            ('punkt', 'tokenizers/punkt'),
            ('punkt_tab', 'tokenizers/punkt_tab'),
            ('stopwords', 'corpora/stopwords'),
            ('wordnet', 'corpora/wordnet'),
            ('omw-1.4', 'corpora/omw-1.4'),
        ]
        
        for resource_id, resource_path in resources:
            try:
                nltk.data.find(resource_path)
            except LookupError:
                try:
                    self.logger.info(f"Скачиваю NLTK ресурс: {resource_id}")
                    nltk.download(resource_id, quiet=True)
                except Exception as e:
                    self.logger.warning(f"Не удалось скачать {resource_id}: {e}")
        
        # Инициализация инструментов
        try:
            self.lemmatizer_en = WordNetLemmatizer()
        except Exception as e:
            self.logger.warning(f"Не удалось инициализировать WordNetLemmatizer: {e}")
            self.lemmatizer_en = None
        
        try:
            self.stemmer_ru = SnowballStemmer('russian')
        except Exception as e:
            self.logger.warning(f"Не удалось инициализировать SnowballStemmer: {e}")
            self.stemmer_ru = None
        
        # Загрузка стоп-слов
        self.stop_words = set()
        try:
            self.stop_words = set(stopwords.words('english')).union(
                set(stopwords.words('russian'))
            )
        except Exception as e:
            self.logger.warning(f"Не удалось загрузить стоп-слова NLTK: {e}")
        
        self.stop_words.update(self.CUSTOM_STOP_WORDS)

    def _normalize_url(self, url):
        if not url:
            return ""
        url = url.split('#')[0]
        url = unquote(url)
        
        parsed = urlparse(url)
        if parsed.query:
            params = parse_qs(parsed.query)
            filtered_params = {k: v for k, v in params.items() if k.lower() in self.ALLOWED_QUERY_KEYS}
            if filtered_params:
                parsed = parsed._replace(query=urlencode(filtered_params, doseq=True))
                url = urlunparse(parsed)
            else:
                parsed = parsed._replace(query="")
                url = urlunparse(parsed)
        
        if url.endswith('/') and url.count('/') > 2:
            url = url.rstrip('/')
        return url.lower()

    def _extract_title(self, response):
        title = response.css('meta[property="og:title"]::attr(content)').get()
        if title: return title.strip()
        title = response.css('title::text').get()
        if title: return title.strip()
        title = response.css('h1::text').get()
        if title: return title.strip()
        return "Untitled"

    def _extract_last_modified(self, response):
        json_ld_scripts = response.css('script[type="application/ld+json"]::text').getall()
        for script in json_ld_scripts:
            try:
                data = json.loads(script)
                if isinstance(data, dict):
                    for key in ['datePublished', 'dateCreated', 'dateModified']:
                        if key in data:
                            return self._parse_date_string(data[key])
                    if '@graph' in data:
                        for item in data['@graph']:
                            for key in ['datePublished', 'dateCreated', 'dateModified']:
                                if key in item:
                                    return self._parse_date_string(item[key])
            except json.JSONDecodeError:
                continue

        meta_selectors = [
            'meta[property="article:published_time"]::attr(content)',
            'meta[property="article:modified_time"]::attr(content)',
            'meta[name="date"]::attr(content)',
            'meta[itemprop="datePublished"]::attr(content)',
        ]
        for selector in meta_selectors:
            value = response.css(selector).get()
            if value:
                return self._parse_date_string(value)

        last_modified = response.headers.get('Last-Modified')
        if last_modified:
            try:
                dt = datetime.strptime(last_modified.decode('utf-8'), '%a, %d %b %Y %H:%M:%S %Z')
                return dt.isoformat()
            except (ValueError, AttributeError):
                pass
        return None

    def _parse_date_string(self, date_str):
        if not date_str: return None
        formats = [
            '%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%dT%H:%M:%SZ', '%Y-%m-%dT%H:%M:%S',
            '%Y-%m-%d %H:%M:%S', '%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d.%m.%Y',
            '%d %B %Y, %H:%M', '%d %B %Y'
        ]
        for fmt in formats:
            try:
                return datetime.strptime(date_str.strip(), fmt).isoformat()
            except ValueError:
                continue
        return date_str.strip()

    def _extract_text_and_keywords(self, response):
        container = None
        for selector in self.CONTENT_SELECTORS:
            nodes = response.css(selector)
            if nodes:
                best = max(nodes, key=lambda n: len("".join(n.xpath('.//text()').getall())))
                if best:
                    container = best
                    break

        if container is None:
            texts = response.xpath('//body//text()').getall()
        else:
            texts = container.xpath('.//text()[not(ancestor::script) and not(ancestor::style) and not(ancestor::noscript)]').getall()

        raw_text = " ".join(texts)
        clean_text = re.sub(r'\s+', ' ', raw_text).strip()
        
        # убираем сноски [1], [a], [i] и тд
        clean_text = re.sub(r'\[\s*[a-zA-Z0-9]+\s*\]', '', clean_text)
        
        # убираем навигационный трэш
        clean_text = re.sub(r'^(Перейти к содержанию|Jump to content|Skip to content|Главное меню|Main menu|Navigation|Навигация)\s*', '', clean_text, flags=re.IGNORECASE)

        snippet = clean_text[:self.MAX_TEXT_SNIPPET_LENGTH]

        # токенизируем текст
        tokens = word_tokenize(clean_text.lower())
        
        processed_keywords = []
        for token in tokens:
            if not re.match(r'^[a-zа-яё]+(-[a-zа-яё]+)*$', token):
                continue
            
            if len(token) <= 2:
                continue
                
            if token in self.stop_words:
                continue
            
            # Лемматизация/стемминг с fallback на исходное слово
            if re.search(r'[а-яё]', token):
                if self.stemmer_ru:
                    processed_keywords.append(self.stemmer_ru.stem(token))
                else:
                    processed_keywords.append(token)
            else:
                if self.lemmatizer_en:
                    processed_keywords.append(self.lemmatizer_en.lemmatize(token))
                else:
                    processed_keywords.append(token)

        keyword_counts = Counter(processed_keywords).most_common(self.MAX_KEYWORDS_TO_SAVE)
        keyword_dict = {word: count for word, count in keyword_counts}

        return snippet, keyword_dict

    def parse(self, response):
        if self.pages_crawled >= self.max_pages:
            self.crawler.engine.close_spider(self, reason="page_limit_reached")
            return

        self.pages_crawled += 1
        current_depth = response.meta.get("depth", 0)
        current_url = self._normalize_url(response.url)
        
        if current_url in self.seen_urls:
            return
        self.seen_urls.add(current_url)

        title = self._extract_title(response)
        text_snippet, keyword_dict = self._extract_text_and_keywords(response)
        last_modified = self._extract_last_modified(response)

        yield NodeItem(
            url=current_url,
            domain=urlparse(current_url).netloc,
            title=title,
            text_snippet=text_snippet,
            last_modified=last_modified,
            keyword_frequencies=keyword_dict,
            depth=current_depth
        )

        for href in response.css("a::attr(href)").getall():
            if not href or href.lower().startswith(('javascript:', 'mailto:', 'tel:', 'ftp:', 'data:')):
                continue

            absolute_url = response.urljoin(href)
            normalized_url = self._normalize_url(absolute_url)

            if not normalized_url or normalized_url in self.seen_urls:
                continue

            if not self._is_valid_content_url(normalized_url):
                continue

            yield EdgeItem(source_url=current_url, target_url=normalized_url)

            if self._should_follow(current_depth):
                yield scrapy.Request(
                    normalized_url,
                    callback=self.parse,
                    meta={"depth": current_depth + 1},
                    errback=self.errback_ignore
                )

    def _is_valid_content_url(self, url):
        parsed = urlparse(url)
        if any(parsed.path.lower().endswith(ext) for ext in self.IGNORED_EXTENSIONS):
            return False
        if any(sub in parsed.path.lower() for sub in self.FORBIDDEN_PATH_SUBSTRINGS):
            return False
        return True

    def _should_follow(self, current_depth):
        return current_depth < self.max_depth and self.pages_crawled < self.max_pages

    def errback_ignore(self, failure):
        self.logger.debug(f"Ignored error: {failure.request.url} - {failure.value}")