# Finance RAG

Finance RAG 是一个面向银行年报问答与对比分析的本地项目。当前版本围绕 `Standard Chartered` 和 `Citi` 的年报与 10-K 构建，提供以下能力：

- 基于年报片段的问答、摘要和对比分析
- 混合检索：Milvus dense + BM25 sparse hybrid retrieval
- 用户偏好记忆：本地结构化偏好 + 可选 Mem0 语义记忆
- Human-in-the-loop 澄清：在问题缺少年份、银行、比较维度或证据不足时先追问
- FastAPI 后端 + Streamlit 前端
- MinerU 解析 PDF，支持重新索引到 Milvus

项目不是一个通用聊天机器人，而是一个面向金融报告分析的垂直 RAG 系统。

## 1. 项目定位

这个仓库解决的是一类非常具体的问题：

- 用户会问银行年报相关问题，例如摘要、同比增长、两家银行对比、某个财务指标解释
- 问题通常包含银行、年份、指标、口径这些结构化约束，但用户不一定一次说清楚
- 回答需要尽量基于证据，不希望模型凭常识泛泛而谈

因此项目采用了“检索优先、澄清优先、数字优先”的设计原则：

- 先做 query planning 和 metadata filter，再检索
- 缺信息时优先澄清，而不是直接生成
- 能保留具体数字时，不用笼统描述替代

## 2. 当前能力

当前代码已经具备以下可运行能力：

- 从 `data/reports/` 发现 PDF 报告
- 使用 MinerU 将 PDF 解析到 `data/mineru/`
- 将解析后的 chunk 写入 Milvus 集合
- 在问答时根据银行、年份、指标构造检索 query
- 对摘要类和增长率类问题扩展关键财务术语
- 对比较问题做 bank coverage 补全和重排序
- 在 agent 层管理 Memory、HITL、检索、答案生成
- 通过 FastAPI 提供 `/chat` 和 `/chat/stream`
- 通过 Streamlit 提供本地聊天界面

## 3. 系统架构

高层架构分为四层：

1. `app`
   提供 API、CLI、Streamlit UI、索引入口和本地调试入口。
2. `agent`
   管理对话状态、澄清逻辑、问题规划、ReAct 工具链编排和最终答案生成。
3. `memory`
   保存用户长期偏好与会话期偏好，支持 Local JSON 和 Mem0 两种后端。
4. `rag`
   负责报告发现、MinerU 解析、chunk 构建、embedding、Milvus 建库和混合检索。

更详细的设计说明见 [docs/architecture_design.md](docs/architecture_design.md)。

## 4. 目录结构

```text
finance_rag/
  app/
    api.py               FastAPI 后端
    streamlit_app.py     Streamlit 前端
    factory.py           组装 agent / memory / retriever
    parse_reports.py     PDF -> MinerU 输出
    index_reports.py     MinerU 输出 -> Milvus
    debug_local.py       本地调试入口
  agent/
    service.py           主对话服务、会话状态、答案生成
    clarification.py     澄清策略与触发规则
  memory/
    service.py           记忆层统一入口
    local_json.py        本地偏好存储
    mem0_adapter.py      Mem0 适配
  rag/
    catalog.py           报告发现与元数据
    chunking.py          chunk 构建与指标标签
    embeddings.py        embedding 客户端
    mineru_parser.py     MinerU 调用封装
    mineru_loader.py     MinerU 输出读取
    milvus_hybrid.py     Milvus schema / index / hybrid retrieval
    retriever.py         本地 fallback retriever
data/
  reports/               原始 PDF 报告
  mineru/                MinerU 解析输出
  mem0/                  Mem0 本地数据
  user_memory.json       本地用户偏好
docs/
  architecture_design.md 架构设计
  requirements_analysis.md
  agent.md
  human_in_the_loop.md
  memory_design.md
  milvus_schema.md
scripts/
  start_backend_local.ps1
  start_frontend_local.ps1
  stop_backend_local.ps1
  stop_frontend_local.ps1
  index_report.ps1
tests/
  test_agent_service.py
  test_mem0_adapter.py
  test_milvus_hybrid.py
```

## 5. 运行环境

建议环境：

- Windows + PowerShell
- Python `3.12.x`
- 已安装并可用的 Milvus
- 可用的 LLM / embedding API

当前依赖见 `requirements.txt`：

- `openai==2.30.0`
- `pymilvus==2.6.11`
- `mineru[all]==3.0.7`
- `mem0ai==1.0.9`
- `streamlit==1.56.0`
- `llama-index==0.14.19`
- `pydantic==2.12.5`

## 6. 安装

```powershell
C:\Users\LeiCao\python312\python.exe -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 7. 环境变量

项目启动时会自动加载仓库根目录下的 `.env`。下面是最常用的一组变量：

```env
FINANCE_RAG_USER_ID=demo-user
FINANCE_RAG_LANGUAGE=zh

FINANCE_RAG_LLM_MODEL=gpt-4.1-mini
FINANCE_RAG_LLM_API_KEY=your_llm_key
FINANCE_RAG_LLM_BASE_URL=https://xiaoai.plus/v1

FINANCE_RAG_EMBED_MODEL=text-embedding-v3
FINANCE_RAG_EMBED_API_KEY=your_embed_key
FINANCE_RAG_EMBED_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
FINANCE_RAG_EMBED_DIM=1024

FINANCE_RAG_ENABLE_MILVUS=true
FINANCE_RAG_MILVUS_URI=tcp://127.0.0.1:19530
FINANCE_RAG_MILVUS_USER=root
FINANCE_RAG_MILVUS_PASSWORD=Milvus
FINANCE_RAG_MILVUS_DB=default
FINANCE_RAG_MILVUS_COLLECTION=finance_reports_v1

FINANCE_RAG_ENABLE_MEM0=true

FINANCE_RAG_ENABLE_HITL=true
FINANCE_RAG_MAX_CLARIFICATION_ROUNDS=2
FINANCE_RAG_MIN_RETRIEVAL_SCORE=0.3

FINANCE_RAG_ENABLE_MINERU=true
FINANCE_RAG_MINERU_CMD=mineru
FINANCE_RAG_MINERU_BACKEND=pipeline
FINANCE_RAG_MINERU_METHOD=auto
FINANCE_RAG_MINERU_LANG=en
FINANCE_RAG_MINERU_FORCE_REPARSE=false
```

说明：

- 如果不启用 Mem0，系统会自动退回到 `data/user_memory.json`
- 如果 Milvus 初始化失败，系统会退回本地 metadata fallback retriever
- 如果没有配置 LLM API key，ReActAgent 不会启用，但基本流程仍可运行

## 8. 数据准备

### 8.1 放置原始报告

将 PDF 报告放到：

```text
data/reports/
```

当前项目主要围绕以下材料：

- Standard Chartered 2024 Annual Report
- Standard Chartered 2025 Annual Report
- Citi 2024 Annual Report
- Citi 2025 10-K / Annual Report

### 8.2 解析 PDF

```powershell
.\.venv\Scripts\python.exe -m finance_rag.app.parse_reports
```

只解析单个文件：

```powershell
.\.venv\Scripts\python.exe -m finance_rag.app.parse_reports --file standard-chartered-2025-annual-report
```

或使用脚本：

```powershell
.\scripts\index_report.ps1 standard-chartered-2025-annual-report
```

注意：`index_report.ps1` 是“单报告重建索引”的快捷脚本，内部调用的是 `index_reports --file ... --skip-parse --append --replace-docs`。

### 8.3 构建 / 更新 Milvus 索引

```powershell
.\.venv\Scripts\python.exe -m finance_rag.app.index_reports
```

只索引单个文件：

```powershell
.\.venv\Scripts\python.exe -m finance_rag.app.index_reports --file citi-2024-annual-report
```

常用参数：

- `--skip-parse`：只使用已有的 MinerU 输出，不重新解析 PDF
- `--append`：在现有集合上增量更新
- `--replace-docs`：先删除同 `doc_id` 的旧 chunk，再写入
- `--delete-docs-only`：只删除，不重建

## 9. 启动项目

### 9.1 启动后端

```powershell
.\scripts\start_backend_local.ps1
```

等价于：

```powershell
.\.venv\Scripts\python.exe -m uvicorn finance_rag.app.api:app --host 127.0.0.1 --port 8000
```

### 9.2 启动前端

```powershell
.\scripts\start_frontend_local.ps1
```

前端默认地址：

- `http://127.0.0.1:8501`

后端默认地址：

- `http://127.0.0.1:8000`

### 9.3 本地调试

```powershell
.\.venv\Scripts\python.exe -m finance_rag.app.debug_local
```

推荐断点位置：

- `finance_rag/app/api.py`
- `finance_rag/app/factory.py`
- `finance_rag/agent/service.py`
- `finance_rag/agent/clarification.py`
- `finance_rag/rag/milvus_hybrid.py`

## 10. 对外接口

### `GET /health`

返回：

```json
{"status":"ok"}
```

### `POST /chat`

请求：

```json
{
  "user_id": "demo-user",
  "session_id": "default",
  "message": "Compare the financial situations of Standard Chartered and Citi in 2024"
}
```

响应字段：

- `message`
- `needs_user_input`
- `sources`
- `trigger_code`
- `partial_evidence`
- `plan`

### `POST /chat/stream`

使用 `application/x-ndjson` 返回流式状态：

- `status`
- `delta`
- `done`

## 11. 检索与回答流程

一次完整问答的主链路如下：

1. API 接收消息
2. `factory.build_agent()` 组装 `memory + retriever + agent`
3. `FinanceChatAgent.chat()` 读取会话状态
4. 如果存在 pending clarification，先合并用户补充信息
5. 读取长期偏好与会话期偏好
6. 识别 casual chat 或 annual-report analysis
7. 进入检索前 HITL 校验
8. 构建 `AgentPlan`
9. 执行 Milvus hybrid retrieval
10. 进入检索后 HITL 校验
11. 由 `AnswerGenerator` 生成最终回答
12. 返回正文、来源、trigger code 和 plan

对摘要、增长率和 compare 类问题，系统会在检索 query 中主动补入高频财务指标词，例如：

- `revenue`
- `net profit`
- `profit before tax`
- `operating income`
- `cet1`
- `rote`
- `capital`
- `asset quality`

## 12. Memory 设计

Memory 层由两部分组成：

1. `LocalJsonMemory`
   存储确定性的结构化偏好，例如语言、输出格式、偏好年份、常看银行、常用指标、财务口径。
2. `Mem0MemoryAdapter`
   存储较弱结构化的语义偏好与跨会话分析习惯。

优先级大致为：

`当前消息显式指定 > 会话偏好 > 长期结构化偏好 > 语义记忆 > 系统默认值`

## 13. HITL 设计

HITL 主要在两个时点触发：

1. 检索前
   例如缺银行、缺年份、问题过宽、利润口径不明确。
2. 检索后
   例如证据为空、只找到单边银行、增长率缺对比基准年、召回分数过低。

当前实现已经支持：

- 最多连续澄清 `2` 轮
- 保存 `pending_query` 和 `pending_trigger_code`
- 记忆已澄清维度，避免同一会话重复追问
- 用户在补充信息后继续回到原问题链路

## 14. 测试

运行核心测试：

```powershell
python -m unittest tests.test_agent_service tests.test_milvus_hybrid tests.test_mem0_adapter
```

如果只跑主要回归用例：

```powershell
python -m unittest tests.test_agent_service tests.test_milvus_hybrid
```

## 15. 关键文档

- [docs/architecture_design.md](docs/architecture_design.md)
- [docs/requirements_analysis.md](docs/requirements_analysis.md)
- [docs/agent.md](docs/agent.md)
- [docs/human_in_the_loop.md](docs/human_in_the_loop.md)
- [docs/memory_design.md](docs/memory_design.md)
- [docs/milvus_schema.md](docs/milvus_schema.md)

## 16. 当前限制

当前版本仍有这些边界：

- 主要围绕少量银行和少量年度报告，知识库规模仍小
- 某些报告中的表格、脚注和多页表在 PDF 解析后仍可能丢信息
- 增长率与跨年对比在证据不足时仍依赖澄清或回退逻辑
- 会话状态目前保存在进程内存中，不是外部持久化 session store
- ReActAgent 依赖 `llama_index` 和可用的 LLM API；缺少时会自动降级

## 17. 后续建议

如果继续演进，优先级建议是：

1. 将 session state 从进程内存迁移到持久化存储
2. 为增长率和多指标 compare 引入结构化计算层
3. 增强 chunk 级数值抽取与跨页表格处理
4. 为更多银行和年份扩展 schema、指标映射和测试集
5. 增加离线评测与检索质量监控
