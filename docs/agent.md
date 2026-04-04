# Finance RAG Agent 设计

## 1. 文档目的

本文档基于以下材料，对本项目的 Agent 设计进行统一收敛，并明确后续实现方向：

- 根需求：[最初的需求文档.md](D:/PythonProject/Finance_Rag/最初的需求文档.md)
- 初版分析：[需求分析v1.md](D:/PythonProject/Finance_Rag/需求分析v1.md)
- 问题澄清与架构讨论：[problem.md](D:/PythonProject/Finance_Rag/problem.md)
- 需求分析：[requirements_analysis.md](D:/PythonProject/Finance_Rag/docs/requirements_analysis.md)
- HITL 设计：[human_in_the_loop.md](D:/PythonProject/Finance_Rag/docs/human_in_the_loop.md)
- 当前实现：[service.py](D:/PythonProject/Finance_Rag/finance_rag/agent/service.py)
- 当前澄清策略：[clarification.py](D:/PythonProject/Finance_Rag/finance_rag/agent/clarification.py)

目标不是再写一版“抽象架构愿景”，而是把需求、现状和下一步可落地的 Agent 方案统一成一个明确设计。

## 2. 需求结论

从最初需求和后续分析文档中，可以稳定提炼出 5 个约束：

1. 系统必须以银行年报问答为主场景，核心任务是报告检索、比较、分析和 Markdown 输出。
2. 系统必须具备长期记忆，用于保存语言、输出格式、常用对象、口径等偏好。
3. 系统必须具备 human-in-the-loop 能力，在问题宽泛、口径歧义、证据不足时先澄清。
4. 系统必须支持非报告类普通对话，至少要能承接问候、能力说明、简单引导，不应把所有输入都打到检索。
5. 交付目标是 MVP，不做重型审批流或复杂流程引擎，HITL 以“澄清式”实现为主。

这意味着系统入口至少要覆盖三类运行状态：

- `闲聊`
- `报告分析`
- `human-in-loop`

这里需要特别强调一点：
`human-in-loop` 不是一个和“闲聊”“报告分析”同层级的业务意图，而是一个跨越报告分析流程的对话控制状态。
但从工程实现上，把它提升为第一类运行状态是正确的，因为它决定当前回合是否继续检索、继续分析，还是优先等待用户补充信息。

因此，本项目推荐采用“三态单入口”设计，而不是“报告意图 + 若干散落布尔开关”的设计。

## 3. 当前实现评估

当前实现已经具备可用雏形，但还没有形成真正统一的 Agent 状态机。

### 3.1 当前已有能力

- `FinanceChatAgent` 已经串起了 memory、clarification、retrieval、answer generation。
- `ClarificationPolicy` 已经实现了检索前和检索后的两阶段 HITL 规则。
- `ReActAgent` 已被接入，能够在报告分析链路中执行 `get_user_memory -> build_agent_plan -> retrieve_financial_evidence -> answer`。
- session 中已经保存了：
  - `pending_query`
  - `pending_trigger_code`
  - `clarification_rounds`
  - `clarified_dimensions`

### 3.2 当前核心问题

当前实现与需求文档之间的主要偏差有 5 点。

1. 闲聊入口仍然依赖 `_is_casual_chat()` 规则分流。
   这说明“是否进入报告分析链路”仍由外层 heuristic 决定，而不是统一交给路由状态机。

2. `human-in-loop` 还不是显式状态，只是若干字段组合出来的隐式状态。
   当前代码能“挂起一个待澄清问题”，但没有明确的状态对象来表达：
   - 当前为什么挂起
   - 还缺什么信息
   - 用户回答后回到哪条任务链

3. `ReActAgent` 的职责边界不清。
   它当前只负责报告分析工具编排，但系统入口的第一层决策并不在 Agent 内。

4. 报告分析路径与普通对话路径没有统一的路由结果对象。
   当前从 `chat()` 进入后，会先走 `_is_casual_chat()`，否则再进入 HITL/检索流程。这里缺少一个统一的 `route_decision`。

5. `ReActAgent` 的 system prompt 当前要求“每次都先调 memory、再调 plan、再调 retrieval”。
   这对报告分析路径是合理的，但对闲聊并不适用，也不适合承担 HITL 状态管理。

### 3.3 结论

当前实现更准确的描述是：

- `外层规则路由`
- `HITL 规则策略`
- `报告分析用 ReActAgent`

它不是一个完整的“三态 Agent”，而是一个“可用 MVP + 部分 Agent 化”的系统。

## 4. 目标架构

推荐将本项目的 Agent 定义为：

“一个单入口、三态运行、以状态管理器为外层控制、以报告分析子 Agent 为核心执行单元的对话系统。”

整体结构如下：

```text
User Message
  -> Session State Manager
  -> Intent / State Router
  -> one of:
       1. Casual Chat
       2. Report Analysis
       3. Human-in-the-Loop
  -> Response
```

更细化后：

```text
用户消息
  -> 读取 session state
  -> 如果存在 pending clarification
       -> 进入 HITL 状态
       -> 解析本轮补充信息
       -> 回填原始任务
       -> 重新路由
  -> 否则执行 Router
       -> casual_chat
       -> report_analysis
  -> report_analysis 内部再执行
       -> memory hydrate
       -> pre-HITL check
       -> plan
       -> retrieval
       -> post-HITL check
       -> answer synthesis
```

## 5. 三态定义

### 5.1 `闲聊`

适用范围：

- 问候
- 寒暄
- 能力说明
- 使用方式引导
- 与报告事实无关的简单对话

设计要求：

- 不触发报告检索
- 不触发财务分析 plan
- 可以读取用户语言偏好，但不需要进入 RAG
- 回答应短、稳、清晰，并把用户引导回可支持的报告问答范围

典型输入：

- “你好”
- “你能做什么”
- “帮我介绍一下你”

### 5.2 `报告分析`

适用范围：

- 单报告问答
- 跨银行对比
- 跨年份对比
- 指标抽取
- 增长率计算
- 摘要和结论生成

设计要求：

- 必须绑定 memory 偏好
- 必须依赖检索证据，不得用先验知识编造答案
- 必须允许在流程中间转入 HITL
- 输出默认使用 Markdown，并附来源

典型输入：

- “Compare the financial situations of Standard Chartered and Citi in 2025”
- “比较两家银行 2025 的 revenue 和 net profit growth rate”
- “总结 Citi 2024 年报里的资本充足情况”

### 5.3 `human-in-loop`

适用范围：

- 问题缺银行
- 缺年份
- 缺指标
- 口径不明
- 问题过宽
- 检索结果为空或相关度低
- 比较题只找到单边证据
- 增长率题缺基准年份

设计要求：

- 这是显式状态，不是普通字符串拼接
- 必须记录当前待补全任务
- 每次只追问一个最关键问题
- 最多连续澄清 `2` 轮，超过后回退到“带假设作答”
- 用户明确说“直接回答”时允许跳过 HITL

## 6. 推荐的状态模型

建议新增统一的状态枚举和路由结果对象。

```python
from dataclasses import dataclass, field
from enum import Enum


class AgentMode(str, Enum):
    CASUAL_CHAT = "casual_chat"
    REPORT_ANALYSIS = "report_analysis"
    HUMAN_IN_LOOP = "human_in_loop"


@dataclass(slots=True)
class RouteDecision:
    mode: AgentMode
    reason: str
    confidence: float = 0.0


@dataclass(slots=True)
class PendingTask:
    original_query: str
    trigger_code: str
    missing_dimension: str
    partial_evidence: str = ""
    prior_route: str = "report_analysis"


@dataclass(slots=True)
class AgentSessionState:
    mode: AgentMode = AgentMode.CASUAL_CHAT
    clarification_rounds: int = 0
    clarified_dimensions: set[str] = field(default_factory=set)
    pending_task: PendingTask | None = None
```

这个模型相比当前实现有三个直接收益：

1. `HITL` 变成显式状态，而不是 `pending_query != ""` 的隐式判断。
2. 路由结果可观测，可记录日志，也便于后续评估准确率。
3. session 内保存的是“任务对象”，而不是只保存一段待拼接的 query 字符串。

## 7. 路由设计

### 7.1 路由原则

推荐采用“两段式路由”：

1. 外层状态路由器
2. 报告分析子工作流

外层状态路由器只做一件事：决定当前回合属于哪一种运行状态。
它不负责具体检索，不负责最终生成财务回答。

### 7.2 路由优先级

推荐优先级如下：

```text
pending HITL > report_analysis > casual_chat
```

原因：

- 只要 session 里有待澄清任务，本轮首先要被解释为“用户正在回复澄清问题”
- 报告类误判成闲聊的损失很大，因为会绕开证据链
- 闲聊误判成报告分析的损失较小，后续仍可通过无检索或轻回复兜底

### 7.3 路由实现建议

MVP 阶段不建议把所有状态控制都丢给单个 ReActAgent。
更稳的做法是：

- 外层使用一个轻量 LLM router 或结构化分类器
- 报告分析内部仍可使用 `ReActAgent`

推荐返回结构化结果：

```python
class RouterOutput(BaseModel):
    mode: Literal["casual_chat", "report_analysis"]
    reason: str
```

注意：
外层 router 不必直接输出 `human_in_loop`，因为 HITL 更可靠的触发源是 session 中是否有 `pending_task`，以及报告分析链路中的 pre/post clarification checks。

换句话说：

- `闲聊` / `报告分析` 由 router 判
- `human_in_loop` 由状态机判

这是本项目最合适的职责拆分。

## 8. 报告分析子 Agent 设计

报告分析建议继续保留 Agent 化，但只在 `REPORT_ANALYSIS` 模式下运行。

### 8.1 推荐职责

报告分析子 Agent 负责：

- 读取用户偏好
- 生成 analysis plan
- 生成 retrieval query
- 调用 retriever
- 组织答案
- 使用 Markdown 输出

不建议让它负责：

- 闲聊承接
- 会话状态持久化
- HITL session 管理

### 8.2 工具设计建议

建议报告分析子 Agent 至少有以下工具：

- `get_user_memory`
- `build_agent_plan`
- `retrieve_financial_evidence`
- `summarize_evidence`
- `compute_growth_metrics`

其中：

- `build_agent_plan` 负责把自然语言问题映射到标准化检索意图
- `retrieve_financial_evidence` 负责召回证据
- `compute_growth_metrics` 负责对增长率、同比等问题做结构化计算

### 8.3 对当前 ReActAgent 的调整建议

当前 `ReActAgent` system prompt 里写死了“每回合都要调用工具再回答”，这适合报告分析，但需要加两点约束：

1. 只有在 `REPORT_ANALYSIS` 模式下才实例化这个 Agent。
2. 检索前和检索后如果触发 HITL，直接中断该子流程，把控制权交回外层状态机。

因此，推荐流程应改为：

```text
router -> report_analysis
  -> pre_hitl_check
  -> if needs clarification: enter HUMAN_IN_LOOP
  -> else run report agent
       -> plan
       -> retrieve
  -> post_hitl_check
  -> if needs clarification: enter HUMAN_IN_LOOP
  -> else answer
```

## 9. HITL 设计收敛

`human_in_the_loop.md` 中的设计总体正确，建议保留其核心规则，并在 Agent 层做一次结构化收敛。

### 9.1 保留的规则

- 检索前触发：`P1-P6`
- 检索后触发：`R1-R5`
- 每次只问一个问题
- 最多连续澄清 2 轮
- Memory 可补全时跳过澄清
- 用户明确要求直接回答时跳过澄清

### 9.2 需要补强的点

当前 HITL 设计更像“规则库”，还缺一个“任务恢复模型”。

推荐在进入 HITL 时保存：

- 原始 query
- 已提取实体
- 已提取年份
- 已提取指标
- 已提取口径
- 已有 partial evidence
- 当前缺失维度
- 目标返回路径

用户回复后，不建议简单做：

```python
pending_query + "\nClarification: user_reply"
```

推荐改为：

```python
resolved_query = merge_pending_task_with_reply(pending_task, user_reply)
```

这里的 `merge_pending_task_with_reply()` 应该是结构化填槽，而不是纯文本拼接。

例如：

- 原问题：`Compare the financial situations of Standard Chartered and Citi in 2025`
- 触发：`P3`，缺 `comparison_dimension`
- 用户补充：`重点看盈利能力和资本充足`

恢复后的任务对象应是：

```python
{
  "entities": ["Standard Chartered", "Citi"],
  "years": ["2025"],
  "metrics": ["profitability", "capital_adequacy"],
  "original_query": "...",
}
```

而不是仅仅变成一段长文本。

## 10. 建议的数据结构变化

为了支撑三态设计，建议修改当前 agent 层的数据结构。

### 10.1 新增

- `AgentMode`
- `RouteDecision`
- `PendingTask`
- `StructuredClarificationContext`

### 10.2 调整

当前：

- `AgentSessionState.pending_query: str`
- `AgentSessionState.pending_trigger_code: str`

建议改为：

```python
pending_task: PendingTask | None
```

当前：

- `ClarificationResult`

建议扩展为：

```python
@dataclass(slots=True)
class ClarificationResult:
    needs_clarification: bool
    question: str = ""
    trigger_code: str = ""
    missing_dimension: str = ""
    partial_evidence: str = ""
```

这样在 session 中保存 pending task 时，信息是完整的。

## 11. 推荐流程

推荐将 `FinanceChatAgent.chat()` 调整为以下顺序：

```python
def chat(user_id: str, query: str, session_id: str = "default") -> AgentResponse:
    session = load_session(user_id, session_id)
    memory = self.memory.capture_from_message(user_id, query)

    # 1. 优先处理 pending HITL
    if session.pending_task is not None:
        resolved_query = self.hitl_resolver.resolve(session.pending_task, query, memory)
        session.pending_task = None
        session.mode = AgentMode.REPORT_ANALYSIS
        query = resolved_query

    # 2. 外层路由：闲聊 or 报告分析
    route = self.router.route(query=query, memory=memory)

    if route.mode == AgentMode.CASUAL_CHAT:
        session.mode = AgentMode.CASUAL_CHAT
        return self.casual_chat_handler.respond(query, memory)

    # 3. 报告分析前置 HITL
    pre = self.clarification.check_pre_retrieval(query, memory, session.clarified_dimensions)
    if pre.needs_clarification:
        session.mode = AgentMode.HUMAN_IN_LOOP
        session.pending_task = PendingTask(...)
        return clarification_response(pre)

    # 4. 报告分析执行
    session.mode = AgentMode.REPORT_ANALYSIS
    plan = self.plan_builder.build(query, memory)
    retrieval = self.retriever.retrieve(plan.retrieval_query)

    # 5. 报告分析后置 HITL
    post = self.clarification.check_post_retrieval(query, retrieval, memory)
    if post.needs_clarification:
        session.mode = AgentMode.HUMAN_IN_LOOP
        session.pending_task = PendingTask(...)
        return clarification_response(post)

    # 6. 生成答案
    return self.answer_generator.generate(query, memory, plan, retrieval)
```

这个流程满足三个关键目标：

- 闲聊不会打到检索
- 报告分析有完整证据链
- HITL 成为显式、可恢复、可观察的状态

## 12. 对当前代码的具体修改建议

### 12.1 第一阶段

先做最小重构，不改变整体模块边界。

建议事项：

1. 删除 `_is_casual_chat()` 作为最终路由依据，改成独立 `router.py`
2. 在 `agent/` 下新增：
   - `router.py`
   - `state.py`
   - `hitl_resolver.py`
3. 把 `pending_query` / `pending_trigger_code` 改成 `pending_task`
4. 保留 `ClarificationPolicy`，但扩展其返回结构
5. 先继续复用现有 `ReActAgent` 作为报告分析子 Agent

### 12.2 第二阶段

完成路由和状态化后，再优化报告分析链路。

建议事项：

1. 让 `build_agent_plan` 输出更结构化的比较任务
2. 对 comparison / growth 类题目做分步证据召回
3. 加入 `compute_growth_metrics`
4. 将 answer synthesis 与 evidence formatting 分离

### 12.3 不建议现在做的事

- 不建议把整个系统重写成多 Agent handoff 工作流
- 不建议把 HITL 扩展成审批流
- 不建议让单个 ReActAgent 同时承担闲聊、状态机和报告分析全部职责

这些都超出当前项目的 MVP 目标，也会让调试复杂度显著上升。

## 13. 最终推荐方案

本项目的最佳落地方案不是“纯 ReActAgent 决策一切”，而是：

- 外层：显式状态机
- 第一层：轻量 router 判断 `闲聊` / `报告分析`
- 中层：`human-in-loop` 作为显式会话状态
- 内层：报告分析子 Agent 负责 plan / retrieval / answer

用一句话概括：

“闲聊和报告分析由路由器决定，HITL 由状态机管理，报告分析内部再由 Agent 编排工具。”

这比当前实现更符合最初需求，也比“把所有事情都塞进一个 ReActAgent”更适合这个项目。

## 14. 验收标准

当以下场景全部成立时，可认为 Agent 设计已经符合本项目需求。

1. 输入“你好”时，系统进入 `闲聊`，不触发 retrieval。
2. 输入“比较渣打和花旗 2025 财务状况”时，系统进入 `报告分析`，并因问题过宽触发 `human-in-loop`。
3. 用户补充“重点看盈利能力和资本充足”后，系统能从 `human-in-loop` 恢复到原任务，而不是丢失上下文。
4. 输入“比较两家银行净利润增长率”时，系统会在缺口径时先澄清，口径明确后再检索。
5. 比较题缺单边证据时，系统能进入 `human-in-loop`，展示已有证据并询问是否继续。
6. 用户说“直接回答，不用问了”时，系统可以跳过澄清，并在回答中明确假设。
7. 所有报告类回答都附带银行、年份、页码或来源路径。

## 15. 结论

结合最初需求、需求分析文档、HITL 设计和当前实现，最终判断如下：

- 三态入口是必要的
- `human-in-loop` 必须成为显式状态
- 当前 `_is_casual_chat()` 规则路由应退出主设计
- `ReActAgent` 应保留，但只作为 `报告分析` 子流程的一部分

因此，`FinanceChatAgent` 的正确演进方向应是：

“从 heuristic router + partial agent，演进为 stateful router + HITL state + report-analysis sub-agent。”
