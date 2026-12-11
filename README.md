# ThyroEval-MMR

This is the code repository for the paper *ThyroEval-MMR: A multimodal benchmark dataset for clinical reasoning and decision-making in thyroid cancer*.

**Co-authors:** Yuqun Zeng<sup>1,2,3,4,#</sup>, Tian Lv<sup>1,2,5,#</sup>, Lunjun Zhu<sup>1,2,6</sup>, Chenyue Li<sup>1,2,3</sup>, Xiaodi Li<sup>7</sup>, Chuanming Zheng<sup>1,2,5</sup>, Jinglan Tang<sup>8</sup>, Chunjie Hou<sup>8</sup>, Dong Jin<sup>4</sup>, and Minghua Ge.

**Contact:** Yuqun Zeng at [zengyuqun@hmc.edu.cn](mailto:zengyuqun@hmc.edu.cn).

English | [简体中文](README.zh-CN.md)

**A thyroid cancer case-report dataset for evidence-grounded clinical reasoning.** Each question identifies a clinical decision time, the facts available at that time, and a reference answer supported by the report. Tasks cover diagnosis, treatment decisions and prognosis. The public release contains **232 case records and 632 questions**. It is a research resource, not a clinical decision system.

![Report selection, public release and validation cohorts](docs/study-flow.svg)

## Explore the release

- **Read a case:** [structured record 001](data/sample_cases/cases/001.json) · [its two questions](data/sample_cases/qa/001.json) · [source citations and DOI](data/screening/rss＞=6文献列表.csv). Join the [source register](data/sample_cases/source_records.json) to the bibliography by `pdf_name`.
- **Inspect screening:** [RSS and QA workbook](data/screening/rss_scores_qa_summary.xlsx) · [machine-readable CSV](data/screening/rss_scores_qa_summary.csv). These cover all **741 scored reports**, including reports with no retained questions. The [RSS ≥ 6 bibliography](data/screening/rss＞=6文献列表.csv) covers **689**, not 741.
- **Inspect validation:** [item scores](data/validation_scores.csv) · [model summaries](data/evaluation_stats.csv). The frozen sample contains **104 questions from 40 human-confirmed reports**. Each was answered by four models. This is not an evaluation of the 232 public reports as a cohort.

## Reproduce

With Python 3.10+ and `openpyxl`, open and run [verify_release_entry.py](tools/verify_release_entry.py) in an IDE. No configuration, network, credentials or source PDFs are needed. It compares workbook and CSV values, reconciles screening counts, checks public QA identities against the human-confirmed inventory, and recomputes all model means and sample standard deviations.

For the complete construction pipeline, follow the [step-by-step guide](docs/study-protocol.md). It distinguishes the released tables from the licensed source papers, clinical review decisions and intermediate files required for a new build.

**LLM access for new runs:** Obtain a full chat-completions endpoint, API key and image-capable model ID from a platform of your choice. Enter the endpoint and model ID in your local `config.json` and keep the key in a private file. No endpoint, key or provider is supplied. See [connection settings](docs/study-protocol.md#llm-connection).

![Case evidence audit, RSS gate, QA generation and blinded answer evaluation](docs/evidence-method.svg)

## Reuse

See the [data dictionary and rights](docs/data.md) before redistribution. The [MIT license](LICENSE) applies to code and original documentation, not to article-derived content. Article-specific licence strings are retained in the [licence register](data/sample_cases/source_licences.json); inclusion does not imply a uniform licence or unrestricted commercial use.
