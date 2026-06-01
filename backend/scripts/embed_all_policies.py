"""One-shot: generate embeddings for all policies."""
import asyncio
import sys
sys.path.insert(0, ".")

from app.core.database import async_session
from app.models.policy import Policy
from app.models.policy_embedding import PolicyEmbedding
from app.api.v1.policies import _build_search_text, _text_hash, _embed_texts
from sqlalchemy import select, func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from app.core.config import settings


async def main():
    async with async_session() as db:
        policies = (await db.execute(select(Policy))).scalars().all()
        print(f"Total policies: {len(policies)}")

        # Check existing embeddings
        existing = (await db.execute(select(PolicyEmbedding.policy_id))).scalars().all()
        existing_set = set(existing)
        print(f"Already embedded: {len(existing_set)}")

        stale = []
        texts = []
        for p in policies:
            text = _build_search_text(p)
            h = _text_hash(text)
            if p.id not in existing_set:
                stale.append(p)
                texts.append(text)

        if not stale:
            print("All policies already embedded.")
            return

        print(f"Embedding {len(stale)} policies with model {settings.QWEN_EMBEDDING_MODEL}...")
        vectors = await _embed_texts(texts)
        print(f"Got {len(vectors)} vectors, dim={len(vectors[0]) if vectors else 0}")

        payload = []
        for p, text, vec in zip(stale, texts, vectors):
            payload.append({
                "policy_id": p.id,
                "search_text": text,
                "text_hash": _text_hash(text),
                "embedding_json": vec,
                "embedding_model": settings.QWEN_EMBEDDING_MODEL,
            })

        stmt = pg_insert(PolicyEmbedding).values(payload)
        stmt = stmt.on_conflict_do_update(
            index_elements=[PolicyEmbedding.policy_id],
            set_={
                "search_text": stmt.excluded.search_text,
                "text_hash": stmt.excluded.text_hash,
                "embedding_json": stmt.excluded.embedding_json,
                "embedding_model": stmt.excluded.embedding_model,
                "updated_at": func.now(),
            },
        )
        await db.execute(stmt)
        await db.commit()
        print(f"Done. {len(stale)} embeddings saved.")


if __name__ == "__main__":
    asyncio.run(main())
