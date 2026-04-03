# Memory Layer 设计文档

## 1. 概述

Finance RAG 的记忆层负责捕获和复用用户的长期偏好与隐式行为模式，使系统在跨会话场景下能持续提供个性化回答。

记忆层采用双层架构：

- **LocalJsonMemory** — 结构化偏好存储（key-value），正则提取，立即生效
- **Mem0 Semantic Memory** — 语义记忆，LLM 自动提取隐式模式，跨会话召回

两层互补，Mem0 不可用时自动降级到纯 LocalJson。

## 2. 架构

```
UserPreferenceMemory (service.py)
├── LocalJsonMemory                    ← 结构化偏好
│   └── data/user_memory.json
└── Mem0MemoryAdapter                  ← 语义记忆（可选）
    ├── Vector Store: Qdrant (本地)
    │   └── data/mem0/qdrant/
    ├── Embedder: qwen text-embedding-v3
    │   └── DashScope API (dims=1024)
    └── LLM: gpt-4.1-mini
        └── xiaoai.plus proxy
```

## 3. 模型配置

| 组件 | Provider | Model | Endpoint |
|---|---|---|---|
| Mem0 LLM | OpenAI-compatible | gpt-4.1-mini | https://xiaoai.plus/v1 |
| Mem0 Embedder | OpenAI-compatible | text-embedding-v3 | https://dashscope.aliyuncs.com/compatible-mode/v1 |
| Mem0 Vector Store | Qdrant | — | 本地文件存储 (data/mem0/qdrant/) |

Embedding 维度：1024

## 4. LocalJsonMemory 结构化偏好

### 4.1 字段定义

| 字段 | 类型 | 示例值 | 触发条件 |
|---|---|---|---|
| `language` | str | `zh` / `en` | 消息含中文字符或"英文"/"English" |
| `output_format` | str | `markdown` / `markdown_table` / `bullet_points` | 消息含"markdown"、"表格"、"分点" |
| `answer_style` | str | `concise` / `detailed` / `conclusion_first` | 消息含"简洁"、"详细"、"先给结论" |
| `preferred_year` | str | `2025` | 消息含年份 |
| `preferred_entities` | str | `standard chartered, citi` | 消息含银行名 |
| `preferred_metrics` | str | `revenue, net_profit` | 消息含指标关键词 |
| `caliber` | str | `reported` / `underlying` / `adjusted` | 消息含口径关键词 |

### 4.2 提取规则

- 正则 + 关键词匹配，从用户消息中提取
- 最新值覆盖旧值
- 无匹配时不更新，保留上次偏好
- 按 `user_id` 隔离存储

### 4.3 存储格式

```json
{
  "demo-user": {
    "language": "zh",
    "output_format": "markdown_table",
    "answer_style": "conclusion_first",
    "preferred_year": "2025",
    "preferred_entities": "standard chartered, citi",
    "preferred_metrics": "revenue, net_profit",
    "caliber": "reported"
  }
}
```

## 5. Mem0 语义记忆

### 5.1 职责

捕获 LocalJson 正则无法提取的隐式偏好和行为模式：

- 分析风格偏好（"先结论后分析"）
- 跨会话对比上下文（"上次查了 SC CET1，这次问 Citi 的"）
- 常用对比维度（"用户最关注 revenue 和 net profit"）
- 纠错历史（"用户纠正过口径偏好"）

### 5.2 Mem0 内部工作机制

Mem0 的核心能力是**用 LLM 自动提取用户偏好**，而不是简单的关键词匹配。

#### 5.2.1 写入机制（`mem0.add()`）

当调用 `mem0.add(message, user_id=user_id)` 时，Mem0 内部执行以下流程：

```
用户消息: "请用markdown表格输出，我比较关注revenue和net profit，用reported口径"
                    │
                    ▼
        ┌─────────────────────────────────┐
        │  Mem0 内部调用 LLM (gpt-4.1-mini) │
        │                                 │
        │  内部 Prompt 大致为:              │
        │  "Extract important facts and   │
        │   preferences from this message │
        │   that should be remembered     │
        │   for future conversations."    │
        └─────────────────────────────────┘
                    │
                    ▼
        LLM 提取出多条独立记忆:
        ├── "User prefers markdown table output format"
        ├── "User focuses on revenue and net profit metrics"
        └── "User prefers reported caliber for financial data"
                    │
                    ▼
        每条记忆 → Embedding (text-embedding-v3)
                    │
                    ▼
        向量存入 Qdrant (data/mem0/qdrant/)
```

关键点：**是 LLM 在判断什么值得记住**，不是我们写规则。Mem0 的 LLM 会自动过滤掉不重要的内容（如寒暄、重复信息），只保留有意义的偏好和事实。

#### 5.2.2 读取机制（`mem0.search()`）

```
Agent 需要了解用户偏好
                    │
                    ▼
        mem0.search("user preferences for output style,
                     format, metrics, financial caliber",
                    user_id="demo-user", limit=5)
                    │
                    ▼
        Query → Embedding (text-embedding-v3)
                    │
                    ▼
        Qdrant 向量相似度搜索
                    │
                    ▼
        返回 top-5 最相关记忆:
        ├── "User prefers markdown table output format"
        ├── "User focuses on revenue and net profit metrics"
        ├── "User prefers reported caliber"
        ├── "User corrected from reported to adjusted profit last time"
        └── "User prefers conclusion-first analysis style"
```

#### 5.2.3 更新与去重机制

Mem0 不是简单追加记忆，它会自动处理冲突和去重：

```
已有记忆: "User prefers reported caliber"
新消息:   "以后都用 underlying 口径"
                    │
                    ▼
        Mem0 内部 LLM 判断:
        ├── 新事实: "User prefers underlying caliber"
        ├── 检测到与已有记忆冲突
        └── 更新已有记忆 → "User prefers underlying caliber"
            (不会同时保留两条矛盾记忆)
```

去重示例：

```
已有记忆: "User prefers markdown table format"
新消息:   "还是用表格输出吧"
                    │
                    ▼
        Mem0 内部 LLM 判断:
        ├── 新事实: "User prefers table format"
        ├── 与已有记忆语义重复
        └── 不新增记忆，保留原条目
```

#### 5.2.4 各类偏好的提取示例

| 用户原始消息 | Mem0 LLM 提取的记忆 | 偏好类型 |
|---|---|---|
| "请用markdown表格" | "User prefers markdown table format" | output format |
| "简洁一点" | "User prefers concise answers" | prompt style |
| "先给结论再分析" | "User prefers conclusion-first analysis style" | prompt style |
| "我主要看revenue和CET1" | "User focuses on revenue and CET1 metrics" | preferred datasets |
| "用underlying口径" | "User prefers underlying caliber for profit metrics" | preferred datasets |
| "比较SC和Citi 2025" | "User is comparing Standard Chartered and Citi for 2025" | context |
| "不对，应该是adjusted" | "User corrected to adjusted profit metric" | preference correction |
| "每次都把来源页码列出来" | "User wants source page numbers cited in every answer" | output format |
| "我不需要看免责声明" | "User does not want disclaimer text in responses" | prompt style |

#### 5.2.5 为什么需要双层（LocalJson + Mem0）

单靠 Mem0 有两个问题：

1. **延迟和成本** — 每次读写都需要 LLM + Embedding API 调用
2. **概率性** — LLM 提取不是 100% 确定的，可能遗漏或误提取

```
LocalJson (毫秒级, 免费, 确定性):
  用户说 "2025" → 正则匹配 → preferred_year = "2025" → 立即生效
  用户说 "citi" → 正则匹配 → preferred_entities = "citi" → 立即生效

Mem0 (秒级, 需要 API 调用, 概率性):
  用户说 "我喜欢先看结论再看数据"
  → LLM 提取 → embedding → 存储 (约 1-2 秒)
  下次 search 时 → embedding → 相似度搜索 → 返回 (约 0.5-1 秒)
```

因此：
- **确定性偏好**（语言、年份、银行名、指标名）→ LocalJson 正则提取，快且准
- **模糊偏好**（分析风格、隐式习惯、纠错历史、跨会话上下文）→ Mem0 LLM 提取，灵活但慢

两层合并后传给 Agent，Agent 在构造 LLM prompt 时注入这些偏好作为 system context。

### 5.4 Mem0 配置

```python
Memory.from_config({
    "vector_store": {
        "provider": "qdrant",
        "config": {
            "collection_name": "finance_rag_memory",
            "path": "data/mem0/qdrant",
            "embedding_model_dims": 1024,
        },
    },
    "llm": {
        "provider": "openai",
        "config": {
            "model": "gpt-4.1-mini",
            "api_key": "<LLM_API_KEY>",
            "openai_base_url": "https://xiaoai.plus/v1",
        },
    },
    "embedder": {
        "provider": "openai",
        "config": {
            "model": "text-embedding-v3",
            "api_key": "<QWEN_API_KEY>",
            "openai_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "embedding_dims": 1024,
        },
    },
})
```

### 5.5 读写流程

写入：

```
用户消息 → capture_from_message(user_id, message)
  ├── 正则提取结构化字段 → LocalJsonMemory.update_preferences()
  └── mem0.add(message, user_id=user_id)  → Mem0 LLM 自动提取语义记忆
```

读取：

```
Agent 需要记忆 → get_preferences(user_id)
  ├── LocalJsonMemory.get_preferences()
  │     → {"language": "zh", "caliber": "reported", ...}
  └── mem0.search("user preferences for style, format, metrics, entities",
  │               user_id=user_id, limit=5)
  │     → ["用户偏好先结论后分析", "用户关注 CET1 指标", ...]
  └── 合并为 MemoryRecord(preferences={...}, semantic_memories=[...])
```

## 6. 场景用例

### Case 1: 输出偏好记忆

```
Session 1:
  用户: "请用markdown表格输出"
  → LocalJson: output_format = "markdown_table"
  → Mem0: "用户偏好 markdown 表格格式输出"

Session 2:
  用户: "SC 2025 revenue 是多少"
  → Agent 读取记忆，自动用表格格式输出
```

### Case 2: 口径偏好记忆

```
Session 1:
  用户: "用 underlying profit 来比较"
  → LocalJson: caliber = "underlying"
  → Mem0: "用户偏好 underlying 口径而非 reported"

Session 3:
  用户: "比较两家银行的 net profit"
  → Agent 读取记忆，默认用 underlying 口径，并在输出中标注
```

### Case 3: 隐式分析模式记忆

LocalJson 无法捕获，仅 Mem0 可处理：

```
Session 1:
  用户: "先给我结论，再展开分析"
  → Mem0: "用户偏好结论先行的分析风格"

Session 2:
  用户: "SC vs Citi revenue growth"
  → Agent 读取 Mem0，先写结论再展开数据
```

### Case 4: 跨会话对比上下文

```
Session 1:
  用户: "SC 2025 CET1 ratio 是多少"
  → Mem0: "用户查询了 SC 2025 CET1 ratio"

Session 2:
  用户: "Citi 的呢？"
  → 纯 RAG 无法理解"的呢"指什么
  → Mem0 搜索到上次查了 SC CET1
  → Agent 理解为 "Citi 2025 CET1 ratio"
```

### Case 5: 常用对比维度记忆

```
多次会话中用户反复问 revenue 和 net profit:
  → Mem0 积累: "用户最关注 revenue 和 net profit 两个指标"

后续用户问: "比较两家银行 2025 年表现"
  → Agent 读取记忆，优先从 revenue 和 net profit 维度展开
```

### Case 6: 语言切换记忆

```
Session 1: 用户全程用中文
Session 2: 用户全程用英文
Session 3: 用户发中文

→ Mem0: "用户中英文混用，但最近偏好中文"
→ LocalJson: language = "zh" (最后一次)
→ Agent 用中文回答
```

### Case 7: 纠错 / 偏好修正

```
Session 1:
  Agent 用 reported profit 回答
  用户: "不对，我要的是 adjusted profit"
  → Mem0: "用户纠正过口径，偏好 adjusted 而非 reported"
  → LocalJson: caliber = "adjusted"

后续会话自动使用 adjusted 口径
```

### Case 8: 记忆冲突处理

```
Mem0 记录: "用户偏好 underlying 口径"
当前消息: "用 reported 口径比较"

→ 当前消息优先级 > 记忆
→ 本次用 reported，但不覆盖长期偏好
→ 只有用户明确说"以后都用 reported"才更新 LocalJson
```

## 7. 优先级规则

当多个来源的偏好冲突时，按以下优先级处理：

```
当前消息显式指定 > LocalJson 结构化偏好 > Mem0 语义记忆 > 系统默认值
```

系统默认值：

| 字段 | 默认值 |
|---|---|
| `language` | `zh` |
| `output_format` | `markdown` |
| `answer_style` | `detailed` |
| `caliber` | `reported` |
| `preferred_year` | 最新可用年份 |

## 8. 多用户隔离

- LocalJsonMemory: 按 `user_id` 作为 JSON 顶层 key 隔离
- Mem0: 按 `user_id` 参数隔离（Mem0 原生支持）
- MVP 阶段使用固定 `user_id = "demo-user"`

## 9. 边界约束

### 9.1 记忆容量

- Mem0 search 限制 `limit=5`，避免 context 过长
- LocalJson 字段数固定，不会无限增长

### 9.2 记忆过期

- MVP 阶段不做自动过期
- 后续可考虑：
  - `preferred_year` 按日历年自动更新
  - Mem0 记忆按时间衰减权重

### 9.3 敏感信息

- 不存储用户 API key、密码等敏感信息
- 不存储用户个人身份信息
- 仅存储与金融分析偏好相关的内容

### 9.4 降级策略

```
Mem0 可用 → 双层记忆（LocalJson + Mem0）
Mem0 不可用（网络/API 错误）→ 纯 LocalJson
LocalJson 文件损坏 → 重建空 JSON，从零开始
```

## 10. 环境变量

| 变量 | 默认值 | 用途 |
|---|---|---|
| `FINANCE_RAG_ENABLE_MEM0` | `false` | 是否启用 Mem0 语义记忆 |
| `FINANCE_RAG_LLM_API_KEY` | — | LLM API key (gpt-4.1-mini) |
| `FINANCE_RAG_LLM_BASE_URL` | `https://xiaoai.plus/v1` | LLM API endpoint |
| `FINANCE_RAG_LLM_MODEL` | `gpt-4.1-mini` | LLM 模型名 |
| `FINANCE_RAG_EMBED_API_KEY` | — | Embedding API key (qwen) |
| `FINANCE_RAG_EMBED_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | Embedding endpoint |
| `FINANCE_RAG_EMBED_MODEL` | `text-embedding-v3` | Embedding 模型名 |
| `FINANCE_RAG_EMBED_DIM` | `1024` | Embedding 维度 |

## 11. 与 Agent 层的接口

Agent 通过 `UserPreferenceMemory` 统一访问记忆层：

```python
class UserPreferenceMemory:
    def get(self, user_id: str) -> MemoryRecord
    def capture_from_message(self, user_id: str, message: str) -> MemoryRecord
```

返回的 `MemoryRecord` 包含：

```python
@dataclass
class MemoryRecord:
    user_id: str
    preferences: dict[str, Any]        # LocalJson 结构化偏好
    semantic_memories: list[str]        # Mem0 语义记忆条目
```

Agent 在构造 LLM prompt 时，将 `preferences` 和 `semantic_memories` 注入 system context，指导回答风格和内容选择。

## 12. Memory 与 RAG 检索的关联设计

用户偏好在三个阶段影响 RAG 系统的行为：检索前、检索中、检索后（生成）。

```
用户消息 → Memory 读取偏好 → ① 检索前(query构造) → ② 检索中(rerank) → ③ 检索后(LLM生成)
```

### 12.1 阶段一：检索前 — 偏好影响 query 构造

用户偏好用于补全模糊 query、扩展检索术语、构造 Milvus metadata filter。

示例：

```
用户问: "比较两家银行的利润"
Memory 返回: preferred_year="2025", caliber="underlying",
             preferred_entities="standard chartered, citi"

没有偏好时的 query:
  → "比较两家银行的利润"
  → 不知道哪两家、哪一年、什么口径

有偏好后的 query rewriting:
  → "Standard Chartered Citi 2025 underlying profit net income"
  → Milvus filter: bank in ["Standard Chartered", "Citi"]
                   AND year in [2025]
                   AND source_type == "pdf"
```

偏好字段到检索参数的映射：

| 偏好字段 | 影响检索的方式 |
|---|---|
| `preferred_entities` | → Milvus `bank in [...]` filter |
| `preferred_year` | → Milvus `year in [...]` filter；增长率题自动补充上一年 |
| `caliber` | → query rewriting（underlying → 扩展对应银行术语） |
| `preferred_metrics` | → query rewriting（revenue → operating income, total revenues...） |
| Mem0: "上次查了 SC CET1" | → 补全模糊 query（"Citi 的呢" → "Citi 2025 CET1"） |

口径到术语的扩展规则：

```
caliber = "reported":
  revenue → "operating income" (SC), "total revenues net of interest expense" (Citi)
  net_profit → "reported profit attributable to ordinary shareholders" (SC),
               "Citigroup net income" (Citi)

caliber = "underlying":
  net_profit → "underlying profit" (SC), "adjusted net income" (Citi)
```

增长率题的自动补年：

```
用户问: "SC 2025 revenue growth"
preferred_year = "2025"
→ 自动构造两个子查询:
   ├── bank=SC, year=2025, metric=revenue
   └── bank=SC, year=2024, metric=revenue  ← 自动补充上一年
```

### 12.2 阶段二：检索中 — 偏好影响 rerank

检索返回候选 chunks 后，用偏好对结果做加权和平衡。

```
Milvus hybrid search → 15 candidate chunks

Rerank 规则:
  - metric_tags 含用户 preferred_metrics 的 chunk → +2 分
  - has_table=True 且用户 output_format=table → +1 分
  - 确保每家 preferred_entity 至少有 2 个 chunk（balanced retrieval）
  - source_priority 高的 chunk 优先

→ 最终选出 top-5 chunks
```

偏好字段到 rerank 的映射：

| 偏好字段 | 影响 rerank 的方式 |
|---|---|
| `output_format=markdown_table` | → 优先选 `has_table=True` 的 chunk |
| `preferred_metrics` | → 优先选 `metric_tags` 匹配的 chunk |
| `preferred_entities` | → balanced retrieval，确保每家银行都有证据 |
| Mem0: "用户关注 CET1" | → `metric_tags` 含 capital 的 chunk 加权 |

### 12.3 阶段三：检索后 — 偏好影响 LLM 生成

检索到的 chunks 作为 context，偏好注入 LLM 的 system prompt。

System prompt 构造：

```python
system_prompt = f"""You are a financial analyst assistant.

## User Preferences
- Language: {preferences.get('language', 'zh')}
- Output format: {preferences.get('output_format', 'markdown')}
- Answer style: {preferences.get('answer_style', 'detailed')}
- Financial caliber: {preferences.get('caliber', 'reported')}
- Preferred metrics: {preferences.get('preferred_metrics', 'revenue, net_profit')}

## Semantic Memory
{chr(10).join(f'- {m}' for m in semantic_memories)}

## Instructions
- Answer in the user's preferred language
- Use the specified financial caliber when discussing profit metrics
- Format output according to user's preferred format
- If answer_style is "conclusion_first", lead with the conclusion then expand
- If caliber is "underlying", map to each bank's specific terminology:
  - SC: "underlying profit"
  - Citi: "adjusted net income"
- Always cite source: bank, year, page number
- If evidence is insufficient, say so rather than fabricate numbers
"""
```

User prompt 构造：

```python
user_prompt = f"""Based on the following retrieved evidence, answer the user's question.

## Retrieved Evidence
{formatted_chunks}

## User Question
{query}
"""
```

偏好字段到生成行为的映射：

| 偏好字段 | 影响生成的方式 |
|---|---|
| `language` | → 回答语言（中文/英文） |
| `output_format` | → markdown / markdown_table / bullet_points |
| `answer_style` | → concise（简短）/ detailed（详细）/ conclusion_first（先结论） |
| `caliber` | → 在回答中标注口径，使用对应术语 |
| `preferred_metrics` | → 优先展开用户关注的指标 |
| Mem0: "先结论后分析" | → 强化结论先行的输出结构 |
| Mem0: "不需要免责声明" | → 省略 disclaimer 段落 |

### 12.4 完整流程示例

```
用户: "比较利润增长率"

Step 1 — 读取 Memory
  LocalJson: {language: "zh", caliber: "underlying",
              preferred_entities: "standard chartered, citi",
              preferred_year: "2025", output_format: "markdown_table"}
  Mem0: ["用户偏好先结论后分析", "用户关注 revenue 和 net profit"]

Step 2 — Query 构造（偏好 → 检索前）
  原始 query: "比较利润增长率"
  补全后: "Standard Chartered Citi 2025 2024 underlying profit
           net income profit attributable growth rate"
  Milvus filter: bank in ["Standard Chartered", "Citi"]
                 AND year in [2024, 2025]
                 AND source_type == "pdf"

Step 3 — 检索 + Rerank（偏好 → 检索中）
  Milvus hybrid search → 15 candidate chunks
  Rerank:
    - metric_tags 含 net_profit 的 chunk +2 分
    - has_table=True 的 chunk +1 分（用户偏好表格）
    - 确保 SC 和 Citi 各至少 2 个 chunk（balanced）
  → 最终选出 top-5 chunks

Step 4 — LLM 生成（偏好 → 检索后）
  System prompt 注入:
    - language=zh → 用中文回答
    - caliber=underlying → 用 underlying profit 口径
    - output_format=markdown_table → 输出表格
    - answer_style=conclusion_first → 先写结论
    - Mem0: "先结论后分析" → 强化结论先行
  LLM 输出:

    渣打银行 2025 年 underlying profit 增长率高于花旗。

    | 银行 | 2024 Underlying Profit | 2025 Underlying Profit | 增长率 |
    |---|---|---|---|
    | Standard Chartered | $X bn | $Y bn | Z% |
    | Citi | $A bn | $B bn | C% |

    数据来源:
    - Standard Chartered Annual Report 2025, p.42
    - Standard Chartered Annual Report 2024, p.38
    - Citi 10-K 2025, p.118
    - Citi Annual Report 2024, p.95

    口径说明: 使用 underlying profit 口径。
    SC = underlying profit; Citi = adjusted net income。
```

### 12.5 偏好未命中时的降级策略

当偏好信息不完整时，按以下规则降级：

```
preferred_entities 为空 → 不加 bank filter，全库检索
preferred_year 为空    → 不加 year filter，全库检索
caliber 为空           → 默认 "reported"
output_format 为空     → 默认 "markdown"
language 为空          → 检测用户消息语言，默认 "zh"
Mem0 不可用            → 仅使用 LocalJson 偏好
所有偏好为空           → 纯 RAG 检索 + 系统默认 prompt
```
