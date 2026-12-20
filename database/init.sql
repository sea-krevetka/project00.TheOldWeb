CREATE TABLE IF NOT EXISTS domains (
    id SERIAL PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS nodes (
    id SERIAL PRIMARY KEY,
    url TEXT UNIQUE NOT NULL,
    domain_id INTEGER REFERENCES domains(id) ON DELETE CASCADE,
    title TEXT,
    text_snippet TEXT,
    last_modified TIMESTAMP WITH TIME ZONE,
    keyword_frequencies JSONB,
    depth INTEGER DEFAULT 0,
    status VARCHAR(20) DEFAULT 'pending',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS edges (
    source_id INTEGER REFERENCES nodes(id) ON DELETE CASCADE,
    target_id INTEGER REFERENCES nodes(id) ON DELETE CASCADE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    PRIMARY KEY (source_id, target_id)
);

CREATE INDEX IF NOT EXISTS idx_nodes_domain_id ON nodes(domain_id);
CREATE INDEX IF NOT EXISTS idx_nodes_status ON nodes(status);
CREATE INDEX IF NOT EXISTS idx_nodes_last_modified ON nodes(last_modified);
CREATE INDEX IF NOT EXISTS idx_nodes_depth ON nodes(depth);

CREATE INDEX IF NOT EXISTS idx_nodes_keywords ON nodes USING GIN (keyword_frequencies);

CREATE INDEX IF NOT EXISTS idx_nodes_fulltext ON nodes 
USING GIN (to_tsvector('english', COALESCE(title, '') || ' ' || COALESCE(text_snippet, '')));

CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(source_id);
CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(target_id);