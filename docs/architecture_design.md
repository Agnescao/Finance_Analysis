# Finance RAG 架构设计

## 2. 设计背景

Finance RAG 面向银行年报分析，核心问题不是“让模型聊天”，而是“让系统围绕有限、明确、可引用的金融文档回答问题”。这类问题有几个典型特征：

- 输入中经常隐含结构化约束，例如银行、年份、指标、口径
- 用户未必一次把约束说清楚
- 只靠 LLM 总结容易丢数字、丢口径、丢年份
- 只靠向量检索又难以处理 compare、growth、summary 这些带有分析意图的问题

因此本项目采用分层设计：

- 上层 Agent 负责意图识别、澄清、状态管理和答案生成
- 下层 RAG 负责证据召回
- Memory 负责个性化偏好补全
- API/UI 负责交互和工程接入

## 3. 设计目标

### 3.1 功能目标

- 支持基于银行年报的问答、摘要与对比
- 支持 revenue、net profit、profit before tax、CET1、RoTE 等财务指标
- 支持两类典型任务：
  - annual report summary
  - numeric compare / growth compare
- 支持用户偏好复用
- 支持 human-in-the-loop 澄清

### 3.2 工程目标

- 没有外部依赖时仍能降级运行
- 检索层与业务层分离
- 可以独立替换 Memory、Retriever、LLM
- 保持本地可调试、可复现、可测试

### 3.3 非目标

- 当前不是生产级多租户平台
- 当前不做复杂审批流
- 当前不做大规模多数据源聚合
- 当前不追求通用金融知识问答，而是聚焦少量年报材料

## 4. 总体架构

```text
User / UI
  -> FastAPI / Streamlit
  -> FinanceChatAgent
       -> Memory Layer
       -> Clarification Policy
       -> Plan Builder
       -> Retriever
       -> Answer Generator
  -> Response with sources / trigger_code / plan
```

更细的运行视角如下：

```text
用户消息
  -> API / Streamlit 接入
  -> 读取会话状态
  -> 读取长期偏好 + 会话偏好
  -> casual chat / report analysis 路由
  -> 检索前 HITL
  -> 构建 AgentPlan
  -> Milvus hybrid retrieval
  -> 检索后 HITL
  -> LLM / fallback 生成答案
  -> 返回正文、来源、plan
```

### 4.1 Frontend / Backend 功能模块图

```mermaid
flowchart LR
    subgraph FE[Frontend]
        UI[Streamlit Chat UI]
        SessionView[Session List and Message View]
        InputBox[Chat Input]
        MetaView[Sources and Debug Panel]
    end

    subgraph BE[Backend]
        API[FastAPI API]
        Factory[App Factory]
        Agent[FinanceChatAgent]
        Clarify[Clarification Policy]
        Answer[Answer Generator]
    end

    subgraph Core[Core Services]
        Memory[Memory Layer]
        Retriever[Retriever]
        Milvus[Milvus Hybrid Search]
        LLM[LLM and ReAct Runtime]
    end

    UI --> SessionView
    UI --> InputBox
    UI --> MetaView
    InputBox --> API
    API --> Factory
    Factory --> Agent
    Agent --> Clarify
    Agent --> Memory
    Agent --> Retriever
    Agent --> Answer
    Retriever --> Milvus
    Agent --> LLM
    Answer --> LLM
    API --> UI
```

### 4.2 前后端交互时序图

```mermaid
sequenceDiagram
    participant U as User
    participant FE as Streamlit UI
    participant API as FastAPI /chat/stream
    participant AG as FinanceChatAgent
    participant MEM as Memory Layer
    participant HITL as Clarification Policy
    participant RET as Milvus Retriever
    participant GEN as Answer Generator

    U->>FE: Enter question
    FE->>API: POST /chat or /chat/stream
    API->>AG: chat(user_id, session_id, query)
    AG->>MEM: get_memory and update preferences
    AG->>HITL: pre-retrieval check

    alt clarification needed before retrieval
        HITL-->>AG: question + trigger_code
        AG-->>API: AgentResponse(needs_user_input=True)
        API-->>FE: clarification payload
        FE-->>U: render clarification question
    else continue retrieval
        AG->>RET: retrieve(plan.retrieval_query)
        RET-->>AG: RetrievalResult
        AG->>HITL: post-retrieval check

        alt clarification needed after retrieval
            HITL-->>AG: question + partial_evidence
            AG-->>API: AgentResponse(needs_user_input=True)
            API-->>FE: clarification payload
            FE-->>U: render clarification with partial evidence
        else answer generation
            AG->>GEN: generate(plan, retrieval, memory)
            GEN-->>AG: final answer
            AG-->>API: AgentResponse
            API-->>FE: status / delta / done
            FE-->>U: render final answer
        end
    end
```

## 5. 模块分层

### 5.1 `finance_rag.app`

职责：

- 提供 API 服务
- 提供 Streamlit 前端
- 提供命令行索引和解析入口
- 负责把配置装配成一个可运行的 agent

关键文件：

- `api.py`
  提供 `/health`、`/chat`、`/chat/stream`
- `streamlit_app.py`
  本地聊天界面
- `factory.py`
  将 `AppSettings` 组装成 `FinanceChatAgent`
- `parse_reports.py`
  执行 PDF -> MinerU 解析
- `index_reports.py`
  执行 MinerU 输出 -> Milvus 索引

### 5.2 `finance_rag.agent`

职责：

- 管理对话主流程
- 管理 session state
- 做 pre/post retrieval clarification
- 构建 plan
- 编排 ReAct 工具链
- 生成最终答案

关键文件：

- `service.py`
  项目当前最核心的服务层
- `clarification.py`
  澄清规则和触发条件

### 5.3 `finance_rag.memory`

职责：

- 保存用户长期偏好
- 提供会话回答时的统一 `MemoryRecord`
- 支持 Local JSON 和 Mem0 两种实现

关键文件：

- `service.py`
- `local_json.py`
- `mem0_adapter.py`

### 5.4 `finance_rag.rag`

职责：

- 发现报告
- 解析 PDF
- chunk 构建
- embedding 调用
- Milvus schema、写入、检索
- 本地 fallback retrieval

关键文件：

- `catalog.py`
- `chunking.py`
- `mineru_parser.py`
- `mineru_loader.py`
- `embeddings.py`
- `milvus_hybrid.py`
- `retriever.py`

## 6. 核心运行链路

### 6.1 在线问答链路

#### 步骤 1：接收请求

API 层接收：

- `user_id`
- `session_id`
- `message`

然后调用：

```python
agent.chat(user_id=..., query=..., session_id=...)
```

#### 步骤 2：会话状态处理

`FinanceChatAgent` 为每个 `(user_id, session_id)` 维护内存态的 `AgentSessionState`，当前保存的信息包括：

- `clarification_rounds`
- `clarified_dimensions`
- `pending_query`
- `pending_trigger_code`
- `session_preferences`

如果上轮处于待澄清状态，本轮先尝试把用户回复合并回原始问题。

#### 步骤 3：Memory 读取和偏好更新

系统先读取长期记忆，再把当前消息里显式声明的偏好写回：

- 长期偏好：本地 JSON / Mem0
- 会话偏好：只在当前 session 生效

最终形成 `effective_memory_record`，供后续 plan、clarification 和 answer generation 使用。

#### 步骤 4：路由

当前实现有一个轻量路由：

- casual chat
- annual report analysis

casual chat 直接走简短回复，不触发检索。

#### 步骤 5：检索前澄清

`ClarificationPolicy.check_pre_retrieval()` 会在进入 RAG 之前判断：

- 是否缺银行
- 是否缺年份
- 是否问题过宽
- 是否利润口径不清
- 是否年份超出知识库范围

如果命中，就返回 `AgentResponse(needs_user_input=True)`，并保存：

- `pending_query`
- `pending_trigger_code`

#### 步骤 6：Plan 构建

如果不需要澄清，系统构建 `AgentPlan`：

- `original_query`
- `retrieval_query`
- `language`
- `output_format`
- `answer_style`
- `caliber`
- `preferred_metrics`
- `expected_entities`
- `expected_years`

这一步是从自然语言问题映射到可检索任务的关键。

#### 步骤 7：RAG 检索

优先使用 `MilvusHybridRetriever`，失败时退回 `ReportRetriever`。

Milvus hybrid retrieval 的关键策略：

- dense semantic search + sparse BM25 search
- metadata filter：`bank / year / source_type`
- query rewrite
- compare / growth / summary 场景下自动提高候选集规模
- 检索后对银行覆盖率和相关度做重排与补全

#### 步骤 8：检索后澄清

`ClarificationPolicy.check_post_retrieval()` 会判断：

- 没有结果
- 分数过低
- compare 题只召回单边银行
- growth 题缺同比基准
- 证据不足以支撑稳定回答

若触发，系统返回澄清问题，并可附带 `partial_evidence`。

#### 步骤 9：答案生成

最终答案由 `AnswerGenerator` 生成。当前实现包含两级策略：

1. LLM 生成
   使用 plan、memory、retrieval 共同构造 prompt
2. deterministic fallback
   当 LLM 不可用或异常时，输出一个包含结论、证据和来源的保底答案

一个重要设计点是：

- 对 summary 类问题，如果 LLM 输出丢数字，系统会把 metric snapshot 自动拼回去

这保证了回答不会只剩抽象措辞。

### 6.2 离线索引链路

```text
data/reports/*.pdf
  -> MinerUPdfParser
  -> data/mineru/
  -> MinerUContentLoader
  -> FinancialChunkBuilder
  -> OpenAIEmbeddingClient
  -> MilvusCollectionManager / MinerUMilvusIndexer
  -> finance_reports_v1
```

步骤如下：

1. `ReportCatalog` 发现 `data/reports/` 下的 PDF
2. `MinerUPdfParser` 调用 MinerU 解析 PDF
3. `MinerUContentLoader` 读取解析结果
4. `FinancialChunkBuilder` 构造 chunk，并打上指标标签
5. `OpenAIEmbeddingClient` 生成 dense embedding
6. `MilvusCollectionManager` 建库并写入
7. `MilvusHybridRetriever` 在查询时执行 hybrid retrieval

### 6.3 Data Ingestion 流程图

```mermaid
flowchart TD
    A[data/reports PDF files] --> B[ReportCatalog.discover]
    B --> C[parse_reports.py or index_reports.py]
    C --> D[MinerUPdfParser]
    D --> E[data/mineru outputs]
    E --> F[MinerUContentLoader]
    F --> G[FinancialChunkBuilder]
    G --> H[Chunk metadata enrichment]
    H --> I[Metric tag detection]
    I --> J[OpenAIEmbeddingClient]
    G --> K[Chunk text]
    J --> L[Dense embeddings]
    K --> M[MilvusCollectionManager]
    L --> M
    M --> N[Milvus collection finance_reports_v1]
    N --> O[MilvusHybridRetriever]

    subgraph Meta[Stored metadata]
        M1[bank]
        M2[year]
        M3[source_type]
        M4[page_label]
        M5[section_title]
        M6[metric_tags]
        M7[has_table and has_numbers]
    end

    H --> M1
    H --> M2
    H --> M3
    H --> M4
    H --> M5
    H --> M6
    H --> M7
```

### 6.4 Data Ingestion 说明

- `parse_reports.py` 只负责 `PDF -> MinerU` 解析输出
- `index_reports.py` 负责 `MinerU 输出 -> chunk -> embedding -> Milvus` 写入
- chunk 在入库前会补齐金融检索需要的 metadata
- 在线检索时，`MilvusHybridRetriever` 直接基于这些 metadata 和 embedding 执行 hybrid retrieval

## 7. 数据模型

### 7.1 Agent 数据模型

#### `AgentPlan`

用于表示一次问答的标准化检索意图。

#### `AgentResponse`

用于向 API/UI 返回：

- `message`
- `needs_user_input`
- `sources`
- `trigger_code`
- `partial_evidence`
- `plan`

#### `AgentSessionState`

用于保存会话态澄清上下文和 session-level 偏好。

### 7.2 Retrieval 数据模型

#### `RetrievedChunk`

字段包含：

- `chunk_id`
- `doc_id`
- `bank`
- `year`
- `report_type`
- `source_type`
- `path`
- `page_label`
- `section_title`
- `chunk_kind`
- `metric_tags`
- `has_table`
- `has_numbers`
- `excerpt`
- `score`

#### `RetrievalResult`

封装：

- query
- documents
- strategy
- chunks

### 7.3 Memory 数据模型

Memory 返回统一的 `MemoryRecord`，包含：

- `preferences`
- `semantic_memories`

其作用是把结构化偏好和语义记忆统一注入 Agent。

## 8. 检索层设计

### 8.1 为什么不用“纯向量检索”

金融问答不是普通 FAQ。用户问：

- `Compare the financial situations of Standard Chartered and Citi in 2024`
- `Compare the revenue and net profit growth rates`
- `can you summary 2024 annual reports`

这类问题需要：

- 强 metadata filter
- 指标词扩展
- 多银行 coverage 保证
- 某些场景下跨年份基准补全

因此系统没有把 retrieval 简化成：

```text
user query -> top_k chunks
```

而是采用：

```text
query understanding
  -> query rewrite
  -> metadata filter
  -> hybrid retrieval
  -> rebalance / rerank
  -> retrieval result
```

### 8.2 Milvus schema

Milvus 中的核心字段包括：

- 主键和文档身份：`chunk_id`, `doc_id`
- 文档元数据：`bank`, `year`, `report_type`, `source_type`, `source_path`
- 页面元数据：`page_start`, `page_end`, `page_label`, `section_title`
- 结构化特征：`metric_tags`, `has_table`, `has_numbers`
- 检索字段：`text`, `dense_embedding`, `sparse_embedding`

其中：

- `dense_embedding` 用于语义检索
- `sparse_embedding` 由 Milvus BM25 function 生成

### 8.3 Query rewrite 原则

对 summary / compare / growth 类问题，系统会主动在检索 query 中扩展：

- 指标同义词
- 财务术语
- 银行与年份约束

例如 growth 问题通常不能只搜一个年份，而要围绕目标年份找可同比的证据。

## 9. Memory 设计

### 9.1 双层记忆

当前设计采用双层记忆：

1. `LocalJsonMemory`
   适合确定性、结构化偏好，例如：
   - language
   - output_format
   - answer_style
   - preferred_year
   - preferred_entities
   - preferred_metrics
   - caliber
2. `Mem0MemoryAdapter`
   适合语义偏好和隐式习惯，例如：
   - 用户习惯先看结论
   - 用户经常关注 revenue 与 net profit
   - 用户经常比较 Citi 与 Standard Chartered

### 9.2 设计原因

只用 Local JSON 不够灵活，只用 Mem0 又不够稳定和可控，因此采用组合方案：

- 结构化字段由规则稳定提取
- 语义偏好由 Mem0 补充

## 10. HITL 设计

### 10.1 设计原则

- 每轮只追问一个最关键问题
- 优先在检索前阻断无效检索
- 在证据不足时允许检索后再追问
- 最多连续澄清 `2` 轮
- 避免同会话反复问相同维度

### 10.2 当前实现方式

当前实现仍然是轻量的 session-based HITL，而不是完整状态机：

- 通过 `pending_query` 保存原始问题
- 通过 `pending_trigger_code` 保存触发原因
- 通过 `clarified_dimensions` 防止重复追问

这已经足够支撑 MVP，但从架构上看，后续更适合升级为显式 `PendingTask` 模型。

## 11. ReActAgent 的角色

当前代码已经接入 LlamaIndex ReAct runtime，但定位是“报告分析子流程编排器”，而不是整个系统的顶层控制器。

ReAct 工具链主要负责：

- 读 memory
- build plan
- retrieve evidence
- 组织工具执行

系统仍然保留外层控制：

- 会话状态
- HITL 触发
- 最终 answer regeneration

这样做的原因是：

- casual chat 不应该强制走完整工具链
- HITL 是对话控制问题，不适合完全交给 ReAct
- 最终答案需要更可控地保留数字和来源

## 12. 配置设计

统一通过 `AppSettings` 读取环境变量，配置分为几类：

- 基础路径：`data_dir`, `reports_dir`, `mineru_dir`
- LLM：`FINANCE_RAG_LLM_*`
- embedding：`FINANCE_RAG_EMBED_*`
- Milvus：`FINANCE_RAG_MILVUS_*`
- MinerU：`FINANCE_RAG_MINERU_*`
- HITL：`FINANCE_RAG_ENABLE_HITL`, `FINANCE_RAG_MAX_CLARIFICATION_ROUNDS`

设计原则：

- 有默认值，保证本地可起
- 初始化失败时尽量自动降级

## 13. 可运维性设计

### 13.1 启动方式

- `start_backend_local.ps1`
- `start_frontend_local.ps1`
- `debug_local.py`

### 13.2 可观测性

项目大量使用 `logging` 输出关键事件，包括：

- route
- retrieval_query
- retrieval strategy
- top chunks
- HITL 触发
- response preview

这些日志对排查“明明召回到了数字，但最终回答没体现”这类问题非常关键。

### 13.3 测试

当前已有的主要测试覆盖：

- agent service
- Mem0 adapter
- Milvus hybrid retrieval

这为后续重构提供了基本回归保护。

## 14. 当前架构优点

- 分层清楚，业务逻辑没有直接写进 UI
- Memory、Retriever、Answer Generation 已经解耦
- 有完整的离线索引链路
- 对 compare / summary / growth 这类金融问题做了专门优化
- 具备从日志定位问题的能力

## 15. 当前架构短板

### 15.1 session state 仍是进程内存

当前 `AgentSessionState` 保存在 agent 实例的内存里：

- 重启后丢失
- 不适合多 worker
- 不适合多实例部署

### 15.2 HITL 还不是显式任务对象

虽然已经可用，但 `pending_query + trigger_code` 仍偏轻量，不利于复杂恢复。

### 15.3 数值抽取与计算层还不够独立

很多 compare / growth 问题仍依赖：

- 检索召回质量
- prompt 质量
- fallback snapshot 拼接

后续更理想的是把“结构化数值抽取”和“财务计算”拆成单独的 domain layer。

### 15.4 文档解析质量仍受 PDF 结构影响

年报中的：

- 多页表
- 脚注
- 页眉页脚
- 复杂版式

仍然会影响 chunk 质量和数值提取质量。

## 16. 推荐演进方向

### 第一阶段

- 将 session state 持久化
- 把 HITL 升级为显式 `PendingTask`
- 继续增强 query rewrite 和 rerank

### 第二阶段

- 引入独立的 financial metric extraction 层
- 对 compare / growth 题做结构化计算
- 引入更强的 answer template 和 evidence assembler

### 第三阶段

- 接入更多银行与年份
- 建立离线评测集
- 加入 retrieval / answer quality dashboard

## 17. 结论

Finance RAG 当前最合适的架构定义是：

“一个以年报证据检索为核心、以 Agent 负责对话控制和答案生成、以 Memory 提供偏好补全、以 HITL 保证问题清晰度的垂直金融 RAG 系统。”

这套设计不是为了追求最复杂的 Agent 框架，而是为了在金融年报分析这个场景下，让系统尽可能：

- 少胡说
- 少丢数字
- 少误解用户问题
- 易于调试和持续演进
