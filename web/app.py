import psycopg2
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pathlib import Path
from fastapi.responses import HTMLResponse, FileResponse, Response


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
    "#aaffc3", "#808000", "#ffd8b1", "#000075", "#808080"
]

site_color_map = {}

def get_site_color(site: str) -> str:
    if site not in site_color_map:
        color_index = len(site_color_map) % len(PALETTE)
        site_color_map[site] = PALETTE[color_index]
    return site_color_map[site]

@app.get("/", response_class=HTMLResponse)
def serve_index():
    html_path = Path(__file__).parent / "index.html"
    return html_path.read_text(encoding="utf-8")

@app.get("/cytoscape.min.js")
def serve_cytoscape():
    js_path = Path(__file__).parent / "cytoscape.min.js"
    return FileResponse(js_path, media_type="application/javascript")

@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.get("/api/graph")
def get_graph_chunk(offset: int = 0, limit: int = 1000):
    if offset == 0:
        site_color_map.clear()

    conn = psycopg2.connect(**DB_PARAMS)
    cur = conn.cursor()

    cur.execute(
        "SELECT source_id, target_id FROM edges ORDER BY source_id, target_id LIMIT %s OFFSET %s",
        (limit, offset)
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

    cur.execute(
        "SELECT id, url, site FROM nodes WHERE id = ANY(%s)",
        (list(node_ids),),
    )
    for node_id, url, site in cur.fetchall():
        color = get_site_color(site)
        node_colors[node_id] = color
        label = url.rstrip("/").split("/")[-1] or site
        nodes_data.append({
            "data": {
                "id": str(node_id),
                "label": label[:25],
                "full_url": url,
                "site": site,
                "color": color,
            }
        })

    edges_data = []
    for src, tgt in edges_rows:
        source_color = node_colors.get(src, "#888888")
        edges_data.append({
            "data": {
                "id": f"{src}_{tgt}",
                "source": str(src),
                "target": str(tgt),
                "color": source_color,
            }
        })

    cur.close()
    conn.close()

    return {
        "elements": nodes_data + edges_data,
        "has_more": len(edges_rows) == limit
    }
