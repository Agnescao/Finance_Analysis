# Human-in-the-Loop 设计文档

## 1. 概述

Finance RAG 采用"澄清式 Human-in-the-Loop"策略：当用户问题模糊、证据不足或口径存在歧义时，系统优先向用户提问澄清，而不是猜测或编造答案。

HITL 的目标是在最少打扰用户的前提下，确保回答的准确性和可追溯性。

## 2. 触发位置

HITL 在 Agent 层触发，分两个阶段：

```
用户消息
    │
    ▼
  Memory 读取偏好
    │
    ▼
  ┌──────────────────────┐
  │ ① 检索前判断          │ ← 省 API 调用，快速拦截
  │   需要澄清?           │
  └──────┬───────────────┘
         │
    是 ──┤── → 返回澄清问题（不调用 RAG）
         │
    否 ──┤
         ▼
  ┌──────────────────────┐
  │ RAG 检索              │
  └──────┬───────────────┘
         │
         ▼
  ┌──────────────────────┐
  │ ② 检索后判断          │ ← 证据质量不足时拦截
  │   证据充分?           │
  └──────┬───────────────┘
         │
    否 ──┤── → 返回澄清问题（附带已有部分证据）
         │
    是 ──┤
         ▼
  ┌──────────────────────┐
  │ LLM 生成回答          │
  └──────────────────────┘
```

## 3. 阶段一：检索前触发

在调用 RAG 之前，基于用户消息 + Memory 偏好判断是否需要澄清。这一阶段不消耗 embedding 或 Milvus 资源。

### 3.1 触发条件

| 编号 | 触发条件 | 判断逻辑 | 示例消息 |
|---|---|---|---|
| P1 | 无银行指定 + 无偏好记忆 | query 中无银行名 且 Memory 中 `preferred_entities` 为空 | "利润增长率是多少" |
| P2 | 无年份指定 + 无偏好记忆 | query 中无年份 且 Memory 中 `preferred_year` 为空 | "SC 的 revenue" |
| P3 | 问题过于宽泛 | query 含"财务状况"/"financial situation" 等泛化词且无具体指标 | "比较两家银行的财务状况" |
| P4 | 口径歧义 | query 含 profit/net profit 但未指定 reported/underlying 且 Memory 中 `caliber` 为空 | "net profit growth rate" |
| P5 | 指标不明确 | query 含"表现"/"performance" 等泛化词且无具体指标名 | "SC 表现怎么样" |
| P6 | 年份超出范围 | query 中年份不在 [2024, 2025] 范围内 | "2023 年的数据" |

### 3.2 对应的澄清问题

| 编号 | 澄清问题 |
|---|---|
| P1 | "请问您想查哪家银行？Standard Chartered、Citi，还是两家对比？" |
| P2 | "请问您想查哪一年？2024 还是 2025？" |
| P3 | "请明确比较维度：盈利能力、收入增长、资本充足、资产质量，还是股东回报？" |
| P4 | "请确认利润口径：reported profit 还是 underlying/adjusted profit？" |
| P5 | "请明确您关注的指标，例如 revenue、net profit、CET1、RoTE？" |
| P6 | "当前知识库仅包含 2024 和 2025 年报。是否改为查询这两年？" |

### 3.3 Memory 可跳过澄清

如果 Memory 中已有对应偏好，则不触发澄清，直接用偏好补全 query。

```
用户: "利润增长率是多少"
Memory: {preferred_entities: "standard chartered, citi", preferred_year: "2025"}
→ 不触发 P1、P2
→ 直接补全为 "SC vs Citi 2025 vs 2024 profit growth rate"

用户: "利润增长率是多少"
Memory: {}
→ 触发 P1: "请问您想查哪家银行？"
```

```
用户: "net profit growth rate"
Memory: {caliber: "underlying"}
→ 不触发 P4
→ 直接用 underlying 口径检索

用户: "net profit growth rate"
Memory: {caliber 为空}
→ 触发 P4: "请确认口径：reported 还是 underlying？"
```

### 3.4 多条件同时触发时的优先级

当多个条件同时满足时，只问最关键的一个问题，避免一次抛出多个问题。

优先级排序：

```
P1 (无银行) > P2 (无年份) > P3 (过于宽泛) > P4 (口径歧义) > P5 (指标不明确) > P6 (年份超范围)
```

原因：银行和年份是 Milvus filter 的核心字段，缺失会导致检索结果过于分散。

## 4. 阶段二：检索后触发

RAG 检索完成后，根据检索结果质量判断是否需要澄清。

### 4.1 触发条件

| 编号 | 触发条件 | 判断逻辑 | 示例场景 |
|---|---|---|---|
| R1 | 检索结果为空 | `len(chunks) == 0` | Milvus 中无匹配数据 |
| R2 | 检索分数过低 | `max(chunk.score for chunk in chunks) < 0.3` | 检索到内容但相关度很低 |
| R3 | 单边证据 | 比较题中只找到一家银行的 chunks | 问 SC vs Citi 但只找到 SC 数据 |
| R4 | 年份缺失 | 增长率题只找到一年的数据 | 问 growth rate 但只有 2025 无 2024 |
| R5 | 口径冲突 | 同一指标在不同 chunks 中出现明显不同的数字 | reported vs underlying 数字混在一起 |

### 4.2 对应的澄清问题

| 编号 | 澄清问题 |
|---|---|
| R1 | "未找到相关数据。请确认银行名称和年份是否正确，或尝试更具体的问题。" |
| R2 | "找到的内容相关度较低，可能不够准确。请尝试更具体的问题，例如指定具体指标或年份。" |
| R3 | "仅找到 {found_bank} 的数据，未找到 {missing_bank} 的相关内容。是否仅展示已有数据？" |
| R4 | "仅找到 {found_year} 年数据，缺少 {missing_year} 年作为增长率基准。是否仅展示绝对值？" |
| R5 | "找到多个利润数字（可能混合了 reported 和 underlying 口径）。请确认使用哪个口径，或是否需要分别展示。" |

### 4.3 检索后触发的特殊处理

与检索前不同，检索后触发时已经有部分证据。此时的澄清应附带已有信息：

```
Agent 回复:
  "仅找到 Standard Chartered 2025 的 revenue 数据（Operating income: $X bn, 
   来源: Annual Report p.42），但未找到 Citi 对应数据。
   
   是否仅展示 Standard Chartered 的数据，还是需要我尝试其他检索方式？"
```

## 5. 不触发澄清的情况

以下情况直接回答，不进入 HITL：

| 场景 | 原因 |
|---|---|
| 问题明确: "SC 2025 revenue 是多少" | 银行、年份、指标都明确 |
| Memory 可补全: "利润增长率" + Memory 有完整偏好 | 偏好已覆盖缺失信息 |
| 简单事实查询: "Citi 2025 CET1 ratio" | 无歧义 |
| 用户刚回答过同类澄清 | 避免重复提问 |
| 用户明确说"不用问了，直接回答" | 尊重用户意愿 |

## 6. 澄清轮次限制

```
最多连续澄清 2 轮。
第 3 轮如果仍不明确 → 用已有信息 + 系统默认值尽力回答，并标注假设。
```

示例：

```
Round 1:
  用户: "比较利润"
  Agent: "请问查哪家银行？"
  用户: "都看看"

Round 2:
  Agent: "请明确指标：revenue 还是 net profit？"
  用户: "都要"

→ 不再追问（已达 2 轮上限）
→ 直接用以下假设回答:
   - 银行: Standard Chartered + Citi
   - 指标: revenue + net_profit
   - 年份: 系统默认（最新可用年份）
   - 口径: 系统默认（reported）
→ 回答中标注: "以下基于 reported 口径，如需 underlying 请说明。"
```

## 7. 澄清与 Memory 的协作

### 7.1 澄清回答写入 Memory

用户对澄清问题的回答包含明确偏好，应同时写入 LocalJson 和 Mem0：

```
Agent: "请确认口径：reported 还是 underlying？"
用户: "underlying"

→ LocalJson: caliber = "underlying"
→ Mem0: mem0.add("用户选择了 underlying 口径", user_id=user_id)
→ 下次遇到同类问题不再触发 P4
```

### 7.2 澄清历史避免重复

Agent 应记录当前会话中已澄清过的维度，避免同一会话内重复提问：

```
Session 内状态:
  clarified_dimensions: set = {"caliber", "entities"}

→ 本次会话内不再触发 P1（银行已澄清）和 P4（口径已澄清）
```

### 7.3 Memory 偏好变化触发提醒（非澄清）

当用户的当前消息与 Memory 中的长期偏好冲突时，不阻断流程，但在回答中附带提醒：

```
Memory: caliber = "underlying"
当前消息: "用 reported 口径比较"

→ 不触发澄清（用户已明确指定）
→ 本次用 reported 口径
→ 回答末尾附带: "注意：本次使用 reported 口径，与您通常偏好的 underlying 口径不同。"
```

## 8. 实现接口

### 8.1 ClarificationPolicy

```python
@dataclass
class ClarificationResult:
    needs_clarification: bool
    question: str = ""
    trigger_code: str = ""          # P1-P6 或 R1-R5
    partial_evidence: str = ""      # 检索后触发时附带的已有证据

class ClarificationPolicy:
    def check_pre_retrieval(
        self,
        query: str,
        memory: MemoryRecord,
        clarified: set[str],        # 本会话已澄清的维度
    ) -> ClarificationResult

    def check_post_retrieval(
        self,
        query: str,
        retrieval: RetrievalResult,
        memory: MemoryRecord,
    ) -> ClarificationResult
```

### 8.2 Agent 调用流程

```python
class FinanceChatAgent:
    def chat(self, user_id: str, query: str) -> AgentResponse:
        memory_record = self.memory.capture_from_message(user_id, query)

        # 阶段一：检索前判断
        pre_check = self.clarification.check_pre_retrieval(
            query, memory_record, self._clarified_dims
        )
        if pre_check.needs_clarification:
            return AgentResponse(
                message=pre_check.question,
                needs_user_input=True,
                trigger_code=pre_check.trigger_code,
            )

        # RAG 检索
        retrieval = self.retriever.retrieve(query, preferences=memory_record.preferences)

        # 阶段二：检索后判断
        post_check = self.clarification.check_post_retrieval(
            query, retrieval, memory_record
        )
        if post_check.needs_clarification:
            return AgentResponse(
                message=post_check.question,
                needs_user_input=True,
                trigger_code=post_check.trigger_code,
                partial_evidence=post_check.partial_evidence,
            )

        # LLM 生成
        answer = self.llm.generate(query, retrieval, memory_record)
        return AgentResponse(message=answer, needs_user_input=False)
```

## 9. 触发条件判断伪代码

### 9.1 检索前判断

```python
def check_pre_retrieval(self, query, memory, clarified):
    lowered = query.lower()
    prefs = memory.preferences

    # P1: 无银行
    if "entities" not in clarified:
        has_bank_in_query = any(b in lowered for b in ["standard chartered", "citi", "sc"])
        has_bank_in_memory = bool(prefs.get("preferred_entities"))
        if not has_bank_in_query and not has_bank_in_memory:
            return ClarificationResult(
                needs_clarification=True,
                question="请问您想查哪家银行？Standard Chartered、Citi，还是两家对比？",
                trigger_code="P1",
            )

    # P2: 无年份
    if "year" not in clarified:
        has_year_in_query = bool(re.search(r"\b20\d{2}\b", query))
        has_year_in_memory = bool(prefs.get("preferred_year"))
        if not has_year_in_query and not has_year_in_memory:
            return ClarificationResult(
                needs_clarification=True,
                question="请问您想查哪一年？2024 还是 2025？",
                trigger_code="P2",
            )

    # P3: 过于宽泛
    broad_terms = ["财务状况", "financial situation", "overall performance", "整体表现"]
    if any(term in lowered for term in broad_terms):
        has_specific_metric = any(m in lowered for m in [
            "revenue", "profit", "income", "cet1", "rote", "收入", "利润"
        ])
        if not has_specific_metric:
            return ClarificationResult(
                needs_clarification=True,
                question="请明确比较维度：盈利能力、收入增长、资本充足、资产质量，还是股东回报？",
                trigger_code="P3",
            )

    # P4: 口径歧义
    if "caliber" not in clarified:
        has_profit = any(t in lowered for t in ["profit", "net income", "利润", "净利"])
        has_caliber_in_query = any(t in lowered for t in [
            "reported", "underlying", "adjusted", "statutory"
        ])
        has_caliber_in_memory = bool(prefs.get("caliber"))
        if has_profit and not has_caliber_in_query and not has_caliber_in_memory:
            return ClarificationResult(
                needs_clarification=True,
                question="请确认利润口径：reported profit 还是 underlying/adjusted profit？",
                trigger_code="P4",
            )

    # P6: 年份超范围
    years = re.findall(r"\b(20\d{2})\b", query)
    valid_years = {"2024", "2025"}
    if years and not any(y in valid_years for y in years):
        return ClarificationResult(
            needs_clarification=True,
            question=f"当前知识库仅包含 2024 和 2025 年报。是否改为查询这两年？",
            trigger_code="P6",
        )

    return ClarificationResult(needs_clarification=False)
```

### 9.2 检索后判断

```python
def check_post_retrieval(self, query, retrieval, memory):
    chunks = retrieval.chunks

    # R1: 结果为空
    if not chunks:
        return ClarificationResult(
            needs_clarification=True,
            question="未找到相关数据。请确认银行名称和年份是否正确，或尝试更具体的问题。",
            trigger_code="R1",
        )

    # R2: 分数过低
    max_score = max((c.score for c in chunks), default=0)
    if max_score < 0.3:
        return ClarificationResult(
            needs_clarification=True,
            question="找到的内容相关度较低。请尝试更具体的问题，例如指定具体指标或年份。",
            trigger_code="R2",
        )

    # R3: 单边证据（比较题）
    is_comparison = self._is_comparison_query(query)
    if is_comparison:
        banks_found = {c.bank for c in chunks}
        expected_banks = self._extract_banks(query, memory)
        missing = expected_banks - banks_found
        if missing and banks_found:
            found = ", ".join(banks_found)
            missed = ", ".join(missing)
            return ClarificationResult(
                needs_clarification=True,
                question=f"仅找到 {found} 的数据，未找到 {missed} 的相关内容。是否仅展示已有数据？",
                trigger_code="R3",
            )

    # R4: 增长率题缺年份
    is_growth = any(t in query.lower() for t in ["growth", "增长", "同比"])
    if is_growth:
        years_found = {c.year for c in chunks}
        if len(years_found) < 2:
            found_year = ", ".join(years_found)
            return ClarificationResult(
                needs_clarification=True,
                question=f"仅找到 {found_year} 年数据，缺少对比基准年份。是否仅展示绝对值？",
                trigger_code="R4",
            )

    return ClarificationResult(needs_clarification=False)
```

## 10. 与前端的交互

### 10.1 CLI

```
You: 比较利润
Agent: 请确认利润口径：reported profit 还是 underlying/adjusted profit？
You: underlying
Agent: [正常回答，使用 underlying 口径]
```

### 10.2 Streamlit

```
澄清问题以特殊样式展示（如黄色背景 info box）:
  st.info("请确认利润口径：reported profit 还是 underlying/adjusted profit？")

提供快捷按钮:
  col1, col2 = st.columns(2)
  col1.button("Reported")
  col2.button("Underlying")

用户点击后自动作为回复发送。
```

## 11. 配置项

| 配置 | 默认值 | 说明 |
|---|---|---|
| `max_clarification_rounds` | `2` | 最大连续澄清轮次 |
| `min_retrieval_score` | `0.3` | 检索后触发 R2 的分数阈值 |
| `enable_hitl` | `true` | 是否启用 HITL（关闭后直接用默认值回答） |

## 12. 边界约束

- 澄清问题使用用户偏好的语言（`language` 字段）
- 每轮只问一个问题，不一次抛出多个
- 最多 2 轮澄清，超过后用默认值回答并标注假设
- 用户明确说"不用问了"/"直接回答" → 跳过所有澄清
- 澄清回答写入 Memory，避免跨会话重复提问
