# 构建与验证

[项目首页](../README.zh-CN.md) · [English](study-protocol.md) · [数据字典](data.zh-CN.md)

## 运行方式

**公开数据分析。** 在 IDE 中直接运行 [`tools/verify_release_entry.py`](../tools/verify_release_entry.py)。该入口只读取 `data/`，输出核验进度和各队列数量，不写文件、不调用模型。统计题目请遍历 `qa_pairs`，不要把文件数当题数。做回答实验时只提供 `question` 和 `known_information`，不能把整个 QA 对象传给回答模型。

**完整重建。** 使用 Python 3.10+ 及[所列依赖](../requirements.txt)。将有权处理的 PDF 放在 `case-reports-used/`，在仓库根目录准备 `included_singlecase_papers.csv`，其中包括 `pdf_name`、`pdf_rel_path`、`included`、`is_single_case`，判定用 `yes`/`no`。保留文件名、登记顺序和已有编号表；已有题录抽取可置于 `backend/result_v1/exported/cases/`。

在 IDE 中直接运行指定的 `*_entry.py`，无需命令行参数。[模型及导出入口](../backend/src_v3/)写入 `backend/result_v3/`。[整理入口](../data_curation/src/)读取阶段快照，写入 `data_curation/exported/stepXX_*/`。两组入口功能不同：整理步骤复用已有证据，不生成缺失的临床判断。

## 模型接口配置

1. 自行选择支持 Bearer 密钥认证和非流式聊天补全请求的平台。处理论文页图时，接口和模型还必须支持 base64 `image_url` 图像输入。从平台控制台或接口文档获取完整 HTTPS 请求地址、自己的 API 密钥，以及当前账号已开通的模型 ID。
2. 以[配置模板](../config.example.json)创建本地 `config.json`。将**完整请求地址**填入 `llm.api_url`，不要填写控制台网址或只填基础地址；代码不会自动追加路径。将平台给出的模型 ID 原样填入 `llm.model`。优先读取当前工作目录的配置，其次读取仓库根目录的配置。
3. 将密钥单独写入 `.secrets/api_key.txt`，文件中仅保留一行密钥；也可用 `llm.api_key_file` 指定其他私有文件，相对路径以仓库根目录为准。直连时保持 `llm.proxy_url` 为空，仅在网络要求代理时填写。不要提交密钥、本地配置或请求日志。
4. 病例构建与首页元数据抽取共用上述连接。角色专用的模型字段留空时继承 `llm.model`。要比较多个回答模型，在 `single_case_v3.models` 中为每个模型添加一项，分别填写稳定且唯一的 `slot` 和平台给出的模型 ID。所有模型都必须能通过所配置的端点访问；续跑已有任务请沿用原槽位名。

## 分步运行

| 步骤 | `data_curation/src/` 下的入口 | 输入、处理与产物 |
|---|---|---|
| 00 登记原文 | `step00_raw_papers_entry.py` | 925 篇 PDF 按文件名前缀数字排序，生成稳定文本编号、文献 CSV 及本地 PDF 链接或副本。题录缺失时可读取首页补齐。 |
| 01 纳入筛选 | `step01_inclusion_screened_entry.py` | 读取登记表 `included=yes`，保留 811 篇，随文献表输出[筛选规则](../data_curation/prompt/step01_inclusion_screening_en.txt)。 |
| 02 单病例筛选 | `step02_single_case_entry.py` | 读取 `is_single_case=yes`，保留 741 篇。这是 RSS 汇总表的分母，不是达到阈值的篇数。 |
| 03 RSS 评分 | `step03_rss_filtered_entry.py` | 逐篇关联 step02 文献与病例登记表，输出紧凑格式的评分、分布和达标文献表。741 篇中 **689 篇**达到 6 分；其中 **461 篇**同时满足 QA 准入。 |
| 04 已生成 QA | `step04_qa_generated_entry.py` | 将达标文献与 `exported_v2` 中实际存在 QA 的病例相交。输出题录、`cases/` 和 `qa/`，共 **458 篇、1,258 题**。满足准入不等于实际生成了题目。 |
| 05 人工确认 | `step05_manual_confirmed_qa_entry.py` | 整理 `exported_v2_manual_confirmed`，按题而非按整篇保留。共 **456 篇、1,210 题**，其中诊断 404、治疗 403、预后 403。 |
| 06 公开子集 | `step06_public_licence_qa_entry.py` | 按 `exported_v2_public` 自身的编号和来源登记表关联，保留 **232 篇、632 题**。依据逐题公开清单，不按许可文本关键词猜测。 |
| 07 收集回答 | `step07_validation_entry.py` | 从人工确认集的冻结验证名单读取 `validation/answers/<slot>/<case_id>/<qa_id>.json`，按回答模型重组并生成 `validation_answers.csv`。共 **40 篇、104 题、416 个回答**。 |
| 08 汇总评分 | `step08_validation_evaluation_entry.py` | 按被评回答的槽位确定**回答模型**，不以评分模型分组。展平各维度分数，生成 `validation_evaluation.csv` 和 `evaluation_stats.csv`，每个模型 104 条。 |

齐备相应源包后，`run_all_数据整理_entry.py` 依次运行 00 至 08。各步可能替换已有输出目录，请勿在其中保存原始资料或手工修改。`step03_repair_rss_scores_entry.py` 可单独将嵌入 CSV 的 JSON 换行规范化，不改变分数。审核数据就绪后运行 `step03_rss_qa_summary_entry.py`，按原始文献名关联 step00/02 登记表、step03 评分、抽取审核文件、46 篇抽样表及生成前后两套 QA 登记表，写出 17 列 XLSX 与 CSV。

## 核心方法

1. **页图与病例抽取。** `step_00_backfill_pdf_pages_entry.py` 以 130 DPI 补充缺失的页码命名 JPEG，高度上限 1,200 像素，等比例缩放，已有页图不重写。v3 协议最多使用前 40 页。`run_single_case_qa_v3_entry.py` 先抽取带页码证据的单患者 CARE 记录，再对照页图独立审核。
2. **推理充分性评分。** [RSS 规则](../backend/prompt/v3_rss_prompt.txt)对四个临床路径节点计分（出现 0–1 个得 0 分，2–3 个得 1 分，4 个得 2 分），对五类检查模态计分（0–1 类得 0 分，2 类得 1 分，至少 3 类得 2 分）。时间顺序、决策与结局各计 0–2 分；独立审核判定事实忠实得 2 分，否则为 0 分。总分由代码相加。RSS ≥6 且 `decision=review`、`faithful=false` 时可对已定位字段修复一轮，随后重新核对页图并评分。最终 RSS ≥6 **且** `decision=accept` 才准入 QA。
3. **命题与审核。** [QA 模板](../backend/prompt/v3_qa_prompt.txt)要求区分决策时已知事实、后续证据与参考答案依据。快照未启用可选的模型 QA 复审；这与人工确认是两件事。`run_export_single_case_v3_v2_entry.py` 生成编号导出与映射。`run_extraction_review_sample_entry.py` 生成独立的 46 篇抽取审核样本。重建人工子集时，`run_manual_qa_subset_entry.py` 需要 `ThyroCaseQA_public_QA_by_name.xlsx` 的 `04_人工确认筛选` 工作表，以及对应的逐题快照 `backend/result_v3/.exported_v2_building/`。`run_public_license_export_entry.py` 读取 `06_可公开QA` 工作表及已生成导出。这些内部输入和构建时生成的 PDF 不属于公开资料。
4. **回答与评价。** `run_sampled_40_qa_validation_v3_entry.py` 复用冻结名单并校验病例摘要，不重新抽样。[回答模板](../backend/prompt/v3_answer_prompt.txt)不提供全文、参考答案或未来信息。[评价模板](../backend/prompt/v3_evaluation_prompt.txt)按六个维度分别给 1–5 分，均为高分较好。每题总分是六维均值，保留一位小数；按模型汇总时使用已保存的逐题总分，均值和样本标准差（`n−1`）保留四位小数。

模型调用为非流式；逐任务检查点由提示词、病例输入与页图哈希确定，不因单独更换模型名而失效。共享限流器最多允许 10 个并发请求；遇 HTTP 429 全局冷却并下调有效并发。运行配置描述的是新任务，不能据此推断历史验证实际使用的评分模型。
