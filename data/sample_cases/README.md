# Sample Cases

This folder contains the first five case IDs in ascending order from the included-paper run. Case-level JSON/XLSX outputs are grouped under the same four names used by the pipeline:

- `Case record/`
- `QA pair/`
- `QC/`
- `validation/`
- `xlsx/` (one consolidated three-gate workbook per case)
- `cases/` (complete case bundles for offline statistics)
- `pdfs/<case_id>/` (the source article PDF)
- `pdf_pages/<pdf-stem>/` (numbered page JPEGs)

The five PDFs and their 29 page JPEGs are included in this teaching repository at the user's request. Page images were rendered at 130 DPI and capped at 1200 px high. The PDFs/images are third-party assets, not covered by the MIT license; do not publish or redistribute them without the required rights. `included_papers.csv` is a ready-to-run five-case input; `manifest.csv` maps IDs to articles, render settings, and rights notes. The `cases/` bundles can feed the offline summary script. All sample artifacts are examples, not a complete or independently validated medical dataset. Review [`../../docs/SAMPLE_DATA_AND_RIGHTS.md`](../../docs/SAMPLE_DATA_AND_RIGHTS.md) before reuse.

该目录按病例编号升序包含前五例 JSON/XLSX 导出、完整 bundle、源 PDF 和 29 张页图，按要求纳入当前教学仓库。页图按 130 DPI 渲染，最大高度限制为 1200 像素。PDF/页图是第三方素材，不受 MIT 许可覆盖；未取得相应权利前不得公开发布或重新分发。`included_papers.csv` 可直接作为五例输入，`manifest.csv` 记录源论文、渲染参数和许可提示；`cases/` 可供离线统计入口使用。样例不构成完整或独立验证过的医疗数据集。复用前请阅读 [`../../docs/SAMPLE_DATA_AND_RIGHTS.md`](../../docs/SAMPLE_DATA_AND_RIGHTS.md)。
