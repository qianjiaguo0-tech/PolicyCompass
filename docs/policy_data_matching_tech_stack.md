# 政策采集、企业材料匹配与申报准确率技术方案

## 目标

围绕重庆、太原、成都三地政府政策，建设一套从政策采集、政策结构化、企业材料解析、政策匹配推荐，到申报结果回流和准确率统计的业务闭环。

核心目标包括：

- 采集并结构化三地政府政策数据
- 将政策数据存入 PostgreSQL
- 根据企业提交材料构建企业画像
- 判断企业适合申报哪些政策
- 输出匹配分、缺口原因和预计扶持金额
- 根据真实申报结果统计推荐准确率

## 1. 政策采集层

### 作用

从重庆、太原、成都政府网站、部门网站、政策服务平台中采集政策原文、标题、发布日期、发布部门、申报入口等信息。

### 推荐技术栈

```text
Python
requests / httpx
BeautifulSoup4
Playwright
trafilatura / readability-lxml
APScheduler / Celery Beat
```

### 技术用途

- `requests` / `httpx`：抓取普通静态网页
- `BeautifulSoup4`：解析 HTML 页面结构
- `Playwright`：处理需要 JavaScript 渲染的网站
- `trafilatura` / `readability-lxml`：抽取政策正文
- `APScheduler` / `Celery Beat`：定时采集和更新政策

### 入库目标表

```text
policies
```

## 2. 政策清洗与结构化

### 作用

将政策原文转成数据库可用的结构化字段，方便后续筛选、匹配和推荐。

### 推荐技术栈

```text
Python
Pydantic
正则规则
LLM：Qwen / OpenAI / DeepSeek
JSON Schema
```

### 建议抽取字段

```text
region                地区，例如重庆、太原、成都
title                 政策标题
issuing_authority     发布部门
level                 政策级别
policy_type           政策类型
support_domain        支持领域
applicable_target     适用对象
conditions            申报条件
materials_required    申报材料
support_details       扶持方式和奖补金额
application_info      申报流程、入口、时间
publish_date          发布日期
apply_start_date      申报开始时间
apply_end_date        申报截止时间
official_url          官方链接
original_text         政策原文
```

### 推荐方式

采用“规则 + LLM”的混合方式：

- 标题、日期、部门、链接优先用规则抽取
- 复杂申报条件、材料清单、金额区间用 LLM 结构化
- 输出前用 Pydantic 校验 JSON 结构

## 3. 政策存储层

### 作用

存储政策主数据、政策原文、结构化条件、材料要求和政策向量。

### 推荐技术栈

```text
PostgreSQL
SQLAlchemy 2.0
Alembic
JSONB
pgvector 可选
```

### 现有相关表

```text
policies
policy_embeddings
```

### 设计建议

- `policies` 存政策主数据和结构化 JSON
- `policy_embeddings` 存政策文本向量，用于语义搜索
- 复杂条件、材料要求、扶持细则继续用 PostgreSQL `JSONB`
- 后期如需更强语义检索，可引入 `pgvector`

## 4. 企业材料上传与解析

### 作用

企业上传营业执照、财务报表、审计报告、专利证书、软著、社保、资质证书等材料后，系统抽取关键信息。

### 推荐技术栈

```text
FastAPI UploadFile
本地文件存储 / MinIO / 阿里云 OSS
pypdf / pdfplumber
python-docx
openpyxl
PaddleOCR / Tesseract OCR
Pydantic
```

### 技术用途

- `FastAPI UploadFile`：接收上传文件
- 本地文件存储：MVP 阶段够用
- `MinIO` / 阿里云 OSS：生产环境文件存储
- `pypdf` / `pdfplumber`：解析 PDF
- `python-docx`：解析 Word
- `openpyxl`：解析 Excel
- `PaddleOCR` / `Tesseract OCR`：图片和扫描件 OCR
- `Pydantic`：规范抽取结果结构

### 入库目标表

```text
materials
enterprises
```

## 5. 企业画像构建

### 作用

将企业上传材料中的信息汇总为可匹配的企业画像。

### 推荐技术栈

```text
Python
Pydantic
SQLAlchemy
规则引擎
LLM 信息抽取
```

### 企业画像字段

```text
企业名称
统一社会信用代码
注册地
成立时间
所属行业
营收
纳税
研发投入
知识产权
资质认证
员工人数
社保人数
高企状态
专精特新状态
融资阶段
算力/AI 相关能力
```

### 现有相关表字段

```text
enterprises.basic_info
enterprises.operation_data
enterprises.certifications
enterprises.intellectual_property
enterprises.ai_compliance
enterprises.general_compliance
enterprises.implicit_tags
```

## 6. 政策匹配引擎

### 作用

根据政策条件和企业画像，判断企业适合申报哪些政策，并输出匹配分、缺口原因和预计扶持金额。

### 推荐技术栈

```text
Python
规则匹配
SQLAlchemy
Pydantic
scikit-learn 可选
pgvector / FAISS 可选
LLM Judge 可选
```

### 推荐匹配方式

#### 硬条件匹配

用于判断必须满足的条件：

```text
地区
行业
企业类型
成立时间
注册地
资质状态
申报时间窗口
```

#### 软条件评分

用于计算加分项和推荐优先级：

```text
研发投入
知识产权数量
营收规模
纳税情况
员工人数
成长性
产业匹配度
```

#### 语义匹配

用于判断企业描述和政策扶持方向是否一致：

```text
企业业务描述
政策适用对象
政策扶持方向
申报条件文本
```

### 输出目标表

```text
match_results
```

### 输出字段建议

```text
match_score             匹配分
match_status            matched / gap / not_matched
estimated_amount        预计扶持金额
gap_list                不满足条件
growth_path             补齐建议
collaboration_matches   可协同资源
```

## 7. 申报结果与准确率统计

### 作用

根据真实申报结果，评估系统推荐是否准确。

### 推荐技术栈

```text
PostgreSQL
FastAPI
SQL 聚合
Pandas 可选
Recharts / ECharts
```

### 相关数据表

```text
applications
match_results
policies
enterprises
```

### 可统计指标

```text
推荐命中率：推荐后实际提交申报的比例
申报成功率：提交后获批的比例
高分政策成功率：match_score > 80 的成功率
误推荐率：高分推荐但被驳回的比例
金额预测误差：预计金额 vs 实际获批金额
材料缺口命中率：系统预测缺口是否真的导致驳回
```

### 重要说明

初期如果没有真实申报结果，只能展示“匹配置信度”，不能严谨地展示“真实准确率”。

真实准确率需要依赖：

```text
applications.actual_result
applications.reject_reason
applications.grant_amount
match_results.match_score
```

## 8. 前端展示层

### 作用

为企业、园区和运营人员提供政策库、企业画像、智能匹配、申报中心和准确率看板。

### 推荐技术栈

```text
React
TypeScript
Vite
Tailwind CSS
Lucide React
Axios
Recharts / ECharts
```

### 建议页面模块

```text
政策库：按城市、部门、领域筛选政策
企业画像：展示企业材料解析结果
智能匹配：推荐政策列表、匹配分、可申报金额
政策详情：条件、材料、缺口说明
申报中心：跟踪申报进度
准确率看板：展示推荐成功率、驳回原因、金额误差
```

## 推荐整体技术栈

```text
后端：FastAPI + SQLAlchemy + Alembic + PostgreSQL
采集：Python + httpx + BeautifulSoup4 + Playwright
解析：Pydantic + LLM + OCR
匹配：规则引擎 + 向量检索 + LLM Judge
任务队列：Celery + Redis
文件存储：本地 uploads 起步，后期换 OSS/MinIO
前端：React + TypeScript + Vite + Tailwind + Recharts
部署：Docker Compose
```

## MVP 实施阶段

### 阶段一：政策入库

- 手动或半自动采集重庆、太原、成都政策
- 解析标题、部门、地区、时间、原文和官方链接
- 将政策写入 `policies`

### 阶段二：政策结构化

- 抽取申报条件、适用对象、材料要求、奖补金额
- 将结构化结果写入 `conditions`、`materials_required`、`support_details`

### 阶段三：企业材料解析

- 支持企业上传材料
- 解析 PDF、Word、Excel、图片
- 将原始文件和 OCR/抽取结果写入 `materials`

### 阶段四：企业画像生成

- 汇总企业基本信息、经营数据、资质、知识产权等
- 更新 `enterprises` 中的 JSONB 字段

### 阶段五：政策匹配推荐

- 实现规则匹配和匹配分计算
- 输出推荐政策、缺口原因、预计金额
- 将结果写入 `match_results`

### 阶段六：申报跟踪

- 用户从推荐结果发起申报
- 记录申报状态、材料包、预审结果和进度
- 将数据写入 `applications`

### 阶段七：准确率统计

- 回填真实申报结果
- 统计推荐成功率、误推荐率、金额预测误差
- 在前端展示准确率看板

