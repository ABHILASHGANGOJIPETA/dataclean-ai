# Portfolio and interview guide

## ATS-friendly project title

**DataClean AI | Python Data Quality, Explainable AI and Spreadsheet Automation**

Relevant stack: Python 3.13, pandas, NumPy, OpenPyXL, FastAPI, Pydantic, SQLite, ReportLab, Matplotlib, React, TypeScript, Vite, Pytest, Vitest and Playwright. Existing optional integration adapters cover Gemini, Groq and Astra DB. Stage 8 assessed those paths with local stubs and simulation.

## Resume bullets

- Built a Python data-quality workflow for CSV and Excel that profiles completeness, uniqueness and applicable business rules, and produces an auditable cleaning plan.
- Implemented a bounded agent planner that selects from validated cleaning tools, with revision-bound human approvals, deterministic execution, masked explanations and reusable SQLite rule memory.
- Evaluated independent synthetic fixtures across six business domains. The deterministic run found 31 labeled findings, corrected eight target cells and removed 11 expected redundant records, with zero observed false positives in the scored scope.
- Delivered a React and TypeScript review workspace over FastAPI with masked previews, consolidated PDF reports and verified original-layout Excel exports.
- Benchmarked a 50,000-row CSV through the local workflow and verified source preservation, replay protection, browser downloads and restart recovery.

## 60-second explanation

Analysts receive CSV and Excel files with inconsistent values, duplicate rows, broken totals and missing data. Manual fixes are hard to review or reproduce. I built DataClean AI to profile these inputs, produce a reviewable plan and preserve the original spreadsheet. Python detects issues and constructs bounded candidates. The planner selects from those candidates, and the operator reviews risk and previews changes. Approved operations run deterministically against a working copy. SQLite records approval, execution, validation and masked evidence for later review. The React workspace presents comparisons, explanations and PDF reports. In an offline held-out evaluation, the deterministic workflow matched 31 labeled findings, eight target corrections and 11 duplicate removals. Those are scoped synthetic results, with live-provider effectiveness still awaiting separate testing.

## 90-second explanation

DataClean AI addresses spreadsheet quality problems that recur in sales, HR, banking and operations. A common failure mode is silently replacing source data and losing the reasoning behind a change. The application fingerprints each input, assigns stable row IDs and profiles issues before creating a working copy. The planner receives limited aggregate context and can choose among typed local candidates. It cannot supply executable Python or arbitrary tool parameters. Each preview reports risk and identifies changes requiring approval. The server binds approval to the exact plan and working revision, prevents replay, and runs validated operations through the cleaning engine. Post-run profiling compares resolved, remaining and introduced findings. SQLite persists ruled decisions and masked audit history. The React frontend made analysis, review and reporting easier to navigate, while FastAPI and Python still control the workflow and Streamlit remains available. My held-out evaluation separated detection, correction and quality scores, included two clean controls, and benchmarked a 50,000-row file. A missing marker normalization even lowered measured completeness because it turned a hidden placeholder into an actual null.

## Technical walkthrough

1. **Ingestion.** Validate limits and supported formats. Fingerprint the source and assign row identifiers tied to the worksheet and original coordinates.
2. **Profiling.** Apply deterministic profiling, typed business rules and optional reference validation. Report applicability as well as scores. Mark ambiguous or uncertain cases for review.
3. **Planning.** Construct local candidates and present a bounded structured decision contract. Select through a deterministic planner, a scripted test provider or a separately consented external provider. Validate outputs through Pydantic and the registry. Keep executable parameters local.
4. **Governance.** Produce a dry run and declare risk. Require human review for high-impact operations. Bind approvals to a plan fingerprint and revision and persist the claim before execution.
5. **Execution and reporting.** Apply changes to a working copy, validate results and compare profiles. Publish masked explanations and reports. Retain workbook features only when the exporter can verify supported preservation.
6. **Memory.** An operator separately approves a versioned reusable rule. Retrieval checks compatible schema and context. A reused rule influences planning and the new run still needs its own execution approval.

## Interview questions

| Question | Answer |
| --- | --- |
| Why build this for analysts? | Repeated spreadsheet cleanup gets expensive to explain and audit. Stable row IDs, review evidence and clean exports make the process reproducible. |
| Why migrate Streamlit to React? | React supports dedicated review screens, richer tables, persisted theme and browser download handling. FastAPI already exposed the workflow, so the Python engine could remain the authority and Streamlit could stay as a fallback. |
| Where is the agentic behavior? | The system observes findings, constructs bounded candidates, plans under policy, exposes approval gates, then reports outcomes and retrieves compatible memory in a later run. |
| How do you prevent prompt injection from becoming a command? | The model is restricted to structured choices over numbered local candidates. The planner rejects unknown or extra fields. Tool parameters, authorization and execution originate in trusted local code. |
| What distinguishes quality score and accuracy? | A quality score summarizes checks that applied. Accuracy needs labeled truth. I scored detection by category, column and row and correction by the exact target cell and expected output. |
| Explain your unusual HR score. | Replacing a hidden sentinel with null was an oracle-correct correction. The completeness check then counted the missing values explicitly, so the score fell slightly. |
| What did you verify about fallback? | Tests simulated schema failures, timeouts, service failures and rate limits. The Stage 8 run used no live Gemini, Groq or Astra calls. |
| How does the audit resist accidental tampering? | Events are chained by hashes and tied to run IDs and revisions. Audit verification detects a broken chain. Database access remains part of the local trust model. |
| How do you verify workbook preservation? | Reopen the generated workbook and verify formulas, worksheets, styles or layout features applicable to the fixture. Unsupported structural changes block the layout export with a reason. |
| Where would you improve scale? | The 50k benchmark showed post-cleaning reprofiling and export publication were material costs. I would profile those stages independently, then evaluate bounded reuse or streaming before changing architecture. |
| What limits matter in a deployment? | The launcher targets one local operator. Durable SQLite history survives restart, while live working revisions and rollback snapshots do not. Hosted use would require its own identity, tenancy, durable job and data governance design. |

## Three-minute demonstration

| Time | Show |
| --- | --- |
| 0:00–0:30 | Open DataClean AI. Select a synthetic CSV or workbook and show stable source row numbers and the masked preview. |
| 0:30–1:00 | Start analysis. Explain assessed dimensions and point to a verified rule conflict or duplicate finding. |
| 1:00–1:40 | Generate deterministic recommendations, inspect the proposed tool and affected rows, show the disabled execution control before approval, then approve the exact preview. |
| 1:40–2:20 | Execute and review resolved, remaining and introduced findings. Open Explainable AI to show the masked change, rationale and audit integrity. |
| 2:20–2:45 | Show an approved reusable rule and explain why it still requires a fresh execution approval. |
| 2:45–3:00 | Preview the consolidated PDF and show the export choices. Close with the scoped evaluation and the local-only verification limits. |
