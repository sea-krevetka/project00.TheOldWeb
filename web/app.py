import psycopg2
import networkx as nx
from collections import defaultdict
from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse, FileResponse, Response
from pathlib import Path

app = FastAPI()

DB_PARAMS = {
    "host": "localhost",
    "dbname": "wiki_parserBETA",
    "user": "wiki_user",
    "password": "ultrapwd",
    "port": 5432,
}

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


def get_cluster_color(comm_idx: int) -> str:
    if comm_idx < 0:
        return "#888888"
    if comm_idx not in _cluster_color_map:
        _cluster_color_map[comm_idx] = PALETTE[comm_idx % len(PALETTE)]
    return _cluster_color_map[comm_idx]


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
        cur.execute("SELECT id, site FROM nodes")
        site_to_idx = {}
        comms_sets = []
        for nid, site in cur.fetchall():
            idx = site_to_idx.setdefault(site or "unknown", len(site_to_idx))
            while len(comms_sets) <= idx:
                comms_sets.append(set())
            comms_sets[idx].add(nid)
        cur.close()
        conn.close()
        comms = comms_sets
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
    cur.execute("SELECT id, url, site FROM nodes WHERE id = ANY(%s)", (list(node_ids),))
    for node_id, url, site in cur.fetchall():
        comm = communities.get(node_id, -1)
        color = get_cluster_color(comm)
        node_colors[node_id] = color
        label = url.rstrip("/").split("/")[-1] or site
        nodes_data.append({
            "data": {
                "id": str(node_id),
                "label": label[:25],
                "full_url": url,
                "site": site,
                "community": comm,
                "color": color,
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