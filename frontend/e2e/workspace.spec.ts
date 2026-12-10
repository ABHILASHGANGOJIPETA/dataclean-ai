import { expect, test, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { resolve } from 'node:path'

const evidenceLabel = process.env.DATACLEAN_ACCEPTANCE_LABEL || 'stage73-petrol-sage'
if (!/^stage[0-9][a-z0-9-]*$/.test(evidenceLabel)) throw new Error('Use a Stage label under data/.')
const polish = resolve('../data', evidenceLabel)
const output = resolve(polish,'workflow')
mkdirSync(output, {recursive:true})
mkdirSync(polish, {recursive:true})
const headings = ['Overview','Dataset Manager','Data Quality Analysis','AI Recommendations','Cleaning Workspace',
  'Explainable AI','Agent Memory','Reports and Downloads']
const fileName = () => 'browser-' + Date.now() + '.csv'
const digest = (value: Buffer) => createHash('sha256').update(value).digest('hex')
const marker = { 'X-DataClean-Client':'workspace' }
const nav = (page:Page, name:string) => page.getByRole('navigation',{name:'Workspace'}).getByRole('link',{name,exact:true}).click()
const selected = (page:Page, label:string) => page.getByRole('combobox',{name:label}).inputValue({timeout:5000})
async function importSource(page:Page, name:string, buffer:Buffer) {
  await page.getByLabel('Source file').setInputFiles({name,mimeType:'application/octet-stream',buffer})
  await page.getByRole('button',{name:'Upload file'}).click()
  await expect(page.getByLabel('Active dataset').locator('option:checked')).toContainText(name)
}
async function api(page:Page,path:string) {
  const response = await page.request.get('/api' + path,{headers:marker})
  expect(response.ok(),await response.text()).toBeTruthy()
  return response.json()
}
async function executePlan(page:Page, capture = false) {
  await nav(page,'Cleaning Workspace')
  const run = await selected(page,'Cleaning run')
  const dataset = await selected(page,'Active dataset')
  const route = '/runs/' + run
  const status = await api(page,route)
  const rejected = await page.request.post('/api' + route + '/execute?dataset_id=' + dataset, {
    headers:{...marker,Origin:new URL(page.url()).origin}, data:{revision:status.revision,confirm:true},
  })
  expect(rejected.status()).toBe(409)
  const plan = await api(page,route + '/plan')
  expect(plan.requests.length).toBeGreaterThan(0)
  const execute = page.getByRole('button',{name:'Execute Cleaning'})
  await page.getByLabel('Execute this exact reviewed plan on a working copy').check()
  await expect(execute).toBeDisabled()
  await expect(execute).toHaveCSS('background-color','rgb(237, 241, 239)')
  const reject = page.getByRole('button',{name:'Reject operation',exact:true})
  await expect(reject).toHaveCSS('background-color','rgb(150, 62, 67)')
  for (const request of plan.requests) {
    await page.getByRole('button',{name:request.operation_id,exact:true}).click()
    const approve = page.getByRole('button',{name:'Approve operation',exact:true})
    await expect(approve).toHaveCSS('background-color','rgb(39, 99, 68)')
    if (capture) {
      await approve.scrollIntoViewIfNeeded()
      await page.screenshot({path:resolve(polish,'cleaning-approval.png')})
      await page.getByRole('button',{name:'Use dark theme'}).click()
      await approve.scrollIntoViewIfNeeded()
      await expect(approve).toHaveCSS('background-color','rgb(39, 99, 68)')
      await expect(reject).toHaveCSS('background-color','rgb(150, 62, 67)')
      await expect(execute).toHaveCSS('background-color','rgb(41, 55, 53)')
      await page.screenshot({path:resolve(polish,'cleaning-approval-dark.png')})
      await page.getByRole('button',{name:'Use light theme'}).click()
      capture = false
    }
    const review = page.waitForResponse(response => response.url().includes('/review') && response.request().method() === 'POST')
    await approve.click()
    expect((await review).ok()).toBeTruthy()
  }
  const submissions: number[] = []
  const count = (request: import('@playwright/test').Request) => {
    if (request.url().includes('/execute?') && request.method() === 'POST') submissions.push(1)
  }
  page.on('request', count)
  await expect(execute).toBeEnabled()
  await page.mouse.move(5,5)
  await expect(execute).toHaveCSS('background-color','rgb(17, 94, 89)')
  await execute.focus()
  await page.keyboard.press('Shift+Tab')
  await page.keyboard.press('Tab')
  await expect(execute).toBeFocused()
  await expect(execute).toHaveCSS('outline-style','solid')
  await expect(execute).toHaveCSS('outline-color','rgb(53, 107, 101)')
  const submit = page.waitForResponse(response => response.url().includes('/execute?') && response.request().method() === 'POST')
  await execute.evaluate(button => {
    ;(button as HTMLButtonElement).click()
    ;(button as HTMLButtonElement).click()
  })
  expect((await submit).status()).toBe(202)
  await expect(page.getByRole('heading',{name:'Execution and validation'})).toBeVisible({timeout:30000})
  await expect.poll(async () => (await api(page,route)).state).toBe('completed')
  page.off('request',count)
  expect(submissions).toHaveLength(1)
  return {run,dataset}
}

test('CSV cleaning, audit, exports and page acceptance', async ({page}) => {
  const errors:string[] = []
  page.on('pageerror',error => errors.push(error.message))
  const navigation = await page.goto('/')
  expect(navigation?.ok()).toBeTruthy()
  await expect(page.getByRole('heading',{name:'Overview',exact:true})).toBeVisible()
  const sidebar = page.getByRole('navigation',{name:'Workspace'})
  const activeLink = sidebar.getByRole('link',{name:'Overview',exact:true})
  await expect(page.locator('.sidebar')).toHaveCSS('background-color','rgb(4, 54, 59)')
  await expect(activeLink).toHaveCSS('background-color','rgb(227, 237, 231)')
  await expect(activeLink).toHaveCSS('color','rgb(4, 54, 59)')
  const uploadLink = page.getByRole('link',{name:'Upload dataset',exact:true})
  await expect(uploadLink).toHaveCSS('background-color','rgb(17, 94, 89)')
  await uploadLink.hover()
  await expect.poll(() => uploadLink.evaluate(el => getComputedStyle(el).backgroundColor)).not.toBe('rgb(17, 94, 89)')
  await nav(page,'Dataset Manager')
  const name = fileName()
  const rows = Array.from({length:1000},(_,index) => `P${index},${index % 2 ? ' East ' : 'West'},${index + 10}`)
  const bytes = Buffer.from('sku,region,quantity\n' + [...rows,rows[2]].join('\n') + '\n')
  await importSource(page,name,bytes)
  await expect(page.getByRole('columnheader',{name:'region'})).toBeVisible()
  await page.getByLabel('Find source row').fill('900')
  await page.getByRole('button',{name:'Find row'}).click()
  await expect(page.getByRole('cell',{name:'900',exact:true})).toBeVisible()
  const profileStart = performance.now()
  await page.getByRole('button',{name:'Start Data Analysis'}).click()
  await expect(page.getByRole('heading',{name:'Findings',exact:true})).toBeVisible({timeout:30000})
  const profileObservedMs = performance.now() - profileStart
  await page.getByLabel('Search findings').fill('exact duplicate')
  await page.getByRole('button',{name:'Search',exact:true}).click()
  await expect(page.getByRole('cell',{name:'exact duplicate',exact:true})).toBeVisible()
  await nav(page,'AI Recommendations')
  await page.getByRole('button',{name:'Generate Recommendations'}).click()
  await expect(page.getByRole('heading',{name:'Finding-to-tool coverage'})).toBeVisible({timeout:30000})
  const run = await executePlan(page,true)
  await nav(page,'Explainable AI')
  await expect(page.getByText('The backend verified the workspace audit event chain.')).toBeVisible()
  await nav(page,'Reports and Downloads')
  await expect(page.getByRole('button',{name:'Cleaned CSV',exact:true})).toHaveCSS('background-color','rgb(71, 85, 105)')
  await expect(page.getByRole('button',{name:/Cleaned Excel.*Standard Table Format/})).toHaveCSS('background-color','rgb(53, 107, 101)')
  await expect(page.getByRole('button',{name:'Preview Data quality report'})).toHaveCSS('background-color','rgb(227, 237, 231)')
  for (const title of ['Cleaned CSV','Cleaned Excel — Standard Table Format','Explainable AI report','Masked audit report']) {
    const waiting = page.waitForEvent('download')
    await page.getByRole('button',{name:title,exact:true}).click()
    const artifact = await waiting
    expect(await artifact.failure()).toBeNull()
    expect(readFileSync((await artifact.path())!).length).toBeGreaterThan(0)
  }
  const reportOutput = resolve(polish,'report-downloads')
  mkdirSync(reportOutput,{recursive:true})
  for (const title of ['Data quality report','Cleaning comparison report','AI recommendation report','Explainable AI report',
    'Masked audit report','Run summary','Download Complete Report','Download Masked Change History']) {
    const button = page.getByRole('button',{name:title,exact:true})
    await page.mouse.move(5,5)
    await expect(button).toHaveCSS('background-color',title === 'Download Complete Report' ? 'rgb(17, 94, 89)' : 'rgb(53, 107, 101)')
    const waiting = page.waitForEvent('download')
    if (title === 'Download Complete Report') {
      let release!: () => void
      const gate = new Promise<void>(resolve => { release = resolve })
      const filter = '**/downloads/complete-pdf?*'
      await page.route(filter,async route => { await gate; await route.continue() })
      try {
        await button.click()
        await expect(button).toHaveAttribute('aria-busy','true')
        await expect(button).toBeDisabled()
        await expect(button.locator('.button-spinner')).toBeVisible()
      } finally { release() }
      await waiting
      await page.unroute(filter)
    } else { await button.click() }
    const artifact = await waiting
    const name = artifact.suggestedFilename()
    const file = readFileSync((await artifact.path())!)
    expect(file.subarray(0,4).toString()).toBe(name.endsWith('.xlsx') ? 'PK\u0003\u0004' : '%PDF')
    await artifact.saveAs(resolve(reportOutput,name))
  }
  await page.getByRole('button',{name:'Preview Complete Consolidated Data Intelligence Report'}).click()
  await expect(page.getByTitle('PDF report preview')).toHaveAttribute('src',/^blob:/)
  await page.getByTitle('PDF report preview').scrollIntoViewIfNeeded()
  await page.screenshot({path:resolve(reportOutput,'reports-preview.png')})
  await page.getByRole('button',{name:'Close preview'}).click()
  await page.getByText('Technical exports · JSON',{exact:true}).click()
  const technical = page.waitForEvent('download')
  await page.getByRole('button',{name:'Explainable AI report JSON',exact:true}).click()
  expect((await technical).suggestedFilename()).toBe('dataclean-decisions.json')
  await page.evaluate(() => document.querySelector('.report-card')?.scrollIntoView({block:'start'}))
  await page.screenshot({path:resolve(reportOutput,'reports-light.png')})
  const timing = await page.evaluate(async id => {
    const headers = {'X-DataClean-Client':'workspace'}
    const start = performance.now()
    const response = await fetch('/api/datasets/' + id + '/preview?limit=25',{headers})
    const payload = await response.text()
    const entry = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming
    return { preview_ms:performance.now() - start, payload_bytes:new TextEncoder().encode(payload).length,
      navigation_dom_content_loaded_ms:entry.domContentLoadedEventEnd }
  },run.dataset)
  const stored = readFileSync(resolve('../data/stage73-browser/datasets',run.dataset,'source.csv'))
  expect(digest(stored)).toBe(digest(bytes))
  const backend = await api(page,'/datasets/' + run.dataset)
  expect(backend.metadata.fingerprint).toBe(digest(bytes))
  writeFileSync(resolve(output,'browser-metrics.json'),JSON.stringify({...timing,profile_observed_ms:profileObservedMs},null,2))
  for (const [index,name] of headings.entries()) {
    await nav(page,name)
    await expect(page.getByRole('heading',{name,exact:true,level:1})).toBeVisible()
    await page.locator('.skeleton').first().waitFor({state:'hidden'})
    await page.evaluate(() => window.scrollTo(0,0))
    await page.screenshot({path:resolve(output,`${index + 1}-light.png`),fullPage:true})
    await page.screenshot({path:resolve(polish,`${index + 1}-light.png`),fullPage:true})
  }
  await nav(page,'Overview')
  await page.evaluate(() => window.scrollTo(0,0))
  const settings = page.getByRole('button',{name:'System settings',exact:true})
  await settings.click()
  await expect(settings).toHaveAttribute('aria-expanded','true')
  await page.getByText('System settings and AI engine',{exact:true}).click()
  await expect(page.getByText(/cloud_opt_in_enabled/)).toBeVisible()
  await page.screenshot({path:resolve(polish,'system-settings-light.png')})
  await settings.click()
  await page.getByRole('button',{name:'Use dark theme'}).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme','dark')
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme','dark')
  await nav(page,'Overview')
  await page.screenshot({path:resolve(output,'overview-dark.png'),fullPage:true})
  await expect(activeLink).toHaveCSS('background-color','rgb(227, 237, 231)')
  const chart = page.locator('.chart').filter({has:page.locator('[fill="var(--chart-before)"]')}).first()
  await expect(chart.locator('.chart-legend-label').filter({hasText:'Before'})).toHaveCSS('color','rgb(237, 244, 240)')
  await expect(chart.locator('[fill="var(--chart-current)"]').first()).toHaveCSS('fill','rgb(82, 153, 141)')
  for (const [index,name] of headings.entries()) {
    await nav(page,name)
    await expect(page.getByRole('heading',{name,exact:true,level:1})).toBeVisible()
    await page.locator('.skeleton').first().waitFor({state:'hidden'})
    await page.evaluate(() => window.scrollTo(0,0))
    await page.screenshot({path:resolve(polish,`${index + 1}-dark.png`),fullPage:true})
  }
  await nav(page,'Reports and Downloads')
  await page.mouse.move(5,5)
  await expect(page.getByRole('button',{name:'Preview Data quality report'})).toHaveCSS('background-color','rgb(227, 237, 231)')
  await expect(page.getByRole('button',{name:'Download Complete Report'})).toHaveCSS('background-color','rgb(17, 94, 89)')
  await expect(page.getByRole('button',{name:'Cleaned CSV',exact:true})).toHaveCSS('background-color','rgb(71, 85, 105)')
  await expect(page.getByRole('button',{name:/Cleaned Excel.*Standard Table Format/})).toHaveCSS('background-color','rgb(53, 107, 101)')
  await nav(page,'Overview')
  await settings.click()
  await page.getByText('System settings and AI engine',{exact:true}).click()
  await expect(page.getByText(/cloud_opt_in_enabled/)).toBeVisible()
  await page.screenshot({path:resolve(polish,'system-settings-dark.png')})
  await settings.click()
  await page.setViewportSize({width:390,height:844})
  await nav(page,'Cleaning Workspace')
  await page.evaluate(() => window.scrollTo(0,0))
  await expect(page.getByRole('heading',{name:'Cleaning Workspace',exact:true})).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.screenshot({path:resolve(output,'cleaning-mobile-dark.png'),fullPage:true})
  await nav(page,'Reports and Downloads')
  await page.evaluate(() => document.querySelector('.report-card')?.scrollIntoView({block:'start'}))
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  await page.screenshot({path:resolve(polish,'reports-mobile-dark.png')})
  expect(errors).toEqual([])
})

test('multi-sheet Excel with explicit worksheet reference and layout export', async ({page}) => {
  const source = resolve(output,'reference-fixture.xlsx')
  execFileSync(resolve('../.venv/Scripts/python.exe'),[resolve('e2e/fixtures.py'),source])
  const bytes = readFileSync(source)
  await page.goto('/#/datasets')
  const name = 'reference-' + Date.now() + '.xlsx'
  await importSource(page,name,bytes)
  await page.getByLabel('Cleaning worksheet').selectOption({label:'Assets'})
  await page.getByRole('button',{name:'Open worksheet'}).click()
  await expect(page.getByRole('columnheader',{name:'Entered rate'})).toBeVisible()
  await page.getByText('Profiling rules and reference sources',{exact:true}).click()
  await page.getByLabel('Reference · sheet_1').check()
  await page.getByLabel('Profiling configuration JSON').fill(JSON.stringify({rules:[{kind:'accuracy',column:'Entered rate',
    reference:'sheet_1',reference_column:'Rate', reference_key:'Asset key',key_column:'Asset key'}]}))
  await page.getByRole('button',{name:'Start Data Analysis'}).click()
  await expect(page.getByRole('heading',{name:'Findings',exact:true})).toBeVisible()
  const id = await selected(page,'Active dataset')
  const profile = await api(page,'/datasets/' + id + '/profile?limit=100')
  const issue = profile.issues.find((item:{category:string}) => item.category === 'rule_accuracy')
  expect(issue).toBeTruthy()
  await nav(page,'AI Recommendations')
  await page.getByText('Configure cleaning strategies',{exact:true}).click()
  await page.getByLabel('Reviewed recipe JSON array').fill(JSON.stringify([{id:'approved-rate',issue_id:issue.id,
    tool:'reconcile_business_values',columns:['c2'],parameters:{basis:'Reference rates are authoritative',
      method:'reference',reference:'sheet_1',reference_key:'Asset key',reference_value:'Rate',lookup_column:'c1'}}]))
  await page.getByRole('button',{name:'Generate Recommendations'}).click()
  await expect(page.getByRole('heading',{name:'Finding-to-tool coverage'})).toBeVisible()
  const result = await executePlan(page)
  await nav(page,'Reports and Downloads')
  const artifact = page.waitForEvent('download')
  await expect(page.getByRole('button',{name:'Cleaned Excel — Preserve Original Layout'})).toHaveCSS('background-color','rgb(17, 94, 89)')
  await page.getByRole('button',{name:'Cleaned Excel — Preserve Original Layout'}).click()
  const layout = await artifact
  await layout.saveAs(resolve(output,'cleaned-layout.xlsx'))
  expect(layout.suggestedFilename()).toBe('dataclean-xlsx-layout.xlsx')
  expect(digest(readFileSync(resolve('../data/stage73-browser/datasets',result.dataset,'source.xlsx')))).toBe(digest(bytes))
  await nav(page,'Cleaning Workspace')
  await page.getByLabel('Confirm restoration of the live working snapshot').check()
  await expect(page.getByRole('button',{name:'Restore working snapshot'})).toHaveCSS('background-color','rgb(137, 85, 35)')
  await page.getByRole('button',{name:'Restore working snapshot'}).click()
  await expect.poll(async () => (await api(page,'/runs/' + result.run)).state).toBe('rolled_back')
  await nav(page,'Reports and Downloads')
  await expect(page.getByRole('button',{name:'Cleaned CSV',exact:true})).toBeDisabled()
})

test('large paginated previews and dataset-scoped run selection', async ({page}) => {
  await page.goto('/#/datasets')
  const metrics = []
  const original = await selected(page,'Active dataset')
  for (const rows of [10000,50000]) {
    const bytes = Buffer.from('item,warehouse,quantity\n' + Array.from({length:rows},(_,index) =>
      `stock-${index},Zone-${index % 6},${index % 131}`).join('\n') + '\n')
    await importSource(page,rows + '-' + fileName(),bytes)
    const id = await selected(page,'Active dataset')
    expect(id).not.toBe(original)
    const start = performance.now()
    const preview = await api(page,`/datasets/${id}/preview?offset=${rows - 25}&limit=25`)
    metrics.push({rows,elapsed_ms:performance.now() - start,preview_response_bytes:Buffer.byteLength(JSON.stringify(preview))})
    expect(preview.total).toBe(rows)
    expect(preview.rows).toHaveLength(25)
    expect(preview.rows[24].id).toMatch(new RegExp(':r' + (rows + 1) + '$'))
    await nav(page,'Cleaning Workspace')
    await expect(page.getByRole('combobox',{name:'Cleaning run'})).toHaveValue('')
    await nav(page,'Dataset Manager')
  }
  writeFileSync(resolve(output,'large-preview-metrics.json'),JSON.stringify(metrics,null,2))
})

test('create, approve and revoke scoped reusable memory', async ({page}) => {
  await page.goto('/#/datasets')
  const lines = Array.from({length:12},(_,index) => `test-${index},${index === 1 ? 'active' : index % 2 ? 'Pending' : 'Active'},${index}`)
  await importSource(page,'memory-' + fileName(),Buffer.from('item,status,units\n' + lines.join('\n') + '\n'))
  await page.getByText('Profiling rules and reference sources',{exact:true}).click()
  await page.getByLabel('Profiling configuration JSON').fill(JSON.stringify({semantic_overrides:{status:'category'}}))
  await page.getByRole('button',{name:'Start Data Analysis'}).click()
  await expect(page.getByRole('heading',{name:'Findings',exact:true})).toBeVisible()
  await nav(page,'Agent Memory')
  await page.getByText('Draft a scoped category mapping',{exact:true}).click()
  await page.getByLabel('Existing category code').fill('active')
  await page.getByLabel('Approved category code').fill('Active')
  const draft = page.waitForResponse(response => response.url().endsWith('/rules') && response.request().method() === 'POST')
  await page.getByRole('button',{name:'Save category rule draft'}).click()
  const result = await draft
  expect(result.status()).toBe(201)
  const rule = await result.json()
  await page.getByRole('button',{name:rule.rule_id,exact:true}).click()
  const decision = page.getByRole('combobox',{name:'Rule decision',exact:true})
  await decision.selectOption('approved')
  const apply = page.getByRole('button',{name:'Apply rule decision'})
  await expect(apply).toBeDisabled()
  await page.getByLabel('Confirm separate reusable-rule decision').check()
  await apply.click()
  await expect.poll(async () => (await api(page,'/rules')).find((item:{rule_id:string}) => item.rule_id === rule.rule_id)?.state).toBe('approved')
  await expect(decision.getByRole('option',{name:'deactivated',exact:true})).toHaveCount(1)
  await decision.selectOption('revoked')
  await page.getByLabel('Confirm separate reusable-rule decision').check()
  await expect(apply).toHaveCSS('background-color','rgb(150, 62, 67)')
  await apply.click()
  await expect.poll(async () => (await api(page,'/rules')).find((item:{rule_id:string}) => item.rule_id === rule.rule_id)?.state).toBe('revoked')
})

test('a second cleaning pass uses the latest working revision and a new approval', async ({page}) => {
  await page.goto('/#/datasets')
  const repeated = Array.from({length:260},(_,index) => `A${index},Depot\nA${index},Depot\n`).join('')
  await importSource(page,'iterative-' + fileName(),Buffer.from('asset,location\n' + repeated + 'A9999,Remote\n'))
  await page.getByRole('button',{name:'Start Data Analysis'}).click()
  await expect(page.getByRole('heading',{name:'Findings',exact:true})).toBeVisible()
  await nav(page,'AI Recommendations')
  await page.getByRole('button',{name:'Generate Recommendations'}).click()
  await expect(page.getByRole('heading',{name:'Finding-to-tool coverage'})).toBeVisible()
  const first = await executePlan(page)
  await page.getByRole('link',{name:'Generate Next Cleaning Plan'}).click()
  await page.getByRole('button',{name:'Generate Next Cleaning Plan'}).click()
  await expect(page.getByRole('combobox',{name:'Cleaning run'})).not.toHaveValue(first.run)
  await expect(page.getByRole('heading',{name:'Finding-to-tool coverage'})).toBeVisible()
  const second = await executePlan(page)
  expect(second.dataset).toBe(first.dataset)
  expect(second.run).not.toBe(first.run)
  const run = await api(page,'/runs/' + second.run)
  expect(run.parent_run_id).toBe(first.run)
  const validation = await api(page,'/runs/' + second.run + '/validation')
  expect(validation.execution[0].removed_rows).toBe(10)
})

test('launcher reuse and recovery after a local service restart', async ({page}) => {
  test.skip(Boolean(process.env.DATACLEAN_BROWSER_URL), 'Restart targets the dedicated test launcher ports only.')
  await page.goto('/#/datasets')
  const name = 'restart-' + fileName()
  await importSource(page,name,Buffer.from('id,location\nAA,Depot\nBB,Remote\n'))
  const id = await selected(page,'Active dataset')
  const managed = resolve('../data/stage73-browser/local-services.json')
  const session = () => JSON.parse(readFileSync(managed,'utf8').replace(/^\uFEFF/,''))
  const launch = (...flags:string[]) => execFileSync('powershell.exe',[
    '-NoProfile','-ExecutionPolicy','Bypass','-File',resolve('../Start-DataClean.ps1'),
    '-NoBrowser','-DataDirectory','data/stage73-browser','-Workspace','stage73',
    '-ApiPort','18730','-FrontendPort','18731',...flags,
  ],{cwd:resolve('..'),stdio:'ignore',timeout:30000})
  const current = session()
  launch()
  expect(session().api.pid).toBe(current.api.pid)
  expect(session().frontend.pid).toBe(current.frontend.pid)
  try {
    launch('-Stop')
    await page.getByRole('button',{name:'Refresh backend status'}).click()
    await expect(page.getByText('Disconnected',{exact:true})).toBeVisible()
  } finally {
    launch()
  }
  await page.getByRole('button',{name:'Refresh backend status'}).click()
  await expect(page.getByText('Local backend',{exact:true})).toBeVisible()
  expect(await selected(page,'Active dataset')).toBe(id)
  expect((await api(page,'/datasets/' + id)).name).toBe(name)
})

test('low-risk preview requires plan confirmation and keeps cell values masked', async ({page}) => {
  const source = resolve(output,'low-risk-fixture.xlsx')
  execFileSync(resolve('../.venv/Scripts/python.exe'),[resolve('e2e/fixtures.py'),source,'--low-risk'])
  await page.goto('/#/datasets')
  await importSource(page,'low-risk-' + Date.now() + '.xlsx',readFileSync(source))
  await page.getByRole('button',{name:'Start Data Analysis'}).click()
  await expect(page.getByRole('heading',{name:'Findings',exact:true})).toBeVisible()
  await nav(page,'AI Recommendations')
  await page.getByRole('button',{name:'Generate Recommendations'}).click()
  await expect(page.getByRole('heading',{name:'Finding-to-tool coverage'})).toBeVisible()
  await nav(page,'Cleaning Workspace')
  const id = await selected(page,'Cleaning run')
  expect((await api(page,'/runs/' + id)).state).toBe('preview_ready')
  await expect(page.getByText('Policy classifies this operation as low risk.',{exact:false})).toBeVisible()
  await expect(page.getByText('Synthetic part 1',{exact:false})).toHaveCount(0)
  await expect(page.getByRole('button',{name:'Approve operation'})).toBeDisabled()
  const execute = page.getByRole('button',{name:'Execute Cleaning'})
  await expect(execute).toBeDisabled()
  await page.getByLabel('Execute this exact reviewed plan on a working copy').check()
  await execute.click()
  await expect.poll(async () => (await api(page,'/runs/' + id)).state).toBe('completed')
  const validation = await api(page,'/runs/' + id + '/validation')
  expect(validation.execution[0].changed_cells).toBe(1)
})
