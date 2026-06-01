from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class GraphNodeSchema(BaseModel):
    id: str
    node_type: str
    name: str
    properties: Optional[dict] = None
    policy_id: Optional[str] = None
    source_type: str = "extracted"
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class GraphNodeWithDegree(GraphNodeSchema):
    degree: int = 0


class GraphEdgeSchema(BaseModel):
    id: str
    source_id: str
    target_id: str
    relationship_type: str
    properties: Optional[dict] = None
    policy_id: Optional[str] = None
    weight: float = 1.0
    bidirectional: bool = False

    model_config = {"from_attributes": True}


class GraphData(BaseModel):
    nodes: list[dict]
    edges: list[dict]


class NodeDetail(BaseModel):
    node: dict
    outbound_edges: list[dict]
    inbound_edges: list[dict]
    degree: int


class PathResult(BaseModel):
    path: list[dict]
    edges: list[dict]
    length: int


class GraphStats(BaseModel):
    total_nodes: int
    total_edges: int
    node_type_counts: dict[str, int]
    edge_type_counts: dict[str, int]
    density: float
    top_nodes: list[dict]


class NeighborResult(BaseModel):
    nodes: list[dict]
    edges: list[dict]


class PaginatedNodes(BaseModel):
    items: list[dict]
    total: int
    page: int
    page_size: int
