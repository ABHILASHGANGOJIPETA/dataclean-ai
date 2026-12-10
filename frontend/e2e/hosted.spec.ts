import { expect, test } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const origin = process.env.DATACLEAN_HOSTED_BROWSER_URL
test.skip(!origin, 'Run with a local hosted-mode frontend and API')
test.use({ baseURL: origin })
const marker = { 'X-DataClean-Client': 'workspace' }
const pages = ['Overview', 'Dataset Manager', 'Data Quality Analysis', 'AI Recommendations', 'Cleaning Workspace',
  'Explainable AI', 'Agent Memory', 'Reports and Downloads']

test('hosted worksheets, approval, exports and two independent browser sessions', async ({ page, browser }) => {
  const output = resolve('../data/stage9-hosted-browser')
  mkdirSync(output, { recursive: true })
  const nav = (title: string) => page.getByRole('navigation', { name: 'Workspace' }).getByRole('link', { name: title, exact: true }).click()
  const navigation = await page.goto('/')
  expect(navigation?.headers()['content-security-policy']).toContain("connect-src 'self'")
  await expect(page.getByText('Public data cleaning demo', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Start a temporary session' }).click()
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible()
  await expect(page.locator('.sidebar')).toHaveCSS('background-color', 'rgb(4, 54, 59)')
  await nav('Dataset Manager')
  const limits = await (await page.request.get('/api/upload-limits', { headers: marker })).json()
  await expect(page.getByText(new RegExp(`Up to ${limits.row_limit.toLocaleString()} data rows, ${limits.column_limit} columns`))).toBeVisible()
  await expect(page.getByText(new RegExp(`XLSX can have ${limits.worksheet_limit} worksheets`))).toBeVisible()
  const fixture = resolve(output, 'sample.xlsx')
  execFileSync(resolve('../.venv/Scripts/python.exe'), [resolve('e2e/fixtures.py'), fixture])
  await page.getByLabel('Source file').setInputFiles(fixture)
  await page.getByRole('button', { name: 'Upload file' }).click()
  await expect(page.getByLabel('Active dataset').locator('option:checked')).toContainText('sample.xlsx')
  await page.getByLabel('Cleaning worksheet').selectOption({ label: 'Assets' })
  await page.getByRole('button', { name: 'Open worksheet' }).click()
  await expect(page.getByRole('columnheader', { name: 'Entered rate' })).toBeVisible()
  const dataset = await page.getByLabel('Active dataset').inputValue()
  await page.getByText('Profiling rules and reference sources', { exact: true }).click()
  await page.getByLabel('Reference · sheet_1').check()
  await page.getByLabel('Profiling configuration JSON').fill(JSON.stringify({ rules: [{
    kind: 'accuracy', column: 'Entered rate', reference: 'sheet_1', reference_column: 'Rate',
    reference_key: 'Asset key', key_column: 'Asset key',
  }] }))
  await page.getByRole('button', { name: 'Start Data Analysis' }).click()
  await expect(page.getByRole('heading', { name: 'Findings', exact: true })).toBeVisible()
  const profile = await (await page.request.get('/api/datasets/' + dataset + '/profile?limit=100', { headers: marker })).json()
  const issue = profile.issues.find((item: { category: string }) => item.category === 'rule_accuracy')
  expect(issue).toBeTruthy()
  await nav('AI Recommendations')
  await expect(page.getByText('This demo uses deterministic local rules.')).toBeVisible()
  await page.getByText('Configure cleaning strategies', { exact: true }).click()
  await page.getByLabel('Reviewed recipe JSON array').fill(JSON.stringify([{
    id: 'hosted-rate', issue_id: issue.id, tool: 'reconcile_business_values', columns: ['c2'],
    parameters: { basis: 'Reference rates are authoritative', method: 'reference', reference: 'sheet_1',
      reference_key: 'Asset key', reference_value: 'Rate', lookup_column: 'c1' },
  }]))
  await page.getByRole('button', { name: 'Generate Recommendations' }).click()
  await expect(page.getByRole('heading', { name: 'Finding-to-tool coverage' })).toBeVisible()
  await nav('Cleaning Workspace')
  const run = await page.getByLabel('Cleaning run').inputValue()
  const route = '/api/runs/' + run
  const read = async (suffix = '') => {
    const response = await page.request.get(route + suffix, { headers: marker })
    expect(response.ok(), await response.text()).toBeTruthy()
    return response.json()
  }
  const current = await read()
  const denied = await page.request.post(route + '/execute', {
    headers: { ...marker, Origin: origin! }, data: { revision: current.revision, confirm: true },
  })
  expect(denied.status()).toBe(409)
  const plan = await read('/plan')
  expect(plan.requests.length).toBeGreaterThan(0)
  for (const request of plan.requests) {
    await page.getByRole('button', { name: request.operation_id, exact: true }).click()
    await page.getByRole('button', { name: 'Approve operation', exact: true }).click()
  }
  await page.getByLabel('Execute this exact reviewed plan on a working copy').check()
  await page.getByRole('button', { name: 'Execute Cleaning' }).click()
  await expect.poll(async () => (await read()).state).toBe('completed')
  await nav('Reports and Downloads')
  for (const [name, expected, signature] of [
    ['Download Complete Report', 'dataclean-complete.pdf', '%PDF'],
    [/Preserve Original Layout/, 'dataclean-xlsx-layout.xlsx', 'PK'],
  ] as const) {
    const download = page.waitForEvent('download')
    await page.getByRole('button', { name }).click()
    const artifact = await download
    expect(artifact.suggestedFilename()).toBe(expected)
    await artifact.saveAs(resolve(output, expected))
    expect(readFileSync(resolve(output, expected)).toString('ascii', 0, signature.length)).toBe(signature)
  }
  await page.getByRole('button', { name: /Preview/i }).last().click()
  await expect(page.locator('iframe[src^="blob:"]')).toBeVisible()
  const other = await browser.newContext({ baseURL: origin })
  try {
    const second = await other.newPage()
    await second.goto('/')
    await second.getByRole('button', { name: 'Start a temporary session' }).click()
    await expect(second.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible()
    expect(await (await second.request.get('/api/datasets', { headers: marker })).json()).toEqual([])
    expect((await second.request.get('/api/datasets/' + dataset, { headers: marker })).status()).toBe(404)
    expect((await second.request.get(route + '/downloads/complete-pdf', { headers: marker })).status()).toBe(404)
    await nav('Dataset Manager')
    await page.getByLabel('Source file').setInputFiles({
      name: 'synthetic.csv', mimeType: 'text/csv', buffer: Buffer.from('id,region\n1,East\n2,West\n'),
    })
    await page.getByRole('button', { name: 'Upload file' }).click()
    await expect(page.getByLabel('Active dataset').locator('option:checked')).toContainText('synthetic.csv')
    for (const [index, title] of pages.entries()) {
      await nav(title)
      await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible()
      await page.screenshot({ path: resolve(output, `${index + 1}-light.png`) })
    }
    await page.getByRole('button', { name: 'Use dark theme' }).click()
    await page.setViewportSize({ width: 390, height: 844 })
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
    await page.screenshot({ path: resolve(output, 'reports-mobile-dark.png') })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  } finally {
    await other.close()
  }
})
