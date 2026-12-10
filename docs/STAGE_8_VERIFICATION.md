# Stage 8 final verification and portfolio delivery

## Release assessment

**Final local, single-user portfolio release approved on December 10, 2026.** Stage 7.3 was approved before this work. Verification used synthetic data and the approved Petrol Teal & Soft Sage theme. The owner accepted offline provider testing and simulated Astra testing. Additional spend was **₹0**, with zero live model requests and zero cloud writes or deletions. GitHub publication is approved. Final live verification for Gemini, Groq and Astra DB remains pending.

The Git branch had no commits at intake. Git listed 115 visible untracked candidate files, with an empty index and no tracked baseline to diff against. The baseline was recorded before changes. It passed 138 Python tests, four Vitest tests and seven Chrome tests, plus TypeScript, the Vite production build and pip check. Python was 3.13.14, Node.js was 24.22.1, npm was 11.19.1 and the frontend package version was 0.7.3. The Windows command launcher started React on loopback. A separate launcher invocation started and health-checked the Streamlit fallback.

| Final check | Result |
| --- | --- |
| Python regression | **138 passed in 104.81 s** |
| Focused provider, governance, memory and storage suite | **52 passed in 9.44 s**, included in the full Python suite |
| Vitest | **4 passed in 4.12 s** |
| Chrome Playwright | **7 passed in 2.4 minutes** |
| TypeScript, production build and pip check | Passed. Vite compiled in **17.28 s** and pip reported no broken requirements. |
| Managed startup and bind | `Start-DataClean.cmd` started and reused the isolated React instance. The backend and gateway listeners were both verified on `127.0.0.1`. |

## Provider, fallback and Astra evidence

| Scope | Stage 8 result |
| --- | --- |
| Gemini live availability, structured output, latency and usage | Unmeasured in Stage 8. Public Free-tier availability was checked in the documentation. The selected verification scope used no live endpoint. |
| Groq live availability, structured output, latency and usage | Unmeasured in Stage 8. The model appears in the public Free-plan limits. Account entitlement and remaining quota were not established. |
| Simulated providers | Focused LLM, agent, governance and storage run passed **52 tests**. It checked catalog and SDK adapters, strict structured JSON, malformed and extra fields, invalid candidate references, Gemini-to-Groq fallback, both-provider failure, deterministic fallback, timeouts, rate limits, bounded retries and sanitized context. |
| Astra live connectivity, mutation and cleanup | Unmeasured in Stage 8. The Free plan has a monthly credit balance. This run used simulated Astra and sent no external commands. |
| Simulated Astra | Validated sanitized schema, exact readback, canonical checksum, idempotent retry, conflict/failure handling and synthetic exact-ID cleanup in the existing tests. The two-process memory demo recorded a simulated timeout after exactly two attempts and retained a valid local audit chain. |
| SQLite memory after restart | The separate process reopened masked run history and retrieved **one** compatible approved rule. It excluded one incompatible and one revoked rule. It denied a historical challenge, blocked a consumed plan and recorded 33 valid audit events. |

The consent packet proposed one catalog check and one generation request per provider, no retries, up to 20 KB of sanitized aggregate prompt plus schema, and up to 768 output tokens. The Astra packet capped the lifecycle at six operations on an existing collection. Before any future live request, verify the configured account's Free tier, remaining quota and approval for that exact scope. [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) · [Groq limits](https://console.groq.com/docs/rate-limits) · [Astra credit and usage documentation](https://docs.datastax.com/en/astra-db-serverless/administration/subscription-usage.html)

## Held-out evaluation methodology and results

`apps.verify_stage8` generates fixed-seed synthetic fixtures separate from the prior development datasets. It runs through FastAPI with live and cloud flags explicitly disabled. Reviewed recipes capture known local business context for the sales, HR, banking and education cases. The inventory fixture uses automatic duplicate selection. The general business cases include one ambiguous date and two clean controls. Field values and both the original and stored source fingerprints are checked. Audit integrity and execution idempotence are asserted for the completed runs. Fuzzy matching is disabled for this scoped benchmark and covered by the separate profiling regression.

- **Detection unit** is a distinct `(finding category, column, zero-based source row)` across six predefined categories: product violation, hidden missing marker, type violation, regex violation, exact duplicate and ambiguous date. Observations from other detectors are outside the confusion matrix.
- **Cell correction unit** is a distinct `(source row, column, expected typed value)`. A wrong value on a target cell is both a false positive and a missed correction. An edit on an unlabelled cell is an unnecessary modification. Numeric types are compared by Decimal value. Numeric strings are distinct from native numbers.
- **Duplicate-removal unit** is a redundant physical source row. Detection can correctly report both members while execution should retain the designated original row.
- **Denominators** use TP/(TP+FP) for precision, TP/(TP+FN) for recall, and 2TP/(2TP+FP+FN) for F1. Undefined values display as N/A. Planning compares labeled tools and reviewed scopes separately from execution. It reports out-of-scope advisory choices without treating them as data edits.
- **Quality** is the application's assessed score by dimension. It is distinct from detection and correction accuracy. Applicability depends on the fixture and rule configuration.

| Mode and metric | TP | FP | FN | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Deterministic detection | 31 | 0 | 0 | 100% | 100% | 100% |
| Deterministic cell correction | 8 | 0 | 0 | 100% | 100% | 100% |
| Deterministic redundant-row removal | 11 | 0 | 0 | 100% | 100% | 100% |
| Scripted sales detection | 2 | 0 | 0 | 100% | 100% | 100% |
| Scripted sales cell correction | 2 | 0 | 0 | 100% | 100% | 100% |
| Scripted sales redundant-row removal | 0 | 0 | 0 | N/A | N/A | N/A |
| Live provider | — | — | — | Unmeasured | Unmeasured | Unmeasured |

The deterministic path selected five labeled tools across five completed runs, with zero out-of-label operations. All four explicitly reviewed recipes matched their expected source scope, supplied parameters and risk level. The one ambiguous case was deferred with a recorded disposition. The scripted sales run matched its one labeled tool and also selected one extra flag-only outlier operation. Both clean controls had zero edits or removals. These observations apply only to the fixtures and their oracles.

| Fixture | Changed applicable dimensions | Overall before → after | Resolved / remaining / introduced findings |
| --- | --- | --- | --- |
| Sales CSV | Consistency 99.8 → 100 | 99.9333 → 100 | 1 / 6 / 0 |
| HR XLSX | Completeness 100 → 99.9023 | 100 → 99.9511 | 1 / 1 / 1 |
| Banking XLSX | Validity 99.98 → 100 | 99.9933 → 100 | 2 / 1 / 0 |
| Education XLSX | Validity 99.2218 → 100 | 99.7406 → 100 | 2 / 3 / 0 |
| Inventory CSV | Uniqueness 99.956 → 100 | 99.978 → 100 | 2 / 31 / 1 |
| General review and both clean controls | Review or no supported change | 100 → N/A | N/A |

Completeness and uniqueness were assessed for all fixtures. Integrity and reference accuracy were not applicable in the held-out cohort. Separately, the Chrome worksheet-reference case assesses two synthetic linked rates, with one corrected from the trusted worksheet. That workflow moved reference accuracy from 50% to 100%, limited to those two assessments. HR's true-positive marker normalization exposed missing values that the completeness check then counted as nulls. The exact dimension vectors, policy checks and stage timings are in the [machine-readable fixture results](evidence/stage8/evaluation-results.json).

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
.\.venv\Scripts\python.exe -m apps.verify_stage8 data/my-heldout-sample --fixtures-only
.\.venv\Scripts\python.exe -m apps.verify_stage8 data/my-heldout-evaluation
```

Use new output directories beneath the ignored `data/` folder. The source generator is also the reproducible sample-dataset deliverable.

## Performance

One Windows run, measured locally through FastAPI's TestClient. Times are seconds. Planning wall time includes preview. Dry-run is a nested phase. Execution and re-profiling are agent-recorded durations. The Excel generation column is a separate measurement using the production standard exporter. Complete PDF time is the request wall time. Total includes benchmark-only cross-checks and the separate Excel measurement.

| Fixture | Ingest | Profile | Plan and preview | Dry-run | Execute | Re-profile | Complete PDF | Generate standard XLSX | Total observed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 CSV | 0.10 | 0.42 | 0.74 | 0.13 | 0.08 | 0.25 | 2.70 | 0.28 | 5.79 |
| 1,024 XLSX | 0.36 | 0.44 | 0.57 | 0.04 | 0.04 | 0.10 | 0.84 | 0.18 | 4.74 |
| 10,000 XLSX | 1.63 | 2.49 | 2.28 | 0.26 | 0.39 | 0.89 | 0.99 | 1.04 | 19.81 |
| 50,000 CSV | 0.23 | 6.23 | 3.85 | 0.65 | 1.97 | 6.66 | 1.39 | 7.42 | 39.26 |

The stored standard workbook response took 0.089 s for the 50,000-row case. Local TestClient 25-row preview requests were 0.054 s at 1,000 CSV rows, 1.112 s at 10,000 XLSX rows and 0.436 s at 50,000 CSV rows. The harness peak process working set was **714.95 MiB** for the full multi-fixture evaluation, including Python, the API and retained fixtures. It is not a per-dataset server memory estimate. At 50,000 rows the main measured bottlenecks were re-profiling and export/report publication, which took about 9.07 s in the publication phase. No manual baseline was measured.

Chrome measured **2.82 s** to DOMContentLoaded and **1.68 s** from profile submission until findings were visible for the 1,001-record browser fixture. The browser read a 25-row page from that dataset in **35 ms**. Additional loopback page checks measured **184 ms** for 10,000 rows and **344 ms** for 50,000 rows, with response bodies near 3.3 KB. [Browser timings](evidence/stage8/browser-metrics.json) · [Large browser preview timings](evidence/stage8/browser-large-previews.json)

## Security, privacy and advanced capability checks

| Verification | Evidence |
| --- | --- |
| Workspace authentication, upload and gateway | Existing FastAPI and gateway tests verify workspace isolation, role checks, origin, credential forwarding, masked previews, file limits and safe rejection. The launcher was exercised on loopback. |
| Provider safety and approvals | Existing tests cover prompt injection in values and rules, local schema validation, invalid tool parameters, stale scope, required approvals, retries and failure routing. |
| Data protection and recovery | Existing regression and browser checks cover source hashes, session restoration, durable history after restart and consumed-plan protection. In the held-out runs repeat execute returned the existing completed run without recording new audit events. |
| Spreadsheet delivery | Regression tests reopen multi-sheet XLSX files and compare worksheets, formulas, formatting, supported layout metadata and authorized values. Unsafe structural shifts block layout export. Formula-like text is covered in standard XLSX/CSV safety tests. |
| Advanced cleaning outside the held-out oracle | The suite separately covers imputation, normalized/fuzzy duplicate review, category mapping, numeric and date formats, reference rules, outlier treatment, derived expressions, join/split, schema alignment and privacy-sensitive operations. |
| Reporting and scale | The browser exercises real PDF preview and all export types. A regression reads back 50,000 masked Excel change rows, including inert formula-like text and intact row count. |

Release scanning checked **152 Git candidates**, **four frontend build files** and **three local session credentials**. It found zero secret indicators and zero unsafe candidate filenames. All seven representative ignore checks passed. The scan covers exact configured values, private-file names, common key signatures and extractable sample PDF text. Arbitrary binary contents and public deployment security are outside its scope. The packaged captures and reports come from synthetic fixtures.

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
.\.venv\Scripts\python.exe -m apps.verify_release_files
```

## Browser evidence

| Page | Light | Dark |
| --- | --- | --- |
| Overview | [Screenshot](evidence/stage8/1-light.png) | [Screenshot](evidence/stage8/1-dark.png) |
| Dataset Manager | [Screenshot](evidence/stage8/2-light.png) | [Screenshot](evidence/stage8/2-dark.png) |
| Data Quality Analysis | [Screenshot](evidence/stage8/3-light.png) | [Screenshot](evidence/stage8/3-dark.png) |
| AI Recommendations | [Screenshot](evidence/stage8/4-light.png) | [Screenshot](evidence/stage8/4-dark.png) |
| Cleaning Workspace | [Screenshot](evidence/stage8/5-light.png) | [Screenshot](evidence/stage8/5-dark.png) |
| Explainable AI | [Screenshot](evidence/stage8/6-light.png) | [Screenshot](evidence/stage8/6-dark.png) |
| Agent Memory | [Screenshot](evidence/stage8/7-light.png) | [Screenshot](evidence/stage8/7-dark.png) |
| Reports and Downloads | [Screenshot](evidence/stage8/8-light.png) | [Screenshot](evidence/stage8/8-dark.png) |
| System Settings | [Screenshot](evidence/stage8/system-settings-light.png) | [Screenshot](evidence/stage8/system-settings-dark.png) |

[390-pixel mobile reports](evidence/stage8/reports-mobile-dark.png) · [Approval controls](evidence/stage8/cleaning-approval-dark.png) · [PDF preview](evidence/stage8/pdf-preview.png)

[Consolidated PDF](evidence/stage8/consolidated.pdf) · [Quality PDF](evidence/stage8/quality.pdf) · [Comparison PDF](evidence/stage8/comparison.pdf) · [Recommendation PDF](evidence/stage8/recommendations.pdf) · [Explainable AI PDF](evidence/stage8/explainable-ai.pdf) · [Masked audit PDF](evidence/stage8/audit.pdf) · [Run summary PDF](evidence/stage8/run-summary.pdf)

The inspected consolidated report is five pages. The downloaded layout-preserving workbook retained both worksheets, the unchanged reference sheet, the source sheet dimensions and freeze pane, and the authorized rate change. The browser covered both themes and responsive widths in Windows Chrome. Other browsers were outside the verification scope.

## Repository and approval status

- [Product guide](PRODUCT_GUIDE.md) documents architecture, installation, operation, API, security and troubleshooting. [Portfolio guide](PORTFOLIO.md) contains resume material, interview answers and a timed demo.
- Code additions are limited to the offline evaluation and release scanner in `apps/`, the browser evidence label in `frontend/e2e/workspace.spec.ts`, and local ignore rules. The remainder is documentation and synthetic evidence.
- The owner approved the [MIT License](../LICENSE). Review the [GitHub publication checklist](GITHUB_PUBLICATION.md) before releasing the repository.
- Live provider and Astra checks require separately confirmed eligibility and authorization. General accuracy, public deployment, wider browser compatibility, cross-restart working snapshots and production identity remain outside the verified scope.
