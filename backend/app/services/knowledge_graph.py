import uuid
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge_graph import GraphEdge, GraphNode


async def get_full_graph(
    db: AsyncSession,
    node_types: Optional[list[str]] = None,
    limit: int = 500,
) -> dict:
    """Return all nodes and edges for graph visualization."""
    node_query = select(GraphNode)
    if node_types:
        node_query = node_query.where(GraphNode.node_type.in_(node_types))
    node_query = node_query.limit(limit)
    nodes_result = await db.execute(node_query)
    nodes = nodes_result.scalars().all()

    node_ids = [n.id for n in nodes]
    edge_query = select(GraphEdge).where(
        GraphEdge.source_id.in_(node_ids),
        GraphEdge.target_id.in_(node_ids),
    )
    edges_result = await db.execute(edge_query)
    edges = edges_result.scalars().all()

    return {"nodes": nodes, "edges": edges}


async def search_nodes(
    db: AsyncSession,
    q: str = "",
    node_type: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    """Search graph nodes by name, with optional type filter."""
    query = select(GraphNode)
    if q:
        query = query.where(GraphNode.name.ilike(f"%{q}%"))
    if node_type:
        query = query.where(GraphNode.node_type == node_type)
    query = query.order_by(GraphNode.name)

    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar() or 0

    query = query.offset((page - 1) * page_size).limit(page_size)
    result = await db.execute(query)
    items = result.scalars().all()

    return {"items": items, "total": total, "page": page, "page_size": page_size}


async def get_node_detail(db: AsyncSession, node_id: str) -> Optional[dict]:
    """Get a single node with all connected edges."""
    node_result = await db.execute(select(GraphNode).where(GraphNode.id == node_id))
    node = node_result.scalar_one_or_none()
    if not node:
        return None

    out_edges = await db.execute(
        select(GraphEdge).where(GraphEdge.source_id == node_id)
    )
    in_edges = await db.execute(
        select(GraphEdge).where(GraphEdge.target_id == node_id)
    )

    # count degree
    degree_result = await db.execute(
        select(func.count()).select_from(GraphEdge).where(
            (GraphEdge.source_id == node_id) | (GraphEdge.target_id == node_id)
        )
    )
    degree = degree_result.scalar() or 0

    return {
        "node": node,
        "outbound_edges": out_edges.scalars().all(),
        "inbound_edges": in_edges.scalars().all(),
        "degree": degree,
    }


async def get_node_neighbors(
    db: AsyncSession,
    node_id: str,
    depth: int = 2,
    types: Optional[list[str]] = None,
    direction: str = "both",
) -> dict:
    """Multi-hop graph traversal from a starting node using recursive CTE."""
    type_filter = ""
    if types:
        quoted = ",".join(f"'{t}'" for t in types)
        type_filter = f"AND gn.node_type IN ({quoted})"

    direction_clause = {
        "outgoing": "(ge.source_id = t.id AND ge.target_id = gn.id)",
        "incoming": "(ge.target_id = t.id AND ge.source_id = gn.id)",
        "both": "((ge.source_id = t.id AND ge.target_id = gn.id) OR (ge.target_id = t.id AND ge.source_id = gn.id))",
    }.get(direction, "both")

    stmt = text(
        f"""
        WITH RECURSIVE traverse AS (
            SELECT gn.id, gn.node_type, gn.name, gn.properties::text AS props,
                   gn.policy_id, gn.source_type,
                   0 AS hop, ARRAY[gn.id] AS path
            FROM graph_nodes gn
            WHERE gn.id = :node_id

            UNION

            SELECT gn.id, gn.node_type, gn.name, gn.properties::text AS props,
                   gn.policy_id, gn.source_type,
                   t.hop + 1, t.path || gn.id
            FROM traverse t
            JOIN graph_edges ge ON (ge.source_id = t.id OR ge.target_id = t.id)
            JOIN graph_nodes gn ON (
                CASE WHEN {direction_clause} THEN gn.id END
                IS NOT NULL
            )
            WHERE t.hop < :depth
              AND NOT gn.id = ANY(t.path)
              {type_filter}
        )
        SELECT DISTINCT ON (id) id, node_type, name, props::jsonb AS properties,
               policy_id, source_type, MIN(hop) AS min_hop
        FROM traverse
        WHERE id != :node_id
        GROUP BY id, node_type, name, props, policy_id, source_type
        ORDER BY id, min_hop
    """
    )

    result = await db.execute(stmt, {"node_id": node_id, "depth": depth})
    nodes = [dict(row._mapping) for row in result.fetchall()]

    if not nodes:
        return {"nodes": [], "edges": []}

    node_ids = [n["id"] for n in nodes] + [node_id]
    edges_result = await db.execute(
        select(GraphEdge).where(
            GraphEdge.source_id.in_(node_ids),
            GraphEdge.target_id.in_(node_ids),
        )
    )
    edges = list(edges_result.scalars().all())

    return {"nodes": nodes, "edges": edges}


async def find_shortest_path(
    db: AsyncSession,
    source_id: str,
    target_id: str,
    max_depth: int = 6,
) -> Optional[dict]:
    """Find the shortest path between two nodes using bidirectional BFS via recursive CTE."""
    stmt = text(
        """
        WITH RECURSIVE bfs AS (
            SELECT gn.id, gn.node_type, gn.name, gn.properties::text AS props,
                   gn.policy_id, gn.source_type,
                   0 AS hop, ARRAY[gn.id] AS path, ARRAY[]::text[] AS edge_ids
            FROM graph_nodes gn
            WHERE gn.id = :source_id

            UNION

            SELECT gn.id, gn.node_type, gn.name, gn.properties::text AS props,
                   gn.policy_id, gn.source_type,
                   b.hop + 1, b.path || gn.id, b.edge_ids || ge.id
            FROM bfs b
            JOIN graph_edges ge ON (ge.source_id = b.id OR ge.target_id = b.id)
            JOIN graph_nodes gn ON (
                CASE WHEN ge.source_id = b.id THEN ge.target_id
                     ELSE ge.source_id END
            ) = gn.id
            WHERE b.hop < :max_depth
              AND NOT gn.id = ANY(b.path)
        )
        SELECT id, node_type, name, props::jsonb AS properties,
               policy_id, source_type, hop, path, edge_ids
        FROM bfs
        WHERE id = :target_id
        ORDER BY hop
        LIMIT 1
    """
    )

    result = await db.execute(
        stmt,
        {"source_id": source_id, "target_id": target_id, "max_depth": max_depth},
    )
    row = result.fetchone()
    if not row:
        return None

    row_dict = dict(row._mapping)
    path_ids = row_dict["path"]
    edge_ids = row_dict["edge_ids"]

    # fetch path nodes
    nodes_result = await db.execute(
        select(GraphNode).where(GraphNode.id.in_(path_ids))
    )
    nodes = list(nodes_result.scalars().all())
    node_map = {n.id: n for n in nodes}
    ordered_nodes = [node_map[nid] for nid in path_ids if nid in node_map]

    # fetch path edges
    if edge_ids:
        edges_result = await db.execute(
            select(GraphEdge).where(GraphEdge.id.in_(edge_ids))
        )
        edges = list(edges_result.scalars().all())
    else:
        edges = []

    return {"path": ordered_nodes, "edges": edges, "length": row_dict["hop"]}


async def get_subgraph(
    db: AsyncSession,
    node_id: str,
    depth: int = 2,
) -> dict:
    """Get the subgraph around a center node."""
    return await get_node_neighbors(db, node_id=node_id, depth=depth, direction="both")


async def get_graph_stats(db: AsyncSession) -> dict:
    """Return graph statistics: node/edge counts by type, density."""
    total_nodes_result = await db.execute(select(func.count()).select_from(GraphNode))
    total_nodes = total_nodes_result.scalar() or 0

    total_edges_result = await db.execute(select(func.count()).select_from(GraphEdge))
    total_edges = total_edges_result.scalar() or 0

    # node counts by type
    node_type_result = await db.execute(
        select(GraphNode.node_type, func.count()).group_by(GraphNode.node_type)
    )
    node_type_counts = {row[0]: row[1] for row in node_type_result.fetchall()}

    # edge counts by type
    edge_type_result = await db.execute(
        select(GraphEdge.relationship_type, func.count()).group_by(
            GraphEdge.relationship_type
        )
    )
    edge_type_counts = {row[0]: row[1] for row in edge_type_result.fetchall()}

    # density = 2*E / (N*(N-1)) for directed graph
    density = 0.0
    if total_nodes > 1:
        density = total_edges / (total_nodes * (total_nodes - 1))

    # top nodes by degree
    top_result = await db.execute(
        text(
            """
            WITH deg AS (
                SELECT source_id AS node_id FROM graph_edges
                UNION ALL
                SELECT target_id FROM graph_edges
            )
            SELECT gn.id, gn.name, gn.node_type, COUNT(*) AS degree
            FROM deg
            JOIN graph_nodes gn ON gn.id = deg.node_id
            GROUP BY gn.id, gn.name, gn.node_type
            ORDER BY degree DESC
            LIMIT 20
        """
        )
    )
    top_nodes = [dict(row._mapping) for row in top_result.fetchall()]

    return {
        "total_nodes": total_nodes,
        "total_edges": total_edges,
        "node_type_counts": node_type_counts,
        "edge_type_counts": edge_type_counts,
        "density": round(density, 6),
        "top_nodes": top_nodes,
    }
