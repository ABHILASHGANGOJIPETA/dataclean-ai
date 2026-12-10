# DataClean AI public demo

Stage 9 prepares an optional public demo on the local `stage9-hosted` branch. The Windows launcher, private workspace and existing local provider settings remain available through `Start-DataClean.cmd`. Public deployment requires separate approval.

## What the demo offers

The React interface retains the Petrol Teal & Soft Sage theme and all eight workspaces. Visitors can upload a small CSV or XLSX, profile it, select a cleaning strategy, review approvals, run deterministic cleaning, and download reports or cleaned files. Use synthetic or public sample data. Ordinary cleaned data exports contain values from the visitor’s file. Audit and explainability views follow the existing masking rules. Original-layout Excel is available when the existing workbook safety checks allow it.

The demo uses deterministic planning. Gemini, Groq, scripted test mode and Astra writes are disabled in this environment. Session memory and history are useful during a visit and disappear on expiration or restart. Download outputs before closing the workspace.

| Resource | Public limit |
| --- | --- |
| CSV/XLSX upload | 256 KiB, 300 data rows and 12 columns |
| XLSX archive | 4 worksheets, 128 entries, 4 MiB expanded, with dimensions checked for every worksheet. Embedded images, objects and controls are rejected. |
| Text size | 1,024 characters per selected cell |
| Workspace | 30 minutes from creation, up to 4 dataset records and 6 runs |
| Shared API | 3 sessions, 12 new sessions per 30 minutes, 360 requests per minute, 8 admitted requests at a time |
| Per-session requests | 180 per minute |
| Processing | 1 background profiling, planning, or execution job across sessions. Heavy foreground requests are serialized. |

Each workspace has separate temporary files and SQLite storage. The browser receives an HTTP-only, Secure, SameSite Strict cookie. The API checks the cookie, exact browser origin for mutations, and workspace scope independently of Vercel. Reports and downloads use the same authorization. The app sends private, no-store headers on API responses. There is no cross-origin CORS allowlist because the website calls the API through a same-origin Vercel rewrite. The direct Render URL exposes readiness at `/health`; it is intentionally not a second application origin.

The service removes expired workspaces after active requests and jobs drain. If the process is forcibly stopped, temporary files can remain until the instance filesystem resets or the host clears them. Limits apply to one process, so keep exactly one worker and one instance. Anonymous visitors can exhaust the shared capacity, which may temporarily prevent legitimate use. This is a small portfolio demo. Treat all uploads, generated reports and downloaded workbooks as untrusted. The platform may process or log connection metadata.

## ₹0 deployment steps after approval

1. Verify both dashboards allow you to proceed with no payment method. Use only **Vercel Hobby** for this personal, non-commercial portfolio and **Render Free** for one web service. Confirm the workspace has free usage remaining and that usage exhaustion suspends service without charges. Stop if the dashboard requests a card, requires a paid plan or permits chargeable overages. Do not add disks, databases, custom domains, external model keys or paid add-ons. [Vercel Hobby](https://vercel.com/docs/plans/hobby) · [Render Free](https://render.com/docs/free) · [Render compute plans](https://render.com/docs/compute-plans)
2. After the branch is separately approved for publication, publish it as `stage9-hosted`. Both platforms must build that branch. Leave the published `main` branch as-is.
3. In Render choose **New → Web Service**, connect the GitHub repository and select `stage9-hosted`. Select **Python** and **Free**. Leave **Root Directory** empty. Use `python -m pip install -r requirements-hosted.txt` for the build. Use the start command below. Set the health check path to `/health` and disable automatic deploys. The root `render.yaml` supplies the same settings if you use a Blueprint instead.

   ```sh
   python -m uvicorn apps.hosted:application --factory --host 0.0.0.0 --port "$PORT" --workers 1 --limit-concurrency 24 --no-access-log --no-proxy-headers
   ```

4. Add the Render variables below. A copyable [environment template](../deploy/.env.example) includes the Vercel setting too. Use the exact Render hostname shown in the service dashboard for `DATACLEAN_DEMO_HOST`, without `https://` or a path. If Render assigns a suffix, include it. Use the intended Vercel production origin at first and update it after Vercel shows the assigned domain.

   | Render variable | Value |
   | --- | --- |
   | `PYTHONPATH` | `src` |
   | `PYTHON_VERSION` | `3.13.14` |
   | `OPENBLAS_NUM_THREADS` and `OMP_NUM_THREADS` | `1` each |
   | `DATACLEAN_DEMO_HOST` | Render hostname, for example `dataclean-ai-demo-api.onrender.com` |
   | `DATACLEAN_DEMO_ORIGIN` | Vercel production origin, for example `https://dataclean-ai-demo.vercel.app` |

5. In Vercel choose **Add New → Project**, import the repository, choose **Vite**, set **Root Directory** to `frontend`, and use a supported Node.js 22 build runtime. Set **Production Branch** to `stage9-hosted`. If the import wizard defaults to `main`, set the branch under **Project Settings → Environments → Production → Branch Tracking** as soon as the project is available, then create a deployment from `stage9-hosted`. Add `DATACLEAN_RENDER_ORIGIN` with the exact `https://…onrender.com` origin and no trailing slash. It is a public service origin. The repo’s `frontend/vercel.ts` sets the hosted production build and forwards `/api/*` to Render. Use the production domain for testing. Preview domains are outside the configured session origin.
6. After Vercel assigns the production URL, set `DATACLEAN_DEMO_ORIGIN` in Render to that exact URL and redeploy Render if the value changed. Open `https://<render-host>/health` and check for `{"status":"ok","mode":"hosted-demo"}`. Open the production Vercel URL and start a session. Do not distribute it until the smoke checks below pass.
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

## Measured baseline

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
