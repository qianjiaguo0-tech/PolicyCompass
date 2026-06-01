from fastapi import APIRouter

from app.api.v1 import (
    applications,
    auth,
    chat,
    collaboration,
    dashboard,
    diagnostics,
    enterprises,
    insights,
    knowledge_graph,
    matching,
    materials,
    messages,
    parks,
    policies,
    stats,
    talents,
    users,
)

api_router = APIRouter(prefix="/api/v1")

api_router.include_router(auth.router, prefix="/auth", tags=["认证"])
api_router.include_router(users.router, prefix="/users", tags=["用户"])
api_router.include_router(enterprises.router, prefix="/enterprises", tags=["企业画像"])
api_router.include_router(talents.router, prefix="/talents", tags=["人才画像"])
api_router.include_router(parks.router, prefix="/parks", tags=["园区"])
api_router.include_router(policies.router, prefix="/policies", tags=["政策"])
api_router.include_router(matching.router, prefix="/matching", tags=["智能匹配"])
api_router.include_router(materials.router, prefix="/materials", tags=["素材管理"])
api_router.include_router(applications.router, prefix="/applications", tags=["申报"])
api_router.include_router(collaboration.router, prefix="/collaboration", tags=["产业协同"])
api_router.include_router(insights.router, prefix="/insights", tags=["产业洞察"])
api_router.include_router(chat.router, prefix="/chat", tags=["申报智能体"])
api_router.include_router(messages.router, prefix="/messages", tags=["消息中心"])
api_router.include_router(stats.router, prefix="/stats", tags=["实时大屏"])
api_router.include_router(dashboard.router, prefix="/dashboard", tags=["工作台"])
api_router.include_router(knowledge_graph.router, prefix="/kg", tags=["知识图谱"])
api_router.include_router(diagnostics.router, prefix="/diagnostics", tags=["项目验收"])
