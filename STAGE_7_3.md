# Stage 7.3 implementation and acceptance

## Pre-implementation audit

Python 3.13.14, Node.js 24.22.1, npm 11.19.1. The existing virtual environment passed 135 tests in 32.44 seconds and pip check reported no broken requirements. The initial Git status showed the project sources as untracked. Work proceeds without staging or committing them.

FastAPI authenticates bearer tokens through the workspace catalog. Dataset and run requests use UUIDs and workspace scope. Run operations use revisions, and the backend owns approvals, queueing, replay protection and execution. The existing launcher prepares the local server session, guards managed processes with a lock and validates the backend workspace through /me.

| React page | Streamlit workflow and existing API |
| --- | --- |
| Overview | Workspace totals, dimensions and distributions, recent runs, comparisons and history via overview, dataset summary and run history |
| Dataset Manager | Binary CSV or XLSX upload, sheet selection, masked preview, profiling configuration, uploaded references and reference sheets via datasets |
| Data Quality Analysis | Dimensions, missingness, types, statistics, warnings and paged findings via profile |
| AI Recommendations | Local, scripted or consented live planning, recipes, provider attempts, finding coverage and memory via plans, strategies, rules and provider status |
| Cleaning Workspace | Preview, required reviews, confirmation, execution, validation, follow-up, recovery and session snapshot via run endpoints |
| Explainable AI | Recorded explanations, masked changes, integrity, audit filters and downloads via history, audit and downloads |
| Agent Memory | Compatibility, drafts, versions, state transitions and usage via rules and dataset rules |
| Reports and Downloads | Validated layout-preserving Excel, standard Excel, CSV, quality, decisions and audit plus opt-in cloud summary via exports and sync |

API gaps identified before implementation include server-side masked row search, finding search and sort, and a browser-safe local transport. The API supplies current recorded job state and durable audit events. It does not supply a live reasoning stream or cross-restart rollback.

## Implementation and backend changes

- The React client uses a loopback-only Python gateway. The browser uses relative API paths and a dedicated request header. The gateway checks the origin on writes, denies cross-site requests, bounds uploads, forwards the private bearer token server-side, and sends protected content with no-store caching. The FastAPI workspace, revision, approval and replay checks continue to apply.
- Dataset preview adds an optional source-row lookup. The API retains its original paginated masked projection by default.
- Profile findings add optional ID, category and column-ID search and sorting by category or affected records. Existing filters and default source order remain available.
- No ingestion, cleaning algorithm, provider orchestration, rule memory, persistence or workbook exporter was replaced. The standalone FastAPI and Streamlit entry points remain available.

## Installed frontend dependencies

| Area | Locked version |
| --- | --- |
| React and React DOM | 19.3.1 |
| TypeScript | 5.9.3 |
| Vite and React plugin | 7.3.8 and 5.2.0 |
| Tailwind CSS and Vite plugin | 4.3.5 |
| shadcn/ui source button | Workspace-adapted source component with clsx 2.1.1 and tailwind-merge 3.7.3 |
| Lucide React | 0.577.0 |
| Recharts | 3.11.3 |
| TanStack Table | 8.21.3 |
| TanStack Query | 5.108.7 |
| React Router | 7.18.7 |
| Vitest | 4.1.12 |
| Playwright | 1.65.2 |

## Reproduce the checks

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pip check
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend test
.\Start-DataClean.cmd -NoBrowser -DataDirectory data/stage73-browser -Workspace stage73 -ApiPort 18730 -FrontendPort 18731
npm.cmd --prefix frontend run e2e
```

The Chrome cases use the isolated workspace and installed Chrome. Test data and captures are written under the ignored `data/` tree. The launcher test stops and restarts only the dedicated test instance. For daily use and the Streamlit fallback, see the [Windows startup instructions](README.md#dataclean-ai-on-windows).

## Browser captures

| Page | Light theme |
| --- | --- |
| Overview | [1-light.png](data/stage73-acceptance/1-light.png) |
| Dataset Manager | [2-light.png](data/stage73-acceptance/2-light.png) |
| Data Quality Analysis | [3-light.png](data/stage73-acceptance/3-light.png) |
| AI Recommendations | [4-light.png](data/stage73-acceptance/4-light.png) |
| Cleaning Workspace | [5-light.png](data/stage73-acceptance/5-light.png) |
| Explainable AI | [6-light.png](data/stage73-acceptance/6-light.png) |
| Agent Memory | [7-light.png](data/stage73-acceptance/7-light.png) |
| Reports and Downloads | [8-light.png](data/stage73-acceptance/8-light.png) |

Dark theme captures include [desktop Overview](data/stage73-acceptance/overview-dark.png) and [390-pixel Cleaning Workspace](data/stage73-acceptance/cleaning-mobile-dark.png).

## Verification and performance

- Python baseline **135 passed**. After implementation **136 passed in 32.37 seconds**, including the gateway origin and credential-boundary regression. `pip check` reported no broken requirements.
- TypeScript checks and the Vite production build passed. Vitest passed four contract tests. The production JavaScript chunks were about 130.6 KB and 132.1 KB compressed, with about 4.2 KB of compressed CSS.
- All seven Playwright Chrome cases passed in 1.1 minutes. They covered all eight pages, CSV and multi-sheet Excel ingestion, worksheet references, low- and high-risk approval paths, duplicate submission prevention, iterative cleaning, masked audit, rule approval and revocation, CSV and Excel exports, rollback, local restart and desktop and small-screen layouts. The Python suite separately exercised an injected execution failure, the consumed-plan gate and recovery on a fresh plan.
- The separately launched Streamlit fallback returned a healthy status and shut down through the managed launcher.
- The offline backend benchmark ran six synthetic domains. The measured end-to-end times were 0.875 s for 1,000-row HR, 6.100 s for 10,000-row banking and 27.882 s for 50,000-row inventory. The benchmark recovered 525 labeled detections and matched 265 labeled corrections. All six original fingerprints matched. These counts apply to the benchmark's labeled cases. [Backend benchmark JSON](data/stage73-advanced-benchmark/verification.json)

| Browser measurement | Observed time | Response size |
| --- | ---: | ---: |
| Initial navigation through DOMContentLoaded | 108.5 ms | — |
| Profiling action to findings visible, 1,001 CSV records | 1,464.9 ms | — |
| Loopback preview through the gateway, 1,001 records | 20.4 ms | 3,282 bytes |
| Loopback preview through the gateway, 10,000 records | 55.8 ms | 3,350 bytes |
| Loopback preview through the gateway, 50,000 records | 318.0 ms | 3,374 bytes |

Preview measurements include local parsing and request overhead for a 25-row page. The profiling measurement includes browser-visible job polling. These are single-run development machine measurements. [Browser timings](data/stage73-acceptance/browser-metrics.json) [Large preview timings](data/stage73-acceptance/large-preview-metrics.json)

## Known limits

- Preview search uses source row numbers. Uploaded cells and audit change values follow the existing masking policy. Previews return one page at a time, while the backend parses the source locally for each preview request.
- Planning progress reflects recorded backend stages and measured completed-stage times. The client polls the selected dataset and run while jobs are active.
- Strategy and profiling configuration accept JSON checked by the existing typed backend schemas. The frontend exposes tool schemas and can generate a starter recipe for a selected finding.
- Historical audit, approved rules and validated completed exports survive restart. Live preview sessions, follow-up working revisions and rollback snapshots are session-bound. After an interruption the dashboard can show durable history and generate a fresh plan from the available source.
- Live Gemini, Groq and Astra calls were excluded from this acceptance run. Cloud actions remain opt-in. Playback uses deterministic rules or explicitly labeled scripted providers.

## Final visual polish

The React button audit covered the eight workspace pages, the System Settings disclosure, the toolbar, confirmation controls, table actions and pagination, preview controls, and retry states. Shared styles define consistent sizing, spacing, icons, keyboard focus, hover, pressed, loading and disabled states. Solid styles use the six requested action colors. Secondary and preview controls use slate tints, and row actions retain a lighter underlined treatment. The light and dark themes share the same action meanings. Colors reinforce the visible labels and disabled states.

| Modified files | Scope |
| --- | --- |
| `frontend/src/button.tsx`, `frontend/src/style.css` | Shared button variants, theme tokens, control sizing, report-card alignment and native file picker styling |
| `frontend/src/main.tsx`, `frontend/src/ui.tsx` | Shell and System Settings actions, retries, pagination, table controls and risk badges |
| `frontend/src/data-pages.tsx` | Overview navigation, upload feedback, dataset controls and finding filters |
| `frontend/src/workflow.tsx` | Planning and preview controls, green approval, red rejection, amber restoration and teal execution |
| `frontend/src/governance.tsx` | Audit and memory actions, report hierarchy, preview controls and download loading feedback |
| `frontend/e2e/workspace.spec.ts` | Browser verification of state, colors, workflows and screenshots |

Preserve Original Layout and Download Complete Report use teal. Standard Table Excel, individual PDFs and the masked history workbook use blue. CSV and technical JSON use slate. PDF previews use a slate tint. Displayed download progress reflects the actual request.

The calculated foreground-to-background contrast for solid actions is **5.02:1 or higher** at rest. Secondary and preview text measures **8.62:1 or higher** in both themes. This was a scoped control review in Chrome, with mobile checks at 390 CSS pixels.

The final production build and TypeScript checks passed. Vitest passed four tests, the Python regression suite passed **138 tests in 73.30 seconds**, and the complete Chrome suite passed **seven tests in 1.6 minutes**. Browser checks exercised keyboard focus, disabled execution pending approval, duplicate submission prevention, rule revocation, workbook restoration, inline PDF preview, and the loading indicator on a real PDF download. The same workflows verified CSV, PDF, JSON and both Excel formats. The verification workspace used local planning.

| Page | Light | Dark |
| --- | --- | --- |
| Overview | [Screenshot](data/stage73-visual-polish/1-light.png) | [Screenshot](data/stage73-visual-polish/1-dark.png) |
| Dataset Manager | [Screenshot](data/stage73-visual-polish/2-light.png) | [Screenshot](data/stage73-visual-polish/2-dark.png) |
| Data Quality Analysis | [Screenshot](data/stage73-visual-polish/3-light.png) | [Screenshot](data/stage73-visual-polish/3-dark.png) |
| AI Recommendations | [Screenshot](data/stage73-visual-polish/4-light.png) | [Screenshot](data/stage73-visual-polish/4-dark.png) |
| Cleaning Workspace | [Screenshot](data/stage73-visual-polish/5-light.png) | [Screenshot](data/stage73-visual-polish/5-dark.png) |
| Explainable AI | [Screenshot](data/stage73-visual-polish/6-light.png) | [Screenshot](data/stage73-visual-polish/6-dark.png) |
| Agent Memory | [Screenshot](data/stage73-visual-polish/7-light.png) | [Screenshot](data/stage73-visual-polish/7-dark.png) |
| Reports and Downloads | [Screenshot](data/stage73-visual-polish/8-light.png) | [Screenshot](data/stage73-visual-polish/8-dark.png) |
| System Settings | [Screenshot](data/stage73-visual-polish/system-settings-light.png) | [Screenshot](data/stage73-visual-polish/system-settings-dark.png) |

[Approval and rejection, light](data/stage73-visual-polish/cleaning-approval.png) · [Approval and rejection, dark](data/stage73-visual-polish/cleaning-approval-dark.png) · [Mobile reports](data/stage73-visual-polish/reports-mobile-dark.png)

## Approved Petrol Teal & Soft Sage theme

The final React palette uses Deep Petrol for the sidebar, Soft Sage for selected navigation and preview controls, Petrol Teal for primary actions, and Muted Teal for secondary actions. Standard Excel, individual PDFs and masked history Excel use Muted Teal. Original-layout Excel and the complete report use Petrol Teal. CSV and technical JSON use Slate Grey. Approval, restoration and rejection retain distinct green, amber and red styles with explicit labels.

The same action colors apply in dark mode. Dark surfaces use petrol-tinted neutrals and higher-contrast text and focus colors. Before-and-after charts use a sage-gray comparison series and a teal current series with text labels in the legend and tooltips. Calculated contrast at rest is **7.58:1** for white on primary teal, **6.10:1** for white on muted teal, and **10.99:1** for dark petrol on Soft Sage.

| Modified file | Changes |
| --- | --- |
| `frontend/src/style.css` | Shared palette, semantic states, sidebar, table highlights, disclosure and form states, and chart tokens |
| `frontend/src/ui.tsx` | Theme-aware fills, tooltip and legend styling for shared charts |
| `frontend/e2e/workspace.spec.ts` | Palette, hover, focus and chart assertions, with screenshots saved in a separate theme artifact directory |
| `STAGE_7_3.md` | Completion report and verification evidence |

| Page | Light | Dark |
| --- | --- | --- |
| Overview | [Screenshot](data/stage73-petrol-sage/1-light.png) | [Screenshot](data/stage73-petrol-sage/1-dark.png) |
| Dataset Manager | [Screenshot](data/stage73-petrol-sage/2-light.png) | [Screenshot](data/stage73-petrol-sage/2-dark.png) |
| Data Quality Analysis | [Screenshot](data/stage73-petrol-sage/3-light.png) | [Screenshot](data/stage73-petrol-sage/3-dark.png) |
| AI Recommendations | [Screenshot](data/stage73-petrol-sage/4-light.png) | [Screenshot](data/stage73-petrol-sage/4-dark.png) |
| Cleaning Workspace | [Screenshot](data/stage73-petrol-sage/5-light.png) | [Screenshot](data/stage73-petrol-sage/5-dark.png) |
| Explainable AI | [Screenshot](data/stage73-petrol-sage/6-light.png) | [Screenshot](data/stage73-petrol-sage/6-dark.png) |
| Agent Memory | [Screenshot](data/stage73-petrol-sage/7-light.png) | [Screenshot](data/stage73-petrol-sage/7-dark.png) |
| Reports and Downloads | [Screenshot](data/stage73-petrol-sage/8-light.png) | [Screenshot](data/stage73-petrol-sage/8-dark.png) |
| System Settings | [Screenshot](data/stage73-petrol-sage/system-settings-light.png) | [Screenshot](data/stage73-petrol-sage/system-settings-dark.png) |

[Mobile Reports and Downloads](data/stage73-petrol-sage/reports-mobile-dark.png) · [Dark approval controls](data/stage73-petrol-sage/cleaning-approval-dark.png) · [Inline PDF preview](data/stage73-petrol-sage/report-downloads/reports-preview.png)

[All eight pages in light mode](data/stage73-petrol-sage/pages-light.png) · [All eight pages in dark mode](data/stage73-petrol-sage/pages-dark.png)

Browser verification used Chrome on Windows at desktop and 390-pixel mobile widths. Playwright exercised the selected sidebar state, hover and keyboard focus, loading and disabled controls, both chart series, and the existing preview and download workflows. The app used the isolated workspace with local planning. Other browser engines were outside this verification run.

The final TypeScript check and production build passed. Vitest passed **4 tests**, Python passed **138 tests in 90.55 seconds**, and Playwright passed **7 tests in 2.2 minutes**.
