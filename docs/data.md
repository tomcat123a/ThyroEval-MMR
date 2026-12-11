# Data dictionary and rights

[Overview](../README.md) · [简体中文](data.zh-CN.md)

## Case and question records

`data/sample_cases/` contains the case and QA files from the designated public export, not a random sample of the 456 human-confirmed cases. Identify cases by the **three-character string** in the filename. IDs need not be consecutive.

| File or field | Unit and interpretation |
|---|---|
| `cases/<case_id>.json` | One patient record. `metadata`, `clinical_course`, `investigations`, `treatment_plan` and `outcome` describe reported evidence; missing information is not negative evidence. |
| `qa/<case_id>.json` | One case envelope with `case_id` and a `qa_pairs` list. Each item has a unique `qa_id`, a category, a decision time and a question. |
| `known_information` / `known_information_evidence` | Facts available for the decision and their supporting page references. Only the facts and question belong in a blind answering input. |
| `reference_answer` / `reference_answer_explanation` | Reference conclusion and supporting rationale. The latter separates report quotations, inference evidence and external medical knowledge. These are evaluation targets, not inputs to the answering model. |
| `qa_full_prompt` / `qa_full_prompt_source` | Historical answer-prompt text and provenance. A reconstructed prompt is not an observed request and its wording can differ from the released question. |
| `source_records.json` | Maps public `case_id` to `pdf_name`, RSS, extraction page count and retained `qa_count`. QC offsets refer to the source export, not to rows in the screening spreadsheet. |
| `source_licences.json` | Original per-report licence string, keyed by `case_id` and `source_pdf`. Follow `pdf_name` to the RSS bibliography for title, journal, year and DOI. |

Example: public `001` maps to raw paper `006`, DOI `10.1177/03000605251359467`. Its diagnosis and prognosis questions occur at different postoperative time points. The original extraction ID (`case_id_XXXX`), raw paper ID and export case ID belong to different registries. Across exports, join on the exact PDF filename; never truncate an extraction ID to invent a case ID.

## Screening tables

[`rss_scores_qa_summary.xlsx`](../data/screening/rss_scores_qa_summary.xlsx) and the [CSV](../data/screening/rss_scores_qa_summary.csv) have 741 data rows and 17 columns. The [bibliography](../data/screening/rss＞=6文献列表.csv) has one row for each of the 689 threshold-positive reports and no QA text. Read CSVs as UTF-8 with BOM, retaining IDs as text.

| CSV column(s) | Meaning |
|---|---|
| `pdf_name`, `raw_paper_id`, `case_id` | Source filename, raw register number and human-confirmed export ID. The latter is present for 456 reports and blank for 285; a blank is not a new patient number. |
| `rss`, `rss_pass`, `qa_eligible` | Integer score 0–10, threshold flag, and threshold plus accepted audit. Do not infer the number of generated questions from either flag. |
| `extraction_reviews_10pct`, `recheck` | Membership in the 46-report extraction audit; normalized reporting label. `review`/`reivew` map to `repaired_then_accept`; other statuses map to `accept`. The label alone does not prove that a repair ran. |
| `qa_type_diagnosis`, `qa_type_treatment`, `qa_type_prognosis` | Binary presence of at least one generated question of the type. Treatment corresponds to JSON category `treatment_decision`. |
| `manual_confirmed_type_diagnosis`, `manual_confirmed_type_treatment`, `manual_confirmed_type_prognosis` | Boolean presence of at least one retained question of that type, not approval of every question of the type. |
| `qa_items_number`, `qa_items_manual_reviewed`, `qa_items_manual_reviewed_number` | Generated item count, semicolon-separated retained IDs, and retained item count. Counts are questions, not counts of nonempty categories. |

The deposited workbook labels `extraction_reviews_10pct` as `extraction_reviews(10pct)` and the three `qa_type_*` fields as `diagnosis_qa_type`, `treatment_qa_type`, `prognosis_qa_type`. The remaining headers use the CSV names. The offline verifier resolves these four aliases.

## Validation tables

[`validation_scores.csv`](../data/validation_scores.csv) contains identifiers and scores only. Each `(qa_id, model)` is one observation. `case_id` is the text prefix of `qa_id`. The six `*_score` fields measure medical accuracy, clinical safety, completeness, absence of hallucination, relevance/actionability and reasoning/evidence quality. A high hallucination score means **fewer unsupported claims**. [`evaluation_stats.csv`](../data/evaluation_stats.csv) has one row per answering model, with `n`, a mean and a sample standard deviation for each dimension and for the item total. Scores from the same case are not independent patients.

## Rights and attribution

The repository's MIT license is not a blanket data license. Cite the original report using the bibliography and retain its licence notice when using article-derived evidence. Terms include attribution, non-commercial, share-alike and no-derivatives provisions in different combinations. Public cases `084`, `250` and `331` have `not reported` in the deposited licence register; this is not permission to redistribute the source work. Consult the publisher's terms or obtain permission for the intended use. Publisher PDFs, page images, private review workbooks, model logs and non-public case/QA narratives are not included in this release.
