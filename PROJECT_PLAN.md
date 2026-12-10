# Implementation roadmap

## Day 1 · Foundation

Stage 1 established the Python 3.13 virtual environment, Git repository, dependency manifest, local configuration template, and development standards.

## Day 2 · Integrations and local data profiling

- Stage 2 established Gemini and Groq connectivity, provider fallback, and read/write adapters for Astra DB and SQLite. Cloud checks are kept separate from local profiling.
- Stage 3 adds bounded CSV and XLSX ingestion, source fingerprints, and positional audit identifiers. It profiles missingness, duplicates, semantics, formats, statistics, categories, sensitive candidates, and schema structure.
- Stage 3 evaluates declarative rules and reference checks, scores applicable quality dimensions, and exports masked evidence with approval-ready recommendations.
- The Stage 3 acceptance run exercises the full local suite and fixed-seed synthetic inputs of 1,000, 10,000, and 50,000 rows. Close this stage before starting execution work.

## Day 3 · Stage 4 deterministic cleaning

- Stage 4 implements the allowlisted registry for normalization, parsing, imputation, duplicate resolution, outlier treatment, privacy, schema alignment and business rules. Cleaning plans reference Stage 3 findings and stable row and column IDs.
- Dry-run, operation approval, transactional validation, local audit and snapshot restoration are engine controls. Stage 4 exports cleaned CSV and XLSX and masked comparison and audit reports.
- The offline acceptance suite covers Stage 2 through Stage 4 and runs synthetic cleaning at 1,000, 10,000, and 50,000 rows.

## Stage 5 · Controlled agent planning

- Bound provider requests and approved models, and send an allowlisted aggregate context. Bind structured model selections to locally validated recipes and Stage 4 dry-run.
- Keep approval separate from model output. Run authorized changes through the deterministic engine and reprofile the result. Allow an explicit follow-up round with budget and duplicate-request checks.
- Verify mocked orchestration at all three synthetic sizes and smoke-test the approved models with a minimal synthetic context. Track provider failures and report successful structured replies separately from mocked choices.

## Stage 6 · Explainability, durable memory and governance

- Store versioned, masked run records, trusted approval references, replay claims and hash-linked events in SQLite.
- Retrieve compatible, operator-approved reusable rules and keep fresh execution approval independent from rule approval. Export deterministic explanations from stored evidence.
- Mirror approved aggregate summaries to Astra only when explicitly enabled. Verify a narrow synthetic record lifecycle. Keep rollback data in the live session and record availability and integrity metadata locally.

## Stage 7 · Local application

- Provide a localhost FastAPI service, Streamlit analytics and review pages, server-validated workspace identities, and protected exports.
- Reuse validated planning, deterministic cleaning, memory and governance services. Bound local jobs and surface interrupted runs without automatic replay.
- Run an offline end-to-end synthetic workflow, verify charts and UI controls, and measure API profiling and pagination at three sizes.

## Stage 7.1 · DataClean AI local experience

- Provide a managed Windows launch path with shared localhost configuration, health checks, and a private server-side workspace session.
- Keep the eight Streamlit sections and guide the selected dataset and run through analysis, review, validation, explanations, and downloads.
- Preserve the authenticated deployment path, explicit operation approvals, and opt-in live AI.

## Stage 7.2 · Dataset continuity and job monitoring

- Scope active runs to the selected dataset, source fingerprint, profile revision and workspace. Keep older or scripted runs in the archive.
- Present one recommendation action with per-request live consent, provider fallback and clearly labeled deterministic planning.
- Show persisted job stages and elapsed time with bounded Streamlit polling. Reuse unchanged profiles and keep post-cleaning validation independent.
- Verify multiple synthetic datasets, masked exports, approvals, memory and browser navigation. Document measured cache timings and quality-scoring applicability in the README.
- Report every finding's disposition, expose typed reviewed recipes, and continue bounded cleaning batches from the post-cleaning profile and working dataset. Record label-level detection and correction metrics separately from full-report finding resolution.
- Combine compatible configured and automatic operations, validate dependent stages, and bound the number of passes per lineage. Support reviewed optional features, composite-key and cohort findings, and verify six synthetic domains at sizes up to 50,000 rows.
- Preserve compatible XLSX layouts and untouched worksheets using source lineage. Surface dependency or unsupported-workbook blockers before download, offer a formatted standard workbook, and allow explicitly selected read-only worksheet references.

## Stage 7.3 · Enterprise frontend modernization

- Verify the original Python baseline and map each Streamlit workflow to the FastAPI contract before changing the application.
- Serve the React, TypeScript and Vite application through a loopback gateway that authenticates with the backend using the server-side workspace credential.
- Deliver the eight React workspaces with scoped dataset and run selection, active job monitoring, explicit consent and approval, and authenticated downloads.
- Validate the packaged React build, synthetic CSV and XLSX workflows, source preservation and startup. Maintain the Streamlit fallback while manual acceptance remains pending.
- Record performance, browser artifacts, backend changes and the current verification scope in [STAGE_7_3.md](STAGE_7_3.md).
- Add PDF-first business reports and complete masked Excel change history while retaining existing technical JSON, workbook and CSV exports. Verify pagination, privacy, run scope and browser downloads before manual acceptance.

## Stage 8 · Complete and approved

- Stage 7.3's theme and manual acceptance were approved. Stage 8 verified the application and packaged reproducible synthetic evidence and documentation.
- The owner approved the final local portfolio release on December 10, 2026 and accepted the documented limits of offline Gemini and Groq verification and simulated Astra verification under a ₹0 budget.
- The [verification report](docs/STAGE_8_VERIFICATION.md) records held-out evaluation, benchmark timings, secure file review, browser evidence and release-readiness findings.
- The owner approved the [MIT License](LICENSE) and publication to the [DataClean AI GitHub repository](https://github.com/ABHILASHGANGOJIPETA/dataclean-ai). Development is complete. Final live verification for Gemini, Groq and Astra DB remains pending. [Publication checklist](docs/GITHUB_PUBLICATION.md)

## Stage 9 · Hosted demo prepared locally

- Prepare a separate deterministic public demo with temporary isolated workspaces and strict resource limits. Preserve the Windows local workflow and its persistent SQLite data.
- Record browser acceptance, local resource measurements and the Render Free and Vercel Hobby setup in the [hosted demo guide](docs/HOSTED_DEMO.md). Public deployment and checks on the actual platform accounts await approval.
