import json
import logging
import psycopg2
import psycopg2.errors
from psycopg2.extras import Json
from urllib.parse import urlparse


class PostgresGraphPipeline:
    def __init__(self, db_params, batch_size=500):
        self.db_params = db_params
        self.batch_size = batch_size
        self.items_since_commit = 0
        self.conn = None
        self.cur = None
        self.url_to_id = {}
        self.domain_cache = {}
        self.logger = logging.getLogger(self.__class__.__name__)

    @classmethod
    def from_crawler(cls, crawler):
        return cls(
            db_params={
                "host": crawler.settings.get("PG_HOST", "localhost"),
                "dbname": crawler.settings.get("PG_DBNAME"),
                "user": crawler.settings.get("PG_USER"),
                "password": crawler.settings.get("PG_PASSWORD"),
                "port": crawler.settings.get("PG_PORT", 5432),
            },
            batch_size=crawler.settings.getint("PG_BATCH_SIZE", 500),
        )

    def open_spider(self):
        self.conn = psycopg2.connect(**self.db_params)
        self.conn.autocommit = False
        self.cur = self.conn.cursor()
        self.logger.info("Пайплайн подключён к БД")

    def close_spider(self):
        try:
            if self.items_since_commit > 0:
                self.conn.commit()
        except Exception as e:
            self.logger.error(f"Ошибка финального коммита: {e}")
            try:
                self.conn.rollback()
            except:
                pass
        finally:
            if self.cur:
                self.cur.close()
            if self.conn:
                self.conn.close()
            self.logger.info("Пайплайн отключён от БД")

    def _rollback_and_reset(self):
        try:
            self.conn.rollback()
        except Exception:
            pass
        self.url_to_id.clear()
        self.domain_cache.clear()
        self.items_since_commit = 0

    def _get_or_create_domain(self, domain_name):
        if not domain_name:
            return None
        if domain_name in self.domain_cache:
            return self.domain_cache[domain_name]

        self.cur.execute(
            """INSERT INTO domains (name) 
               VALUES (%s) 
               ON CONFLICT (name) DO NOTHING 
               RETURNING id""",
            (domain_name,)
        )
        result = self.cur.fetchone()
        if result:
            domain_id = result[0]
        else:
            self.cur.execute("SELECT id FROM domains WHERE name = %s", (domain_name,))
            row = self.cur.fetchone()
            if not row:
                return None
            domain_id = row[0]

        self.domain_cache[domain_name] = domain_id
        return domain_id

    def _get_or_create_node(self, url, domain=None, title=None, text_snippet=None,
                            last_modified=None, keyword_frequencies=None,
                            depth=0, status='pending'):
        if (url in self.url_to_id
                and title is None
                and text_snippet is None
                and last_modified is None
                and keyword_frequencies is None):
            return self.url_to_id[url]

        if not domain:
            domain = urlparse(url).netloc

        domain_id = self._get_or_create_domain(domain)
        keywords_json = Json(keyword_frequencies) if keyword_frequencies else None

        self.cur.execute(
            """INSERT INTO nodes (url, domain_id, title, text_snippet, last_modified,
                                keyword_frequencies, depth, status)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (url) DO UPDATE SET
                   domain_id = COALESCE(EXCLUDED.domain_id, nodes.domain_id),
                   title = COALESCE(EXCLUDED.title, nodes.title),
                   text_snippet = COALESCE(EXCLUDED.text_snippet, nodes.text_snippet),
                   last_modified = COALESCE(EXCLUDED.last_modified, nodes.last_modified),
                   keyword_frequencies = COALESCE(EXCLUDED.keyword_frequencies, nodes.keyword_frequencies),
                   depth = LEAST(nodes.depth, EXCLUDED.depth),
                   status = EXCLUDED.status,
                   updated_at = NOW()
               RETURNING id""",
            (url, domain_id, title, text_snippet, last_modified,
             keywords_json, depth, status),
        )
        node_id = self.cur.fetchone()[0]
        self.url_to_id[url] = node_id
        return node_id

    def process_item(self, item):
        try:
            item_type = item.__class__.__name__

            if item_type == "NodeItem":
                self._get_or_create_node(
                    url=item["url"],
                    domain=item.get("domain"),
                    title=item.get("title"),
                    text_snippet=item.get("text_snippet"),
                    last_modified=item.get("last_modified"),
                    keyword_frequencies=item.get("keyword_frequencies"),
                    depth=item.get("depth", 0),
                    status=item.get("status", "crawled"),
                )
                self.items_since_commit += 1

            elif item_type == "EdgeItem":
                source_id = self._get_or_create_node(item["source_url"])
                target_id = self._get_or_create_node(
                    item["target_url"],
                    status="pending"
                )
                if source_id and target_id:
                    self.cur.execute(
                        """INSERT INTO edges (source_id, target_id)
                           VALUES (%s, %s) ON CONFLICT (source_id, target_id) DO NOTHING""",
                        (source_id, target_id),
                    )
                self.items_since_commit += 1

            if self.items_since_commit >= self.batch_size:
                self.conn.commit()
                self.items_since_commit = 0

        except psycopg2.errors.InFailedSqlTransaction:
            self.logger.warning("⚠️ InFailedSqlTransaction — ROLLBACK и очистка кэшей")
            self._rollback_and_reset()

        except psycopg2.errors.UniqueViolation:
            self.logger.debug(f"Дубликат: {item.get('url', item.get('source_url', 'unknown'))}")
            try:
                self.conn.rollback()
            except:
                pass
            self.items_since_commit = 0

        except Exception as e:
            self.logger.error(f"❌ Ошибка в пайплайне: {e}")
            try:
                self.conn.rollback()
            except:
                pass
            self.items_since_commit = 0

        return item