from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.common import AnyResponseModel
from app.services import knowledge_graph as kg

router = APIRouter()


@router.get("/graph", response_model=AnyResponseModel)
async def get_knowledge_graph(
    node_types: str | None = Query(None, description="Comma-separated node types"),
    limit: int = Query(500, le=2000),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    result = await kg.get_full_graph(
        db,
        node_types=node_types.split(",") if node_types else None,
        limit=limit,
    )
    return {"success": True, "data": result}


@router.get("/graph/nodes", response_model=AnyResponseModel)
async def search_nodes(
    q: str = Query("", description="Search keyword"),
    node_type: str | None = Query(None, description="Filter by node type"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    result = await kg.search_nodes(db, q=q, node_type=node_type, page=page, page_size=page_size)
    return {"success": True, "data": result}


@router.get("/graph/node/{node_id}", response_model=AnyResponseModel)
async def get_node_detail(
    node_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    result = await kg.get_node_detail(db, node_id)
    if result is None:
        return {"success": False, "message": "Node not found"}
    return {"success": True, "data": result}


@router.get("/graph/node/{node_id}/neighbors", response_model=AnyResponseModel)
async def get_node_neighbors(
    node_id: str,
    depth: int = Query(2, ge=1, le=5, description="Traversal depth"),
    types: str | None = Query(None, description="Comma-separated target node types"),
    direction: str = Query("both", pattern="^(outgoing|incoming|both)$"),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    type_list = types.split(",") if types else None
    result = await kg.get_node_neighbors(db, node_id, depth=depth, types=type_list, direction=direction)
    return {"success": True, "data": result}


@router.get("/graph/path", response_model=AnyResponseModel)
async def find_path(
    source_id: str = Query(..., description="Start node ID"),
    target_id: str = Query(..., description="End node ID"),
    max_depth: int = Query(6, ge=1, le=10),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    result = await kg.find_shortest_path(db, source_id, target_id, max_depth)
    if result is None:
        return {"success": False, "message": "No path found between nodes"}
    return {"success": True, "data": result}


@router.get("/graph/subgraph", response_model=AnyResponseModel)
async def get_subgraph(
    node_id: str = Query(..., description="Center node ID"),
    depth: int = Query(2, ge=1, le=4),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    result = await kg.get_subgraph(db, node_id, depth)
    return {"success": True, "data": result}


@router.get("/graph/stats", response_model=AnyResponseModel)
async def get_graph_stats(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    result = await kg.get_graph_stats(db)
    return {"success": True, "data": result}
