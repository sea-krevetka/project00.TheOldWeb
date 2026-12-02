import psycopg2
from urllib.parse import urlparse

class PostgresGraphPipeline:
    def __init__(self, db_params, batch_size=500):
        self.db_params = db_params
        self.batch_size = batch_size
        self.items_since_commit = 0
        self.conn = None
        self.cur = None
        self.url_to_id = {}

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

    def open_spider(self, spider):
        self.conn = psycopg2.connect(**self.db_params)
        self.cur = self.conn.cursor()

    def close_spider(self, spider):
        if self.conn:
            self.conn.commit()
        if self.cur:
            self.cur.close()
        if self.conn:
            self.conn.close()

    def _get_or_create_node(self, url, site=None, title=None, text_snippet=None, last_modified=None):
        # Кэш используем ТОЛЬКО когда у нас нет полезных данных для обновления
        if url in self.url_to_id and title is None and text_snippet is None and last_modified is None:
            return self.url_to_id[url]

        if not site:
            site = urlparse(url).netloc

        self.cur.execute(
            """INSERT INTO nodes (url, site, title, text_snippet, last_modified)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (url) DO UPDATE SET
                   site = EXCLUDED.site,
                   title = COALESCE(EXCLUDED.title, nodes.title),
                   text_snippet = COALESCE(EXCLUDED.text_snippet, nodes.text_snippet),
                   last_modified = COALESCE(EXCLUDED.last_modified, nodes.last_modified)
               RETURNING id""",
            (url, site, title, text_snippet, last_modified),
        )
        node_id = self.cur.fetchone()[0]
        self.url_to_id[url] = node_id
        return node_id

    def process_item(self, item, spider):
        item_type = item.__class__.__name__
        if item_type == "NodeItem":
            self._get_or_create_node(
                item["url"],
                item.get("site"),
                item.get("title"),
                item.get("text_snippet"),
                item.get("last_modified"),
            )
            self.items_since_commit += 1
        elif item_type == "EdgeItem":
            source_id = self._get_or_create_node(item["source_url"])
            target_id = self._get_or_create_node(item["target_url"])
            self.cur.execute(
                """INSERT INTO edges (source_id, target_id)
                   VALUES (%s, %s) ON CONFLICT DO NOTHING""",
                (source_id, target_id),
            )
            self.items_since_commit += 1

        if self.items_since_commit >= self.batch_size:
            self.conn.commit()
            self.items_since_commit = 0

        return item