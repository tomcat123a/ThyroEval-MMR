# Modules, Entry Points, and Output Formats

## English

### Entry points

| Script | Purpose | Inputs | Outputs |
|---|---|---|---|
| `src/thyrommr/run_care_qa_pipeline_entry.py` | Runs the full P2/P3/P4/P5/P6/P7/P10 case workflow. | `config.json`, included-paper CSV, PDFs, optional pre-rendered pages, prompt templates. | Cache, source snapshots, case bundles, logs, four incremental export groups. |
| `src/thyrommr/run_care_qa_summary_entry.py` | Builds offline descriptive and QA/stage statistics. | Completed or partial case bundles in `output_dir`. | Six XLSX workbooks in `stats_dir`. |

Both scripts accept no command-line arguments. Edit the active JSON configuration instead.

### Python modules

| Module | Responsibility |
|---|---|
| `care_runtime.py` | Root/config discovery, atomic JSON/text writes, fingerprints, prompt templating, retries, response parsing, task cache, and LLM task orchestration. |
| `llm_client.py` | Synchronous provider-neutral OpenAI-compatible Chat Completions HTTP transport. Sets Bearer authorization and forces `stream: false`. |
| `care_source.py` | CSV input, stable case IDs, safe PDF path resolution, page text extraction, page-image rendering/encoding, sliding windows, and source-anchor checks. |
| `care_schema.py` | CARE record shape, normalized examination categories/subtypes, and auditable field paths. |
| `care_quality.py` | P2-P7/P10 response contracts, P3 summary recomputation, masking, RSS/Gate 2 logic, and QA checks. |
| `care_pipeline.py` | Per-case ordered stage orchestration, cross-case thread pool, resume, ETA, and case bundle persistence. |
| `care_completion.py` | Strict whole-case completeness verification for stage output, successful cache entries, and validation outcomes. |
| `care_exports.py` | JSON/XLSX serialization, flattening, per-case output artifacts, export groups, and metadata workbook generation. |
| `care_export_sync.py` | Background export queue, incremental updates, startup repair, and export status. |
| `care_stats.py` | Offline aggregation, demographics, subtype/exam distributions, timeline, stage, Gate 2, and QA summaries. |
| `__init__.py` | Package metadata and version. |

### Output tree

With default settings:

```text
results/
  care_pipeline/
    case_id_registry.json
    cache/<case_id>/<task>.json
    cases/<case_id>.json
    source/<case_id>/source.json
    source/<case_id>/pages/<page-number>.jpg
    stages/<case_id>/<stage>.json
    export_status/<case_id>.json
    xlsx/<case_id>_three_gate_results.xlsx
  exported/
    Case record/<case_id>.json, <case_id>.xlsx
    QA pair/<case_id>.json, <case_id>.xlsx
    QC/<case_id>.json, <case_id>.xlsx
    validation/<case_id>.json, <case_id>.xlsx
    cases/<case_id>.json
    xlsx/<case_id>_three_gate_results.xlsx
    metadata.xlsx
  exported_stat/
    01_overview.xlsx
    02_subtype_examinations.xlsx
    03_demographics.xlsx
    04_clinical_course.xlsx
    05_stage_and_QA.xlsx
    06_merged_dataset.xlsx
logs/agent_data/care_v1_<uuid>/<case_id>/<task>/
  prompt.txt
  request_metadata.txt
  response_<attempt>.txt
  error_<attempt>.txt
```

The exact output roots can be changed in `pipeline`. Case bundles are UTF-8 JSON objects containing `case_id`, source metadata, `status`, `stages`, Gate 2 result, program checks, validation rows, and final retained/rejected QA items. Stage JSON preserves structured nested values; XLSX files flatten nested objects into field/value rows where appropriate. Long Excel cell text is chunked rather than silently truncated.

`exported_stat/` contains six workbooks:

- `01_overview.xlsx`: cohort/pipeline overview, definitions, and file errors.
- `02_subtype_examinations.xlsx`: subtype and examination category/item distributions.
- `03_demographics.xlsx`: age and demographic distributions.
- `04_clinical_course.xlsx`: event/timeline and intervention distributions.
- `05_stage_and_QA.xlsx`: stage completion, Gate 2, P5 probes, and QA metrics/items.
- `06_merged_dataset.xlsx`: merged cases, CARE fields, examinations, timelines, and QA items.

`data/sample_cases/` includes the first five case bundles, four export groups, five source PDFs, and all corresponding page images. The sample CSV and `config.sample.example.json` run those cases; `config.sample-statistics.example.json` analyzes the included bundles offline. PDFs and page images are teaching assets, remain subject to third-party rights, and are not covered by the MIT code license. This sample is not a replacement for the complete source dataset.

## 中文

### 入口脚本

| 脚本 | 功能 | 输入 | 输出 |
|---|---|---|---|
| `src/thyrommr/run_care_qa_pipeline_entry.py` | 执行 P2/P3/P4/P5/P6/P7/P10 完整病例流水线。 | `config.json`、纳入 CSV、PDF、可选页图、提示词模板。 | 缓存、来源快照、病例结果、日志、四组增量导出。 |
| `src/thyrommr/run_care_qa_summary_entry.py` | 离线生成描述性、阶段和 QA 统计。 | `output_dir` 中完整或部分病例 bundle。 | `stats_dir` 中六个 XLSX。 |

两个入口都不接受命令行参数；应修改活动 JSON 配置。

### Python 模块

| 模块 | 功能 |
|---|---|
| `care_runtime.py` | 仓库根目录和配置发现、原子写入、任务指纹、提示词模板、重试、响应解析、缓存和模型任务调度。 |
| `llm_client.py` | 同步、供应商无关的 OpenAI 兼容 Chat Completions HTTP 传输，使用 Bearer 验证并强制 `stream: false`。 |
| `care_source.py` | CSV、稳定病例编号、PDF 路径安全检查、逐页文本抽取、页图渲染/编码、滑动窗口及来源锚点检查。 |
| `care_schema.py` | CARE 记录结构、检查类别/亚型标准化及审计字段路径。 |
| `care_quality.py` | P2-P7/P10 响应契约、P3 汇总重算、遮蔽、RSS/Gate 2 逻辑和 QA 检查。 |
| `care_pipeline.py` | 单病例串行阶段、病例线程池、续跑、ETA 和病例 bundle 持久化。 |
| `care_completion.py` | 对阶段输出、成功缓存和验证状态执行严格病例完成核验。 |
| `care_exports.py` | JSON/XLSX 序列化、字段扁平化、病例导出分组和 metadata 工作簿。 |
| `care_export_sync.py` | 后台导出队列、增量更新、启动修复和导出状态。 |
| `care_stats.py` | 离线人口统计、亚型/检查分布、病程、阶段、Gate 2 和 QA 汇总。 |

### 输出结构和格式

默认输出目录结构见上方英文树状图。病例 bundle 是 UTF-8 JSON 对象，包含病例编号、来源元数据、状态、阶段结果、Gate 2、程序检查、验证行及最终保留/拒绝的 QA。阶段 JSON 保留嵌套结构；XLSX 在适当场景按 field/value 展开嵌套字段，超长单元格会分片保存。

`exported` 下四组目录为 `Case record`、`QA pair`、`QC` 和 `validation`，每病例导出 JSON 和 XLSX，并同步 `cases/`、总 XLSX 和 metadata。离线统计生成六份英文标签工作簿，文件名和内容分别见上方清单。样例目录包含前五例病例 bundle、四组导出、五份 PDF 和所有页图；两个样例配置分别运行流水线与离线统计。这些 PDF/页图仅供当前教学工作区，已从 Git 跟踪中排除，且不受 MIT 许可覆盖，不得未经授权公开发布。
