"""One-shot: use LLM to extract policy relationships from all policies."""
import asyncio
import json
import sys
sys.path.insert(0, ".")

from openai import OpenAI
from app.core.config import settings
from app.core.database import async_session
from app.models.policy import Policy
from app.models.policy_relationship import PolicyRelationship
from sqlalchemy import select, delete


async def main():
    async with async_session() as db:
        policies = (await db.execute(select(Policy))).scalars().all()
        # Use simple numeric IDs that LLM can reliably reproduce
        idx_to_id: dict[int, str] = {}
        titles: list[str] = []
        for i, p in enumerate(policies):
            idx_to_id[i + 1] = p.id
            titles.append(f"#{i + 1}: {p.title} ({p.policy_type or '-'}, {p.region or '-'})")

        client = OpenAI(api_key=settings.QWEN_API_KEY, base_url=settings.QWEN_BASE_URL, timeout=120.0)

        prompt = f"""你是政策分析专家。从以下政策列表中识别政策之间的关联关系。

关系类型：
- prerequisite: A是B的前置条件（必须先完成A才能申请B）
- complement: A和B互补（可以同时申请，相互增强）
- upgrade: A是B的低阶版本（完成A后可升级申请B）

政策列表：
{chr(10).join(titles)}

请输出 JSON：
{{"relations": [
  {{"source": 编号, "target": 编号, "type": "prerequisite", "desc": "简要说明"}}
]}}

规则：
- source 和 target 必须是政策编号（如 1, 2, 3）
- 仔细分析每对政策之间是否存在明确的前置/互补/升级关系
- 最多输出 30 条关系"""

        print("Extracting policy relationships via LLM...")
        resp = client.chat.completions.create(
            model=settings.QWEN_MODEL,
            messages=[
                {"role": "system", "content": "你是政策分析专家。只输出 JSON。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            response_format={"type": "json_object"},
        )
        raw = resp.choices[0].message.content or "{}"
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1].strip()
            if raw.startswith("json"):
                raw = raw[4:].strip()

        data = json.loads(raw)
        relations = data if isinstance(data, list) else data.get("relations", data.get("relationships", []))

        # Clear old relationships
        await db.execute(delete(PolicyRelationship))
        count = 0
        for item in relations:
            if not isinstance(item, dict):
                continue
            src_raw = item.get("source")
            tgt_raw = item.get("target")
            rel_type = str(item.get("type", "")).strip()
            desc = str(item.get("desc", item.get("description", ""))).strip()[:500]

            if not rel_type or rel_type not in ("prerequisite", "complement", "upgrade"):
                continue

            # Parse numeric ID (handles 1, "1", "#1", "[1]")
            def parse_idx(v: object) -> int | None:
                if isinstance(v, int) and 1 <= v <= len(policies):
                    return v
                if isinstance(v, str):
                    v = v.strip().lstrip("#").replace("[", "").replace("]", "")
                    try:
                        n = int(v)
                        return n if 1 <= n <= len(policies) else None
                    except ValueError:
                        return None
                return None

            src_idx = parse_idx(src_raw)
            tgt_idx = parse_idx(tgt_raw)
            if src_idx is None or tgt_idx is None:
                print(f"  Skip: cannot parse {src_raw} -> {tgt_raw}")
                continue

            full_src = idx_to_id.get(src_idx)
            full_tgt = idx_to_id.get(tgt_idx)
            if not full_src or not full_tgt:
                continue

            db.add(PolicyRelationship(
                source_policy_id=full_src,
                target_policy_id=full_tgt,
                relationship_type=rel_type,
                description=desc,
            ))
            count += 1

        await db.commit()
        print(f"Extracted {count} relationships from {len(policies)} policies.")


if __name__ == "__main__":
    asyncio.run(main())
