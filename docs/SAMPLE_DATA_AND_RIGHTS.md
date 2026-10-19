# Sample Cases and Third-Party Rights

## English

### What is included

`data/sample_cases/` contains the complete case bundles, per-case JSON/XLSX exports, five source PDFs, and all 29 corresponding rendered page images for `case_id_0001` through `case_id_0005`, in case-ID order. The sample CSV preserves the stable case ordering. These are local teaching materials, not the full corpus.

The PDFs and page images are included in this teaching repository at the user's explicit direction. They are third-party materials and are **not** covered by the repository's MIT license. Do not publish or redistribute them unless you independently obtain all required rights. Open access or free-to-read availability by itself is not permission to republish an asset.

### Source references and review status

| Case ID | Article | DOI / source | Asset handling in this repository |
|---|---|---|---|
| `case_id_0001` | “Preoperative Cytological Diagnosis of Intrathyroidal Thymic Carcinoma: A Case Report With Review of the Literature” (2025) | [10.1002/dc.70011](https://doi.org/10.1002/dc.70011) | Included only in the local teaching workspace. Publisher copyright notice is present; no broad redistribution license confirmed. |
| `case_id_0002` | “Thyroid Fibrosarcoma as a Rare Differential Diagnosis of Anaplastic Thyroid Cancer: A Case Report” (2025) | [10.1155/crie/6675175](https://doi.org/10.1155/crie/6675175) | Included only in the local teaching workspace. The article is labeled Open Access; verify the exact article-level terms before any further redistribution. |
| `case_id_0003` | “Collision tumor of thyroid: A case report of synchronous papillary and follicular thyroid carcinoma” (2025) | [10.1097/MD.0000000000043982](https://doi.org/10.1097/MD.0000000000043982) | Included only in the local teaching workspace. Explicit redistribution rights were not confirmed. |
| `case_id_0004` | “Naphazoline eye drops for the treatment of Horner syndrome following radical thyroid cancer surgery: A case report” (2025) | [10.1177/03000605251359467](https://doi.org/10.1177/03000605251359467) | Included under separate CC BY-NC 4.0 terms. This is not the repository MIT license and does not permit commercial reuse. |
| `case_id_0005` | “Medullary thyroid cancer arising from a thyroid rest: a case report” (2025) | [10.1093/jscr/rjaf613](https://doi.org/10.1093/jscr/rjaf613) | Included only in the local teaching workspace. Exact article-level redistribution terms were not confirmed. |

This is a practical repository review, not legal advice. Check the license attached to the article version and any figure/image-specific credit lines before copying material. License status can vary by version and by included third-party figure.

### Sample layout and local run

```text
data/sample_cases/
  included_papers.csv
  cases/<case_id>.json
  pdfs/<case_id>/<original-pdf-name>.pdf
  pdf_pages/<pdf-stem>/page_001.jpg
  Case record/  QA pair/  QC/  validation/  xlsx/
```

The five page-image counts are 6, 5, 8, 6, and 4 (29 total). All supplied page images were rendered at 130 DPI and resized only when needed to cap height at 1200 pixels. The sample page-image directories use the original PDF stems expected by the source loader. `config.sample.example.json` points to this CSV/PDF/page layout and writes new pipeline results outside the sample tree. To reproduce offline statistics from the included bundles without an LLM, use `config.sample-statistics.example.json`.

For other material, obtain PDFs lawfully and place them under the configured `pdf_dir`; reference their names in the included-paper CSV. Missing page images can be rendered locally at 130 DPI with a maximum height of 1200 pixels. Do not publish supplied PDFs/images or derived page images unless their licenses permit that use.

The included structured outputs may contain short source quotations and article-derived fields. Their presence in the sample set does not change the rights of the cited article. Users should review sample outputs before downstream redistribution.

## 中文

### 仓库包含内容

`data/sample_cases/` 按 case ID 顺序包含 `case_id_0001` 至 `case_id_0005` 的完整病例 bundle、JSON/XLSX 导出、五份源 PDF 和对应的 29 张逐页图片。这些仅作为当前非公开教学工作区的本地素材，不是完整语料。

应用户明确要求，这些 PDF 和页图已纳入当前教学仓库；它们是第三方材料，不受 MIT 许可覆盖。未取得所需权利前，不得公开发布或重新分发。开放获取或可免费阅读不自动等于有权重新发布。

### 来源和许可核查状态

上表列出了前五个病例的论文和 DOI。五份 PDF 和对应页图均已按要求纳入教学仓库；29 张页图按 130 DPI 渲染，并将高度限制为最多 1200 像素。各素材许可条件不同：case 0001 有出版商版权声明且未确认广泛再分发许可；case 0002 标示开放获取但具体复用条款仍需核查；case 0003、0005 未确认明确再分发权；case 0004 为 CC BY-NC 4.0。它们不因放入该目录而变成 MIT 许可内容。

这只是仓库层面的实际核查，不构成法律意见。复制前请核对具体版本的文章许可及图表的单独署名/许可说明；不同版本或第三方图像可能适用不同条件。

### 如何使用自己的源文件

可直接使用 `config.sample.example.json` 在本地运行随附五例；该配置将 CSV、PDF 和页图目录指向 `data/sample_cases/`，并把新结果写在该目录之外。若只需从已附病例 bundle 生成统计表，使用 `config.sample-statistics.example.json`，不需要 API key。

其他源文件仍须合法取得后放入配置的 `pdf_dir`，并在 CSV 中填写文件名。未提供页图时，程序会在本地按 130 DPI 渲染缺失页，并将高度限制为 1200 像素。除非许可允许公开分发，否则不要公开自备 PDF/页图或派生页图。

结构化样例仍可能包含短来源引文及基于论文整理的字段。将其纳入样例并不会改变原论文的权利；用于二次分发前请自行审查。
