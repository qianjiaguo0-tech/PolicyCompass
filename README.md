# PolicyCompass - AI 政策罗盘

PolicyCompass 面向科技企业、转型企业、科技人才和园区运营方，围绕“政策可查、资格可算、材料可办、机会可协同”做政策服务闭环。当前版本已经打通一条可演示的 MVP 链路：

```text
企业画像 -> 材料归集 -> 政策匹配 -> 智能体分析 -> 材料清单/申报草稿 -> 产业协同 -> 端到端验收
```
11111111111
123456
园区账号


18800000001
123456
个人账号
## 当前状态

本地验收脚本当前结果：

```text
状态: passed
分数: 100.0%
通过 10 / 警告 0 / 阻塞 0 / 总计 10
```

已验收通过的核心能力：

- 数据库连接、用户画像、政策库质量
- 政策结构化与材料清单
- 政策知识图谱关系
- 企业材料库
- 政策匹配结果
- 大模型申报智能体
- 申报材料包/申报草稿
- 产业协同机会

当前本地演示数据基线：

- 政策：42 条，活跃 42 条，脏标题 0 条，泛标题 0 条
- 结构化政策：42 条，含材料清单 42 条
- 知识图谱关系：10 条
- 企业材料：13 份
- 当前企业匹配结果：42 条，高匹配 3 条
- 申报记录：1 条，含材料包 1 条
- 协同机会：9 条

## 技术栈

| 层级 | 技术 |
|------|------|
| 前端 | Vite + React 19 + TypeScript + React Router 7 + Tailwind CSS + React Flow |
| 后端 | FastAPI + SQLAlchemy 2.0 async + Pydantic v2 + Alembic |
| 数据库 | PostgreSQL，JSONB 存储半结构化画像、政策结构化结果和材料包 |
| 大模型 | OpenAI 兼容接口，通过 `QWEN_*` 环境变量接入 Qwen/DeepSeek 等模型 |
| 文档导出 | `python-docx` 导出申报材料包 |
| 部署 | Docker + Docker Compose + Caddy |

## 项目结构

```text
PolicyCompass/
├── backend/
│   ├── app/
│   │   ├── api/v1/             # FastAPI 路由：认证、画像、政策、匹配、申报、协同、验收等
│   │   ├── core/               # 配置、数据库、认证
│   │   ├── models/             # SQLAlchemy 数据模型
│   │   ├── schemas/            # Pydantic 请求/响应模型
│   │   ├── services/           # 匹配分析、智能体、协同引擎、项目验收
│   │   ├── utils/              # 政策清洗等工具
│   │   └── main.py             # FastAPI 应用入口
│   ├── alembic/                # 数据库迁移
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   ├── contexts/
│   │   ├── layouts/
│   │   ├── pages/
│   │   ├── services/
│   │   └── types/
│   └── package.json
├── scripts/
│   ├── validate_project_flow.py          # 一键验收主链路
│   ├── clean_policy_titles.py            # 清理明显脏标题
│   ├── repair_generic_policy_titles.py   # 用 raw_link_text 修复 [索引号] 标题
│   ├── crawl_policies.py                 # 基础政策爬取
│   ├── crawl_policies_browser.mjs        # Playwright 政策爬取
│   ├── import_llm_filtered_policies.py   # 导入 LLM 过滤后的政策
│   ├── structure_policies_with_deepseek.py # 政策结构化
│   ├── audit_policy_quality.py           # 政策质量审计
│   ├── show_db.py
│   └── show_policies.py
├── data/policies/              # 爬取、过滤、结构化中间数据
├── docker/
├── docs/prd.md
├── README.deploy.md
└── .env.example
```

## 快速开始

### 环境要求

- Python 3.12+
- Node.js 20+
- PostgreSQL 16 或兼容 PostgreSQL 服务

### 1. 配置环境变量

```powershell
Copy-Item .env.example .env
```

编辑 `.env`：

```env
DATABASE_URL=postgresql+asyncpg://user:password@host:5432/policy
SECRET_KEY=change-me
QWEN_API_KEY=sk-your-api-key
QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
QWEN_MODEL=qwen-plus
UPLOAD_DIR=./uploads
```

说明：智能体使用 OpenAI 兼容 SDK，实际可以接 Qwen、DeepSeek 或其他兼容接口。只要 `QWEN_API_KEY`、`QWEN_BASE_URL`、`QWEN_MODEL` 配好即可。

### 2. 启动后端

```powershell
.\venv\Scripts\Activate.ps1
cd backend

python -m uvicorn app.main:app --reload --port 8000

python -m alembic upgrade head
```

API 文档：

```text
http://localhost:8000/docs
```

迁移说明：

- 首次部署或模型表结构变化时执行 `python -m alembic upgrade head`
- 只改 API、服务逻辑、前端页面、脚本时不需要重复迁移

### 3. 启动前端

```powershell
.\venv\Scripts\Activate.ps1
cd frontend
npm run dev
```

Vite 默认访问地址：

```text
http://localhost:5173
```

### 4. 一键验收

从项目根目录运行：

```powershell
venv\Scripts\python.exe scripts\validate_project_flow.py
```

输出 JSON：

```powershell
venv\Scripts\python.exe scripts\validate_project_flow.py --json
```

指定用户验收：

```powershell
venv\Scripts\python.exe scripts\validate_project_flow.py --phone 18800000001
```

后端也提供验收接口：

```text
GET /api/v1/diagnostics/readiness
```

该接口需要登录态 Bearer Token；脚本直接读数据库，适合本地调试和交付验收。

## 演示路线

推荐演示顺序：

1. 登录企业账号
2. 进入工作台查看画像、政策机会、申报进度
3. 进入政策广场，查看高匹配政策
4. 打开政策详情，查看匹配分析、政策状态和材料要求
5. 进入申报智能体，提问“我现在最适合申报什么政策”或“我缺哪些材料”
6. 进入申报中心，生成材料清单/材料包
7. 进入产业协同，刷新并查看协同机会
8. 运行 `scripts\validate_project_flow.py` 展示端到端验收结果

## 功能模块

### 用户与画像

- 手机号 + 密码注册/登录
- 注册时自动创建对应角色画像
- 支持科技企业、转型企业、科技人才、园区运营方
- 企业/人才/园区画像使用 JSONB 存储，支持在线编辑和完整度计算

### 政策广场

- 政策列表、搜索、分类筛选、收藏
- 政策详情页展示发文机构、发布日期、申报状态、有效期、材料清单
- 自动清洗政策标题中的网页脚本、来源尾巴、`[索引号]` 泛标题

### 政策知识图谱

- 返回政策节点与政策关系
- 已支持前置条件、互补政策、升级路径等关系类型
- 图谱数据来自 `policy_relationships`

### 智能匹配

- 基于企业画像、上传材料和政策结构化字段计算匹配度
- 生成匹配理由、缺口、证据、预估金额
- 提供卡点分析与成长路径接口

### 申报智能体

- 真实接入大模型时，执行意图识别、工具规划、工具调用、最终回答
- 可调用企业画像、材料库、政策匹配、卡点分析、成长路径、知识图谱
- 未配置 `QWEN_API_KEY` 时会明确提示“未启用大模型”，不伪装成智能体

### 材料工厂

- 根据政策结构化字段生成材料清单
- 有材料时调用大模型生成申报材料包
- 材料缺失或大模型不可用时，仍会生成申报草稿和缺口清单，不让流程断掉
- 支持导出 `.docx` 材料包

### 产业协同

- 从政策匹配结果识别可联合申报机会
- 支持企业、人才、园区之间的协同推荐
- 机会详情包含协同模式、双方角色、里程碑、风险建议和推荐动作

### 园区工作台

- 园区画像
- 产业洞察
- 政策推送与招商相关视图
- 当前为 MVP 能力，后续可继续加强真实招商决策模型

### 项目验收

- `GET /api/v1/diagnostics/readiness`
- `scripts/validate_project_flow.py`
- 覆盖数据库、画像、政策库、结构化、知识图谱、材料、匹配、智能体、申报、协同 10 个检查项

## API 概览

所有接口以 `/api/v1` 为前缀，除认证接口外需要 JWT Bearer Token。

| 模块 | 前缀 | 关键端点 |
|------|------|----------|
| 认证 | `/auth` | 登录、注册、刷新、密码相关能力 |
| 用户 | `/users` | 当前用户信息 |
| 企业 | `/enterprises` | 我的企业画像、CRUD |
| 人才 | `/talents` | 我的人才档案、CRUD |
| 园区 | `/parks` | 我的园区、政策发布、推送相关能力 |
| 政策 | `/policies` | 政策列表、详情、创建、收藏、政策关系 |
| 知识图谱 | `/kg` | 图谱节点与边 |
| 匹配 | `/matching` | 匹配计算、结果查询、卡点分析、成长路径、RAG 匹配 |
| 素材 | `/materials` | 上传、列表、详情、删除、预审 |
| 申报 | `/applications` | 申报记录、材料生成、反馈、进度、导出 docx |
| 协同 | `/collaboration` | 协同机会、详情、邀请、接受、拒绝 |
| 洞察 | `/insights` | 产业图谱、招商目标、趋势、报告 |
| 智能体 | `/chat` | 申报智能体对话、会话列表、历史消息 |
| 消息 | `/messages` | 消息列表、已读状态 |
| 工作台 | `/dashboard` | 企业概览、任务、成长导航 |
| 验收 | `/diagnostics` | 项目端到端 readiness |

## 数据处理流程

### 政策爬取

```powershell
python scripts\crawl_policies.py
node scripts\crawl_policies_browser.mjs
```

### LLM 过滤与导入

```powershell
venv\Scripts\python.exe scripts\import_llm_filtered_policies.py --dry-run
venv\Scripts\python.exe scripts\import_llm_filtered_policies.py
```

### 政策结构化

```powershell
venv\Scripts\python.exe scripts\structure_policies_with_deepseek.py
```

### 政策质量审计与修复

```powershell
venv\Scripts\python.exe scripts\audit_policy_quality.py
venv\Scripts\python.exe scripts\clean_policy_titles.py --dry-run
venv\Scripts\python.exe scripts\clean_policy_titles.py
venv\Scripts\python.exe scripts\repair_generic_policy_titles.py --dry-run
venv\Scripts\python.exe scripts\repair_generic_policy_titles.py
```

说明：

- `clean_policy_titles.py` 清明显混入 JS、来源、日期尾巴的标题
- `repair_generic_policy_titles.py` 只用 `classification.raw_link_text` 修复 `[索引号]` 标题，不从正文乱猜

### 查看数据库

```powershell
python scripts\show_db.py
python scripts\show_policies.py
```

## 当前 MVP 边界

- 政策匹配已经能跑通，但规则和大模型评审仍可继续增强
- 知识图谱已有关系展示，复杂图布局和关系解释仍可继续打磨
- 材料工厂已经能生成清单、草稿和大模型材料包，正式申报模板填充还可继续细化
- 产业协同已有机会识别和邀请流程，真实园区/企业/人才数据越多，推荐越有价值
- 园区工作台目前偏展示和 MVP 决策辅助，后续可接更完整招商模型

## 构建与检查

后端语法检查：

```powershell
python -m py_compile backend\app\api\v1\applications.py backend\app\api\v1\policies.py backend\app\services\project_diagnostics.py
```

前端生产构建：

```powershell
cd frontend
npm run build
```

端到端验收：

```powershell
venv\Scripts\python.exe scripts\validate_project_flow.py
```

## 部署

开发 Docker：

```powershell
docker compose -f docker-compose.dev.yml up
```

生产 Docker：

```powershell
docker compose up -d
```

更多部署说明见 [README.deploy.md](./README.deploy.md)。

## 协作规范

- 不提交 `.env`、`node_modules/`、`__pycache__/`、大体积临时文件
- 修改模型后才生成 Alembic 迁移；仅改业务逻辑或前端不用迁移
- 提交前建议跑：

```powershell
venv\Scripts\python.exe scripts\validate_project_flow.py
cd frontend
npm run build
```

推荐 Commit 格式：

```text
feat(scope): 描述新增能力
fix(scope): 描述修复问题
docs: 更新文档
refactor(scope): 重构说明
```

## 相关文档

- [部署说明](./README.deploy.md)
- [产品需求文档](./docs/prd.md)

## License

Private - All Rights Reserved
