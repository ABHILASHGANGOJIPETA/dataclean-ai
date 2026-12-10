# DataClean AI public demo

Stage 9 prepares an optional public demo on the local `stage9-hosted` branch. The Windows launcher, private workspace and existing local provider settings remain available through `Start-DataClean.cmd`. Public deployment requires separate approval.

## What the demo offers

The React interface retains the Petrol Teal & Soft Sage theme and all eight workspaces. Visitors can upload a small CSV or XLSX, profile it, select a cleaning strategy, review approvals, run deterministic cleaning, and download reports or cleaned files. Use synthetic or public sample data. Ordinary cleaned data exports contain values from the visitor’s file. Audit and explainability views follow the existing masking rules. Original-layout Excel is available when the existing workbook safety checks allow it.

The demo uses deterministic planning. Gemini, Groq, scripted test mode and Astra writes are disabled in this environment. Session memory and history are useful during a visit and disappear on expiration or restart. Download outputs before closing the workspace.

| Resource | Public limit |
| --- | --- |
| CSV/XLSX upload | 1 MiB, 5,000 data rows, 50 columns and 30,000 data cells per worksheet or CSV |
| XLSX archive | Up to 10 worksheets and 60,000 cells total. Maximum 128 archive entries and 8 MiB expanded. Dimensions, physical cells and merge ranges are checked on every worksheet. Embedded images, objects and controls are rejected. |
| Text size | 1,024 characters per selected cell and 1,048,576 text characters per selected or reference worksheet |
| Workspace | 30 minutes from creation, up to 4 dataset records and 6 runs, with a combined 90,000 source cells charged across cleaning plans |
| Shared API | 3 sessions, 12 new sessions per 30 minutes, 360 requests per minute, 8 admitted requests at a time |
| Per-session requests | 180 per minute |
| Processing | One background profiling, planning or execution job across sessions. Uploads, worksheet changes and downloads use the same slot. Heavy foreground requests wait up to eight seconds to be admitted. An upload has a 30-second body deadline and a 10-second idle read limit. |

Cell limits are applied together. A 5,000-row sheet can contain up to six columns, and a 50-column sheet can contain up to 600 data rows. The workbook budget counts the rectangle occupied by each worksheet, so distant populated or formatted cells can count even when the cells in between are blank. The upload form reads these limits from the hosted API. Cold starts can require retrying the session or refreshing the upload limits.

Each workspace has separate temporary files and SQLite storage. The browser receives an HTTP-only, Secure, SameSite Strict cookie. The API checks the cookie, exact browser origin for mutations, and workspace scope independently of Vercel. Reports and downloads use the same authorization. The app sends private, no-store headers on API responses. There is no cross-origin CORS allowlist because the website calls the API through a same-origin Vercel rewrite. The direct Render URL exposes readiness at `/health`; it is intentionally not a second application origin.

The service removes expired workspaces after active requests and jobs drain. If the process is forcibly stopped, temporary files can remain until the instance filesystem resets or the host clears them. Limits apply to one process, so keep exactly one worker and one instance. Anonymous visitors can exhaust the shared capacity, which may temporarily prevent legitimate use. This is a small portfolio demo. Treat all uploads, generated reports and downloaded workbooks as untrusted. The platform may process or log connection metadata.

## ₹0 deployment steps after approval

1. Verify both dashboards allow you to proceed with no payment method. Use only **Vercel Hobby** for this personal, non-commercial portfolio and **Render Free** for one web service. Confirm the workspace has free usage remaining and that usage exhaustion suspends service without charges. Stop if the dashboard requests a card, requires a paid plan or permits chargeable overages. Do not add disks, databases, custom domains, external model keys or paid add-ons. [Vercel Hobby](https://vercel.com/docs/plans/hobby) · [Render Free](https://render.com/docs/free) · [Render compute plans](https://render.com/docs/compute-plans)
2. After the branch is separately approved for publication, publish it as `stage9-hosted`. Both platforms must build that branch. Leave the published `main` branch as-is.
3. In Render choose **New → Web Service**, connect the GitHub repository and select `stage9-hosted`. Select **Python** and **Free**. Leave **Root Directory** empty. Use `python -m pip install -r requirements-hosted.txt` for the build. Use the start command below. Set the health check path to `/health` and disable automatic deploys. The root `render.yaml` supplies the same settings if you use a Blueprint instead.

   ```sh
   python -m uvicorn apps.hosted:application --factory --host 0.0.0.0 --port "$PORT" --workers 1 --limit-concurrency 24 --no-access-log --no-proxy-headers
   ```

4. Add the Render variables below. The [environment template](../deploy/.env.example) matches the existing deployment. If the Render hostname changes, update both `DATACLEAN_DEMO_HOST` and the rewrite in `frontend/vercel.json`.

   | Render variable | Value |
   | --- | --- |
   | `PYTHONPATH` | `src` |
   | `PYTHON_VERSION` | `3.13.14` |
   | `OPENBLAS_NUM_THREADS` and `OMP_NUM_THREADS` | `1` each |
   | `DATACLEAN_DEMO_HOST` | `dataclean-ai-19tn.onrender.com` |
   | `DATACLEAN_DEMO_ORIGIN` | `https://dataclean-ai-omega.vercel.app` |

5. In Vercel choose **Add New → Project**, import the repository, choose **Vite**, set **Root Directory** to `frontend`, and use a supported Node.js 22 build runtime. Set **Production Branch** to `stage9-hosted` under **Project Settings → Environments → Production → Branch Tracking**. The repo’s `frontend/vercel.json` configures the hosted production build, security headers, and the `/api/*` rewrite to the existing Render service. No Vercel environment variable is needed for the rewrite. Use the production domain for testing. Preview domains are outside the configured session origin.
6. In Render, open the web service’s **Environment** settings, set `DATACLEAN_DEMO_ORIGIN` to the exact Vercel production URL from the table, and redeploy Render if the value changed. Open `https://<render-host>/health` and check for `{"status":"ok","mode":"hosted-demo"}`. If the health check passes but session requests return `403 demo_origin_required`, verify the origin value and that the redeploy finished. Open the production Vercel URL and start a session. Do not distribute it until the smoke checks below pass.
7. Upload a synthetic CSV in one browser. Start a session in an incognito window and verify it starts empty. Exercise profiling, an approval-required cleaning operation, a consolidated PDF preview/download, and original-layout XLSX download. In developer tools, confirm the session cookie is set on the Vercel production domain with Secure, HttpOnly, SameSite Strict and no Domain attribute. Confirm API responses are never shared-cache hits. Verify a direct cross-origin request cannot read a workspace. On Render, monitor memory and restarts during the test. If quota or memory limits are reached, suspend the demo and keep using the local app.

Render Free currently provides 512 MB RAM, 0.1 CPU, 750 shared free instance-hours per workspace per month, and an ephemeral filesystem. It idles after 15 minutes without traffic. Cold starts can take about one minute. The UI may need a manual retry. Vercel’s external rewrite has a 120-second timeout. Free-tier plan and billing behavior must be reconfirmed in the actual accounts before provisioning. Request caps help with traffic but do not cap platform billable usage on their own. [Render Free](https://render.com/docs/free) · [Render compute plans](https://render.com/docs/compute-plans) · [Vercel limits](https://vercel.com/docs/limits)

## Verify locally on Windows

Install the existing local dependencies plus `requirements-hosted.txt` in the development venv. Have Chrome available for Playwright. Run the following in the repository root:

```powershell
$env:PYTHONPATH = 'src'
$env:DATACLEAN_DEMO_ORIGIN = 'http://127.0.0.1:4173'
$env:DATACLEAN_DEMO_HOST = '127.0.0.1'
.\.venv\Scripts\python.exe -m uvicorn apps.hosted:application --factory --host 127.0.0.1 --port 18740 --workers 1 --limit-concurrency 24 --no-access-log --no-proxy-headers
```

In a second PowerShell terminal in `frontend`:

```powershell
$env:VITE_DATACLEAN_HOSTED = '1'
npm.cmd run build -- --outDir ../data/hosted-preview
$env:DATACLEAN_DEMO_DEV_BACKEND = 'http://127.0.0.1:18740'
node node_modules/vite/bin/vite.js preview --port 4173 --outDir ../data/hosted-preview
```

From another terminal in `frontend`:

```powershell
$env:DATACLEAN_HOSTED_BROWSER_URL = 'http://127.0.0.1:4173'
npm.cmd run e2e -- hosted.spec.ts
```

The browser test saves synthetic evidence under the ignored `data/stage9-hosted-browser` directory. For measurements, restart the loopback hosted API to free all three slots, then run `.\.venv\Scripts\python.exe -m apps.verify_hosted_resources` from the root. The script occupies three sessions until they expire and reports timings for 20 and 300 rows. Run it only against a disposable test workspace.

### Upgrade an existing deployment after approval

1. Push the approved revision only to `stage9-hosted`. In Render, select **Manual Deploy → Deploy latest commit** for that branch. Keep the existing Free instance, commands and environment values. Wait for `/health`, then check the new limits through the endpoint below.
2. In Vercel, wait for the production deployment of the same branch, or manually redeploy that revision. Keep the existing Hobby project, production domain, and rewrite. Render must be ready before testing uploads with the new frontend.
3. Visit the existing production site. Test a small synthetic CSV, then a representative larger file within both cell budgets. Verify creation of a cleaning plan, approval and download. Watch Render memory and restart events, and use the previous deployment if the service exceeds its limits. Existing hosted workspaces expire on the backend restart.

```sh
curl -H "X-DataClean-Client: workspace" https://dataclean-ai-19tn.onrender.com/api/upload-limits
```

## Measured baseline

### Stage 9.1 capacity

The measurements below come from loopback Windows runs with Python 3.13.14. The benchmark pinned the API interpreter to one logical CPU and alternated 20 ms running with 180 ms suspended to approximate a 0.1-CPU allowance. It sampled the larger of combined working set and private memory for the API process tree and used a 440 MiB stop guard. This is a local simulation. Render Linux CPU scheduling, process memory and proxy behavior remain to be checked after release. [Render compute plans](https://render.com/docs/compute-plans)

| Synthetic input | Upload | Profile | Plan and preview | Review, execute and validate, including prepared exports | PDF | Standard Excel download | Layout Excel download | Total measured stages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| CSV 300 × 12 | 0.21 | 1.49 | 3.87 | 5.25 | 14.15 | 0.20 | — | 25.17 |
| CSV 450 × 50 | 0.23 | 6.01 | 3.25 | 10.68 | 2.61 | 0.20 | — | 22.98 |
| XLSX 1,000 × 30, 2 sheets | 12.66 | 17.29 | 13.79 | 40.13 | 7.74 | 0.40 | 0.03 | 92.05 |
| XLSX 2,500 × 12, 2 sheets | 36.28 | 37.57 | 31.03 | 71.85 | 12.68 | 0.02 | 0.20 | 189.63 |
| CSV 5,000 × 6 | 0.42 | 8.65 | 5.18 | 39.30 | 16.97 | 0.22 | — | 70.73 |
| XLSX 5,000 × 6, 1 sheet | 41.28 | 55.69 | 45.54 | 45.93 | 5.74 | 0.21 | 0.21 | 194.61 |
| XLSX 600 × 10, 10 sheets | 19.05 | 9.45 | 10.12 | 45.14 | 4.76 | 0.22 | 0.41 | 89.14 |
| CSV 600 × 50 | 0.43 | 13.53 | 2.57 | 21.29 | 15.54 | 0.20 | — | 53.56 |
| Text CSV 600 × 50, 1,026,423 bytes | 2.71 | 30.29 | 9.39 | 48.33 | 24.42 | 0.62 | — | 115.75 |

Times are seconds. Totals sum the named API stages and include waits for background work. They exclude fixture creation, UI navigation and dataset browsing. Render and Vercel were not used for the benchmarks. Each valid case used an exact duplicate and completed one reviewed cleaning operation. **9/9 valid workflows completed, and 3/3 over-budget shapes were rejected.** The highest sampled process memory was **240.39 MiB**, in the three-workspace batch containing the ten-sheet workbook. The stop guard did not trigger. This is a fixture result, with no guarantee for all combinations of source data, rules, reports and retained runs.

The first masked preview of the near-limit text CSV took 2.68 seconds and the next page took 0.20 seconds. Hosted previews cache only column labels, row identifiers and the missing-value mask. The original file fingerprint is checked before a cached page is returned. Profile requests still reuse results for the same revision and configuration. Planning retains the hosted fuzzy-comparison and affected-record budgets, so a large input can produce findings that need smaller cleaning batches or the local application. Original-layout export still depends on the workbook's supported features.

For reproduction, install the local development dependencies, the hosted dependencies, and `psutil` in the development venv, then run from the repository root:

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe -m apps.simulate_hosted_capacity --case 300 12 0 --case 450 50 0 --case 1000 30 2 --case 2500 12 2 --case 5000 6 0 --case 5000 6 1 --case 600 10 10 --case 600 50 0 --case 5000 50 0
.\.venv\Scripts\python.exe -m apps.simulate_hosted_capacity --case 600 50 0 --text-width 34
```

The third case argument is the number of worksheets, with zero indicating CSV. Fixtures are generated in memory. The benchmark opens only loopback connections. The demo has no automatic keep-alive requests.

Stage 9.1 regression verification passed 141 Python tests, 4 frontend tests, 7 local Chrome tests, and 1 hosted Chrome test, along with TypeScript, the hosted production build, and `pip check`. The hosted checks covered two isolated users, simultaneous admission attempts, busy-job responses, expiry cleanup, and the backend-supplied limits shown on the upload screen.

### Stage 9 original verification

Local verification recorded 140 Python regression tests, 4 frontend tests, 7 local Chrome regression tests, and 1 hosted Chrome test passing. TypeScript, both production bundle builds and the development virtual environment’s `pip check` passed. The hosted Chrome test checked the Content Security Policy, all eight pages, desktop light and mobile dark, CSV and reference-sheet XLSX uploads, approval enforcement, deterministic cleaning, PDF preview and download, original-layout XLSX download, and cross-session access. The hosted Python tests checked cookie lifetime, origin enforcement, cleanup, shared job capacity, size and archive guards, and rate limiting.

The hosted Chrome test also passed against an isolated Windows Python process with only the hosted dependency set. The exported workbook retained both worksheet names and the original freeze panes. The approved reference correction changed the expected value from 10 to 20. The consolidated PDF opened as a four-page document.

Windows, Python 3.13.14, single API worker, three separate sessions retained in one process. Synthetic 12-column CSVs contained one exact duplicate per file. Times are seconds, include the loopback API request, and include polling for background jobs. The first PDF request includes cold initialization in the Python process.

| Rows | Upload | Profile | Plan and preview | Review, execute and validate | Consolidated PDF | Standard Excel |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 20 | 0.100 | 0.361 | 0.692 | 0.592 | 1.959 | 0.037 |
| 300 | 0.055 | 0.431 | 0.703 | 0.972 | 0.906 | 0.030 |
| 300 | 0.038 | 0.481 | 0.739 | 0.916 | 0.601 | 0.023 |

The API’s Windows working set was 121.2 MiB before the sample runs and peaked at 177.3 MiB with all three sessions present. This is a local baseline with three sequential workflows. It does not establish a Render memory ceiling or model worst-case workbooks or simultaneous users at maximum capacity. PDF initialization was the slowest measured step.

## Release checks still needed on the platforms

The local preview exercises the separate API and same-origin routing. Render Linux performance, production Vercel cookie forwarding, cold starts, rate-limit behavior behind both real proxies, account-level billing controls and quota exhaustion require deployment-specific checks. Verify them using synthetic data before sharing the site.
