# End-to-End Workflow

## English

### Inputs and identity

The pipeline reads `included_papers.csv` and expects one source PDF per unique `pdf_name`. Optional `pdf_rel_path` keeps files organized below `pdf_dir`. Case IDs are stable: the first run writes a PDF-name-to-ID registry, and later runs reuse it. The registry prevents case identities from shifting when input rows are reordered.

For every PDF, the source loader extracts selectable text page by page and locates pre-rendered page JPEGs by PDF stem when available. If a page image is missing, it renders that PDF page at 130 DPI and limits the image height to 1200 pixels. Reports longer than 20 pages are presented to the model in configured sliding windows; the final accumulated extraction/audit is carried forward between windows.

### Stages

1. **P2 - CARE extraction.** The generator receives ordered page images and extracts a structured case record. Values carry page number and supporting quote anchors. Examination category labels use the controlled schema in `care_schema.py`; thyroid subtype labels prefer sorted uppercase abbreviations.
2. **P3 - Fidelity review.** The assessor checks each auditable field against the full extracted text and page images. The validator checks verdict format, field coverage, duplicate paths, and source anchors. The model's original summary is retained for traceability; code recomputes the authoritative summary and records a warning if counts disagree.
3. **P4 - Evidence sufficiency.** The assessor scores whether the record supports a clinical reasoning task and reports sufficiency/RSS components. Program code validates the response contract.
4. **P5 - Masked probes.** For each configured decision point, the pipeline masks the corresponding CARE fields and tests whether the decision remains answerable. Per-probe results are cached and saved independently.
5. **Gate 2 - Retain or review.** Deterministic code combines P3 evidence checks, P4 sufficiency, P5 probes, source anchors, and the configured RSS threshold. This is a data-quality gate, not a decision about whether the article belongs in the paper corpus.
6. **P6 - QA generation.** For cases retained by Gate 2, the generator creates reasoning-focused questions from the structured record and passed decision points. The source PDF is not passed as the authority for answer facts at this stage.
7. **P7 - Leakage review.** Both configured model slots independently check each question for answer leakage.
8. **P10 - Entailment review.** Both model slots independently check each answer claim against the structured record. Programmatic checks, P7, and P10 determine whether a QA pair is retained or routed to review.
9. **Exports and statistics.** Completed or partial case bundles are saved atomically. An export worker updates four case-level groups as cases finish. The statistics entry point aggregates bundles offline and does not create LLM requests.

Within a case, stages execute in the order above. Different cases execute concurrently up to `pipeline.workers` (default 10, hard maximum 20). The export thread does not count against model-call concurrency. Progress and ETA are based on cases still pending at the start of the run.

### Resume behavior

Each model task has a cache file and a fingerprint over its task name, fully rendered system/user prompt, and source-image hashes. Model name and endpoint identity are not part of that fingerprint. A successful cached result is revalidated before reuse. Interrupted cases retain completed task caches and resume at the first missing/invalid task. A whole case is skipped only after strict P2-P10, dual-review, and export-completion checks pass. Set `rerun_completed` to `true` to force regeneration.

Logs are written beneath a UUID-named subdirectory in `log_dir`. They contain rendered prompts, request metadata, model responses, and errors; treat them as research data and do not publish them without review.

### Run commands

Configure `config.json` and run from the repository root:

```bash
python src/thyrommr/run_care_qa_pipeline_entry.py
python src/thyrommr/run_care_qa_summary_entry.py
```

No CLI arguments are defined. The configured `included_csv`, `pdf_dir`, `pages_dir`, prompts, output, exports, and logs determine all inputs and outputs.

## 中文

### 输入和病例编号

流水线读取 `included_papers.csv`，每个唯一的 `pdf_name` 对应一份 PDF；可选字段 `pdf_rel_path` 用于在 `pdf_dir` 下组织文件。首次运行会保存 PDF 文件名到 case ID 的映射，之后重复使用，避免 CSV 行顺序变化导致病例编号漂移。

程序按页抽取 PDF 可选中文本，并优先按 PDF 文件名查找已有页图。缺失页图会按 130 DPI 渲染，图片高度限制为 1200 像素。超过 20 页的报告按配置滑动窗口输入模型，并将前一窗口累积的抽取或审查结果带入后续窗口。

### 各阶段

1. **P2 CARE 抽取：** 生成模型基于有序页面图片抽取结构化病例记录；字段包含页码和支持引文。检查类别受 `care_schema.py` 的标准枚举约束，甲状腺亚型优先采用排序后的大写缩写。
2. **P3 保真审查：** 评审模型对照全文和页图审查字段。程序核验 verdict 格式、字段覆盖、重复路径和来源锚点。保留模型原始汇总供追溯；正式汇总由代码重算，计数不一致时仅记录警告。
3. **P4 证据充分性：** 评估结构化记录能否支持临床推理任务，并报告充分性/RSS 组成项。
4. **P5 遮蔽探测：** 针对各决策点遮蔽对应 CARE 信息，检查剩余记录是否仍足以回答。每个探测结果独立缓存和保存。
5. **Gate 2 保留或复核：** 确定性代码综合 P3 证据检查、P4、P5、来源锚点和 RSS 门槛作出处理。它是数据质量门，不代表论文纳入筛选。
6. **P6 问答生成：** 对 Gate 2 保留的病例，基于结构化记录和通过的决策点生成推理型 QA；此阶段结构化记录是答案事实来源。
7. **P7 泄漏审查：** 两个模型槽独立检查问题是否泄露答案。
8. **P10 蕴含审查：** 两个模型槽独立检查答案主张是否能由结构化记录支持。程序检查、P7、P10 共同决定保留或复核 QA。
9. **导出与统计：** 病例结果原子写入，后台导出线程在病例完成时更新四组文件。统计入口离线汇总已有结果，不调用模型。

单病例内各阶段严格按顺序执行；病例之间按 `pipeline.workers` 并发（默认 10，硬上限 20）。不涉及模型调用的导出线程不占模型并发数。进度和 ETA 按运行开始时的待处理病例计算。

### 断点续跑

每个模型任务拥有独立缓存，指纹由任务名称、渲染后的 system/user 提示词及源图片哈希生成，不包含模型名或接口身份。成功缓存重用前会再次通过对应结构校验。中断病例保留已完成缓存，从第一个缺失或无效任务继续；只有 P2-P10、双模型验证及导出完整性均通过的病例才会整体跳过。设置 `rerun_completed=true` 可强制重跑。

运行日志保存在 `log_dir` 下 UUID 子目录，包含提示词、请求元数据、模型响应和错误。请将其视为研究数据，未经审查不要公开。

### 运行命令

在仓库根目录配置 `config.json` 后运行上方两个入口脚本。没有命令行参数；所有输入输出均由配置中的 CSV、PDF、页图、提示词、结果、导出和日志路径确定。
