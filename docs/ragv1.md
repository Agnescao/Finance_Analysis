# Finance RAG PDF 解析与切分方案 v1

## 1. 背景

当前项目的核心知识来源是银行年报 PDF，主要任务不是通用问答，而是支持如下金融对比场景：

- 比较 Standard Chartered 和 Citi 在 2024 / 2025 年的收入、净利润、增长率
- 基于年报原文和表格做可追溯引用
- 在后续 RAG 检索中支持按银行、年份、指标做过滤和对比

因此，PDF 解析方案的重点不是单纯 OCR 准确率，而是：

- 是否能恢复正确阅读顺序
- 是否能保留标题、段落、表格、表注、脚注的结构
- 是否适合后续按语义块切分
- 是否方便保留页码和块级元数据


## 2. 先看当前 PDF 是否真的需要全量 OCR

对本地 4 份核心年报 PDF 做了抽样检查：

- `standard-chartered-2025-annual-report.pdf`
- `standard-chartered-2024-annual-report.pdf`
- `citi-2025-10-k.pdf`
- `citi-2024-annual-report.pdf`

抽样结果显示，这几份 PDF 通过 `pypdf` 已经可以直接提取出大段文本，说明它们不是纯扫描件，也不是必须先走全量 OCR 才能使用。

结论：

- 主路径不应是“全量 OCR 后再切分”
- 更合理的主路径是“优先使用 PDF 原生文本层 + 必要时对异常页做 OCR fallback”

这和金融年报场景是匹配的，因为：

- 很多年报是数字原生 PDF
- 全量 OCR 会引入额外噪声
- 表格和注释在 OCR 过程中更容易失真
- 你的核心需求是比较和引用，不是扫描件数字化


## 3. 这类需求真正要选的不是纯 OCR，而是 PDF 文档解析方案

如果目标是支持后续对比型 RAG，真正需要比较的是：

- 文档解析
- 版面理解
- 阅读顺序恢复
- 表格结构恢复
- 输出结构化 Markdown / JSON

而不是只看“字符识别率”。

因此，这里的选型对象应该是“PDF 文档解析 / 布局恢复方案”，不是传统 OCR 引擎。


## 4. 候选方案判断

### 4.1 首选：MinerU

MinerU 最适合当前项目作为 PDF 解析主方案，原因是它的目标和你的需求高度一致。

根据官方说明，MinerU 的关键能力包括：

- 删除页眉、页脚、页码等元素，尽量保持语义连贯
- 输出符合人类阅读顺序的文本
- 保留标题、段落、列表等原始结构
- 提取表格、表格标题、表格脚注
- 自动检测扫描版 PDF 和乱码 PDF，并按需启用 OCR
- 输出 Markdown、按阅读顺序排序的 JSON、中间结构化结果

这意味着它不是一个“只做 OCR”的工具，而更像“为 PDF RAG 准备结构化语料”的解析器。

对银行年报特别有价值的点：

- 多栏正文能够按阅读顺序恢复
- 页眉页脚、页码等噪声可被清理
- 表格主体、表格标题、表格脚注能被识别为不同块
- 输出可以直接作为后续 chunking 的输入

结论：

- 如果只选一个方案，优先选 MinerU
- 如果你现在的目标是尽快让 PDF 对比问答跑通，MinerU 的工程性价比最高


### 4.2 次选：PaddleOCR PP-StructureV3

PP-StructureV3 更偏底层能力平台，适合要做本地部署和二次开发的情况。

它的优势在于：

- 开源、本地可控
- 支持版面分析、表格识别、阅读顺序恢复
- 支持结构化导出和 Markdown 相关流程

它的问题不是能力不够，而是你要自己补更多工程层逻辑，例如：

- 年报专用后处理
- 页眉页脚过滤
- 结构块归并
- 表注和表格绑定
- 最终适合 RAG 的 chunk 输出

结论：

- 如果你以后想把 PDF 解析做成长期可控模块，PP-StructureV3 值得保留
- 但对于当前 Finance RAG MVP，它比 MinerU 更重


### 4.3 云服务方案

也看过 Google Document AI、Azure Document Intelligence、AWS Textract 这类官方文档方案。

其中更贴近当前需求的是：

- Google Document AI Layout Parser
- Azure Document Intelligence + 结构化 chunking 路线

这类方案的优点：

- 布局理解能力成熟
- 对标题、段落、表格的结构化支持较强
- 更适合企业级稳定运行

缺点：

- 成本更高
- 有云依赖
- 数据安全和网络依赖需要额外考虑

对当前本地 MVP 项目，不建议作为第一优先级。


### 4.4 不建议作为主方案的工具

不建议直接用这些纯 OCR 引擎作为主方案：

- Tesseract
- EasyOCR
- RapidOCR

原因：

- 它们主要解决“识别字符”
- 不擅长恢复复杂 PDF 的语义结构
- 多栏阅读顺序、表格结构、表格脚注绑定、页眉页脚清洗都需要自己补工程

它们更适合作为 fallback，而不是主解析链路。


## 5. 当前项目推荐方案

对于这 4 份银行年报 PDF，建议采用下面的策略：

1. 主方案使用 MinerU 解析 PDF
2. 优先使用 PDF 原生文本和版面结构
3. 只在异常页启用 OCR fallback
4. 不做全量 OCR

建议触发 OCR fallback 的条件：

- 该页 `extract_text()` 为空或接近为空
- 该页文本明显乱码
- 该页主要是扫描图片
- 该页表格抽取结果明显失真

这样做的原因：

- 兼顾精度和成本
- 避免在原生 PDF 上引入不必要 OCR 噪声
- 更符合“可比较、可引用、可解释”的项目目标


## 6. MinerU 能够在切割过程中保证语义完整性吗

结论先写在前面：

- 不能理解成“绝对保证”
- 但它比纯 OCR 更接近“语义完整切分”
- 在你的场景里，它足够适合作为主解析器
- 真正决定语义完整性的，仍然是“MinerU 输出结构 + 你自己的 chunking 策略”


## 7. 为什么说它不能被当成绝对保证

官方文档中，MinerU 对自己的表述是：

- 删除页眉、页脚、页码等元素，以保持语义连贯
- 输出符合人类阅读顺序的文本
- 保留标题、段落、列表等结构
- 提取表格、表格标题、表格脚注

这些能力说明它在“帮助你保持语义块完整”方面是有明确设计目标的。

但这不等于：

- 它能在所有复杂年报页面上 100% 正确恢复结构
- 它能自动把每个财务表都切成最适合 RAG 的 chunk
- 它能天然理解“这段话和下一页的表属于同一财务口径”

尤其在下面这些情况里，仍然可能出现语义破损：

- 跨页表格
- 多栏和侧栏混排
- 表格标题在上一页，表格主体在下一页
- 表格脚注离主体过远
- 数字表和解释段落物理上分开，但语义上应绑定
- 年报里大量免责声明、审计附注、目录页混入正文

所以，“MinerU 能不能保证语义完整性”这个问题，准确回答应该是：

- 它能提升语义完整性
- 但不能单独保证最终语义完整性


## 8. 为什么它仍然适合当前项目

因为你的需求不是生成最终答案，而是做“证据召回”。

只要解析结果满足下面几个条件，就已经足够支撑你的 RAG：

- 阅读顺序大体正确
- 标题和正文能区分
- 表格标题、表格主体、表格脚注可识别
- 页面级引用可保留
- 能输出结构化块，供后续自定义切分

而 MinerU 的输出文件里正好提供了这些能力基础：

- `layout.pdf` 用于检查版面分析和阅读顺序
- `content_list.json` 提供按阅读顺序展开的扁平内容块
- `model.json` / 中间结构可用于二次开发
- 内容块类型可区分 `title`、`text`、`table`、`table_caption`、`table_footnote` 等

这意味着，你可以把“最终语义完整性”控制权放在自己的 chunking 逻辑里，而不是全押在 OCR 模型本身上。


## 9. 对当前项目最稳的切分策略

即便使用 MinerU，也不建议直接把它输出的整篇 Markdown 按固定 token 生切。

更稳的做法是：

### 9.1 一级切分：页级引用单元

先保留页级边界，确保后续可以稳定引用页码。


### 9.2 二级切分：按布局块或语义块切

优先基于以下结构切：

- title
- text
- list
- table
- table_caption
- table_footnote


### 9.3 表格块特殊处理

财务对比场景里，表格不能被普通段落规则对待。

建议把以下内容优先合并成一个 chunk：

- `table_caption`
- `table`
- `table_footnote`

如果表太大，再按“表格内部逻辑块”切，不要按固定 token 随机切。


### 9.4 正文块处理

正文建议按以下逻辑切：

- 一个标题 + 后续若干自然段落
- 遇到下一个同级标题再断开
- 超长再轻切分


### 9.5 不要依赖“一次召回解决全部比较题”

对于如下问题：

- Compare the revenue and net profit growth rate of Standard Chartered vs Citi

仍然应该拆成多次召回：

- SC 2025 revenue
- SC 2024 revenue
- Citi 2025 revenue
- Citi 2024 revenue
- SC 2025 net profit
- SC 2024 net profit
- Citi 2025 net profit
- Citi 2024 net profit

再统一口径后计算增长率。

这和 `rag.md` 里的判断一致：RAG 更像证据召回器，不应直接承担复杂比较题的一次性求解。


## 10. 真正影响“语义完整性”的不是 OCR 本身，而是后处理

对你的项目来说，影响最终质量的因素排序大致如下：

1. 是否保留页级引用能力
2. 是否正确绑定表格标题、主体、脚注
3. 是否按阅读顺序恢复多栏内容
4. 是否把目录、页眉页脚、法律声明等噪声降权或过滤
5. 是否按“指标 + 银行 + 年份”做 metadata 和后续过滤
6. 是否把复杂比较题拆成多次召回

所以不要把问题理解成：

- “MinerU 准不准”

更准确的理解应该是：

- “MinerU 提供的结构化输出，能不能支持我们做正确的语义块切分和证据召回”

对当前项目，答案是：能，而且比纯 OCR 路线更合适。


## 11. 最终建议

如果当前目标是尽快做出适合年报对比问答的 PDF RAG：

- 首选 MinerU
- 不做全量 OCR
- 只对异常页做 OCR fallback
- 基于其结构化输出做页级 + 块级切分
- 把表格标题、主体、脚注绑定成一个语义单元
- 后续比较题仍然采用“多次召回 + 统一口径 + 再计算”的链路

一句话总结：

MinerU 不能单独“保证”切割后的语义完整性，但它已经提供了实现语义完整切分所需的大部分结构信息，因此非常适合作为当前金融年报 PDF RAG 的主解析器。


## 12. 年报 PDF 的 Chunk Schema

这一部分给出适合当前项目的最小可用 chunk 结构。目标不是一次覆盖所有复杂情况，而是先把“可比较、可引用、可过滤”三件事做好。

### 12.1 Chunk 设计原则

- 每个 chunk 必须可以追溯到原始 PDF 的具体页码
- 每个 chunk 必须携带银行、年份、来源类型等可过滤字段
- 表格相关内容优先作为独立语义单元
- 不追求把整份年报切成均匀 token 块，而是优先保留财务语义边界


### 12.2 推荐的 chunk 类型

建议在解析后至少区分以下 `chunk_kind`：

- `text`
- `title`
- `table`
- `table_with_notes`
- `list`
- `mixed`

说明：

- `text` 用于普通正文段落
- `title` 用于章节标题或小节标题
- `table` 用于没有明显脚注的表格块
- `table_with_notes` 用于表格标题、表格主体、表格脚注已合并的块
- `list` 用于项目符号或编号列表
- `mixed` 用于跨块归并后的复杂内容，例如“标题 + 两段正文 + 一个短列表”


### 12.3 推荐的 chunk 元数据

每个 chunk 至少包含下面这些字段：

```json
{
  "chunk_id": "sc_2025_ar:p011:02",
  "doc_id": "sc_2025_ar",
  "bank": "Standard Chartered",
  "year": 2025,
  "report_type": "annual_report",
  "source_type": "pdf",
  "file_name": "standard-chartered-2025-annual-report.pdf",
  "source_path": "data/reports/standard-chartered-2025-annual-report.pdf",
  "page_start": 11,
  "page_end": 11,
  "page_label": "page 11",
  "section_title": "Our strategy",
  "section_path": ["Strategic report", "Our strategy"],
  "chunk_index": 2,
  "chunk_kind": "mixed",
  "metric_tags": ["strategy"],
  "source_priority": 100,
  "has_table": false,
  "has_numbers": false,
  "text": "..."
}
```

其中最关键的字段是：

- `chunk_id`
- `doc_id`
- `bank`
- `year`
- `page_start`
- `page_end`
- `section_title`
- `chunk_kind`
- `metric_tags`
- `source_priority`


### 12.4 字段说明

- `doc_id`
  建议人工定义，不要只依赖文件名推断。
  例如：
  - `sc_2025_ar`
  - `sc_2024_ar`
  - `citi_2025_10k`
  - `citi_2024_ar`

- `report_type`
  建议固定枚举：
  - `annual_report`
  - `10k`

- `source_priority`
  用于冻结口径优先级。
  例如：
  - 核心 PDF：`100`
  - 次级解释材料：`50`

- `metric_tags`
  这是后续比较题检索稳定性的关键字段。
  MVP 阶段可以先做轻量关键词标注，例如：
  - `revenue`
  - `net_profit`
  - `net_income`
  - `operating_income`
  - `cet1`
  - `rote`
  - `capital`
  - `asset_quality`


## 13. MinerU 输出到 Chunk 的映射规则

MinerU 负责把 PDF 解析成结构块，但最终写入向量库的 chunk 不应直接等于原始输出块，而应该经过一层面向金融 RAG 的归并。

### 13.1 基本映射规则

- `title` 块
  不单独入库。
  先缓存为当前 `section_title`，等待和后续正文块合并。

- `text` 块
  按同一标题下的相邻段落归并。
  若累计长度过长，再在同一 section 内轻切分。

- `list` 块
  如果是对标题正文的补充，则与前一正文块合并。
  如果内容独立，则单独成块。

- `table_caption + table + table_footnote`
  尽量归并为一个 `table_with_notes` chunk。

- 跨页表格
  如果 MinerU 的结构信息足够明确，允许合并成 `page_start != page_end` 的 chunk。
  如果无法稳定判断，就按页拆开，但在 metadata 里加：
  - `is_cross_page_candidate = true`
  - `table_group_id`


### 13.2 推荐的归并逻辑

可以按下面的顺序处理每一页内容块：

1. 过滤噪声块
   - 页眉
   - 页脚
   - 页码
   - 目录页块
   - 法律声明块

2. 建立当前 section 上下文
   - 遇到 `title`，更新 `section_title`
   - 后续块默认继承这个 section

3. 归并正文块
   - 连续 `text` 合并
   - `text + list` 可合并
   - 超出阈值再切开

4. 归并表格块
   - `table_caption + table + table_footnote` 优先合并
   - 表格与前后解释段落默认不要合并

5. 补打 `metric_tags`
   - 根据表头、标题、正文关键词做轻量打标


### 13.3 不建议的映射方式

下面这些方式不适合当前项目：

- 直接把整页 Markdown 当成一个 chunk
- 直接把每个 OCR block 单独入库
- 忽略表格标题和脚注
- 只保留文本，不保留页码和 section 信息
- 完全按固定 token 长度切，不考虑块类型


## 14. Milvus Collection 设计

当前项目只考虑 PDF 年报，因此推荐先建立一个主 collection：

- `finance_reports_v1`

不建议现在就按银行、年份拆成多个 collection。语料量还小，跨银行比较需求又很强，单 collection + metadata filter 更适合。


### 14.1 推荐 collection 结构

主 collection 存储：

- 向量字段：chunk embedding
- 主键字段：`chunk_id`
- 标量字段：metadata
- 文本字段：原始 chunk 文本


### 14.2 推荐字段

Milvus 中建议至少有以下字段：

```text
chunk_id           VARCHAR   主键
doc_id             VARCHAR
bank               VARCHAR
year               INT64
report_type        VARCHAR
source_type        VARCHAR
file_name          VARCHAR
source_path        VARCHAR
page_start         INT64
page_end           INT64
page_label         VARCHAR
section_title      VARCHAR
chunk_kind         VARCHAR
source_priority    INT64
has_table          BOOL
has_numbers        BOOL
metric_tags        ARRAY<VARCHAR> 或 JSON 字符串
text               VARCHAR
embedding          FLOAT_VECTOR
```

如果当前 Milvus 版本或 SDK 对数组字段支持不方便，`metric_tags` 可以先存成 JSON 字符串。


### 14.3 为什么不拆成多个 collection

不建议拆成：

- `citi_2025`
- `sc_2024`
- `sc_2025`
- `citi_2024`

原因：

- 比较题天然要跨文档、跨银行、跨年份
- 多 collection 检索后还得自己 merge
- 当前语料规模很小，没必要用 collection 划分复杂度换性能
- 你更需要的是 metadata filter，而不是物理拆库


### 14.4 推荐的 metadata filter 方式

对于问题：

- Compare Citi and Standard Chartered revenue in 2025

建议先构造如下过滤条件：

- `bank in ["Citi", "Standard Chartered"]`
- `year == 2025`
- `source_type == "pdf"`
- `metric_tags contains "revenue"` 或 query rewrite 后召回

对于增长率问题：

- Compare the revenue and net profit growth rate of Standard Chartered vs Citi

不要一次检索全部证据，而是拆成：

- `bank=SC, year=2025, metric=revenue`
- `bank=SC, year=2024, metric=revenue`
- `bank=Citi, year=2025, metric=revenue`
- `bank=Citi, year=2024, metric=revenue`
- `bank=SC, year=2025, metric=net_profit`
- `bank=SC, year=2024, metric=net_profit`
- `bank=Citi, year=2025, metric=net_profit`
- `bank=Citi, year=2024, metric=net_profit`

这样比“大 query 一把捞”稳定得多。


## 15. 推荐的 Chunking 参数

即便走 MinerU 结构化解析，仍然需要给归并和轻切分设定参数。

### 15.1 正文块参数

- 目标长度：`500-900 tokens`
- overlap：`60-120 tokens`
- 边界优先级：
  - `section_title`
  - 自然段
  - 列表


### 15.2 表格块参数

- 优先整块保留，不按普通 token 阈值切
- 如果表格特别大，优先按：
  - 子表
  - 表头分组
  - 行组
  切分，而不是按字数切


### 15.3 页级策略

- 正常情况下，chunk 不跨页
- 只有在“明确属于同一表格或同一语义单元”时才允许跨页
- 跨页 chunk 必须保留：
  - `page_start`
  - `page_end`
  - `table_group_id` 或等价字段


## 16. 对比题的检索流程

这一部分是当前项目最关键的实现逻辑。RAG 在这里的角色不是直接生成最终答案，而是做“证据召回”。

### 16.1 检索流程

1. 解析用户问题
   - 抽取银行
   - 抽取年份
   - 抽取指标
   - 判断是否是比较题或增长率题

2. 如果问题过宽，先澄清
   - 例如未说明年份
   - 未说明是 revenue 还是 net profit
   - 未说明 reported / underlying 口径

3. 做 query normalization
   - revenue 扩展为：
     - `operating income`
     - `total revenues`
     - `total revenues, net of interest expense`
   - net profit 扩展为：
     - `net income`
     - `profit attributable`
     - `Citigroup net income`

4. 构造 metadata filter
   - 银行
   - 年份
   - `source_type=pdf`
   - 必要时 `report_type`

5. 逐个子问题检索证据
   - 每个子问题拿 2 到 3 个候选 chunk
   - 优先选表格块，其次选正文解释块

6. 做 rerank 和冲突处理
   - 同页表格优先于纯叙述性正文
   - 高优先级来源优先
   - 同指标多个口径冲突时，按默认口径冻结规则选取

7. 进入 domain 层统一口径并计算
   - 解析数值
   - 统一单位
   - 计算增长率
   - 生成 Markdown 表格

8. 输出引用
   - 银行
   - 年份
   - 页码
   - 原始 chunk 摘要


### 16.2 伪代码

```python
def answer_growth_query(user_query: str) -> Answer:
    intent = parse_finance_query(user_query)

    if intent.needs_clarification:
        return ask_clarification(intent)

    sub_queries = build_sub_queries(intent)
    evidence = []

    for item in sub_queries:
        filters = {
            "bank": item.bank,
            "year": item.year,
            "source_type": "pdf",
        }
        rewritten = expand_metric_terms(item.metric)
        hits = retrieve_with_filters(
            query=rewritten,
            filters=filters,
            top_k=3,
        )
        best_hit = rerank_metric_evidence(hits, preferred_kind="table_with_notes")
        evidence.append(best_hit)

    normalized = normalize_metric_definitions(evidence)
    comparison = calculate_growth_and_compare(normalized)
    return render_markdown_answer(comparison, evidence)
```


## 17. 与当前代码的对应关系

当前代码已经有一些正确方向，但还停留在 MVP 的早期形态。

- 当前检索器已经有 `bank/year/source_type/page_label` 这类基础元数据，方向是对的。
- 当前 PDF 还是按整页抽取文本，适合作为过渡版本。
- 当前还没有真正基于结构块做 chunking。
- 当前 `chunk_size`、`chunk_overlap` 参数还没有进入真实的页内轻切分逻辑。
- 当前也还没有 `metric_tags`、`report_type`、`source_priority` 等关键字段。

这意味着后续演进路径应该是：

1. 先把 PDF 解析从“整页文本”升级到“MinerU 结构块”
2. 在结构块基础上做面向金融对比的 chunk 归并
3. 补齐 metadata
4. 再把存储层从当前本地索引切换到 Milvus

这样可以尽量不推翻现有 RAG 控制逻辑，只替换“解析层”和“索引层”。


## 18. 参考资料

- MinerU 官方主页：https://opendatalab.github.io/MinerU/
- MinerU 输出文件说明：https://opendatalab.github.io/MinerU/reference/output_files/
- PaddleOCR PP-StructureV3：https://www.paddleocr.ai/main/en/version3.x/algorithm/PP-StructureV3/PP-StructureV3.html
- PaddleOCR PP-StructureV3 使用说明：https://www.paddleocr.ai/latest/en/version3.x/pipeline_usage/PP-StructureV3.html
- Google Document AI Layout Parser：https://cloud.google.com/document-ai/docs/layout-parse-chunk
- Azure 结构化分块说明：https://learn.microsoft.com/en-us/azure/search/search-how-to-semantic-chunking
- Azure Document Intelligence Layout Skill：https://learn.microsoft.com/en-us/azure/search/cognitive-search-skill-document-intelligence-layout
- AWS Textract Layout：https://docs.aws.amazon.com/textract/latest/dg/layoutresponse.html
- AWS Textract Tables：https://docs.aws.amazon.com/textract/latest/dg/how-it-works-tables.html
