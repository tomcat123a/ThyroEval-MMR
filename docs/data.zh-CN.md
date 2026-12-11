# 数据字典与许可

[项目首页](../README.zh-CN.md) · [English](data.md)

## 病例与问答记录

`data/sample_cases/` 收录指定公开导出的病例与 QA，不是从 456 篇人工确认病例中随机抽样。以文件名中的**三位文本编号**识别病例，编号不必连续。

| 文件或字段 | 单位与含义 |
|---|---|
| `cases/<case_id>.json` | 一位患者的记录。`metadata`、`clinical_course`、`investigations`、`treatment_plan`、`outcome` 分别组织元数据、病程、检查、治疗和结局。未报告不等于阴性。 |
| `qa/<case_id>.json` | 一个病例一个文件，包含 `case_id` 和 `qa_pairs` 数组。每题有唯一 `qa_id`、题型、决策时点和问题。 |
| `known_information` / `known_information_evidence` | 决策时可用的事实及其页码依据。盲答输入只包含问题与已知事实。 |
| `reference_answer` / `reference_answer_explanation` | 参考结论与理由；后者区分报告引文、推断依据和外部医学知识。这些字段用于评价，不能输入回答模型。 |
| `qa_full_prompt` / `qa_full_prompt_source` | 历史回答提示词及其来源。标为重建的提示词不等于实际请求记录，措辞可能与公开题目不完全相同。 |
| `source_records.json` | 将公开 `case_id` 映射到 `pdf_name`，并记录 RSS、抽取使用页数及保留题数 `qa_count`。QC 行号指向源导出，不是筛选工作簿行号。 |
| `source_licences.json` | 按 `case_id` 与 `source_pdf` 保存逐篇原始许可文字。通过 `pdf_name` 可在达标题录中找到题名、期刊、年份与 DOI。 |

例如，公开病例 `001` 对应原始文献 `006`，DOI 为 `10.1177/03000605251359467`；其诊断与预后题对应不同的术后时点。抽取编号（`case_id_XXXX`）、原始文献号和导出病例号属于不同登记表。跨包时应按完整 PDF 文件名关联，不能截断抽取编号来推算病例号。

## 筛选资料

[RSS 与 QA 工作簿](../data/screening/rss_scores_qa_summary.xlsx)和[配套 CSV](../data/screening/rss_scores_qa_summary.csv)各有 741 行数据、17 列。[达标题录](../data/screening/rss＞=6文献列表.csv)每行对应一篇 RSS ≥6 的报告，共 689 篇，不含 QA 正文。CSV 使用带 BOM 的 UTF-8 编码，编号列须按文本读取。

| CSV 字段 | 含义 |
|---|---|
| `pdf_name`、`raw_paper_id`、`case_id` | 原文文件名、全量登记号、人工确认病例号。病例号 456 行有值、285 行为空，空值不代表新患者。 |
| `rss`、`rss_pass`、`qa_eligible` | 0–10 整数分、阈值达标标志、达标且审核接受标志。不能由两个标志反推实际生成题数。 |
| `extraction_reviews_10pct`、`recheck` | 是否属于 46 篇抽取审核样本；规范化报告标签。`review`/`reivew` 记为 `repaired_then_accept`，其他状态记为 `accept`。仅凭该标签不能证明实际执行过修复。 |
| `qa_type_diagnosis`、`qa_type_treatment`、`qa_type_prognosis` | 对应题型是否至少生成过一题，取 0 或 1。治疗类对应 JSON 中的 `treatment_decision`。 |
| `manual_confirmed_type_diagnosis`、`manual_confirmed_type_treatment`、`manual_confirmed_type_prognosis` | 该题型是否至少有一题经人工确认保留，不表示同类所有题都获通过。 |
| `qa_items_number`、`qa_items_manual_reviewed`、`qa_items_manual_reviewed_number` | 生成题数、半角分号分隔的保留题号、保留题数。数量统计的是题，不是非空题型数。 |

原始工作簿将 `extraction_reviews_10pct` 写作 `extraction_reviews(10pct)`，将三个 `qa_type_*` 字段写作 `diagnosis_qa_type`、`treatment_qa_type`、`prognosis_qa_type`。其余表头与 CSV 一致。离线核验入口识别这四组对应名称。

## 验证资料

[逐项评分](../data/validation_scores.csv)只含标识符与分数。每个 `(qa_id, model)` 是一条观测，`case_id` 保留题号前缀的三位文本形式。六个 `*_score` 分别评价医学准确性、临床安全性、完整性、无幻觉程度、相关性与可操作性、推理与证据质量。幻觉维度分数越高，表示**无依据的断言越少**。[模型统计](../data/evaluation_stats.csv)每个回答模型一行，包含 `n`、六维与逐题总分各自的均值和样本标准差。同一病例的多条评分不代表多位独立患者。

## 许可与署名

MIT 不是整套数据的统一许可。使用源自论文的证据时，请按题录引用原报告并保留许可声明。不同来源分别包含署名、非商业性使用、相同方式共享、禁止演绎等条件。公开病例 `084`、`250`、`331` 的原始许可栏为 `not reported`；这不构成对原文的再分发授权。具体使用应核对出版方条款或取得相应许可。本次发布不含出版社 PDF、页图、内部审核工作簿、模型日志或非公开病例及 QA 正文。
