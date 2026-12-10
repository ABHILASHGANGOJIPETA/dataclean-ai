# DataClean AI product guide

## Architecture

DataClean AI gives analysts an auditable way to inspect and repair business spreadsheets. Python owns data access, profiling, policy, execution, storage and reporting. React gives operators dedicated workspaces for review and handoff.

```mermaid
flowchart LR
    Browser["React and TypeScript"] --> Gateway["Loopback gateway<br/>same-origin API"]
    Streamlit["Streamlit fallback"] --> API["FastAPI"]
    Gateway --> API
    API --> Source["Original files<br/>fingerprints and row IDs"]
    API --> Profile["Deterministic profiling"]
    Profile --> Plan["Bounded planning<br/>local or consented provider"]
    Plan --> Preview["Typed allowlist and dry run"]
    Preview --> Approval["Revision-bound human approval"]
    Approval --> Execute["Deterministic cleaning and validation"]
    Execute --> Ledger["SQLite<br/>run history, rules and audit"]
    Execute --> Exports["PDF, Excel, CSV and JSON"]
    Plan -. "Optional aggregate context" .-> Providers["Gemini / Groq"]
    Ledger -. "Optional sanitized summary" .-> Astra["Astra DB"]
```

The planner selects among locally constructed candidates. Its structured output uses candidate numbers, predefined decisions, reason codes and uncertainty. The engine validates the final tool parameters, risk, source fingerprint and working revision. Existing rules and tool arguments stay in Python. SQLite remains authoritative for runs, audit records and approved rule versions.

## Install and start

Use Windows PowerShell with Python 3.13 and compatible Node.js installed. The Stage 8 run used Node.js 24.22.1. Run the following from the project root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\Start-DataClean.cmd
```

The launcher opens the application at `http://127.0.0.1:8501`. It keeps the server credential under the ignored application data directory and checks the workspace connection before opening the UI. The offline workflow supports local planning without provider credentials.

- Start headlessly with `.\Start-DataClean.cmd -NoBrowser`.
- Stop managed services with `.\Start-DataClean.cmd -Stop`.
- After stopping React, use `.\Start-DataClean.cmd -Streamlit` for the fallback.
- Use `-DataDirectory data/another-demo -Workspace another-demo -ApiPort 18750 -FrontendPort 18751` to isolate another local instance. Use the same arguments when stopping it.

## User workflow

1. **Dataset Manager** uploads supported Excel or CSV files to managed local storage. Select the worksheet and any separate reference worksheets. Confirm the detected header, column names and masked previews.
2. **Data Quality Analysis** shows dimensions, category counts, severity and column statistics. Treat similarities, anomalies and ambiguous dates as review evidence. Business rules require a rule and applicable scope.
3. **AI Recommendations** displays available strategies, risk, affected findings and the recorded planning source. Enter a reviewed recipe when a rule requires business context or exact parameters.
4. **Cleaning Workspace** shows the preview and required reviews. Approve each required operation for the exact revision, then confirm execution. Review validation and remaining findings before preparing a follow-up run.
5. **Explainable AI** shows why operations were suggested, what ran, validation, masked changes and audit events. Use **Agent Memory** to draft, approve or revoke separately governed reusable rules.
6. **Reports and Downloads** provides business PDFs, masked Excel change history, technical JSON and clean dataset exports. Choose native layout only when the exporter has verified it. A blocked layout export includes a reason and leaves the standard workbook available as a separate option.

## API and workspace scope

The React browser calls the gateway's `/api` routes over the same local origin. The gateway forwards a private server-side workspace credential. Direct FastAPI automation uses a separately provisioned scoped token. See the generated OpenAPI reference at `http://127.0.0.1:8000/docs` while the default service is running.

| Workflow | Main FastAPI routes |
| --- | --- |
| Inspect system and workspace | `GET /health`, `GET /me`, `GET /system/providers`, `GET /system/storage` |
| Upload and profile | `POST /datasets`, `POST /datasets/{dataset_id}/profile`, `GET /datasets/{dataset_id}/profile` |
| Plan and preview | `POST /datasets/{dataset_id}/plans`, `GET /runs/{run_id}`, `GET /runs/{run_id}/plan` |
| Review and execute | `POST /runs/{run_id}/operations/{operation}/review`, `POST /runs/{run_id}/execute` |
| Explain and export | `GET /runs/{run_id}/history`, `GET /runs/{run_id}/audit`, `GET /runs/{run_id}/report-options`, `GET /runs/{run_id}/downloads/{kind}` |
| Manage rule memory | `GET /rules`, `POST /rules`, `POST /rules/{rule_id}/versions/{version}/state` |
| Session restoration or opt-in sync | `POST /runs/{run_id}/rollback`, `POST /runs/{run_id}/sync` |

Use the dataset and run IDs returned by the API. The API checks workspace ownership, permissions and the reviewed revision. Profile, planning and execution are background jobs. Poll the revision-scoped record until it reaches a terminal state.

## Security and privacy

- Local services bind to loopback. The gateway checks origin and a dedicated workspace header, limits requests, and forwards credentials server-side. Local desktop access and workspace directory permissions are part of the trust model.
- Original inputs are fingerprinted and retained under managed storage. Uploaded extensions, filenames, sizes and workbook structures are checked. Exported text that resembles a formula is neutralized in standard table results. Supported formulas in a preserved source layout keep their original workbook semantics.
- Planner output is untrusted. The server rejects malformed choices, unsupported candidates, extra fields and invalid parameters. Execution requires an approved revision and an explicit confirmation. Replay claims and audit state are recorded transactionally.
- Audit exports mask cell changes. Downloads, input files and SQLite belong in an access-controlled local workspace. The audit hash chain detects consistency failures in its recorded history. A party able to replace the entire database and recompute its chain remains outside this local guarantee.
- Keep credentials in environment variables or the ignored `.env`. Live requests require confirmed Free-tier eligibility, available quota and explicit consent. Only minimized aggregate context may be sent. Astra sync requires a separate opt-in and projects one sanitized summary. Stage 8 verified the local and simulated paths.

## Troubleshooting and limits

| Symptom | Action |
| --- | --- |
| Launcher reports port collision | Stop the managed instance or use a separate loopback port pair and data directory. |
| React assets are missing | Install locked frontend dependencies, run the production build and launch again. |
| Run stays incomplete after restart | Read durable history and validation evidence. Prepare a fresh preview and approval if needed. |
| Original-layout workbook is unavailable | Review the structural reason in Reports and Downloads. The standard Excel export is a separate choice. |
| An issue cannot be cleaned automatically | Review the evidence. Supply a compatible rule, authoritative reference or strictly scoped recipe and inspect the resulting preview. |
| Live quota, model access or cloud scope is unclear | Use local planning or scripted verification. Confirm the configured account and limits before requesting live operations. |

The project targets a single local operator. Working revisions and rollback snapshots are session-bound. The profiling heuristics can surface false positives and negatives on unfamiliar data. Quality percentages reflect assessed checks and applicable rules. Detection precision and correction accuracy require labeled ground truth.
