# AI Market Intelligence：产品需求文档

- 版本：v0.4
- 日期：2026-12-04
- 仓库：https://github.com/ehan229/ai-market-intelligence
- 阶段：MVP 开发中
- 英文版：`PRD.md`（内容不一致时以本中文版为准）

## 1. 概述

面向研究员和编辑的行业情报工具：提交一条新闻或公告后，判断是否报道过、比已有信息多了什么，找出相关历史，提取带原文证据的事实，并生成简报。项目源于金融科技媒体研究中的实际需求。

原则：

1. 结论可追溯到原文。
2. 无法确认的字段记为 null，不推测。
3. AI 辅助判断，最终决定由人做出。
4. 公开的指标必须来自实测。

| 用户 | 场景 |
|---|---|
| 编辑 | 判断事件是否已报道，是否有新进展 |
| 研究员 / 分析师 | 提取事实，检索相关历史，获得简报 |

## 2. 当前状态

| 能力 | 状态 |
|---|---|
| 命令行：文本文件或 URL 输入 | 已实现 |
| URL 标准化、内容哈希、精确查重 | 已实现 |
| 同一 URL 的内容版本记录 | 已实现 |
| SQLite 存储 | 已实现（过渡方案） |
| 版本组标识、来源名称与发布时间（用户填写或网页提取） | 已实现 |
| 处理记录 | 已实现（尚无分阶段记录） |
| FastAPI：提交与查询文档、查询处理记录、健康检查 | 已实现（仅限本地，无鉴权） |
| 安全网页抓取与正文解析 | 已实现（尚未用真实网站验证） |
| AI 分析、语义查重、检索、部署 | 未实现 |

## 3. 范围

**P0（MVP）**：文本与公开 HTML 网页输入；精确查重与版本记录；结构化事实提取（含原文证据）；事件级语义查重与历史检索；Briefing 与 JSON 输出（中英文）；待审核标记；FastAPI 接口（用自带接口文档页面演示）；自动化测试、Docker Compose、英文 README。

**P1**：Streamlit 界面、人工编辑与反馈、Research Note、长文档库与分块、RSS/API 采集、混合检索、实体别名库、来源交叉验证、重要性评分、通知、CI/CD、云端部署。

**P2**：公司与行业监控、跨事件关联、自动研究报告、多用户与权限。

**非目标**：自动交易或投资建议、行情终端、自动发布、大规模爬虫、微服务与 Kubernetes、训练基础模型、PDF 解析（MVP 阶段）、使用未经许可的内部数据。

## 4. 核心概念

- **文档快照**：某个来源在某一时刻的正文。保存后正文不可修改，`documents` 表每行一个。
- **版本组**：`document_group_id` 串联同一来源的多个版本。同一标准化 URL 属于同一组；无 URL 的文本各自成组。
- **事件**：现实中发生的一件事。文档与事件是多对多关系。
- **分析与证据**：始终关联具体的 `document_id`，来源更新后旧证据仍对应旧正文。
- `duplicate_of`：指向系统中最早的相同正文快照，不形成链。它可以指向同一版本组的旧版本。
- 列表、搜索和相似记录默认只含每组最新版本；详情接口可查看全部版本。

## 5. 功能需求与验收标准（P0）

### FR-01 输入与元数据

接收文本或 URL，可附标题、来源、发布时间。

- 空内容被拒绝并给出明确错误。
- 网页抓取失败时返回原因，并允许改为提交正文。
- 冲突时优先级：用户填写 > 网页提取 > 模型提取；保留每个值的来源。
- 取不到的字段用 null，不用空字符串。
- 提供了正文就不抓取网页；只给 URL 时才抓取。
- 保存提交的 URL（非重定向后的地址）和提取出的正文，不保存原始 HTML。

### FR-02 标准化与精确查重

按下表自上而下匹配：

| 条件 | 结果 | 保存行为 |
|---|---|---|
| 同一 URL，正文与该 URL 最新版本相同 | `exact_duplicate` | 返回已有记录 |
| 同一 URL，正文与最新版本不同 | `updated` | 新建版本；若正文与任一已有快照相同，记录 `duplicate_of` |
| 无 URL，正文已存在，且来源名称是该正文未记录过的 | `same_content` | 新建来源记录并设置 `duplicate_of` |
| 无 URL，正文已存在，其他情况 | `exact_duplicate` | 返回同来源记录；未填来源则返回最早的记录 |
| 新 URL，正文已存在 | `same_content` | 新建来源记录并设置 `duplicate_of` |
| 其他 | `new` | 新建记录 |

- 旧版本正文在同一 URL 再次出现（如撤回更正）时，按 `updated` 新建版本。
- URL 标准化：协议和域名转小写；去掉默认端口、片段、用户信息、`utm_*`、`fbclid`、`gclid` 和路径末尾斜杠；查询参数排序。
- 哈希前：正文做 Unicode NFKC 归一化，连续空白（含换行）合并为一个空格，去首尾空白；再计算 SHA-256。
- 只比较正文。仅标题变化不算更新。
- 已知局限：NFKC 会把上标等字符转为普通字符（如 `10²` 与 `102` 哈希相同）；中文换行变为空格可能改变哈希。M3 复核后保持现有规则（修改会使已存哈希失效）。

### FR-03 事实提取与证据

提取事件类型、机构与人物、事件日期、金额、地区、关键事实、观点和不确定项。结构见附录 A。

- 事件类型使用 FR-05 的九类。
- 每条关键事实有稳定的 `fact_id` 和原文引用。
- `quote_verified` 只表示引用片段确实存在于指定文档，**不表示事实为真**。校验时引用与正文使用相同的归一化规则。
- 引用校验失败的事实保留并标记，不进入简报的事实部分。
- 相对日期按发布时间换算，保留原文表述；没有发布时间则不换算。
- 输出格式错误时，首次调用后最多再调用 2 次；仍失败则保留文档，记录失败阶段和原因。

### FR-04 事件级语义查重

回答两个问题：**是不是同一事件？比已有信息多了什么？**

1. 先用 FR-03 提取事件要素：主体、动作、对象、时间、金额、阶段。
2. 用事件摘要（不用全文）做向量召回 Top-K，结合机构名和时间范围。
3. LLM 对候选逐一判断关系：`same_event`、`related`、`unrelated`、`uncertain`。
4. 对 `same_event` 比较增量，下列标记可同时成立：

| 标记 | 含义 | 处理 |
|---|---|---|
| `has_new_facts` | 有新事实或新进展 | 注明来源 |
| `has_commentary` | 有作者分析或观点（如大 V 点评） | 署名单独保存，不计入事实 |
| `has_conflict` | 金额、日期、主体等说法不一致 | 保留双方说法 |

三个标记都为否时视为转述。

- 没有 `same_event` 候选时新建事件。
- 文档与事件的关联可撤销；系统不自动删除或合并文档。
- 一篇文章涉及多件事时可关联多个事件。
- 转载或同源引用不算独立佐证。
- 以下情况标记 `review_required` 并记录原因：关系为 `uncertain`、存在冲突、新事实仅有单一来源、引用校验失败。
- 相似记录排除当前版本组。
- 分别返回向量相似度分数、LLM 判断的关系和理由。
- 机构相同但事件不同，不得判为同一事件。
- 使用支持中英文的 embedding 模型；跨语言单独报告样本数和结果。

### FR-05 历史检索、分析与简报

分类：Regulation、Funding、Product Launch、Corporate Development、Market Update、Technology、Security Incident、Financial Results、Research。

- 返回标题、来源、时间、链接。
- 低于相似度阈值的结果丢弃；全部低于阈值时返回“没有相关结果”。阈值用标注数据确定。
- 时间筛选使用 `published_at`；启用时间筛选时排除该字段为空的记录，并返回排除数量。
- 实体筛选匹配原文名称及归一化名称（NFKC、忽略大小写）。
- 分析区分：原文明确陈述、来源观点、AI 推断、待核实信息。
- 只引用实际检索到的记录。
- 简报中的事实引用 `fact_id`。
- Prompt 用独立模板文件管理并记录版本。

### FR-06 失败与重试

- 抓取或输入校验失败：不建文档，保留处理记录。
- 文档保存后任何阶段失败：不删除文档，记录阶段和原因。
- 事实提取失败：终止后续阶段，状态 `failed`。
- 召回或关系判断失败：继续生成不含历史背景的简报，状态 `partial`。
- 重新分析失败：保留上一次成功结果作为当前结果。
- 完全重复且已有成功分析时直接返回，不再调用模型；没有成功分析时重新处理。
- 提交与重新分析接口支持 `Idempotency-Key` 请求头：相同键和内容返回原处理记录，不重复调用模型；相同键但内容不同返回 409。
- `request_id` 仅用于日志追踪，与幂等键无关。

### FR-07 接口

| 方法与路径 | 用途 |
|---|---|
| POST `/api/v1/documents` | 提交并同步处理 |
| GET `/api/v1/documents` | 分页列表 |
| GET `/api/v1/documents/{id}` | 详情、版本与分析 |
| GET `/api/v1/documents/{id}/similar` | 相似记录 |
| POST `/api/v1/documents/{id}/analyze` | 重新分析，保留旧结果 |
| POST `/api/v1/search` | 语义检索 |
| GET `/api/v1/jobs/{id}` | 处理记录 |
| GET `/health` | 健康检查 |

请求与响应经过校验，错误格式统一。MVP 同步处理，不引入任务队列。

## 6. 技术方案与流程

模块化单体：Python 3.12+、FastAPI、Pydantic、BeautifulSoup、PostgreSQL + pgvector、Pytest、Ruff、Docker Compose。

- 网页抓取用标准库 `http.client`，以便连接到已校验过的 IP。
- 现阶段用 SQLite；做语义检索前迁移到 PostgreSQL，引入 SQLAlchemy 和 Alembic。
- LLM 与 embedding 通过适配层调用，并提供不需要 API Key 的模拟实现。
- MVP 用确定性 Pipeline，确有复杂分支后再考虑 LangGraph。

流程：校验输入 → 获取正文 → 标准化与精确查重 → 保存文档和处理记录 → 事实提取与证据校验 → 向量召回 → 关系与增量判断 → 生成简报 → 保存分析和状态。

模型调用不包在数据库事务内；中途失败后仍可查询已保存内容。

## 7. 数据模型（目标设计）

| 表 | 主要字段 |
|---|---|
| documents | document_group_id、canonical_url、version、title、source_name、raw_content、content_hash、duplicate_of、published_at、ingested_at、language、metadata_sources |
| events | summary、event_type、created_at |
| document_events | document_id、event_id、relation、has_new_facts、has_commentary、has_conflict、similarity、reasoning、review_required |
| embeddings | document_id、event_id、embedding、model |
| analyses | document_id、model、prompt_version、schema_version、result、created_at |
| evidence | analysis_id、document_id、fact_id、quote、quote_verified |
| jobs | request_id、idempotency_key、payload_hash、document_id（可空）、status、created_at |
| job_stages | job_id、stage、status、duration_ms、tokens、cost、error |
| feedback（P1） | target_type、target_id、original、corrected、comment |

时间一律以 UTC 存储。

## 8. 安全与合规

- 密钥只放环境变量，仓库提供 `.env.example`。
- 防 SSRF：限制协议，拒绝私有地址，逐跳检查重定向，处理 DNS 重绑定，限制响应大小和超时。只允许默认端口 80/443，不使用环境代理。
- 网页内容视为不可信输入，防范 Prompt Injection。
- 云端部署前必须有鉴权和限流。
- 只提交自写、虚构或许可明确的样本；原单位的 Prompt 和编辑规则未经确认不公开。

## 9. 评估

| 对象 | 指标 |
|---|---|
| 关系判断 | 各类 Precision、Recall、F1，同一事件误报率 |
| 增量标记 | 三个标记分别的 Precision、Recall |
| 检索 | Recall@K、Precision@K、MRR |
| 提取 | 日期与金额准确率、关键事实覆盖率、引用校验通过率 |
| 工程 | 处理耗时、失败率、单篇 token 与成本 |

初始目标：至少 60 对人工标注的新闻对，覆盖转述、评论、进展、冲突、相关和无关，含少量中英对照。调阈值与最终测试的数据分开。报告注明样本量及局限。

## 10. 里程碑

| 阶段 | 内容 | 完成标志 |
|---|---|---|
| M1（已完成） | 入库与精确查重 | 测试通过，已推送 |
| M2（已完成） | 版本组标识、FastAPI 提交与查询、处理记录 | FR-02 决策表有测试 |
| M3 | 安全抓取网页 | SSRF 用例有测试 |
| M4 | 事实提取、证据校验、失败与幂等 | Schema 定稿，一条端到端案例 |
| M5 | PostgreSQL、事件级查重、检索 | 有首份评估结果 |
| M6 | Docker Compose、README | 新环境无需 API Key 可启动模拟模式 |

真实模型的端到端验证单独执行并记录。

## 11. MVP 完成定义

- FR-01 至 FR-07 的验收标准全部满足。
- 核心逻辑有自动化测试。
- Docker Compose 可启动。
- 有英文 README、合法样本和可复现的评估脚本；只公布实测指标。
- 仓库中没有密钥或未授权内容。

## 12. 待定事项

- LLM 与 embedding 提供商、预算上限。
- 旧新闻助手代码是否还能找到。
- 开源许可证。

## 附录 A：提取结果示例（虚构，v1 草案）

M4 时以 Pydantic 模型为准并导出 JSON Schema。除标注“可空”的字段外均必填；列表无内容时用 `[]`。可空字段：`event_date`、`amounts[].value`、`amounts[].currency`、`region`、`opinions[].author`。

原文：`Example Pay said on Monday it raised $5 million in a seed round. We think merchant settlement is heating up.`
发布时间假定为 2026-12-02。

```json
{
  "schema_version": "1",
  "document_id": 1,
  "events": [
    {
      "event_type": "Funding",
      "summary": "Example Pay raised a USD 5 million seed round.",
      "entities": [{"name": "Example Pay", "type": "organization"}],
      "event_date": {"value": "2026-11-30", "original_text": "on Monday"},
      "amounts": [{"value": "5000000", "currency": "USD", "original_text": "$5 million"}],
      "region": null,
      "facts": [
        {
          "fact_id": "f1",
          "statement": "Example Pay raised USD 5 million in a seed round.",
          "quote": "it raised $5 million in a seed round",
          "quote_verified": true
        }
      ],
      "opinions": [{"author": null, "statement": "Merchant settlement is heating up."}],
      "uncertainties": []
    }
  ]
}
```

`quote_verified` 由程序填写，不采用模型自报的值。`fact_id` 在一次分析内唯一，引用时与分析 ID 一起使用。金额用字符串保存十进制数，单位已换算到元级。简报格式：`{"sentences": [{"text": "...", "fact_ids": ["f1"]}]}`。
