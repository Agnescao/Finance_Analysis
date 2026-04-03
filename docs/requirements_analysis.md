# Finance RAG Chatbot 需求分析

## 1. 文档信息

- 项目名称：Finance RAG Chatbot with LlamaIndex + Mem0
- 编写日期：2026-04-01
- 当前目标交付日期：2026-04-04（本周六）
- 项目目录：`D:\PythonProject\Finance_Rag`

## 2. 项目目标

构建一个基于 `LlamaIndex + Mem0` 的金融问答聊天机器人，满足以下目标：

1. 支持基于银行年报的 RAG 问答。
2. 支持记忆用户的长期偏好和个性化信息，例如：
   - prompt 风格
   - 输出格式偏好
   - 偏好的数据集或年份
   - 偏好的比较维度和财务指标
3. 采用 Agent 框架，并具备 human-in-the-loop 能力，在问题歧义较大时先向用户澄清。
4. 使用 Standard Chartered 和 Citi 的 2024、2025 年度报告作为主要知识库。
5. 输出结果优先支持 Markdown 格式，适配演示和后续二次集成。

## 3. 用户需求拆解

### 3.1 核心业务需求

系统需要支持以下典型问题：

- Compare the financial situations of Standard Chartered and Citi in 2025.
- Compare the revenue and net profit growth rate of Standard Chartered vs Citi.
- Output the result in a markdown format.

从这些问题可抽象出 4 类能力：

1. 文档检索能力
   - 能从四份核心年报中召回相关片段。
   - 能同时处理跨公司、跨年份比较。
2. 指标抽取与标准化能力
   - 能定位并统一 revenue、net profit 等指标口径。
   - 能计算增长率并输出结构化对比。
3. 个性化记忆能力
   - 能记住用户长期偏好，而不是只依赖当前对话上下文。
4. 智能澄清能力
   - 当用户问题过宽或指标定义不清时，优先澄清后再回答。

### 3.2 用户偏好记忆需求

Mem0 应用于“用户长期偏好”，而不是替代 RAG 文档知识库。建议记忆以下信息：

- 语言偏好：中文 / 英文
- 回答风格：简洁 / 详细 / 先结论后分析
- 输出格式：Markdown 表格、分点、摘要、标题层级
- 数据范围偏好：优先 2025、是否默认比较 2024 vs 2025
- 指标偏好：revenue、net profit、RoTE、CET1、资产质量等
- 数据口径偏好：reported / underlying / adjusted
- 常用对象偏好：Standard Chartered、Citi 或固定对比两家

### 3.3 Human-in-the-loop 需求

本期建议采用“澄清式 human-in-the-loop”作为 MVP：

- 当问题过于宽泛时，先提问澄清，而不是直接作答。
- 当财务口径存在歧义时，先确认定义。
- 当召回证据不足时，提示用户限定年份、公司或指标。

示例：

- 用户问：`Compare the financial situations of Standard Chartered and Citi in 2025`
  - 系统应先追问：要重点比较盈利能力、资本充足、收入增长、资产质量，还是股东回报？
- 用户问：`Compare the net profit growth rate`
  - 系统应进一步确认：是否按 reported net profit 口径比较？

## 4. 数据范围与知识库

### 4.1 指定数据源

本项目当前明确的数据源如下：

- Standard Chartered 2025 Annual Report 页面
  - <https://www.sc.com/en/investors/financial-results/annual-report/>
- Standard Chartered 2025 Annual Report PDF
  - <https://www.sc.com/en/uploads/sites/66/content/docs/standard-chartered-plc-2025-annual-report.pdf>
- Standard Chartered 2024 Annual Report PDF
  - <https://www.sc.com/en/uploads/sites/66/content/docs/standard-chartered-plc-full-year-2024-report.pdf>
- Citi Annual Reports 页面
  - <https://www.citigroup.com/global/investors/annual-reports-and-proxy-statements>
- Citi 2025 10-K
  - <https://www.citigroup.com/rcs/citigpa/storage/public/citi-2025-10-k-2-20-26.pdf>
- Citi 2024 Annual Report PDF
  - <https://www.citigroup.com/rcs/citigpa/storage/public/citi-2024-annual-report.pdf>

### 4.2 数据源优先级

为避免同一指标在不同材料中出现多套口径，建议冻结主数据源优先级：

1. Standard Chartered：以 Annual Report PDF 为主。
2. Citi：以 2025 10-K / Annual Report PDF 为主。
3. 年报页面作为辅助说明来源，可用于摘要展示，但不作为首要数字口径来源。

### 4.3 文档处理要求

- 所有外部文档需下载到项目本地并纳入统一目录管理。
- 文档切分后需保留元数据：
  - bank
  - year
  - source_type
  - file_name
  - page 或 section
- 检索结果必须支持引用追踪，至少能追溯到具体银行、年份与页面位置。

## 5. 财务指标口径建议

该项目成功与否的关键之一是指标标准化。建议在 MVP 中先固定以下默认口径。

### 5.1 Revenue 口径

- Standard Chartered：`Operating income`
- Citi：`Total revenues, net of interest expense`

### 5.2 Net Profit 口径

- Standard Chartered：默认使用 `reported profit attributable to ordinary shareholders`
- Citi：默认使用 `Citigroup net income`

### 5.3 Growth Rate 计算

默认同比增长率：

`growth_rate = (current_year - previous_year) / previous_year`

例如：

- 2025 相对 2024 的 revenue growth
- 2025 相对 2024 的 net profit growth

### 5.4 口径冻结原则

- 未经用户明确要求，默认使用 reported 口径。
- 若用户指定 underlying / adjusted，则切换计算逻辑并在结果中明确说明。
- 输出中必须标注所采用的指标定义。

## 6. 技术方案建议

### 6.1 总体架构

建议采用如下分层：

1. UI 层
   - 推荐使用 `Streamlit` 快速构建演示页面。
2. Agent 层
   - 使用 `LlamaIndex FunctionCallingAgent` 组织工具调用与澄清逻辑。
3. Memory 层
   - 使用 `Mem0Memory` 存储用户长期偏好。
4. RAG 层
   - 使用 `LlamaIndex` 构建文档索引与检索。
5. Metrics 层
   - 对财务指标做标准化映射、增长率计算和格式化输出。

### 6.2 为什么不建议仅使用简单聊天引擎

如果只用简单 chat engine，会有以下问题：

- 难以显式控制澄清逻辑
- 难以稳定编排检索、抽取、比较、格式化等步骤
- 难以扩展成可维护的金融分析 Agent

因此建议优先使用支持工具调用的 Agent 方案。

### 6.3 推荐的核心模块

- `app/`
  - 聊天入口和页面逻辑
- `agent/`
  - Agent 定义、路由、澄清逻辑
- `memory/`
  - Mem0 封装与用户偏好读写
- `rag/`
  - 文档加载、切分、索引、召回
- `domain/`
  - 财务指标映射、增长率计算、口径声明
- `data/reports/`
  - 下载后的官方年报和页面文件
- `docs/`
  - 需求分析、设计文档、使用说明

## 7. 功能边界与 MVP 范围

### 7.1 本周六前应完成的 MVP

1. 能加载并索引 4 份核心 PDF 文档及必要页面说明。
2. 能回答标准比较问题，并附带引用。
3. 能记住用户的输出格式和部分分析偏好。
4. 能在问题模糊时主动澄清。
5. 能输出 Markdown 结果。
6. 能在本地运行并完成演示。

### 7.2 本期不建议纳入的复杂功能

- 多轮复杂审批流
- 自动抓取更多银行资料并动态扩库
- 专业财务报表重构和图表仪表盘
- 多租户权限与生产级鉴权
- 高级评测平台与线上部署流水线

## 8. 验收标准

建议使用以下标准作为 MVP 验收条件：

1. 用户首次声明偏好后，系统能通过 Mem0 在后续对话自动复用。
2. 对于“过宽”问题，系统不会直接编造答案，而会优先提问澄清。
3. 对于 revenue 和 net profit growth rate 类问题，系统能给出：
   - 明确的比较对象
   - 明确的年份
   - 明确的指标口径
   - Markdown 格式输出
   - 可追溯引用
4. 本地文档目录中保留原始报告文件，便于后续重建索引。

## 9. 主要风险

### 9.1 指标口径不统一

不同银行的披露口径不同，如果不先标准化，回答会不稳定。

### 9.2 官方材料存在多版本数字展示

同一年度数字可能在 annual report、10-K、earnings release 中展示方式不同，因此必须冻结主数据源。

### 9.3 Human-in-the-loop 范围失控

若把 HITL 扩展为复杂审批流程，会明显超出本周六前可交付范围。

### 9.4 文档解析质量

年报 PDF 内容复杂，表格和脚注可能影响抽取质量，因此 MVP 应以“可引用、可比较、可解释”为优先，而不是追求全自动精确表格提取。

## 10. 交付计划

### 2026-04-01

- 完成需求分析
- 下载指定年报文档
- 建立目录结构

### 2026-04-02

- 完成文档解析、切分、索引和元数据设计
- 完成 RAG 检索链路验证

### 2026-04-03

- 接入 Mem0 与 Agent
- 实现澄清逻辑和 Markdown 输出

### 2026-04-04

- 联调、回归测试、准备演示

## 11. 当前建议结论

该需求在 2026-04-04 前可以交付一个可演示的 MVP，但建议坚持以下实现原则：

1. 优先交付 `Streamlit + LlamaIndex + Mem0 + Agent + 本地年报文档` 的可运行版本。
2. 先做“澄清式 HITL”，不要扩展为重型流程系统。
3. 先冻结 revenue 和 net profit 的默认比较口径。
4. 所有回答默认输出 Markdown，并附带来源说明。

## 12. 后续实现输入

后续开发阶段仍需尽快明确以下事项：

- 默认模型提供方与 API 配置
- 是否需要中英文双语 UI
- 是否需要把网页页面内容一并索引
- 是否需要在回答中显示逐条 citation
- 是否需要额外加入 2023 作为增长率参考基准
