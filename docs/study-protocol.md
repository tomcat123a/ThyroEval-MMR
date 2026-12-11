# Construction and validation

[Overview](../README.md) · [简体中文](workflow.zh-CN.md) · [Data dictionary](data.md)

## Run modes

**Public analysis.** Run [`tools/verify_release_entry.py`](../tools/verify_release_entry.py) directly in an IDE. It reads only `data/`, prints progress and the verified cohort totals, and writes nothing. To analyze individual questions, iterate over `qa_pairs` rather than counting JSON files. For an answering experiment supply only `question` and `known_information`, never the entire QA object.

**Full reconstruction.** Use Python 3.10+ with [these dependencies](../requirements.txt). Place lawfully obtained PDFs under `case-reports-used/` and the screening ledger at `included_singlecase_papers.csv` in the repository root. Its columns include `pdf_name`, `pdf_rel_path`, `included`, and `is_single_case`; decisions use `yes`/`no`. Preserve filenames, source order and existing registries. Where available, place the original bibliographic extraction under `backend/result_v1/exported/cases/`.

Open the named `*_entry.py` file and run it with no arguments. The [model and export scripts](../backend/src_v3/) write to `backend/result_v3/`. The [curation scripts](../data_curation/src/) read those snapshots and write to `data_curation/exported/stepXX_*/`. The two sequences serve different purposes: a curation entry materializes existing evidence; it does not generate missing clinical decisions.

## LLM connection

1. Choose a service that accepts non-streaming chat-completions requests with bearer authentication. For image-based stages, it must accept base64 `image_url` inputs. Obtain the full HTTPS request URL, your own API key and a model ID enabled for your account from the service console or API documentation.
2. Create a local `config.json` from [config.example.json](../config.example.json). Set `llm.api_url` to the **complete request endpoint**, not the console address or a base URL: the client does not append a path. Set `llm.model` to the exact model ID. The working-directory configuration takes precedence over the repository-root configuration.
3. Put only the key on one line in `.secrets/api_key.txt`, or set `llm.api_key_file` to another private file. Relative key paths resolve against the repository root. Leave `llm.proxy_url` empty for a direct connection; set it only if your network requires a proxy. Do not commit credentials, local configuration or request logs.
4. The main pipeline and first-page metadata extraction use the same connection. Blank role-specific model fields inherit `llm.model`. To compare answering models, add one entry per model to `single_case_v3.models`, each with a distinct stable `slot` and the exact service model ID. All IDs must be available at the configured endpoint. Keep the original slot names when resuming a run.

## Study steps

| Step | Curation entry in `data_curation/src/` | Input, operation and output |
|---|---|---|
| 00 · Register | `step00_raw_papers_entry.py` | Sort 925 source PDFs by numeric filename prefix, assign stable text IDs, publish a literature CSV and local links or copies of the PDFs. Missing article metadata can be filled from the first page. |
| 01 · Screen | `step01_inclusion_screened_entry.py` | Read `included=yes` from the screening ledger; retain 811 reports. The [screening rubric](../data_curation/prompt/step01_inclusion_screening_en.txt) accompanies the literature table. |
| 02 · Select single cases | `step02_single_case_entry.py` | Select `is_single_case=yes`; retain 741 reports. This set, not the RSS-positive subset, is the denominator of the scoring workbook. |
| 03 · Score | `step03_rss_filtered_entry.py` | Match RSS rows to step 02 and the source registry. Export compact per-report scores, distribution and bibliography. Of 741, **689** score ≥6; **461** also meet the QA gate. |
| 04 · Locate generated QA | `step04_qa_generated_entry.py` | Intersect RSS-positive reports with QA-bearing cases in `exported_v2`. Write bibliography, `cases/` and `qa/`: **458 reports, 1,258 questions**. Eligibility alone does not establish that an item was produced. |
| 05 · Confirm questions | `step05_manual_confirmed_qa_entry.py` | Materialize `exported_v2_manual_confirmed`: **456 reports, 1,210 questions** (404 diagnosis, 403 treatment, 403 prognosis). Review is at question level. |
| 06 · Select public items | `step06_public_licence_qa_entry.py` | Materialize `exported_v2_public` using its own IDs and source register. Retain **232 reports, 632 questions**. Use the approved question list, not a keyword search of licence strings. |
| 07 · Collect answers | `step07_validation_entry.py` | Read the confirmed export's frozen sample, not the public set. Collect `validation/answers/<slot>/<case_id>/<qa_id>.json` into per-model folders and `validation_answers.csv`: **40 reports, 104 questions, 416 answers**. |
| 08 · Summarize scores | `step08_validation_evaluation_entry.py` | Attribute each evaluation to the **answering model** via its slot, not the judge. Flatten the dimension scores; write `validation_evaluation.csv` and `evaluation_stats.csv` (104 rows scored per model). |

`run_all_数据整理_entry.py` runs steps 00–08 in order once the required source packages exist. It can replace local step output directories; do not store source material or edits there. `step03_repair_rss_scores_entry.py` separately normalizes line breaks in embedded JSON without changing the scores. After the review inputs exist, run `step03_rss_qa_summary_entry.py` to join the step 00/02 registers, step 03 scores, extraction audit files, the 46-report review sample and both generated/confirmed QA registries into a 17-column XLSX and CSV.

## Model and review procedure

1. **Render and extract.** `step_00_backfill_pdf_pages_entry.py` writes missing numbered JPEGs at 130 DPI, at most 1,200 pixels high, keeping the aspect ratio. Existing images are reused. The deposited v3 protocol uses the available page images up to page 40. `run_single_case_qa_v3_entry.py` extracts one CARE record with page anchors, then independently audits the record against the images.
2. **Calculate reasoning sufficiency.** The [RSS rubric](../backend/prompt/v3_rss_prompt.txt) scores four pathway nodes (0–1 present = 0; 2–3 = 1; 4 = 2), five diagnostic modalities (0–1 present = 0; 2 = 1; ≥3 = 2), temporal order (0–2), and documented decision/outcome (0–2). The independent fidelity audit contributes 2 for faithful facts and 0 otherwise. Code sums the five terms; it does not use a model-generated total. For RSS ≥6 with `decision=review` and `faithful=false`, one repair may target identified fields; the changed record is rechecked and rescored. QA requires final RSS ≥6 **and** `decision=accept`.
3. **Generate and adjudicate questions.** The [QA template](../backend/prompt/v3_qa_prompt.txt) separates facts known at the decision time from later evidence and the reference rationale. Automated QA review is optional and was disabled in the deposited snapshot; it is not the human-confirmation step. `run_export_single_case_v3_v2_entry.py` builds the numbered export and its case mapping. `run_extraction_review_sample_entry.py` prepares the separate 46-report extraction audit. For full reconstruction, `run_manual_qa_subset_entry.py` requires the adjudication workbook `ThyroCaseQA_public_QA_by_name.xlsx` (sheet `04_人工确认筛选`) and its matching per-item build snapshot `backend/result_v3/.exported_v2_building/`. `run_public_license_export_entry.py` uses sheet `06_可公开QA` and the generated export. These private reconstruction inputs and their PDF outputs are not release assets.
4. **Validate.** `run_sampled_40_qa_validation_v3_entry.py` reuses the frozen sample manifest and verifies case digests before answering. The [answer prompt](../backend/prompt/v3_answer_prompt.txt) excludes the report, reference answer and later findings. The [evaluation prompt](../backend/prompt/v3_evaluation_prompt.txt) scores six dimensions, each from 1 to 5 with higher always better. The item total is their mean rounded to one decimal. Model summaries use the stored item totals and sample standard deviations (`n−1`), rounded to four decimals.

Model requests are non-streaming. Prompt text, case inputs and page hashes identify individual cached tasks; changing a model name does not by itself invalidate completed tasks. The shared limiter caps concurrent calls at ten, pauses new requests on HTTP 429 and reduces effective concurrency during recovery. Runtime configuration describes a new run, not the historical identity of a validation judge.
