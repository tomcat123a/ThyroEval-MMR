# Configuration and LLM Setup

## English

### 1. Create the active configuration

Copy `config.example.json` to `config.json` in the repository root. The runtime first checks `config.json` in the current working directory; if it is absent, it checks the repository root. Run commands from the repository root so relative paths and prompt lookup are predictable.

The configuration has two sections:

- `llm`: compatible endpoint, credential, model names, optional proxy, and Chat Completions request options.
- `pipeline`: input/output paths, concurrency, PDF page windows, retries, and quality-gate threshold.

### 2. Set the endpoint URL and key

Set `llm.base_url` to the base URL provided by your service operator. Do not include a key in the URL. The client accepts a base such as `https://YOUR-HOST/v1` and appends `/chat/completions`; it also accepts a URL that already ends in `/chat/completions`.

Set `OPENAI_API_KEY` in the process environment (recommended). The runtime uses that value first. Alternatively, set `llm.api_key` in the local `config.json`; keep this file untracked and never publish it. The example configuration intentionally contains no real endpoint or secret.

Example shell setup:

```bash
export OPENAI_API_KEY="replace-with-your-key"
```

The request uses the standard non-streaming chat format:

```json
{
  "model": "gpt-5.5",
  "messages": [
    {"role": "system", "content": "System instructions"},
    {"role": "user", "content": "User input"}
  ],
  "stream": false
}
```

For pages with images, the user message content is a standard multimodal content array containing `text` and `image_url` items. Images are sent as base64 data URLs. The client expects the response at `choices[0].message.content`; JSON tasks must return a JSON object matching the stage contract.

### 3. Configure model slots

`llm.models.generator` and `llm.models.assessor` map the two logical roles to model strings accepted by your endpoint. Defaults are `gpt-5.5` and `gemini-3.1-pro`. The software does not select a vendor, rewrite model names, or load provider SDKs. A single compatible endpoint may route both model strings, or the operator may expose a gateway that supports both.

### 4. Configure files and pipeline options

All paths in `pipeline` may be absolute or relative. Relative paths resolve from the detected repository root. The usual input layout is:

```text
data/
  included_papers.csv
  pdfs/
  pdf_pages/       # optional pre-rendered pages, grouped by PDF stem
prompts/
```

The CSV must contain a `pdf_name` column. `pdf_rel_path` is optional and, when supplied, must remain inside `pdf_dir`. Duplicate PDF names are ignored. `case_id` values are assigned and persisted in the pipeline output directory's `case_id_registry.json`.

| Setting | Default | Meaning |
|---|---:|---|
| `workers` | 10 | Concurrent cases; permitted range 1-20. Requests inside one case remain serial. |
| `timeout` | 360 | HTTP request timeout in seconds. |
| `retries` | 3 | Attempts for each uncached task. |
| `window_size` | 10 | PDF pages per model window for reports longer than 20 pages; range 1-20. |
| `window_overlap` | 0 | Shared pages between adjacent windows; must be less than `window_size`. |
| `rss_threshold` | 6 | Minimum RSS score used by Gate 2. |
| `rerun_completed` | false | Set true to force completed cases through the pipeline again. |
| `request_options` | `{}` | Additional endpoint-supported options such as `temperature`; transport always forces `stream: false`. |
| `http_proxy`, `https_proxy` | empty | Optional proxy URLs. Leave blank for direct connections. |

### 5. Run

From the repository root:

```bash
python src/thyrommr/run_care_qa_pipeline_entry.py
python src/thyrommr/run_care_qa_summary_entry.py
```

There are no CLI arguments. The pipeline writes caches and case bundles to `output_dir`; the summary entry reads those bundles and writes six XLSX files to `stats_dir`. For bulk processing, progress and estimated remaining time are printed from the number of pending cases.

### 6. Run the five local teaching cases

The repository includes `config.sample.example.json`, which points to the five-row `data/sample_cases/included_papers.csv`, corresponding PDFs, and pre-rendered page JPEGs. Copy it to the active config, set your endpoint/key, and run the pipeline command above. This config uses separate `results/sample_*` output directories so it does not overwrite full-corpus results.

To regenerate statistics from the included case bundles without making an LLM request, copy `config.sample-statistics.example.json` to `config.json` and run only the summary entry point. The five PDF/page-image pairs are included as teaching materials, remain subject to third-party rights, and are not covered by the MIT license; do not publish them without permission.

## 中文

### 1. 创建活动配置

将仓库根目录下的 `config.example.json` 复制为 `config.json`。程序优先查找当前工作目录的 `config.json`，不存在时回退到仓库根目录。建议始终从仓库根目录执行命令。

配置分为两部分：`llm` 配置兼容接口、密钥、逻辑模型、可选代理和请求参数；`pipeline` 配置输入输出路径、并发数、PDF 页窗口、重试次数和质量门槛。

### 2. 填写接口 URL 和 API Key

将 `llm.base_url` 设置为服务运营方提供的兼容接口基础地址，不要将密钥拼进 URL。客户端会对如 `https://YOUR-HOST/v1` 的基础地址追加 `/chat/completions`；若填写的地址已经以该路径结尾，则直接使用。

推荐通过环境变量设置 `OPENAI_API_KEY`，程序会优先读取它；也可在本地 `config.json` 的 `llm.api_key` 中填写。`config.json` 已被 `.gitignore` 排除，不要提交真实密钥。请求使用标准 OpenAI Chat Completions 的 `model`、`messages` 格式，并始终设置 `stream: false`。图片通过 user message 的 `image_url` 数据项发送。

### 3. 配置模型槽

`generator` 和 `assessor` 分别指定生成与评审角色所使用的模型字符串，默认值为 `gpt-5.5` 和 `gemini-3.1-pro`。代码不会选择供应商、改写模型名或加载供应商 SDK；所配置的兼容接口须能接收这些模型名。

### 4. 配置文件和流水线

CSV 必须有 `pdf_name` 列，`pdf_rel_path` 可选且不得越出 `pdf_dir`。重复 PDF 名会忽略；`case_id` 会分配并写入输出目录下的 `case_id_registry.json`。相对路径以仓库根目录为基准。

关键参数：`workers` 默认 10，范围 1-20；`timeout` 默认 360 秒；`retries` 默认 3 次；长于 20 页的报告按 `window_size`（默认 10 页）切窗，`window_overlap` 默认 0；`rss_threshold` 默认 6；`rerun_completed=true` 可强制重跑已完成病例。其余字段详见上方英文配置表。

### 5. 运行

在仓库根目录执行上方两条命令即可，无需命令行参数。流水线输出缓存和病例结果；统计入口从已完成结果读取数据并输出六个 XLSX。批量处理期间会显示待处理病例进度和预计剩余时间。

### 6. 运行随附五例教学样例

仓库提供 `config.sample.example.json`，已指向五行样例 CSV、对应 PDF 和页图。复制为活动配置、填写兼容接口与密钥，然后运行流水线入口；样例配置把输出放在单独的 `results/sample_*` 目录，不覆盖全量数据结果。

如需对随附病例 bundle 离线重算统计且不调用模型，将 `config.sample-statistics.example.json` 复制为 `config.json`，只运行汇总入口。五组 PDF/页图作为教学素材纳入仓库，但仍受第三方权利约束且不受 MIT 许可覆盖，未经许可不得公开发布。
