from uuid import uuid4
import asyncio
import hashlib
import math

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select, func as sa_func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert as pg_insert
from openai import OpenAI

from app.core.database import get_db
from app.core.config import settings
from app.core.security import get_current_user
from app.models.favorite import Favorite
from app.models.policy import Policy
from app.models.policy_embedding import PolicyEmbedding
from app.models.policy_relationship import PolicyRelationship
from app.models.user import User
from app.schemas.common import AnyResponseModel, PaginatedData, ResponseModel
from app.schemas.policy import PolicyCreate, PolicyListItem, PolicyResponse
from app.utils.policy_cleaning import clean_policy_text, clean_policy_title

router = APIRouter()


def _apply_policy_filters(
    query,
    *,
    keyword: str | None = None,
    level: str | None = None,
    policy_type: str | None = None,
    support_domain: str | None = None,
    applicable_target: str | None = None,
    department_category: str | None = None,
    source_type: str | None = None,
    status: str | None = None,
    is_opc_policy: bool | None = None,
    region: str | None = None,
):
    if keyword:
        pattern = f"%{keyword}%"
        keyword_clause = or_(
            Policy.title.ilike(pattern),
            Policy.issuing_authority.ilike(pattern),
            Policy.original_text.ilike(pattern),
            Policy.interpretation.ilike(pattern),
        )
        query = query.where(keyword_clause)
    if level:
        query = query.where(Policy.level == level)
    if policy_type:
        query = query.where(Policy.policy_type == policy_type)
    if support_domain:
        query = query.where(Policy.support_domain == support_domain)
    if applicable_target:
        query = query.where(Policy.applicable_target == applicable_target)
    if department_category:
        query = query.where(Policy.department_category == department_category)
    if source_type:
        query = query.where(Policy.source_type == source_type)
    if status:
        query = query.where(Policy.status == status)
    if is_opc_policy is not None:
        query = query.where(Policy.is_opc_policy == is_opc_policy)
    if region:
        query = query.where(Policy.region == region)
    return query


def _build_search_text(policy: Policy) -> str:
    parts = [
        clean_policy_title(policy.title, policy.original_text),
        policy.issuing_authority or "",
        policy.level or "",
        policy.policy_type or "",
        policy.support_domain or "",
        policy.applicable_target or "",
        policy.department_category or "",
        policy.region or "",
        clean_policy_text(policy.interpretation) or "",
        clean_policy_text(policy.original_text) or "",
    ]
    return "\n".join([p.strip() for p in parts if p and p.strip()])


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a += a * a
        norm_b += b * b
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


async def _embed_texts(texts: list[str]) -> list[list[float]]:
    if not settings.QWEN_API_KEY:
        raise HTTPException(status_code=500, detail="QWEN_API_KEY 未配置，无法执行语义搜索")
    client = OpenAI(api_key=settings.QWEN_API_KEY, base_url=settings.QWEN_BASE_URL)

    def _call_api():
        resp = client.embeddings.create(model=settings.QWEN_EMBEDDING_MODEL, input=texts)
        return [list(item.embedding) for item in resp.data]

    try:
        return await asyncio.to_thread(_call_api)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"语义向量生成失败: {exc}") from exc


async def _serialize_policies(
    *,
    db: AsyncSession,
    rows: list[Policy],
    current_user: User,
    semantic_scores: dict[str, float] | None = None,
) -> list[PolicyListItem]:
    policy_ids = [p.id for p in rows]
    favorite_set: set[str] = set()
    if policy_ids:
        fav_rows = await db.execute(
            select(Favorite.policy_id).where(Favorite.user_id == current_user.id, Favorite.policy_id.in_(policy_ids))
        )
        favorite_set = set(fav_rows.scalars().all())
    items = [
        PolicyListItem(
            id=p.id,
            title=clean_policy_title(p.title, p.original_text),
            issuing_authority=p.issuing_authority,
            level=p.level,
            policy_type=p.policy_type,
            support_domain=p.support_domain,
            applicable_target=p.applicable_target,
            department_category=p.department_category,
            source_type=p.source_type,
            status=p.status,
            is_opc_policy=p.is_opc_policy,
            is_favorited=p.id in favorite_set,
            region=p.region,
            publish_date=p.publish_date,
            expiry_date=p.expiry_date,
            apply_start_date=p.apply_start_date,
            apply_end_date=p.apply_end_date,
            support_details=p.support_details,
            semantic_score=(semantic_scores or {}).get(p.id),
        )
        for p in rows
    ]
    return items


@router.get("", response_model=ResponseModel[PaginatedData[PolicyListItem]])
async def list_policies(
    keyword: str | None = None,
    level: str | None = None,
    policy_type: str | None = None,
    support_domain: str | None = None,
    applicable_target: str | None = None,
    department_category: str | None = None,
    source_type: str | None = None,
    status: str | None = None,
    is_opc_policy: bool | None = None,
    region: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = _apply_policy_filters(
        select(Policy),
        keyword=keyword,
        level=level,
        policy_type=policy_type,
        support_domain=support_domain,
        applicable_target=applicable_target,
        department_category=department_category,
        source_type=source_type,
        status=status,
        is_opc_policy=is_opc_policy,
        region=region,
    )
    count_query = _apply_policy_filters(
        select(sa_func.count()).select_from(Policy),
        keyword=keyword,
        level=level,
        policy_type=policy_type,
        support_domain=support_domain,
        applicable_target=applicable_target,
        department_category=department_category,
        source_type=source_type,
        status=status,
        is_opc_policy=is_opc_policy,
        region=region,
    )

    total = (await db.execute(count_query)).scalar() or 0
    result = await db.execute(
        query.offset((page - 1) * page_size).limit(page_size).order_by(Policy.created_at.desc())
    )
    rows = result.scalars().all()
    items = await _serialize_policies(db=db, rows=rows, current_user=current_user)
    return ResponseModel(data=PaginatedData(total=total, page=page, page_size=page_size, items=items))


@router.get("/semantic-search", response_model=ResponseModel[PaginatedData[PolicyListItem]])
async def semantic_search_policies(
    query: str = Query(..., min_length=1, max_length=500),
    level: str | None = None,
    policy_type: str | None = None,
    support_domain: str | None = None,
    applicable_target: str | None = None,
    department_category: str | None = None,
    source_type: str | None = None,
    status: str | None = None,
    is_opc_policy: bool | None = None,
    region: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    base_query = _apply_policy_filters(
        select(Policy),
        level=level,
        policy_type=policy_type,
        support_domain=support_domain,
        applicable_target=applicable_target,
        department_category=department_category,
        source_type=source_type,
        status=status,
        is_opc_policy=is_opc_policy,
        region=region,
    )
    candidate_rows = (await db.execute(base_query)).scalars().all()
    if not candidate_rows:
        return ResponseModel(data=PaginatedData(total=0, page=page, page_size=page_size, items=[]))

    policy_ids = [p.id for p in candidate_rows]
    embedding_rows = (
        await db.execute(select(PolicyEmbedding).where(PolicyEmbedding.policy_id.in_(policy_ids)))
    ).scalars().all()
    embedding_map = {row.policy_id: row for row in embedding_rows}

    stale_policies: list[Policy] = []
    stale_texts: list[str] = []
    for p in candidate_rows:
        text = _build_search_text(p)
        current_hash = _text_hash(text)
        emb = embedding_map.get(p.id)
        if not emb or emb.text_hash != current_hash or emb.embedding_model != settings.QWEN_EMBEDDING_MODEL:
            stale_policies.append(p)
            stale_texts.append(text)

    if stale_policies:
        vectors = await _embed_texts(stale_texts)
        upsert_payload = []
        for p, text, vec in zip(stale_policies, stale_texts, vectors):
            upsert_payload.append(
                {
                    "policy_id": p.id,
                    "search_text": text,
                    "text_hash": _text_hash(text),
                    "embedding_json": vec,
                    "embedding_model": settings.QWEN_EMBEDDING_MODEL,
                }
            )
        stmt = pg_insert(PolicyEmbedding).values(upsert_payload)
        stmt = stmt.on_conflict_do_update(
            index_elements=[PolicyEmbedding.policy_id],
            set_={
                "search_text": stmt.excluded.search_text,
                "text_hash": stmt.excluded.text_hash,
                "embedding_json": stmt.excluded.embedding_json,
                "embedding_model": stmt.excluded.embedding_model,
                "updated_at": sa_func.now(),
            },
        )
        await db.execute(stmt)
        await db.commit()

        embedding_rows = (
            await db.execute(select(PolicyEmbedding).where(PolicyEmbedding.policy_id.in_(policy_ids)))
        ).scalars().all()
        embedding_map = {row.policy_id: row for row in embedding_rows}

    query_vec = (await _embed_texts([query]))[0]

    scored: list[tuple[Policy, float]] = []
    for p in candidate_rows:
        emb = embedding_map.get(p.id)
        if not emb or not emb.embedding_json:
            continue
        score = _cosine_similarity(query_vec, list(emb.embedding_json))
        scored.append((p, score))

    scored.sort(key=lambda x: x[1], reverse=True)
    total = len(scored)
    start = (page - 1) * page_size
    end = start + page_size
    page_rows = scored[start:end]
    policy_rows = [row[0] for row in page_rows]
    semantic_scores = {row[0].id: round(float(row[1]), 6) for row in page_rows}
    items = await _serialize_policies(db=db, rows=policy_rows, current_user=current_user, semantic_scores=semantic_scores)
    return ResponseModel(data=PaginatedData(total=total, page=page, page_size=page_size, items=items))


@router.get("/relationships", response_model=AnyResponseModel)
async def get_policy_relationships(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Return policy knowledge graph: nodes + edges for visualization."""
    policies = (await db.execute(select(Policy))).scalars().all()
    relationships = (await db.execute(select(PolicyRelationship))).scalars().all()

    # Build node list
    policy_type_color: dict[str, str] = {
        "资金补贴": "#f59e0b", "资质认定": "#10b981", "税收优惠": "#3b82f6",
        "人才补贴": "#8b5cf6", "设备补贴": "#ef4444", "场景开放": "#06b6d4",
    }
    nodes = []
    for p in policies:
        nodes.append({
            "id": p.id,
            "label": clean_policy_title(p.title, p.original_text)[:20],
            "fullTitle": clean_policy_title(p.title, p.original_text),
            "type": p.policy_type or "其他",
            "region": p.region or "",
            "color": policy_type_color.get(p.policy_type or "", "#6366f1"),
            "level": p.level or "",
        })

    # Build edge list
    edges = []
    for r in relationships:
        edges.append({
            "source": r.source_policy_id,
            "target": r.target_policy_id,
            "type": r.relationship_type,
            "label": r.description,
        })

    return ResponseModel(data={
        "nodes": nodes,
        "edges": edges,
    })


@router.get("/{policy_id}", response_model=ResponseModel[PolicyResponse])
async def get_policy(
    policy_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Policy).where(Policy.id == policy_id))
    policy = result.scalar_one_or_none()
    if not policy:
        raise HTTPException(status_code=404, detail="政策不存在")
    fav = (
        await db.execute(select(Favorite.id).where(Favorite.user_id == current_user.id, Favorite.policy_id == policy_id))
    ).scalar_one_or_none()
    payload = PolicyResponse(
        id=policy.id,
        title=clean_policy_title(policy.title, policy.original_text),
        issuing_authority=policy.issuing_authority,
        level=policy.level,
        policy_type=policy.policy_type,
        support_domain=policy.support_domain,
        applicable_target=policy.applicable_target,
        department_category=policy.department_category,
        source_type=policy.source_type,
        status=policy.status,
        is_opc_policy=policy.is_opc_policy,
        is_favorited=bool(fav),
        region=policy.region,
        publish_date=policy.publish_date,
        apply_end_date=policy.apply_end_date,
        support_details=policy.support_details,
        policy_number=policy.policy_number,
        classification=policy.classification,
        application_info=policy.application_info,
        conditions=policy.conditions,
        prerequisites=policy.prerequisites,
        materials_required=policy.materials_required,
        review_status=policy.review_status,
        original_text=clean_policy_text(policy.original_text),
        interpretation=clean_policy_text(policy.interpretation),
        effective_date=policy.effective_date,
        expiry_date=policy.expiry_date,
        apply_start_date=policy.apply_start_date,
        official_url=policy.official_url,
        apply_url=policy.apply_url,
        created_at=policy.created_at,
        updated_at=policy.updated_at,
    )
    return ResponseModel(data=payload)


@router.post("", response_model=ResponseModel[PolicyResponse])
async def create_policy(
    body: PolicyCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role not in ("park", "admin"):
        raise HTTPException(status_code=403, detail="仅园区或管理员可创建政策")
    payload = body.model_dump()
    payload["title"] = clean_policy_title(payload.get("title"), payload.get("original_text"))
    payload["original_text"] = clean_policy_text(payload.get("original_text"))
    policy = Policy(id=uuid4().hex, **payload)
    if current_user.role == "park":
        policy.source_type = "park"
    db.add(policy)
    await db.commit()
    await db.refresh(policy)
    return ResponseModel(data=PolicyResponse.model_validate(policy))


@router.post("/{policy_id}/favorite", response_model=ResponseModel)
async def favorite_policy(
    policy_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    existing = await db.execute(
        select(Favorite).where(Favorite.user_id == current_user.id, Favorite.policy_id == policy_id)
    )
    if existing.scalar_one_or_none():
        return ResponseModel(message="已收藏")
    db.add(Favorite(id=uuid4().hex, user_id=current_user.id, policy_id=policy_id))
    await db.commit()
    return ResponseModel(message="收藏成功")


@router.delete("/{policy_id}/favorite", response_model=ResponseModel)
async def unfavorite_policy(
    policy_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Favorite).where(Favorite.user_id == current_user.id, Favorite.policy_id == policy_id)
    )
    fav = result.scalar_one_or_none()
    if fav:
        await db.delete(fav)
        await db.commit()
    return ResponseModel(message="取消收藏")
