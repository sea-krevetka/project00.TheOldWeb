import logging
import psycopg2
import networkx as nx
import re
from collections import defaultdict
from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse, Response
from pathlib import Path
from datetime import datetime
from src.search_engine import HybridSearchEngine

logger = logging.getLogger(__name__)

app = FastAPI()

DB_PARAMS = {
    "host": "localhost",
    "dbname": "wiki_parserBETA",
    "user": "wiki_user",
    "password": "ultrapwd",
    "port": 5432,
}

search_engine = HybridSearchEngine(DB_PARAMS)

PALETTE = [
    "#e6194b", "#3cb44b", "#ffe119", "#4363d8", "#f58231",
    "#911eb4", "#46f0f0", "#f032e6", "#bcf60c", "#fabebe",
    "#008080", "#e6beff", "#9a6324", "#fffac8", "#800000",
    "#aaffc3", "#808000", "#ffd8b1", "#000075", "#808080",
    "#f6768e", "#7c1f6e", "#d3f30d", "#ed0000", "#008080",
]

_community_cache = {}
_active_method = "louvain"
_cluster_color_map = {}
_date_range = None


def get_cluster_color(comm_idx: int) -> str:
    if comm_idx < 0:
        return "#888888"
    if comm_idx not in _cluster_color_map:
        _cluster_color_map[comm_idx] = PALETTE[comm_idx % len(PALETTE)]
    return _cluster_color_map[comm_idx]


def get_age_color(last_modified) -> str:
    if not last_modified or not _date_range:
        return "#888888"
    min_date, max_date = _date_range
    if min_date == max_date:
        return "#ffe119"
    try:
        if isinstance(last_modified, str):
            dt = datetime.fromisoformat(last_modified.replace('Z', '+00:00'))
        else:
            dt = last_modified
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=min_date.tzinfo)
        total_seconds = (max_date - min_date).total_seconds()
        if total_seconds == 0:
            return "#ffe119"
        age_factor = (dt - min_date).total_seconds() / total_seconds
        age_factor = max(0, min(1, age_factor))
        r = int(255 + (60 - 255) * age_factor)
        g = int(225 + (180 - 225) * age_factor)
        b = int(25 + (75 - 25) * age_factor)
        return f"#{r:02x}{g:02x}{b:02x}"
    except Exception:
        return "#888888"


def load_date_range():
    global _date_range
    conn = psycopg2.connect(**DB_PARAMS)
    cur = conn.cursor()
    cur.execute("SELECT MIN(last_modified), MAX(last_modified) FROM nodes WHERE last_modified IS NOT NULL")
    row = cur.fetchone()
    cur.close()
    conn.close()
    if row and row[0] and row[1]:
        _date_range = (row[0], row[1])
    else:
        _date_range = None


def load_full_graph() -> nx.DiGraph:
    conn = psycopg2.connect(**DB_PARAMS)
    cur = conn.cursor()
    cur.execute("SELECT source_id, target_id FROM edges")
    rows = cur.fetchall()
    cur.close()
    conn.close()
    G = nx.DiGraph()
    G.add_edges_from(rows)
    return G


def _similarity_graph(G: nx.DiGraph, use_predecessors: bool, hub_cutoff: int = 300) -> nx.Graph:
    pair_count = defaultdict(int)
    adj = G.predecessors if use_predecessors else G.successors
    for center in G.nodes():
        nbrs = list(adj(center))
        if len(nbrs) > hub_cutoff:
            continue
        for i in range(len(nbrs)):
            a = nbrs[i]
            for j in range(i + 1, len(nbrs)):
                b = nbrs[j]
                if a > b:
                    a, b = b, a
                pair_count[(a, b)] += 1
    H = nx.Graph()
    for (a, b), w in pair_count.items():
        H.add_edge(a, b, weight=w)
    return H


def _tokenize(text: str) -> set:
    if not text:
        return set()
    return set(re.findall(r'\w+', text.lower()))


def _jaccard_similarity(set1: set, set2: set) -> float:
    if not set1 or not set2:
        return 0.0
    return len(set1 & set2) / len(set1 | set2) if (set1 | set2) else 0.0


def compute_communities(method: str) -> dict:
    if method in _community_cache:
        return _community_cache[method]

    G = load_full_graph()
    U = G.to_undirected()

    if method == "louvain":
        comms = nx.community.louvain_communities(U, resolution=1.0, seed=42)
    elif method == "label":
        comms = list(nx.community.label_propagation_communities(U))
    elif method == "cocitation":
        sim = _similarity_graph(G, use_predecessors=False)
        comms = nx.community.louvain_communities(sim, weight="weight", seed=42)
    elif method == "bibcoupling":
        sim = _similarity_graph(G, use_predecessors=True)
        comms = nx.community.louvain_communities(sim, weight="weight", seed=42)
    elif method == "site":
        conn = psycopg2.connect(**DB_PARAMS)
        cur = conn.cursor()
        cur.execute("SELECT n.id, d.name FROM nodes n LEFT JOIN domains d ON n.domain_id = d.id")
        domain_to_nodes = defaultdict(set)
        for nid, dname in cur.fetchall():
            domain_to_nodes[dname or "unknown"].add(nid)
        cur.close()
        conn.close()
        comms = list(domain_to_nodes.values())
    elif method == "title":
        conn = psycopg2.connect(**DB_PARAMS)
        cur = conn.cursor()
        cur.execute("SELECT id, title FROM nodes WHERE title IS NOT NULL")
        rows = cur.fetchall()
        cur.close()
        conn.close()
        if not rows:
            comms = []
        else:
            ids = [r[0] for r in rows]
            titles = [_tokenize(r[1]) for r in rows]
            H = nx.Graph()
            threshold = 0.3
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    sim = _jaccard_similarity(titles[i], titles[j])
                    if sim > threshold:
                        H.add_edge(ids[i], ids[j], weight=sim)
            comms = list(nx.community.louvain_communities(H, weight="weight", seed=42))
    else:
        raise ValueError(f"Неизвестный метод: {method}")

    mapping = {}
    for idx, cset in enumerate(comms):
        for nid in cset:
            mapping[nid] = idx

    _community_cache[method] = mapping
    return mapping


def set_active_method(method: str) -> dict:
    global _active_method
    _active_method = method
    _cluster_color_map.clear()
    return compute_communities(method)


@app.get("/", response_class=HTMLResponse)
def serve_index():
    html_path = Path(__file__).parent / "index.html"
    return html_path.read_text(encoding="utf-8")


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.get("/api/clusters")
def clusters(method: str = Query(_active_method)):
    mapping = set_active_method(method)
    return {"method": method, "communities": len(set(mapping.values()))}


@app.get("/api/graph")
def get_graph_chunk(offset: int = 0, limit: int = 1000, method: str = Query(_active_method)):
    if offset == 0:
        if method != _active_method:
            set_active_method(method)
        _cluster_color_map.clear()
        load_date_range()

    communities = _community_cache.get(_active_method)
    if communities is None:
        communities = compute_communities(_active_method)

    conn = psycopg2.connect(**DB_PARAMS)
    cur = conn.cursor()

    cur.execute(
        "SELECT source_id, target_id FROM edges ORDER BY source_id, target_id LIMIT %s OFFSET %s",
        (limit, offset),
    )
    edges_rows = cur.fetchall()

    if not edges_rows:
        cur.close()
        conn.close()
        return {"elements": [], "has_more": False}

    node_ids = set()
    for src, tgt in edges_rows:
        node_ids.add(src)
        node_ids.add(tgt)

    nodes_data = []
    node_colors = {}

    cur.execute("""
        SELECT n.id, n.url, d.name AS domain_name, n.title, n.text_snippet, n.last_modified, n.keyword_frequencies
        FROM nodes n
        LEFT JOIN domains d ON n.domain_id = d.id
        WHERE n.id = ANY(%s)
    """, (list(node_ids),))

    for node_id, url, domain_name, title, text_snippet, last_modified, keyword_frequencies in cur.fetchall():
        comm = communities.get(node_id, -1)
        color = get_cluster_color(comm)
        node_colors[node_id] = color

        date_str = None
        if last_modified:
            if isinstance(last_modified, datetime):
                date_str = last_modified.strftime("%Y-%m-%d %H:%M")
            else:
                date_str = str(last_modified)[:16]

        label = url.rstrip("/").split("/")[-1] or domain_name or "unknown"

        nodes_data.append({
            "data": {
                "id": str(node_id),
                "label": label[:25],
                "full_url": url,
                "site": domain_name or "unknown",
                "title": title,
                "community": comm,
                "color": color,
                "text_snippet": text_snippet,
                "last_modified": date_str,
                "age_color": get_age_color(last_modified),
                "keyword_frequencies": keyword_frequencies or {},
            }
        })

    edges_data = []
    for src, tgt in edges_rows:
        edges_data.append({
            "data": {
                "id": f"{src}_{tgt}",
                "source": str(src),
                "target": str(tgt),
                "color": node_colors.get(src, "#888888"),
            }
        })

    cur.close()
    conn.close()

    return {
        "elements": nodes_data + edges_data,
        "has_more": len(edges_rows) == limit,
    }


@app.get("/api/search")
def search(
    q: str = Query(..., description="Поисковый запрос"),
    link_weight: float = Query(1.0, description="Вес входящих ссылок"),
    age_weight: float = Query(0.5, description="Вес возраста"),
    priority_domains: str = Query("", description="Приоритетные домены через запятую"),
    banned_domains: str = Query("", description="Запрещённые домены через запятую"),
    date_from: str = Query("", description="Дата от (YYYY-MM-DD)"),
    date_to: str = Query("", description="Дата до (YYYY-MM-DD)"),
    negative_keywords: str = Query("", description="Запрещённые слова через запятую"),
    limit: int = Query(30, description="Макс. релевантных узлов"),
):
    options = {
        'link_weight': link_weight,
        'age_weight': age_weight,
        'priority_domains': [d.strip() for d in priority_domains.split(',') if d.strip()] if priority_domains else [],
        'banned_domains': [d.strip() for d in banned_domains.split(',') if d.strip()] if banned_domains else [],
        'date_from': date_from if date_from else None,
        'date_to': date_to if date_to else None,
        'negative_keywords': [w.strip() for w in negative_keywords.split(',') if w.strip()] if negative_keywords else [],
        'limit': limit,
    }
    try:
        result = search_engine.search(query=q, options=options)
        if not result:
            return {"error": "Ничего не найдено", "results_count": 0}

        load_date_range()
        communities = _community_cache.get(_active_method, {})
        for node in result['relevant_nodes']:
            node['age_color'] = get_age_color(node['last_modified'])
            comm = communities.get(node['id'], -1)
            node['color'] = get_cluster_color(comm)
            node['community'] = comm
        return result
    except Exception as e:
        logger.error(f"Ошибка поиска: {e}")
        return {"error": str(e), "results_count": 0}