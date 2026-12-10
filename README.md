# DataClean AI · Explainable Spreadsheet Cleaning and Automation

Recurring spreadsheet cleanup can introduce inconsistent fixes and leave analysts without evidence of what changed. DataClean AI profiles CSV and Excel inputs, creates a reviewable cleaning plan, and validates changes before producing exportable results. It preserves original files and records governance evidence in SQLite.

## Current status

The optional public demo configuration and deployment approval checklist are documented in the [hosted demo guide](docs/HOSTED_DEMO.md).

Development is complete. Stage 8 and the final local portfolio release were approved on December 10, 2026. The accepted scope covers local verification and simulated provider checks. **Final live verification for Gemini, Groq and Astra DB remains pending.**

Python and FastAPI control data access, profiling, planning, approvals, execution, audit and exports. React and TypeScript provide the analyst workspace in the approved Petrol Teal & Soft Sage theme. Streamlit remains available as a fallback.

The project is licensed under the [MIT License](LICENSE). The approved publication destination is [DataClean AI on GitHub](https://github.com/ABHILASHGANGOJIPETA/dataclean-ai). See the [publication checklist and repository metadata](docs/GITHUB_PUBLICATION.md).

The workflow covers missing values, duplicates, typed conversions, text and category normalization, outlier review, reference and business rules, structural review, and derived columns. The agent selects among allowlisted candidates. Operators see the preview, approve required operations and review validation before downloading a cleaned workbook, masked audit or business PDF. Reusable cleaning rules have their own approval and version lifecycle.

### Stage 8 evaluation

The deterministic workflow matched **31 labeled detections, 8 target cell corrections and 11 redundant-record removals** across the scored synthetic fixtures. The two clean controls had no edits. The 50,000-row CSV run took **39.26 seconds** through export, revalidation and benchmark checks on the test machine. These results apply to the defined evaluation units and fixtures. A separate scripted run, provider failure simulations and the remaining limits are documented in the verification report.

[Final verification and evaluation methodology](docs/STAGE_8_VERIFICATION.md) · [Architecture, setup, API and user guide](docs/PRODUCT_GUIDE.md) · [Portfolio and interview guide](docs/PORTFOLIO.md)

![DataClean AI Overview in Petrol Teal and Soft Sage](docs/evidence/stage8/1-light.png)

[Dark reports workspace](docs/evidence/stage8/8-dark.png) · [Sample consolidated PDF](docs/evidence/stage8/consolidated.pdf) · [All eight page captures](docs/STAGE_8_VERIFICATION.md#browser-evidence)

## DataClean AI on Windows

Run from the project directory or double-click the launcher.

```powershell
.\Start-DataClean.cmd
```

The launcher uses the existing Python 3.13 virtual environment and default application data directory under `data/application`. It starts or reuses managed loopback processes, checks backend identity and service health, and opens `http://127.0.0.1:8501`. On the first launch without a frontend build, it uses Node.js and npm to install the locked dependencies and compile the production assets. Provider requests are disabled by default. `-EnableLivePlanning` allows per-request consent in the UI. The launcher disables cloud synchronization and telemetry.

```powershell
.\Start-DataClean.cmd -NoBrowser
.\Start-DataClean.cmd -Stop
.\Start-DataClean.cmd -Streamlit
```

Stop the managed services before switching between React and Streamlit. Both use the same local application directory and durable workspace. A service stop ends live rollback snapshots and in-memory follow-up state. The launcher checks the workspace before reuse and leaves unmanaged port listeners alone.

### Frontend architecture

- `frontend/src/main.tsx` provides navigation, persistent theme preference and dataset-scoped run selection.
- `frontend/src/data-pages.tsx`, `workflow.tsx`, and `governance.tsx` implement the eight workspaces.
- `frontend/src/api.ts` provides typed request helpers, upload progress, active-job polling and protected downloads. Python remains authoritative for validation, risk classification, execution and export eligibility.
- `frontend/src/ui.tsx`, `button.tsx`, and `style.css` provide reusable components, tables, charts and design tokens.
- `apps/frontend.py` serves the production bundle and mediates same-origin requests over loopback. It reads the private local session server-side and forwards authentication to FastAPI. The browser stores the theme and selected resource IDs.

For development, run the normal launcher with `-NoBrowser`, then run `npm.cmd --prefix frontend run dev` and open `http://127.0.0.1:5173`. The loopback Vite proxy uses the existing gateway on port 8501. To rebuild production assets after code changes, run `npm.cmd --prefix frontend run build`.

See [Stage 7.3 implementation and acceptance](STAGE_7_3.md) for feature parity, dependency versions, backend changes, verification results, screenshots and known limitations.

### Business report downloads

Open **Reports and Downloads** to download or preview a Data Quality, Cleaning Comparison, AI Recommendation, Explainable AI, Masked Audit, Run Summary or Complete Consolidated Data Intelligence PDF. A profiled dataset can generate a quality PDF before planning begins. Run reports become available as the corresponding evidence is recorded.

Use **Masked Change History · Excel** for all recorded masked changes. **Technical exports · JSON** retains the existing report downloads and includes a complete masked audit export. PDFs summarize long sections and state their coverage. Report generation uses recorded local evidence and requires no AI-provider requests. See the [reporting enhancement acceptance notes](STAGE_7_3_REPORTS.md) for sample files, screenshots and testing.

## Planned architecture

1. Streamlit accepts uploads and displays quality findings, proposed changes, approvals, and results. FastAPI exposes the same workflow for automation.
2. Python loads the file and assigns stable row identifiers. A profiler detects issues such as missing values, duplicates, inconsistent formatting, and invalid types.
3. Gemini proposes approved tool calls from a minimized issue summary. Groq is the backup. If both are unavailable, a deterministic planner proposes supported rules and leaves ambiguous cases for review.
4. Pydantic validates tool names and arguments against the registry. A policy gate requires explicit approval for operations such as deleting rows, imputing values, or coercing ambiguous values.
5. Deterministic Python functions apply approved actions to a copy. Validation checks the result. Each change records the original value, new value, row identifier, column, operation, reason, and validation status.
6. Local SQLite stores rules and history by default when Astra DB is unconfigured or unavailable. The exporter writes the cleaned workbook and quality report separately from the source.

## Technology stack

| Area | Tools |
| --- | --- |
| Runtime and processing | Python 3.13, pandas, NumPy, OpenPyXL |
| Planning | Google Gemini, Groq backup, optional future Azure OpenAI |
| Schemas and configuration | Pydantic, python-dotenv |
| Persistence | Astra DB and Python's built-in SQLite |
| API and dashboard | FastAPI, Uvicorn, Streamlit, Plotly |
| Testing | Pytest and HTTPX |

## Windows setup

Run from the project root in PowerShell with Python 3.13 installed. If the `python` alias is unavailable, substitute the full interpreter path.

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-cache-dir -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

In VS Code, select `.venv\Scripts\python.exe` as the Python interpreter. The commands above work without PowerShell activation. Cloud integrations will use optional credentials documented in `.env.example`. Stage 1 requires no credentials or billing.

## Stage 2 connectivity

Use the workspace's ignored `.env` or set process environment variables. Process variables take precedence. Configure `GEMINI_API_KEY`, `GROQ_API_KEY`, `ASTRA_DB_API_ENDPOINT`, and `ASTRA_DB_APPLICATION_TOKEN` for live checks. Use free-tier projects or accounts for the live checks because the model catalog does not report the account's billing tier. `ASTRA_DB_KEYSPACE` defaults to `default_keyspace` and `REQUEST_TIMEOUT_SECONDS` defaults to 12.

Run from the project root in PowerShell.

```powershell
$env:PYTHONPATH = (Join-Path $PWD 'src')
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m data_cleaning_agent.connectivity
.\.venv\Scripts\python.exe -m data_cleaning_agent.connectivity --live
```

The local probe writes and reads a synthetic record in a temporary SQLite database under `data/`. The optional live probe checks each LLM's catalog for its approved model, then sends one short synthetic prompt to each available model. The Astra probe lists collection metadata without displaying collection names or reading or changing records. The live command exits with status 1 if any check fails or credentials are missing.

The approved models are `gemini-3.1-flash-lite` and `openai/gpt-oss-20b`. See the [Gemini free-tier pricing](https://ai.google.dev/gemini-api/docs/pricing) and [Groq free-plan limits](https://console.groq.com/docs/rate-limits).

`generate_with_fallback` tries Gemini first and tries Groq if Gemini fails or is unconfigured. It retries a service failure once per provider and switches promptly after rate limits and timeouts. Each handled failure appears in the returned result. When both providers fail, the result status is `unavailable`.

For application storage, pass an Astra adapter factory and a local database path to `select_storage`. It chooses SQLite if Astra is unavailable or the configured collection is missing. Set `ASTRA_DB_COLLECTION` to a pre-existing, project-owned collection to enable Astra record storage. The default is `cleaning_agent_records`. The backend stays fixed for the lifetime of that selection so a failed write cannot silently move records between databases.

## Stage 3 local profiling

The loader reads the source without writing to it, computes a SHA-256 fingerprint, and assigns row IDs scoped to that fingerprint and sheet. Column IDs such as `c1` follow source column order so duplicate headers stay distinguishable. The original headers and values are available in the in-memory dataset. The profiler reads that dataset, applies deterministic detection and configured rules, and produces a Pydantic report. Reports contain masked evidence, quality scores, and proposed future operations requiring approval. Stage 3 is offline and uses no cloud credentials.

The profiler covers observed and candidate missingness, missingness patterns, exact and normalized duplicates, identifier conflicts, bounded RapidFuzz entity candidates, Unicode and formatting findings, semantic hints, numeric and categorical distributions, anomaly candidates, schema differences, and heuristic sensitivity flags.

From the workspace root in PowerShell, use the setup instructions above if dependencies are missing. The demo needs a new output directory. Keep private inputs and outputs under the Git-ignored `data/` folder.

```powershell
$env:PYTHONPATH = (Join-Path $PWD 'src')
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m data_cleaning_agent.profiling.demo demo --output data/stage3-demo
.\.venv\Scripts\python.exe -m data_cleaning_agent.profiling.demo sheets data/input.xlsx
.\.venv\Scripts\python.exe -m data_cleaning_agent.profiling.demo profile data/input.xlsx --sheet-index 0 --output data/profile.json
.\.venv\Scripts\python.exe -m data_cleaning_agent.profiling.demo profile data/stage3-demo/employees.csv --config data/stage3-demo/employees_config.json --reference verified=data/stage3-demo/employees_reference.csv --output data/employee-profile.json
```

### Rule configuration

Use exact header names or references like `@c2` for duplicated headers. Column, factor, and comparison arguments name source columns. Reference keys resolve in the supplied dataset. String equality uses the source strings, so CSV identifiers and allowed values containing leading zeros should be specified as JSON strings.

```json
{
  "expected_columns": ["employee_id", "status", "start_date", "end_date", "salary"],
  "identifiers": ["employee_id"],
  "semantic_overrides": {"start_date": "date", "end_date": "date"},
  "allowed_categories": {"status": ["active", "inactive"]},
  "rules": [
    {"kind": "required", "column": "employee_id"},
    {"kind": "unique", "column": "employee_id"},
    {"kind": "regex", "column": "employee_id", "pattern": "[0-9]{7}"},
    {"kind": "range", "column": "salary", "minimum": "0", "when": {"column": "status", "equals": "active"}},
    {"kind": "compare", "column": "start_date", "other_column": "end_date", "comparison": "date", "operator": "le"}
  ]
}
```

Rules also support `allowed`, `type`, `product` with a tolerance, `reference` membership, and keyed `accuracy`. For `product`, set `column` to the total, `other_column` to the first operand, and `factor_column` to the second operand. For `reference`, set `reference` and `reference_column`. A keyed `accuracy` check also takes `key_column` and `reference_key`. Supply each reference as `--reference NAME=PATH`. Regex rules use Rust regex syntax and match the entire field. Review-only prohibited character patterns and configured government or financial patterns can be set separately through `special_characters` and `sensitive_patterns`.

### Quality scoring

Each applicable dimension is `100 × (assessed − violations) / assessed`. An overlapping group of checks counts each failing row or cell once per dimension. A zero denominator produces JSON `null`. The overall score is the weighted mean of applicable dimensions with positive weights, with equal weights by default.

| Dimension | Denominator and what fails |
| --- | --- |
| Completeness | Every source cell. Null, empty, and whitespace-only cells fail. Hidden markers remain candidates. |
| Uniqueness | Every source row. All members of exact duplicate groups and violations of explicitly configured uniqueness rules fail. |
| Validity | Distinct cells assessed by allowed-value, range, type, and regex rules. |
| Consistency | Distinct target cells assessed by explicit cross-column and arithmetic rules. |
| Integrity | Distinct cells checked against supplied reference keys. |
| Accuracy | Distinct cells compared to known reference values using unique reference keys. |

Optional inputs missing from a cross-column rule and unmatched accuracy keys are unassessed. The report records assessed and failed counts. High scores can reflect limited rule coverage, and a small reference sample can strongly influence an equally weighted score. Review findings from fuzzy matching, semantic inference, and statistical checks do not lower these scores on their own.

### Reports and limitations

The demo writes synthetic CSVs, fixed-seed manifests, reference inputs, rule configs, full profiling JSON, and a benchmark summary. The full report includes positional column IDs, row IDs, masked representative evidence, frequency counts, severity, rule evidence, proposed operation IDs, and required validation.

Example issue from the generated employee report

```json
{
  "issue_id": "issue-0013",
  "category": "invalid_email",
  "column_id": "c3",
  "affected_row_ids": ["5a958fb214c0ddf056b5b59f5e851dcd50d27f48ed572139256998a8a7d48a27:csv:r7"],
  "affected_records": 1,
  "evidence": {"preview": "[masked]"},
  "severity": "medium",
  "confidence": 0.9
}
```

Measured on the development workspace with Python 3.13.14 and RapidFuzz 3.14.3. Each manifest check requires its expected issue category and column to include all injected rows. The manifests cover known injections, so they measure recovery for those cases only. The issue totals count report entries, some of which group many rows.

| Dataset | Rows × columns | Findings | Manifest checks found | Score | Profile | Ingest + profile | JSON export |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Employees | 1,000 × 15 | 83 | 40/40 | 83.0715 | 0.512 s | 0.574 s | 0.023 s |
| Transactions | 10,000 × 15 | 82 | 40/40 | 83.3072 | 5.113 s | 5.250 s | 0.389 s |
| Performance | 50,000 × 12 | 79 | 40/40 | 83.3281 | 21.758 s | 22.322 s | 2.263 s |

The synthetic accuracy reference assessed one row in each dataset and deliberately disagreed with its source value, giving accuracy a score of zero. SHA-256 fingerprints matched before and after profiling for all three inputs.

- CSV detection supports commas, semicolons, tabs, and pipes, with UTF-8, BOM-marked UTF-8/16/32, and Windows-1252 fallback. Ambiguous dialects can be set with `--delimiter`. CSV values stay as text, including leading zeros.
- XLSX ingestion keeps formula expressions inert and blocks macro archive markers and DTD/entity declarations. Excel display masks such as `00000` and rich styling are kept in the source workbook. A numeric cell with a display mask stays numeric in the ingested frame.
- Inputs are bounded to 32 MiB, 100,000 rows, and 256 columns by default, with additional archive expansion limits for XLSX. Profiling is in memory and exported row evidence can make JSON files large.
- Fuzzy matching uses bounded prefix/suffix candidate blocks. Related values outside those blocks can be missed. Category mappings are bounded and abbreviation matching covers initials. Grouped findings and sensitivity flags require review.
- Date, numeric, currency, and unit recognition uses conservative lexical patterns. Date comparisons use calendar days, and the profiler leaves ambiguous day/month and decimal/grouping interpretations unresolved. It does not check phone validity using country numbering plans or email deliverability.
- Reports mask raw values and column names. Numeric summaries and correlations for suspected sensitive columns are withheld. The remaining aggregate statistics and row identifiers still warrant access controls.
- Pandera declares Python 3.13 support. Stage 3 uses the existing Pandas and Pydantic stack to keep conditional rows, reference matching, audit IDs, and scoring denominators in one validation pass. [Pandera on PyPI](https://pypi.org/project/pandera/)

## Stage 4 deterministic cleaning

The engine ties a plan to a source SHA-256 fingerprint and a working revision. Every operation names an allowlisted tool, stable targets, and one or more Stage 3 issue IDs. An operation can depend on earlier operations. Dry-run computes changes on scratch state and emits masked previews with affected counts, conflicts, and approval tokens.

### Registry and recommendation mapping

| Stage 3 recommendation | Registry tools |
| --- | --- |
| `review_missing_value_policy` | `normalize_missing_markers`, `impute_missing`, `remove_empty_rows`, `align_schema` |
| `review_duplicate_candidates` | `resolve_duplicates`, `merge_records` |
| `map_reviewed_categories` | `map_categories` |
| `normalize_reviewed_text` | `normalize_text` |
| `review_statistical_candidate` | `treat_outliers`, `map_categories` |
| `review_sensitive_data_handling` | `protect_sensitive_values` |
| `review_schema_structure` | `align_schema` |
| `review_rule_violation` | `reconcile_business_values`, `convert_numeric`, `normalize_dates`, `normalize_boolean` |
| `standardize_reviewed_format` | `normalize_text`, `convert_numeric`, `normalize_dates`, `normalize_boolean`, `convert_units` |

Each mapping is further filtered by issue category. The `inspect` command prints every issue's allowed tools, using an empty list for unsupported findings. Examples include formula cells, primary-key candidates, high cardinality, missingness patterns, and invalid email or phone values with no authoritative correction. Some mapped tools provide flags or a protected schema review only. The supported measurements are g/kg, cm/m, and ml/l. No exchange-rate conversion is implemented.

### Approval, execution and rollback

- Low-risk whitespace and NFC operations or flag-only reviews can run from an explicit plan, with an optional policy requiring approval. Case changes, character removal, numeric/date conversion, and explicit format choices require review. Imputation, deletion, merging, category remapping, outlier edits, business corrections, and privacy changes require approval.
- Approval binds to the full plan, operation, source fingerprint, working revision, and reference context. Identifier or suspected sensitive-field imputation requires separate authorization on that approval. The calling application owns approver identity and authentication. Keep approval input separate from future model output.
- Committing an operation requires its dependencies to succeed. The default failure policy stops subsequent operations, and `continue` allows independent operations. Each operation uses scratch state and is discarded if validation fails. Pass the Stage 3 configuration to also reject newly introduced configured rule violations.
- The current session can restore its latest committed working snapshot, including deleted rows and columns. Raw original and new values, reason, and parameters remain in the local in-memory audit; exports mask them. Replay tracking is session-scoped. JSON plan inputs should be stored locally because parameters can contain literals and business context.
- Column renames keep internal column IDs. Prefer `@cN` references for rules when renaming headers. A rule targeting a dropped column must be revised explicitly before post-cleaning comparison. Whole-dataset post-profiling highlights resolved, remaining and introduced findings and reports per-dimension score deltas. A finding match requires the same category and column, plus overlapping stable rows where available.
- CSV and XLSX exports use exclusive file creation and neutralize formula-like strings in data and headers. XLSX converts illegal XML control characters to visible escape sequences. Sensitive data can still be present in cleaned exports if no approved privacy operation covered it.

### Run the demonstration or review a plan

```powershell
$env:PYTHONPATH = (Join-Path $PWD 'src')
.\.venv\Scripts\python.exe -m data_cleaning_agent.cleaning.cli tools
.\.venv\Scripts\python.exe -m data_cleaning_agent.cleaning.cli demo --inputs data/stage3-verified --output data/stage4-demo
.\.venv\Scripts\python.exe -m data_cleaning_agent.cleaning.cli inspect data/stage3-verified/employees.csv --findings data/stage3-verified/employees_profile.json
```

The synthetic benchmark writes a fully bound example plan under each dataset directory. In a regular plan, use the fingerprint and revision printed by `inspect`, and select actual issue and row IDs. A simple operation entry looks like this.

```json
{
  "id": "trim-notes",
  "tool": "normalize_text",
  "issue_ids": ["issue-0011"],
  "columns": ["c2"],
  "reason": "The approved note format excludes outer whitespace.",
  "parameters": {"trim": true}
}
```

Use a new output path for each command. The same source, plan, config, and references must be used during preview and execution. A reviewed approval file is a JSON array with `operation_id` and the corresponding `token` from the preview. Set `allow_sensitive_or_identifier_imputation` only when that additional authorization is explicit.

```powershell
$source = 'data/stage3-verified/employees.csv'
$report = 'data/stage3-verified/employees_profile.json'
$cfg = 'data/stage3-verified/employees_config.json'
$ref = 'verified=data/stage3-verified/employees_reference.csv'
$plan = 'data/stage4-demo/employees/synthetic_plan.json'
.\.venv\Scripts\python.exe -m data_cleaning_agent.cleaning.cli preview $source --findings $report --config $cfg --reference $ref --plan $plan --output data/preview.json
.\.venv\Scripts\python.exe -m data_cleaning_agent.cleaning.cli execute $source --findings $report --config $cfg --reference $ref --plan $plan --approvals data/approved.json --output data/cleaned-employee
```

The local demonstration uses known synthetic values only. General corrections still require domain evidence. The merge tool supports a reviewed pair with field-level decisions. More complex multi-record reconciliation, advanced statistical imputation, and persistent audit or rollback are future work. Pseudonymization uses a caller-supplied local HMAC key through the Python API and does not guarantee anonymization.

### Measured Stage 4 results

The verified run wrote `data/stage4-final/`. Each plan ran nine operations, edited five cells, and removed four rows. The five labeled cell values and four labeled removals and lineage decisions matched expectations on every dataset. The demonstrations used three duplicate removals and one empty-row removal per dataset. Pairwise merge, column deletion, and their restoration were exercised in Pytest.

| Records | Overall before → after | Resolved / remaining / introduced findings | Preview | Execute | Reprofile + export | End to end |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 83.0715 → 99.8628 | 34 / 49 / 1 | 0.671 s | 0.644 s | 1.037 s | 2.589 s |
| 10,000 | 83.3072 → 99.9863 | 34 / 48 / 2 | 6.955 s | 7.325 s | 10.258 s | 26.059 s |
| 50,000 | 83.3281 → 99.9973 | 31 / 48 / 1 | 32.151 s | 32.309 s | 41.280 s | 112.944 s |

All three runs verified snapshot restoration and source hashes. The increase in the overall score is strongly influenced by correcting the one synthetic record assessed for accuracy. Source loading, governance checks, and post-cleaning profiling are included in the end-to-end time. The pipeline holds data and its reports in memory. The CLI accepts profiles up to 256 MiB, plans up to 8 MiB, and configuration and approval JSON up to 1 MiB each.

## Stage 5 controlled agent

The agent observes the profiling report, creates eligible local choices, asks a provider to select among them, validates the response, and runs Stage 4 dry-run. A plan can pause for human approval or for further context. Explicit execution applies authorized operations through Stage 4. The agent reprofiles the working copy and reports resolved, remaining, and new findings. An additional planning round is caller-initiated and bounded by the session limits.

### Provider and privacy controls

- Gemini `gemini-3.1-flash-lite` is primary and Groq `openai/gpt-oss-20b` is backup. An exact-model availability check precedes live generation. Startup reads the existing local settings. Use credentials assigned to free-tier accounts and enable live mode explicitly. A catalog response can verify model availability, while billing tier is confirmed by the operator.
- Provider output is constrained JSON with numbered candidates, a decision enum, a rationale enum, and a qualitative uncertainty label. Local validation rejects unknown fields, fabricated candidates, unsupported choices, and uncertain operations. It then binds selected candidates to a local dataset fingerprint, revision, stable IDs, and validated parameters. The model cannot supply executable parameters or grant approval. Uncertainty labels are review signals.
- The outbound context is constructed from allowlisted columns, semantic and issue labels, aggregate counts, tool descriptions and parameter shapes, rule kinds, available reference counts, and candidate dependencies. Raw cells, headers, row IDs, fingerprints, evidence strings, reference names, constraint values, and recipe literals stay local.
- A rate limit or timeout switches providers without retry. A service failure can retry once per provider by default. Invalid JSON and policy rejections can also fall back while the generation budget remains. Reports include provider, model, attempt status, safe HTTP status, duration, and SDK-reported token counts.
- `Limits` defaults to two planning rounds, four generation requests, one retry per provider per round, eight operations, a 500 affected-record budget, and 20,000 outbound prompt bytes. Execution has a 120-second cooperative deadline checked by Stage 4 between operations and before committing. The timer cannot interrupt an operation already in progress.

### Tool selection and approval

Stage 4's 15 tools remain available through validated local recipes where their findings and protected-field policy permit. The default candidate builder offers whitespace and NFC normalization, exact duplicate resolution, empty-row review, and outlier flagging. Business-specific choices need operator recipes. These can supply trusted category maps, conversion formats, reference data, approved merge decisions, or dependencies. An unsupported observation can be reviewed, deferred, or left unchanged.

Recipes are local JSON arrays. Each entry has `id`, `issue_id`, `tool`, and optional `columns`, `rows`, `parameters`, and `depends_on`. Only include explicit business context you can verify. The decision report separates selected strategies from deterministic validation and execution outcomes.

Execution checks all required approvals before starting the plan. Approved selections remain bound to the operation, parameters, and working revision. The CLI asks for explicit confirmation of the displayed plan; a separate calling application must authenticate any remote approver. Session memory stores proposal and outcome history without carrying approval authority into a new plan.

### Run locally

```powershell
$env:PYTHONPATH = (Join-Path $PWD 'src')
.\.venv\Scripts\python.exe -m data_cleaning_agent.planning.agent_cli mock-demo --output data/stage5-mock-demo
.\.venv\Scripts\python.exe -m data_cleaning_agent.planning.agent_cli run data/input.csv --mode mock --output data/stage5-preview
.\.venv\Scripts\python.exe -m data_cleaning_agent.planning.agent_cli run data/input.csv --mode mock --execute --output data/stage5-executed
.\.venv\Scripts\python.exe -m data_cleaning_agent.planning.agent_cli live-smoke --authorize-free-tier-live --output data/stage5-live-demo
```

Use a new output directory for each run. The mock demo uses labeled recipes and explicit fixture approvals. The live smoke generates a tiny synthetic CSV, verifies each approved model, and saves local decisions and proposed plans. It stops at preview. The regular `run` command defaults to preview-only unless `--execute` is supplied.

### Measured Stage 5 results

The scripted provider selected **18/18** pre-labeled tools, with one mock request and zero cloud requests per benchmark. These fixtures test routing and execution, not model accuracy.

| Synthetic rows | Planning + preview | Execution | Reprofile | Findings resolved / remaining / introduced | Quality before → after |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 0.541 s | 0.610 s | 0.547 s | 22 / 61 / 0 | 83.0715 → 99.7963 |
| 10,000 | 5.012 s | 5.005 s | 4.067 s | 22 / 60 / 1 | 83.3072 → 99.9797 |
| 50,000 | 21.133 s | 22.117 s | 18.992 s | 19 / 60 / 0 | 83.3281 → 99.9959 |

The 50,000-row fixture used an 8,421-byte aggregate prompt. All three preserved their source files. The quality increase is strongly influenced by one corrected synthetic accuracy reference on each dataset.

Groq returned a schema-valid plan, selected one of the two labeled synthetic choices, and reported 654 input and 201 completion tokens, including 139 reasoning tokens. Gemini catalog checks succeeded, and three generation attempts returned service errors. The final attempt returned HTTP 503. No live plan was executed. General selection precision, durable identity and approval tracking, and persistent agent memory remain outside the verified scope.

## Stage 6 durable governance

`GovernedRun` wraps the Stage 5 agent with a workspace-scoped SQLite ledger. It stores versioned dataset metadata, profile and planning summaries, plan fingerprints, run-scoped approvals, masked changes, execution and validation results, quality history, preferences, snapshot metadata, and synchronization status. Writes use parameterized SQL, foreign keys, indexed queries, and transactions. An append-oriented event chain records the lifecycle. Its hashes can detect ordinary changes and inconsistencies, but a party able to rewrite the entire ledger can also rewrite its hashes.

### Approval and restart behavior

- Call the governed workflow from the trusted application boundary. An `Authority` object carries an application-asserted UUID, workspace and scopes. The local CLI is an operator tool. Stage 7 must authenticate identities and enforce workspace access for remote callers.
- A new run issues fresh challenges from the exact Stage 4 preview. Old grants cannot satisfy new challenges. SQLite stores challenge hashes, subject references, plan fingerprints, and revisions. An atomic unique replay claim is committed before the deterministic engine starts, and remains consumed even if execution fails.
- If an application stops with a claimed run still executing, local history reports `review_required`. Inspect the outcome before attempting any remediation. The system does not automatically rerun or resume an interrupted operation.
- Snapshot metadata includes a revision integrity hash, expiry and availability. An authorized same-session restore verifies the original hash. After restart the SQLite ledger can report snapshot availability, while raw snapshots remain in memory and cannot be restored across the restart.

### Reusable rules and explanations

Use `RuleMemory.create` for a draft and explicitly call `change_state` with an authorized identity to approve, deactivate, or revoke a version. Approval of a newer version deactivates the old approved version. Expired, revoked, out-of-scope, incompatible, and conflicting rules are excluded. Retrieval ranks exact dataset and context matches ahead of broader workspace matches and checks that the approved mapping applies to observed candidates. Rule references and usage times are local. The `include_advisory_rules` preference can disable retrieval for an operator.

Supported persistent templates cover approved non-sensitive category codes, explicit date conventions, missing markers, and context-bound arithmetic using stable operand columns. One-time corrections and model responses do not create reusable rules. The agent receives numbered candidates as in Stage 5. Stored recipe literals stay local, and historical approval never grants execution authority.

The explanation view renders stored evidence with deterministic templates. It exposes dataset quality, column findings, operation rationale and approval, and stable cell IDs with masked values. A decision records whether it came from the scripted local provider or combines a model selection with deterministic validation. Failed operations remain failed in the explanation. Historical memory influence does not involve retraining.

### Cloud projection and local privacy

SQLite remains authoritative. `sync_configured` is disabled by default and requires a trusted synchronization scope plus explicit opt-in. Astra receives only the `CloudSummary` allowlist of opaque record ID, schema version, dimensions, status, count of changed cells, and optional aggregate quality scores. Raw data, reusable mapping literals, approval records, change rows, and snapshots stay local. Sync uses one-way read-back, bounded retries, and a stable record ID. Conflicting cloud documents are reported, and cloud errors leave local history available.

The live synthetic Astra probe verified create, retrieve, update, retrieve again, and cleanup of one unique record. Collection creation timed out at the client, and the configured collection was present on the next check. The empty project collection remains. No actual run history was synchronized to the live service.

New SQLite files request owner-only permissions where supported. On Windows, protection depends on the inherited workspace ACL. SQLite is not encrypted at rest by this project. Keep files and reports under Git-ignored `data/`. Store only explicitly approved, non-sensitive rule codes and treat masked reports and source identifiers as controlled local artifacts.

### Local CLI and verified demonstration

Run the first two commands as separate Python processes. Use a new demo output directory.

```powershell
$env:PYTHONPATH = (Join-Path $PWD 'src')
.\.venv\Scripts\python.exe -m data_cleaning_agent.storage.governance_cli demo-first data/stage6-demo
.\.venv\Scripts\python.exe -m data_cleaning_agent.storage.governance_cli demo-second data/stage6-demo
$summary = Get-Content -Raw data/stage6-demo/second-summary.json | ConvertFrom-Json
.\.venv\Scripts\python.exe -m data_cleaning_agent.storage.governance_cli history data/stage6-demo/history.sqlite3 --workspace synthetic --run $summary.run_id --rules --output data/stage6-demo/history.json
```

In the offline demo, the first run corrected two category cells and separately approved one reusable mapping. After restart the second run retrieved that rule, excluded one incompatible schema and one revoked rule, and corrected two more cells following fresh approval. The ledger rejected replay of the first plan and retained the audit trail when the mocked cloud timed out twice. The planning prompts were both 1,385 bytes. Quality remained 100 because category representation without a failing explicit rule is a review finding. General memory-assisted model quality and token savings remain unmeasured.

The final run wrote 39 audit events across both processes and the replay check. All event hashes verified. Creating and approving the rule took 30.1 ms. Reopening the ledger and reading the first run took 24.0 ms, rule retrieval took 4.8 ms, and second-run planning with preview took 10.8 ms. These are single-run measurements from the synthetic fixture. The full local suite passed 107 tests and `pip check` found no broken requirements.

## Stage 7 local web application

Streamlit makes authenticated HTTP requests to FastAPI over loopback. FastAPI validates inputs and workspace access before calling the application services. The services schedule bounded local work and use the existing profiling engine, agent, deterministic cleaning registry, governance ledger, and guarded exporters.

### Start the Streamlit fallback on Windows

After stopping any managed React instance, run `.\Start-DataClean.cmd -Streamlit`. The launcher uses the existing virtual environment, provisions a local workspace under `data/application`, starts both services on loopback, verifies the shared workspace, and opens the [dashboard](http://127.0.0.1:8501). Use the same command to reopen the dashboard. It reuses healthy managed processes.

The dashboard opens directly. Its local access token stays in a Git-ignored, server-side file under the application data directory. Local single-user mode trusts people with access to that desktop and loopback server. Use authenticated mode for situations that require separate user identities, and keep the local dashboard off network proxies.

The launcher uses a process-scoped execution policy for the script it invokes. Machine policy and Python settings stay unchanged. For a headless health check or to stop services started by this launcher, use:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-DataClean.ps1 -Streamlit -NoBrowser
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-DataClean.ps1 -Stop
```

If another application owns one of the default ports, stop it separately or specify `-ApiPort` and `-FrontendPort` when launching. The launcher leaves unmanaged processes alone. Local startup logs are in the application data folder. Pass `-EnableLivePlanning` when starting a stopped instance to make the Live AI workflow available. Every live request still requires confirmation in the dashboard. Cloud synchronization stays disabled in the single-user launcher.

### Start in authenticated mode

From the project root in PowerShell, provision a local identity. The command writes a generated token only to the chosen Git-ignored file.

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
.\.venv\Scripts\python.exe -m data_cleaning_agent.application.local_access --workspace demo --role manager --token-file data/application/demo-access.local
.\.venv\Scripts\python.exe -m uvicorn apps.api:app --host 127.0.0.1 --port 8000 --no-access-log
```

In a second PowerShell terminal at the project root, start the dashboard.

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
.\.venv\Scripts\python.exe -m streamlit run apps/dashboard.py --server.address 127.0.0.1 --port 8501 --server.headless true --browser.gatherUsageStats false
```

Open the [dashboard](http://127.0.0.1:8501) and copy the workspace token from the local file into the masked sign-in field. The [health check](http://127.0.0.1:8000/health), [Swagger UI](http://127.0.0.1:8000/docs), and [OpenAPI schema](http://127.0.0.1:8000/openapi.json) are available on the same machine. Swagger's Authorize control accepts the provisioned token. Use `CLEANING_APP_DATA` in both provisioning and the backend process only when selecting a different application folder under `data/`.

### Workflow and pages

| Page | Workflow |
| --- | --- |
| Overview | Workspace totals, recent activity, quality dimensions, outcome and history charts. |
| Dataset upload | Upload CSV or XLSX, select an Excel sheet, preview masked rows, supply optional profiling rules and references, then start profiling. |
| Data quality | Review applicable dimensions, missingness, distributions, issue categories and severity. Filter findings by column, tool and category. |
| Recommendations | Choose manual or scripted mode, or explicitly authorize live planning if the backend enables it. Review selections, reasons, risk, timing and memory influence. |
| Cleaning workspace | Review the dependency-ordered plan and masked dry-run. Approve or reject individual operations. Confirm execution separately and review validation. |
| Explainability and audit | Inspect dataset, column, operation and cell evidence, and filter audit events by date, operation, and event type. |
| Reusable memory | Inspect compatibility, create a draft, approve the rule separately, version it, deactivate it, or revoke it. |
| Reports and exports | Download authenticated CSV, XLSX, and JSON reports and inspect before-and-after quality. |

In DataClean AI, the workflow strip shows the current stage. The next-step buttons carry the selected dataset or run forward through analysis, recommendations, review, explanations, and downloads. The cleaning workspace shows one selected operation at a time. Each required approval and final execution confirmation remains explicit.

The Stage 7.1 verification entered the dashboard without a login widget, recorded four required approvals through the redesigned controls, and executed eight operations on the 1,000-row synthetic employee dataset. Both exports contained 998 rows. Quality changed from 83.0715% to 99.7879%. The backend reported 19 resolved findings, 64 remaining, and none introduced. Verification also uploaded a two-sheet XLSX, selected its second worksheet, and approved a reusable rule separately in Agent Memory. Results are under `data/stage71-verified/` and actual browser screenshots are under `data/stage71-screenshots/`.

### REST endpoints

| Area | Endpoints |
| --- | --- |
| System | `GET /health`, `/me`, `/overview`, and `/system/{providers,storage,capabilities}` |
| Datasets | `GET/POST /datasets`, `GET /datasets/{id}`, `GET /datasets/{id}/preview`, `POST /datasets/{id}/sheet`, `GET/POST /datasets/{id}/profile` |
| Plans and runs | `POST /datasets/{id}/plans`, `GET /runs`, `GET /runs/{id}`, `GET /runs/{id}/{plan,approvals,validation}` |
| Review and execution | `POST /runs/{id}/operations/{operation}/review`, `POST /runs/{id}/{execute,rollback,sync}` |
| Governance and export | `GET /runs/{id}/{history,audit}`, `GET /runs/{id}/downloads/{kind}` |
| Memory | `GET/POST /rules`, `GET/POST /datasets/{id}/rules`, `POST /rules/{id}/versions`, `POST /rules/{id}/versions/{version}/state` |

Upload via `POST /datasets?name=sample.csv` using an `application/octet-stream` body. Poll the dataset or run resource after a 202 response. Dataset previews use `offset` and `limit` and never return raw cell values.

### Local security and operational limits

- Access tokens are randomly provisioned and hashed in the backend catalogue. The backend establishes identity, role and workspace. Viewers read workspace data and approved exports, operators run and review plans, and managers also manage reusable rules and opt-in cloud synchronization. Review endpoints accept a decision and exact revision. Approver identities and approval challenges come from the server.
- Uploads use generated storage paths with exclusive creation, a 32 MiB limit, Stage 3 workbook expansion checks, and a 100,000-row ingestion limit. Dataset access and protected exports are workspace-scoped. Cleaned downloads can contain authorized source data and should be handled accordingly.
- Set `CLEANING_APP_ENABLE_LIVE=1` in the backend process to make live planning available. Each live plan also requires request-level confirmation. Set `CLEANING_APP_ENABLE_CLOUD=1` to permit separately confirmed manager synchronization. Both remain disabled by default. The UI reads cached availability without initiating provider checks on refresh.
- The local executor has two workers, a four-job capacity including queued work, and a bounded in-memory working-session cache. After restart, unfinished or preview-only runs are marked interrupted. Cleaned artifacts and durable history persist. Session rollback requires the original working snapshot and becomes unavailable after restart or eviction.
- Rejecting an operation closes the immutable plan. Generate a revised plan using an explicit recipe selection. There is no distributed job queue, production identity provider, TLS termination, public deployment, or durable snapshot restoration in this stage.
- Dashboard totals cover a bounded 200-record window. Findings pagination is backend-driven. The review-status display filter applies to the current page. Numeric charts show backend quantiles for eligible columns. Accuracy is unassessed when a reliable reference is absent. SQLite and local export files rely on the workspace ACL and application controls.

### Verification commands

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m apps.verify_application --token-file data/application/demo-access.local --output data/stage7-local-verification
```

Run the verification program against a fresh synthetic workspace. It exercises both localhost services, walks all eight Streamlit pages, approves a memory draft through the UI, verifies protected exports, and measures paginated API access for the existing three synthetic dataset sizes. It uses the scripted provider.

The verified 1,000-row workflow executed eight operations after four explicit approvals. The CSV and XLSX exports each contained 998 records. Quality changed from 83.0715% to 99.7879%, with 19 resolved findings, 64 remaining, and none introduced. The Streamlit test rendered 11 Plotly charts across Overview, Data quality, and Reports. It approved a reusable rule through the UI. No live model or cloud synchronization requests were made.

| Synthetic records | Upload and validation | Profiling job | Last preview page | First findings page |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 0.078 s | 1.014 s | 0.079 s | 0.119 s |
| 10,000 | 0.145 s | 6.123 s | 0.201 s | 0.335 s |
| 50,000 | 0.624 s | 27.143 s | 0.627 s | 0.639 s |

The three previews returned five masked records each and source fingerprints matched. The 1,000-row run used the synthetic configuration and reference dataset. The two larger inputs verified upload, profiling, and pagination.

## Stage 7.2 · Dataset workflow and automatic monitoring

Double-click `Start-DataClean.cmd` to open [DataClean AI](http://127.0.0.1:8501). The launcher manages the local backend and dashboard with one data directory. The [API docs](http://127.0.0.1:8000/docs) and [health check](http://127.0.0.1:8000/health) run on the backend port. Local single-user access uses the launcher-managed server session.

Upload and analyze a dataset, then select **Generate AI Recommendations**. The active dataset follows you through cleaning, explanations, memory context, and downloads. The active run must match that dataset and its current profiling revision. Older and scripted runs are available separately under **Overview → Workspace history and demonstrations**.

Local planning is available by default. Starting with `-EnableLivePlanning` makes the per-request consent option available. With consent, Gemini is tried first and Groq is the fallback. If providers cannot produce an accepted plan, the application discloses its deterministic fallback. System Settings and AI Engine Details contain model and request information. Cleaning still requires explicit operation approval where applicable.

The dashboard checks active jobs approximately every 1.5 seconds. It shows backend-recorded phases and elapsed time, stops at a terminal state, and provides a status-check option after repeated disconnections or the 20-minute observation limit. It reuses an unchanged saved profile and still independently profiles cleaned data. Unavailable dimensions appear as N/A and are excluded from the overall weighted average.

### Verified workflow

The isolated 1,000-row employee workflow rendered all eight pages and 11 Plotly charts. Three explicitly approved operations produced 999 rows in each cleaned export. Overall quality moved from 83.0715% to 99.7713%, with four findings resolved, 79 remaining and zero introduced. The workflow also verified masked reports, an integrity-checked audit history, separately approved reusable memory, and worksheet selection. No external AI calls were made. Local evidence is under `data/stage72-verified/` and real browser captures are under `data/stage72-screenshots/`.

The 10,000-row transaction API run reported 74 findings. Upload took 0.187 s and profiling took 7.266 s. The last five-row masked preview and first findings page took 0.129 s and 0.221 s respectively. Source fingerprints matched before and after. Chrome also verified that the 50,000-row quality page advanced from profiling to its results without a manual refresh.

The archived 12,500-row sales run completed planning in 1.669 s and independently profiled the cleaned data in 6.608 s. Its three whitespace findings resolved without changing the two assessed metrics. Completeness was 99.8563%, uniqueness was 94.88%, and the overall score stayed at 97.3681%. Other dimensions lacked an applicable assessment. The workbook was examined locally and left unchanged.

### Matched offline timing

The same process ran two identical synthetic operations at each size with and without working revision and intermediate rule-result reuse. Both variants produced identical quality comparisons. These are single samples, with the cached variant run second. Preview is included in planning time. The 12,500-row synthetic subset is separate from the uploaded sales workbook.

| Records | Planning, uncached → cached | Preview, uncached → cached | Execution, uncached → cached | Independent reprofile, cached |
| ---: | ---: | ---: | ---: | ---: |
| 1,000 | 0.126 → 0.101 s | 0.093 → 0.092 s | 0.134 → 0.163 s | 0.672 s |
| 10,000 | 1.388 → 0.563 s | 1.123 → 0.554 s | 1.669 → 1.225 s | 4.287 s |
| 12,500 | 1.258 → 0.544 s | 1.002 → 0.534 s | 1.957 → 1.433 s | 4.316 s |
| 50,000 | 4.384 → 1.829 s | 3.600 → 1.819 s | 5.520 → 3.741 s | 15.950 s |

Deterministic coverage is limited to safe, bounded candidates and explicitly configured recipes. Context-dependent, protected-field, unsupported and oversized findings stay reviewable. A legacy run with an unknown profile revision stays in the archive. Active jobs are local, and restart rollback and live Gemini generation remain unverified or unsupported as previously documented.

### Recovering a failed cleaning execution

Open **Cleaning Workspace → Generate a fresh plan**, then generate recommendations for the same dataset. Review the new preview, record any required approvals, and confirm execution. Each newly generated plan has an independent execution identity. Identical proposed changes can share a diagnostic fingerprint while using distinct approvals and durable execution claims. An interrupted job stays in history for review.

Fresh plans from the original upload start with that upload's profile. After successful execution, use **Cleaning Workspace → Generate Next Cleaning Plan** to plan from the actual cleaned working dataset and the profile generated for it. Both the parent run and the working profile revision are recorded. The next plan has a fresh identity and any required approvals must be granted again. If the local process restarts or evicts the working session, upload the cleaned export as a separate dataset to continue. The workspace shows preview row numbers relative to the loaded tabular data, including the header, and keeps untrusted cell contents masked.

### Finding coverage and configurable strategies

The **Disposition of every finding** table shows local evidence classification, candidate disposition, and approved tool options even when the AI request budget excludes a finding. After execution, the workspace shows the remaining and newly detected findings from the cleaned profile. Statistical observations, candidate matches, and violations of explicit rules have distinct labels.

Local planning can propose bounded exact-duplicate removal, fully empty row removal, observed text formatting changes, and conservative numeric conversions with native numeric evidence. Large exact-duplicate candidates use stable source order and retain an exact matching record. Further batches require a fresh plan and approval. Ambiguous date and number formats, missing values, fuzzy matches, category decisions, structure changes, statistical outlier treatment, and business reconciliation require the applicable context.

Use **Optional local cleaning recipes** to choose a finding and open the tool's parameter reference. For example, an approved business recipe can use `reconcile_business_values` with `method: "multiply"`, two authoritative `operands` and a documented `basis`. The `join_text` and `split_text` methods populate explicitly scoped existing empty destinations. They require a literal separator, and splitting also requires an exact part count and zero-based part index. These methods preserve source columns and reject ambiguous splits, protected text sources, and nonempty destinations.

### Labeled cleaning evaluation

The offline inventory CSV had 520 labeled duplicate-member records and 260 labeled redundant rows. Detection found all 520 members, and two separately approved batches removed exactly the 260 expected rows. One of three baseline findings resolved. The warehouse XLSX had three labeled required-field and arithmetic-rule violations and four expected corrections, including date normalization. The test recovered all three labeled violations and applied exactly the four expected corrections. Ten of 16 baseline findings resolved. Both fixtures retained the original source bytes, and each showed one newly introduced profiling finding in the after report. Precision, recall and F1 were 100% within the stated labels, with zero false positives and false negatives. These fixtures do not establish real-world precision or recall.

The uploaded sales workbook was inspected locally. Its most recent completed run published 3 recommendations and 17 review decisions across 168 findings. The remaining 148 findings had no published decision. A new local dry run proposed a first batch of 250 exact-duplicate rows for explicit approval. No cleaning was executed on that workbook. The detailed diagnostic is stored locally in `data/stage72-cleaning-coverage/sales-finding-disposition.json`.

### Advanced integration and capability audit

The local planner can combine configured recipes with compatible automatic formatting and numeric operations within the same plan. It reserves columns named by configured recipes and keeps automatic row deletion separate when a configured strategy is present. Missing-marker normalization precedes a same-column imputation recipe. Use `depends_on` when a calculation reads a result from another operation. The preview validates business rules and scopes before approval. Default limits are 500 affected record references and five passes. An operator can configure a maximum of 5,000 references per plan and 12 passes per lineage. Approvals are bound to each new preview and execution identity.

| Capability | Integrated behavior and conditions |
| --- | --- |
| Missingness | Detects nulls, blanks, hidden tokens and fully empty structures. Confirm marker vocabulary and imputation methods. Existing tools support mean, median, mode, group-based donors, approved constants and directional fills with validated ordering. Missing indicators are optional derived columns. |
| Duplicates | Exact batches are automatically proposed when eligible and always require approval. Configured composite keys add duplicate and conflict findings. Normalized and fuzzy matches support investigation and scoped review. Record merges require identity evidence and explicit conflict handling. |
| Type and format | Existing integer, decimal, currency, percentage, Boolean, date, datetime, time-zone, text and Unicode tools use typed parameters. Ambiguous formats require explicit interpretation. Identifier values and leading zeros are protected. Email and phone findings support validation and review. |
| Categories | Case, whitespace, similar spelling and unknown-value findings offer approved mappings or reference review. Similarity alone does not authorize replacement. |
| Outliers | IQR and Z-score profiling can use explicitly configured cohorts. The tool supports group size, reviewed domain bounds, flagging, clipping, winsorization and evidence-based replacement. The local planner leaves unusual values for review by default. |
| Business rules | Required, allowed, range, type, regex, cross-column, arithmetic, conditional and reference rules reuse the validation engine. Corrections require an authoritative rule, mapping or reference, and revalidate the working data. |
| Structure | Empty and duplicate headers, empty or redundant columns, schema differences and sequential exported-index candidates are visible. Renaming, ordering and deletion use explicit schema recipes. Index removal requires both a recognized header and a verified sequence. |
| Optional derivations | The sixteenth tool, `derive_column`, creates reviewed calculated, conditional, joined, extracted, date-part and missing-indicator outputs. Existing tools can fill scoped destinations or convert known units. Derived-column operations are kept separate from detected error counts. |

Example optional worksheet or CSV feature recipe. The original source column is preserved. For a subset, provide explicit stable row IDs. The operator must approve the preview.

```json
{
  "id": "month-feature",
  "issue_id": "operator-feature",
  "tool": "derive_column",
  "columns": ["c2"],
  "parameters": {
    "output": "Enrollment month",
    "method": "date_part",
    "sources": ["c2"],
    "component": "month"
  }
}
```

Set profiling `duplicate_keys` to an array of ordered column-name lists, such as `[["region", "invoice_id"]]`. Set `outlier_groups` to a mapping from target to group columns, such as `{"amount": ["region"]}`. Grouped anomaly findings exclude rows with missing group keys and skip excessive cardinality. Small or constant cohorts can produce no statistical finding.

Run the reproducible offline evaluation on six generated datasets using a new output directory:

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
.\.venv\Scripts\python.exe -m apps.verify_advanced_cleaning data/stage72-multidomain-local
```

Detection precision uses correctly detected labeled category-row pairs divided by all detected pairs in those evaluated categories. Correction precision uses exact labeled cell-and-value corrections and expected row removals divided by all applied corrections. Recall uses the corresponding injected labels. Finding resolution compares baseline findings with the latest profile and can count several resolved findings for a single correction. A clean control with no evaluated positives has undefined precision, recall and F1. The full results report durations, quality scores, residual findings and provenance. Live provider orchestration is tested with stubs. No external requests are required for this evaluation.

| Synthetic fixture | Rows | Edits / removals | Resolved / baseline findings | Overall quality, before → after | Elapsed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Sales CSV | 12,500 | 2 / 0 | 8 / 14 | 99.9973% → 100% | 13.414 s |
| HR XLSX | 1,000 | 1 / 0 | 1 / 4 | 100% → 99.975% | 0.727 s |
| Banking CSV | 10,000 | 1 / 0 | 2 / 5 | 99.9967% → 100% | 3.722 s |
| Education XLSX | 1,000 | 1 / 0 | 2 / 5 | 99.9667% → 100% | 0.770 s |
| Inventory CSV | 50,000 | 0 / 260 | 2 / 18 | 99.48% → 100% | 19.240 s |
| Unfamiliar clean XLSX | 1,000 | 0 / 0 | 0 / 3 observations | 100% → 100% | 0.329 s |

Elapsed time covers loading, profiling, planning, execution, reprofiling, exports and local audit verification. Fuzzy matching was disabled in this controlled timing run. Across the labeled scopes, detection found 525 of 525 pairs and correction matched 265 of 265 expected changes or removals, with zero false positives. Seven benchmark operations succeeded. Newly profiled findings were a constant column, an explicit null from reviewed marker normalization, and a primary-key candidate. Source fingerprints matched in all six cases. Comparable run quality excludes newly added optional columns from that pass. The full output profile is recorded separately.

Verification output is in `data/stage72-multidomain-final/verification.json`. Chrome screenshots of the synthetic workflow are in `data/stage72-advanced-screenshots/`.

### Excel export and workbook preservation

**Preserve Original Layout** is the default Excel download for an XLSX upload. The exporter opens a separate copy of the source with OpenPyXL, verifies its fingerprint, and uses stable row and column IDs to apply the cleaned revision to the selected worksheet. Other worksheets remain in the workbook. **Standard Table Format** creates one formatted `Cleaned` sheet with styled headers, readable widths, filters and a frozen header. It is the default for CSV uploads. Cleaned CSV and quality, decisions and audit reports remain available.

For compatible workbooks, the layout export retains worksheet names, order and visibility, styles and number formats, row and column dimensions, frozen panes, filters, merged ranges, tables, named ranges, formula expressions, validation, conditional formatting and supported charts. Formulas are retained as expressions. The application does not evaluate them, and Excel may recalculate on open. The standard exports neutralize formula-like text. New optional columns remain outside existing tables and chart source ranges unless the workbook is edited separately.

Row deletions can remap simple table and filter ranges, static validation and conditional formatting, and surviving row styles. The exporter reopens its output and checks structure and formulas before making the download available. Coordinate shifts that might invalidate workbook dependencies, including formulas, names, charts, internal links or unsupported ranges, disable the layout option and show a reason. Unsupported package components such as external links, embedded controls, legacy drawings, slicers or pivot tables can also disable layout export. Excel formula caches and exact package serialization are outside the preservation guarantee. Use Standard Table Format or CSV after reviewing the warning. Historical runs without a layout artifact retain their standard download.

To reconcile using another tab of the same workbook, select it under **Dataset Upload → Optional profiling rules → Reference worksheets**. Use its displayed alias such as `sheet_2` in an explicit accuracy or reference rule or in a reviewed reconciliation recipe. The API supports `reference_sheets` with alias keys and zero-based worksheet indexes. The selected cleaning worksheet cannot be its own reference. Reference worksheet values stay local and unchanged.

Verification covered a styled, multi-sheet reference workbook with formulas, a named range, chart and hidden sheet, a stock workbook with duplicate removal and calculated-column creation, and a warehouse workbook with approved join, split, arithmetic and date corrections. A separate dependent-formula case correctly refused layout export after row deletion. Tests compare approved data changes, untouched data and workbook structures, and source bytes. The offline localhost verification is stored in `data/stage72-layout-demo/verification.json`. All 135 regression tests passed and `pip check` found no broken requirements.

The six-domain advanced cleaning evaluation was also rerun after the export changes. All 525 labeled detections and 265 expected corrections matched again. The clean control received no edits. Results are in `data/stage72-layout-advanced-review/verification.json`. This evaluation uses deterministic planning and scoped synthetic labels. Live AI effectiveness, broader correction accuracy, and restart recovery of cleaned working copies remain unverified or unsupported.

## Repository layout

- `src/data_cleaning_agent/` will contain the reusable application package.
- `apps/` will contain FastAPI and Streamlit entry points.
- `tests/` will contain automated tests using synthetic data.
- `data/` is reserved for local inputs, outputs, and database files.
- [PROJECT_PLAN.md](PROJECT_PLAN.md) describes the three-day roadmap.
- [AGENTS.md](AGENTS.md) defines project standards.
