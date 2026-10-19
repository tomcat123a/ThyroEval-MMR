# Thyro-MMR

**Thyro-MMR is the code repository for the paper _Thyro-MMR_.** It documents and implements an end-to-end workflow for thyroid-cancer case-report data construction, multimodal extraction, reasoning QA generation, staged quality validation, and offline statistical analysis.

> **Research and licensing notice:** This repository's MIT license applies to its source code and original documentation only. The five sample case records are limited research examples. Publisher PDFs, rendered page images, and article-derived content are governed by the rights of their respective publishers/authors; consult [`docs/SAMPLE_DATA_AND_RIGHTS.md`](docs/SAMPLE_DATA_AND_RIGHTS.md) before redistributing them. The repository does not include a complete paper corpus.

**Thyro-MMR 是论文 _Thyro-MMR_ 的代码库。** 本仓库展示甲状腺癌病例报告的数据构建、多模态抽取、推理问答生成、分阶段质量校验及离线统计分析全流程。

> **研究与许可说明：** MIT 许可仅适用于本项目的源代码和原创文档。前五个病例记录仅作为研究示例；出版商 PDF、页面图片及源自论文的内容仍受各自权利人许可约束。重新分发前请阅读 [`docs/SAMPLE_DATA_AND_RIGHTS.md`](docs/SAMPLE_DATA_AND_RIGHTS.md)。仓库不包含完整论文语料。

## Pipeline At A Glance / 流程概览

```mermaid
flowchart LR
    A[Included-paper CSV<br/>PDFs + page images] --> B[P2 CARE extraction]
    B --> C[P3 fidelity & source audit]
    C --> D[P4 evidence sufficiency]
    D --> E[P5 masked decision probes]
    E --> F{Gate 2}
    F -->|retain| G[P6 reasoning QA generation]
    F -->|review| H[No QA generated]
    G --> I[P7 leakage review<br/>two independent model slots]
    I --> J[P10 entailment review<br/>two independent model slots]
    J --> K[Case bundles + four export groups]
    K --> L[Offline six-workbook statistics]
    M[OpenAI-compatible Chat Completions] --> B
    M --> C
    M --> D
    M --> E
    M --> G
    M --> I
    M --> J
```

Cases run concurrently (default 10); stages within one case are serialized. Every model request is synchronous and non-streaming. Fine-grained task fingerprints support resume after interruption and are based on task inputs, prompt text, and image hashes rather than model identity.

病例之间并发执行（默认 10）；单个病例内各阶段串行。模型请求均为同步、非流式。细粒度任务指纹由任务输入、提示词和图片哈希构成，支持中断续跑且不因模型 ID 改变而丢失缓存。

## Quick Start / 快速开始

Requirements: Python 3.10+ and the packages in [`requirements.txt`](requirements.txt). Use Linux/macOS shell commands:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp config.example.json config.json
```

Edit `config.json` as described in [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md), put your included-paper CSV at `data/included_papers.csv`, and place licensed source PDFs under `data/pdfs/`. Then run:

```bash
python src/thyrommr/run_care_qa_pipeline_entry.py
python src/thyrommr/run_care_qa_summary_entry.py
```

The scripts take no command-line arguments. Configure all paths and options in `config.json`. The first command runs extraction, generation, validation, and incremental exports; the second reads existing bundles and writes six English-labeled XLSX summaries without calling an LLM.

Optional offline client tests can be run after installing the project test extra:

```bash
pip install -e ".[test]"
pytest
```

运行环境要求 Python 3.10+，依赖见 [`requirements.txt`](requirements.txt)。将 `config.example.json` 复制为 `config.json`，按 [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) 配置兼容接口，将纳入病例 CSV 放到 `data/included_papers.csv`，并将具有合法使用权限的 PDF 放入 `data/pdfs/`。之后运行上述两个入口脚本。脚本不接受命令行参数，路径和选项均通过配置文件设置。

## Stage Map / 阶段说明

| Stage | Responsibility | Model slot |
|---|---|---|
| P2 | Build a structured CARE record with page-level source anchors and standardized exam categories/subtypes. | `generator` |
| P3 | Review extracted fields for fidelity, coverage, duplicates, and source evidence. The code recomputes authoritative summary counts. | `assessor` |
| P4 | Assess evidence and reasoning sufficiency; calculate RSS components. | `assessor` |
| P5 | Probe decision points using masked records before proceeding. | `assessor` |
| Gate 2 | Apply the configured RSS threshold and evidence checks to retain or route a case for review. | Code |
| P6 | Generate reasoning-focused QA candidates for retained decision points. | `generator` |
| P7 | Independently check generated QA for answer leakage. | Both slots |
| P10 | Independently check claim-level entailment against the extracted case evidence. | Both slots |
| Statistics | Produce six XLSX workbooks from existing case bundles. | No LLM |

The stage sequence and quality gates are described in [`docs/WORKFLOW.md`](docs/WORKFLOW.md). This software supports research data preparation and is not a clinical decision system.

各阶段的详细输入、校验规则、输出见 [`docs/WORKFLOW.md`](docs/WORKFLOW.md)。本软件用于研究数据处理，不是临床决策系统。

## Repository Layout / 仓库结构

```text
src/thyrommr/        Modular pipeline, source handling, validators, exports, statistics, and API client
prompts/             Versioned text prompt templates loaded at runtime
data/sample_cases/   Five case-ID-sorted example exports and source-rights manifest
docs/                English-first bilingual technical guides
tests/               Offline unit tests for the provider-neutral API client
config.example.json  Safe configuration template; no real endpoint or credential
requirements.txt     Runtime Python dependencies
```

See [`docs/MODULES_AND_OUTPUTS.md`](docs/MODULES_AND_OUTPUTS.md) for module relationships and exact output schemas.

## Model Names / 模型名称

The default logical slots use the repository-facing names `gpt-5.5` (generator) and `gemini-3.1-pro` (assessor). These are ordinary configurable model strings, not SDK integrations. The transport sends them unchanged to the endpoint configured by the user. No vendor SDK or provider-specific URL is included.

默认逻辑模型槽为 `gpt-5.5`（生成）和 `gemini-3.1-pro`（评审），均为可配置的普通模型字符串，由用户配置的接口接收。本项目不集成供应商 SDK，也不内置特定供应商 URL。

## Documentation / 文档

- [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md): OpenAI-compatible endpoint, URL, API key, models, input paths, and options.
- [`docs/WORKFLOW.md`](docs/WORKFLOW.md): stage-by-stage data construction and quality workflow.
- [`docs/MODULES_AND_OUTPUTS.md`](docs/MODULES_AND_OUTPUTS.md): Python module responsibilities, run commands, and output formats.
- [`docs/SAMPLE_DATA_AND_RIGHTS.md`](docs/SAMPLE_DATA_AND_RIGHTS.md): first-five sample scope, article references, and asset license boundaries.

## License / 许可

Source code and original documentation: MIT. Sample records and third-party article materials: see their individual notices and source citations. No warranty is provided, and users must obtain rights for all source materials they supply.
