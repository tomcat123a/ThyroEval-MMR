# ThyroEval-MMR

本仓库是论文《ThyroEval-MMR: A multimodal benchmark dataset for clinical reasoning and decision-making in thyroid cancer》的配套代码库。

**共同作者：** Yuqun Zeng<sup>1,2,3,4,#</sup>、Tian Lv<sup>1,2,5,#</sup>、Lunjun Zhu<sup>1,2,6</sup>、Chenyue Li<sup>1,2,3</sup>、Xiaodi Li<sup>7</sup>、Chuanming Zheng<sup>1,2,5</sup>、Jinglan Tang<sup>8</sup>、Chunjie Hou<sup>8</sup>、Dong Jin<sup>4</sup>、Minghua Ge。

**联系方式：** Yuqun Zeng，[zengyuqun@hmc.edu.cn](mailto:zengyuqun@hmc.edu.cn)。

[English](README.md) | 简体中文

**基于甲状腺癌病例报告的循证临床推理数据集。** 每道题标明一个临床决策时点，区分当时可用的信息与支持参考答案的后续证据。题型包括诊断、治疗决策和预后。公开部分包含 **232 篇病例报告、632 道题**，仅用于研究，不用于临床决策。

![文献筛选、公开数据与验证队列](docs/study-flow.svg)

## 浏览数据

- **阅读一个病例：**[001 号结构化记录](data/sample_cases/cases/001.json)、[该病例的两道题](data/sample_cases/qa/001.json)、[论文题录与 DOI](data/screening/rss＞=6文献列表.csv)。通过[来源登记表](data/sample_cases/source_records.json)取得 `pdf_name`，即可定位原文题录。
- **查看筛选结果：**[RSS 与 QA 汇总工作簿](data/screening/rss_scores_qa_summary.xlsx)和[配套 CSV](data/screening/rss_scores_qa_summary.csv)覆盖全部 **741 篇已评分报告**，包括最终没有保留题目的报告。[RSS ≥ 6 文献表](data/screening/rss＞=6文献列表.csv)只含达标的 **689 篇**。
- **查看验证结果：**[逐题分数](data/validation_scores.csv)、[按模型汇总](data/evaluation_stats.csv)。冻结样本包含人工确认集中的 **40 篇报告、104 道题**，每题由四个模型分别回答；验证分母不是 232 篇公开报告。

## 复现

在 Python 3.10+ 和 `openpyxl` 环境中，用 IDE 打开并运行 [verify_release_entry.py](tools/verify_release_entry.py)。无需配置、联网、密钥或原始 PDF。入口逐值比较工作簿与 CSV，核对筛选数量、公开题目与人工确认清单的对应关系，并从逐项评分重算各模型均值与样本标准差。

完整构建见[逐步运行指南](docs/workflow.zh-CN.md)，其中分别列出公开数据可复算的结果，以及重新构建时需要自行准备的授权论文、人工判断与中间文件。

**新运行的 LLM 接入：** 请从自行选择的平台获取完整的聊天补全接口地址、API 密钥和支持图像输入的模型 ID。地址与模型 ID 填入本地 `config.json`，密钥单独保存在私有文件中。仓库不预设厂商，也不提供接口地址或密钥。详见[模型接口配置](docs/workflow.zh-CN.md#模型接口配置)。

![病例证据审核、RSS 门槛、问题生成及盲答评价方法](docs/evidence-method.svg)

## 使用许可

再分发前请阅读[数据字典与许可说明](docs/data.zh-CN.md)。[MIT 许可](LICENSE)适用于代码与原创文档，不覆盖源自论文的内容。[逐篇许可表](data/sample_cases/source_licences.json)保留原始许可文字；入选公开集不代表统一许可或允许不受限制的商业使用。
