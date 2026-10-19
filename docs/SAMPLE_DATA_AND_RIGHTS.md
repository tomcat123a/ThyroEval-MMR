# Sample Cases and Third-Party Rights

## English

### What is included

`data/sample_cases/` contains per-case JSON/XLSX exports for `case_id_0001` through `case_id_0005`, in case-ID order. These are a small demonstration subset, not the full corpus. The original sample mapping is recorded in `manifest.csv`.

The sample folder does **not** contain the article PDFs or rendered page images. Those assets reproduce publisher content, and the five sources do not share one uniform license. Open access or free-to-read availability by itself is not permission to republish a PDF or page image under MIT.

### Source references and review status

| Case ID | Article | DOI / source | Asset handling in this repository |
|---|---|---|---|
| `case_id_0001` | Yamada et al. “Preoperative Cytological Diagnosis of Intrathyroidal Thymic Carcinoma” (2025) | [10.1002/dc.70011](https://doi.org/10.1002/dc.70011) | Publisher copyright notice is present; no repository redistribution license confirmed. PDF/page images omitted. |
| `case_id_0002` | Chamnanvej et al. “Thyroid Fibrosarcoma as a Rare Differential Diagnosis of Anaplastic Thyroid Cancer” (2025) | [10.1155/crie/6675175](https://doi.org/10.1155/crie/6675175) | Publisher labels the article Open Access; the exact article-level reuse terms must be checked before redistributing its PDF/page images. Omitted pending that verification. |
| `case_id_0003` | Kim et al. “Collision tumor of thyroid: A case report of synchronous papillary and follicular thyroid carcinoma” (2025) | [10.1097/MD.0000000000043982](https://doi.org/10.1097/MD.0000000000043982) | Publisher access and reuse terms are separate from the MIT code license. PDF/page images omitted pending explicit reuse-rights verification. |
| `case_id_0004` | Li et al. “Naphazoline eye drops for the treatment of Horner syndrome following radical thyroid cancer surgery” (2025) | [10.1177/03000605251359467](https://doi.org/10.1177/03000605251359467) | Article states CC BY-NC 4.0. That non-commercial license is not the repository MIT license; no PDF/page images are bundled. |
| `case_id_0005` | Beiriger et al. “Medullary thyroid cancer arising from a thyroid rest” (2025) | [10.1093/jscr/rjaf613](https://doi.org/10.1093/jscr/rjaf613) | Publisher page provides the article; exact article-level reuse terms were not confirmed for this bundle. PDF/page images omitted pending verification. |

This is a practical repository review, not legal advice. Check the license attached to the article version and any figure/image-specific credit lines before copying material. License status can vary by version and by included third-party figure.

### Using your own source files

To run the pipeline, obtain PDFs lawfully and place them under the configured `pdf_dir`; reference their names in the included-paper CSV. Page images may be pre-rendered under `pages_dir/<pdf-stem>/`, or the pipeline can render missing pages locally at 130 DPI with a maximum height of 1200 pixels. Keep locally supplied PDFs/images and any derived page images out of public distributions unless their licenses permit that use.

The included structured outputs may contain short source quotations and article-derived fields. Their presence in the sample set does not change the rights of the cited article. Users should review sample outputs before downstream redistribution.

## 中文

### 仓库包含内容

`data/sample_cases/` 按 case ID 顺序包含 `case_id_0001` 至 `case_id_0005` 的病例级 JSON/XLSX 导出。这只是演示子集，不是完整语料。原始映射记录在 `manifest.csv`。

样例目录**不包含**论文 PDF 和渲染页图。这些文件会复制出版商内容，且五篇论文的许可并不统一。免费阅读或开放获取本身不等于允许在 MIT 许可下重新发布 PDF/页图。

### 来源和许可核查状态

上表列出了前五个病例的论文和 DOI。case 0001 有出版商版权声明，未确认可在仓库再分发的许可；case 0002 虽标示开放获取，但未完成具体文章复用条款确认；case 0003 未确认明确再分发权；case 0004 明确为 CC BY-NC 4.0，与 MIT 许可不同；case 0005 未确认该文章可用于本仓库分发的具体许可。因此，当前统一不打包这五例 PDF 和页面图，以免误将第三方作品纳入 MIT 许可。

这只是仓库层面的实际核查，不构成法律意见。复制前请核对具体版本的文章许可及图表的单独署名/许可说明；不同版本或第三方图像可能适用不同条件。

### 如何使用自己的源文件

请自行合法获取 PDF，放入配置的 `pdf_dir`，并在纳入 CSV 中填写文件名。可将页图预先放入 `pages_dir/<pdf-stem>/`；未提供页图时，程序会在本地按 130 DPI 渲染缺失页，并将高度限制为 1200 像素。除非其许可允许公开分发，否则不要将自备 PDF/页图或派生页图加入公开发布版本。

结构化样例仍可能包含短来源引文及基于论文整理的字段。将其纳入样例并不会改变原论文的权利；用于二次分发前请自行审查。
