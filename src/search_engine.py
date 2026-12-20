import psycopg2
from psycopg2 import sql
from collections import deque
import nltk
from nltk.stem import WordNetLemmatizer, SnowballStemmer
from nltk.corpus import stopwords
import re
import logging

logger = logging.getLogger(__name__)


class HybridSearchEngine:
    def __init__(self, db_params):
        self.db_params = db_params
        self.conn = None
        self.cur = None
        self._init_nltk()

    def _init_nltk(self):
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
                    nltk.download(resource_id, quiet=True)
                except Exception as e:
                    logger.warning(f"Не удалось скачать {resource_id}: {e}")

        try:
            self.lemmatizer_en = WordNetLemmatizer()
        except Exception:
            self.lemmatizer_en = None

        try:
            self.stemmer_ru = SnowballStemmer('russian')
        except Exception:
            self.stemmer_ru = None

        self.stop_words = set()
        try:
            self.stop_words = set(stopwords.words('english')).union(
                set(stopwords.words('russian'))
            )
        except Exception:
            pass

        custom_stop_words = {
            'этот', 'такой', 'свой', 'весь', 'быть', 'мочь', 'тот', 'что', 'как', 'так',
            'this', 'that', 'these', 'those', 'also', 'using', 'make', 'get', 'one', 'two'
        }
        self.stop_words.update(custom_stop_words)

    def _normalize_word(self, word: str) -> str:
        word = word.lower().strip()
        if not re.match(r'^[a-zа-яё]+(-[a-zа-яё]+)*$', word):
            return ''
        if len(word) <= 2:
            return ''
        if word in self.stop_words:
            return ''
        if re.search(r'[а-яё]', word):
            return self.stemmer_ru.stem(word) if self.stemmer_ru else word
        else:
            return self.lemmatizer_en.lemmatize(word) if self.lemmatizer_en else word

    def connect(self):
        self.conn = psycopg2.connect(**self.db_params)
        self.cur = self.conn.cursor()

    def close(self):
        if self.cur:
            self.cur.close()
        if self.conn:
            self.conn.close()

    def search(self, query: str, options: dict = None):
        options = options or {}
        link_weight = float(options.get('link_weight', 1.0))
        age_weight = float(options.get('age_weight', 0.5))
        priority_domains = [d.lower() for d in options.get('priority_domains', []) if d]
        banned_domains = [d.lower() for d in options.get('banned_domains', []) if d]
        date_from = options.get('date_from')
        date_to = options.get('date_to')
        negative_keywords_raw = options.get('negative_keywords', [])
        limit = int(options.get('limit', 30))

        self.connect()

        query_words = [self._normalize_word(w) for w in query.strip().split()]
        query_words = list(set([w for w in query_words if w]))
        if not query_words:
            self.close()
            return None

        negative_words = [self._normalize_word(w) for w in negative_keywords_raw]
        negative_words = [w for w in negative_words if w]

        conditions = [
            sql.SQL("n.status = 'crawled'"),
            sql.SQL("n.keyword_frequencies ?| {}").format(sql.Literal(query_words)),
        ]

        if banned_domains:
            conditions.append(sql.SQL("d.name NOT IN {}").format(sql.Literal(tuple(banned_domains))))

        if date_from:
            conditions.append(sql.SQL("n.last_modified >= {}").format(sql.Literal(date_from)))
        if date_to:
            conditions.append(sql.SQL("n.last_modified <= {}").format(sql.Literal(date_to)))

        if negative_words:
            for nw in negative_words:
                conditions.append(
                    sql.SQL("COALESCE((n.keyword_frequencies->>{})::int, 0) = 0").format(sql.Literal(nw))
                )

        where_clause = sql.SQL(" AND ").join(conditions)

        sum_freq_exprs = []
        for kw in query_words:
            sum_freq_exprs.append(
                sql.SQL("COALESCE((n.keyword_frequencies->>{})::int, 0)").format(sql.Literal(kw))
            )
        sum_freq_sql = sql.SQL(" + ").join(sum_freq_exprs) if sum_freq_exprs else sql.SQL("0")

        l2_norm_sql = sql.SQL("""
            CASE 
                WHEN (SELECT SUM((v::int)^2) FROM jsonb_each_text(n.keyword_frequencies) AS t(k, v)) > 0
                THEN sqrt((SELECT SUM((v::int)^2) FROM jsonb_each_text(n.keyword_frequencies) AS t(k, v)))
                ELSE 1
            END
        """)

        text_score_sql = sql.SQL("({sum_freq})::float / ({l2_norm})").format(
            sum_freq=sum_freq_sql,
            l2_norm=l2_norm_sql
        )

        query_sql = sql.SQL("""
            WITH 
            Stats AS (
                SELECT MIN(last_modified) AS min_date, MAX(last_modified) AS max_date
                FROM nodes WHERE status = 'crawled' AND last_modified IS NOT NULL
            ),
            MaxInDegree AS (
                SELECT MAX(log_in_deg) AS max_log_in_deg
                FROM (SELECT LOG(1 + COUNT(*)) AS log_in_deg FROM edges GROUP BY target_id) sub
            ),
            ScoredNodes AS (
                SELECT 
                    n.id, n.url, n.title, n.domain_id, n.last_modified,
                    n.text_snippet, n.keyword_frequencies,
                    d.name AS domain_name,
                    (SELECT COUNT(*) FROM edges e WHERE e.target_id = n.id) AS in_degree,
                    ({text_score}) AS text_score_raw,
                    s.min_date, s.max_date, m.max_log_in_deg
                FROM nodes n
                LEFT JOIN domains d ON n.domain_id = d.id
                CROSS JOIN Stats s
                CROSS JOIN MaxInDegree m
                WHERE {where}
            )
            SELECT 
                id, url, title, domain_id, last_modified, text_snippet,
                domain_name, text_score_raw, in_degree,
                text_score_raw AS text_score,
                CASE WHEN max_log_in_deg > 0 THEN LOG(1 + in_degree)::float / max_log_in_deg::float ELSE 0 END AS link_score,
                CASE WHEN max_date > min_date AND last_modified IS NOT NULL
                     THEN EXTRACT(EPOCH FROM (last_modified - min_date))::float / EXTRACT(EPOCH FROM (max_date - min_date))::float
                     ELSE 0.5 END AS age_score,
                (text_score_raw 
                 + {link_weight} * CASE WHEN max_log_in_deg > 0 THEN LOG(1 + in_degree)::float / max_log_in_deg::float ELSE 0 END
                 + {age_weight} * CASE WHEN max_date > min_date AND last_modified IS NOT NULL
                     THEN EXTRACT(EPOCH FROM (last_modified - min_date))::float / EXTRACT(EPOCH FROM (max_date - min_date))::float
                     ELSE 0.5 END
                ) AS final_score
            FROM ScoredNodes
            ORDER BY final_score DESC
            LIMIT {limit}
        """).format(
            text_score=text_score_sql,
            where=where_clause,
            link_weight=sql.Literal(link_weight),
            age_weight=sql.Literal(age_weight),
            limit=sql.Literal(limit),
        )

        self.cur.execute(query_sql)
        rows = self.cur.fetchall()
        if not rows:
            self.close()
            return None

        relevant_nodes = []
        for row in rows:
            node = {
                'id': row[0],
                'url': row[1],
                'title': row[2],
                'domain_id': row[3],
                'last_modified': row[4].isoformat() if row[4] else None,
                'text_snippet': row[5],
                'domain_name': row[6] or 'unknown',
                'text_score': round(float(row[7]), 4),
                'in_degree': row[8],
                'link_score': round(float(row[9]), 4),
                'age_score': round(float(row[10]), 4),
                'final_score': round(float(row[11]), 4),
            }
            if node['domain_name'].lower() in priority_domains:
                node['final_score'] *= 1.5
                node['priority_boost'] = True
            else:
                node['priority_boost'] = False
            relevant_nodes.append(node)

        relevant_nodes.sort(key=lambda x: x['final_score'], reverse=True)

        # Находим кратчайшие пути между релевантными узлами
        relevant_ids = [n['id'] for n in relevant_nodes]
        self.cur.execute("""
            SELECT source_id, target_id FROM edges
            WHERE source_id = ANY(%s) OR target_id = ANY(%s)
        """, (relevant_ids, relevant_ids))
        all_edges = self.cur.fetchall()

        # Строим граф (ненаправленный)
        graph = {}
        for s, t in all_edges:
            graph.setdefault(s, set()).add(t)
            graph.setdefault(t, set()).add(s)

        # BFS от каждого релевантного узла до всех остальных
        path_edge_set = set()
        for start_id in relevant_ids:
            paths = self._bfs_paths(graph, start_id, relevant_ids)
            for target_id, path in paths.items():
                if target_id != start_id:
                    for i in range(len(path) - 1):
                        edge_key = tuple(sorted([path[i], path[i+1]]))
                        path_edge_set.add(edge_key)

        # Разделяем рёбра на path (кратчайшие пути) и context (остальные между релевантными)
        path_edges = []
        context_edges = []
        for s, t in all_edges:
            edge_key = tuple(sorted([s, t]))
            edge_data = {'source': s, 'target': t}
            if edge_key in path_edge_set:
                path_edges.append(edge_data)
            else:
                if s in relevant_ids and t in relevant_ids:
                    context_edges.append(edge_data)

        self.close()
        return {
            'query': query,
            'relevant_nodes': relevant_nodes,
            'path_edges': path_edges,
            'context_edges': context_edges,
            'stats': {
                'total_relevant': len(relevant_nodes),
                'path_edges_count': len(path_edges),
                'context_edges_count': len(context_edges),
            }
        }

    def _bfs_paths(self, graph, start, targets):
        target_set = set(targets)
        visited = {start: [start]}
        queue = deque([start])
        paths = {start: [start]}
        while queue:
            node = queue.popleft()
            if len(paths) == len(target_set):
                break
            for neighbor in graph.get(node, []):
                if neighbor not in visited:
                    visited[neighbor] = visited[node] + [neighbor]
                    queue.append(neighbor)
                    if neighbor in target_set:
                        paths[neighbor] = visited[neighbor]
        return paths