import { mkdtempSync } from 'node:fs'
import { resolve } from 'node:path'
import { test, expect } from './runtime'
import type { Page } from './runtime'

async function prepare(page: Page, origin = 'https://127.0.0.1:9743') {
  await page.goto(`${origin}/auth`)
  await page.getByRole('link', { name: /Sign in|Start local rehearsal/, exact: true }).click()
  await expect(page.getByRole('heading', { name: 'You are signed in' })).toBeVisible()
  await page.getByRole('link', { name: 'Open operational analysis', exact: true }).click()
  await expect(page.getByText('Your session is active', { exact: true })).toBeVisible()
}
async function compare(page: Page) {
  const response = page.waitForResponse((value) => value.url().includes('/api/analytics/service-metrics?'))
  await page.getByRole('button', { name: 'Compare periods', exact: true }).click()
  const actual = await response
  expect(actual.status()).toBe(200)
  await expect(page.getByRole('heading', { name: 'Comparison ready', exact: true })).toBeFocused()
  return actual.json()
}

test('actual analyst aggregates, permitted guidance, keyboard navigation and mobile reflow', async ({ page }) => {
  await prepare(page)
  const result = await compare(page)
  expect([result.baseline.delayed_orders, result.baseline.eligible_orders, result.current.delayed_orders, result.current.eligible_orders]).toEqual([111, 114, 194, 206])
  expect(result.change_percentage_points).toBe('-3.193664')
  expect(result.scope).toBe('organization_aggregate')
  expect(result.guidance.evidence.map((item: {document_id: string}) => item.document_id)).toEqual(['syn-policy-a-05', 'syn-policy-a-06'])
  await expect(page.getByText('-3.193664 percentage points', { exact: true })).toBeVisible()
  expect(await page.evaluate(async () => (await fetch('/api/orders/syn-order-000553')).status)).toBe(403)
  await page.getByRole('link', { name: 'Read guidance passage 1', exact: true }).focus()
  await page.keyboard.press('Enter')
  await expect(page.locator('#analytics-passage-1')).toBeFocused()
  const folder = mkdtempSync(resolve('../qa/n17-browser-evidence-'))
  await page.screenshot({ path: resolve(folder, 'analyst-desktop.png'), fullPage: true })
  await page.setViewportSize({ width: 320, height: 780 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1)).toBe(true)
  await page.screenshot({ path: resolve(folder, 'analyst-mobile.png'), fullPage: true })
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0])
  console.log(`Sanitized N17 screenshots: ${folder}`)
})

test('edited periods clear the old result and invalid overlap never sends a metric request', async ({ page }) => {
  await prepare(page)
  await compare(page)
  let requests = 0
  page.on('request', (request) => { if (request.url().includes('/api/analytics/service-metrics?')) requests += 1 })
  await page.getByLabel('Current start', { exact: true }).fill('2026-09-07')
  await page.getByLabel('Current end (exclusive)', { exact: true }).fill('2026-09-14')
  await expect(page.getByRole('heading', { name: 'Comparison ready', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Compare periods', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Check the comparison periods', exact: true })).toBeVisible()
  expect(requests).toBe(0)
})

test('empty historical cohort is unknown and cannot imply improvement', async ({ page }) => {
  await prepare(page, 'https://127.0.0.1:9744')
  await page.getByLabel('Baseline end (exclusive)', { exact: true }).fill('2026-09-02')
  await page.getByLabel('Current start', { exact: true }).fill('2026-09-02')
  await page.getByLabel('Current end (exclusive)', { exact: true }).fill('2026-09-03')
  const result = await compare(page)
  expect(result.baseline.eligible_orders).toBe(0)
  expect(result.baseline.delay_rate).toBeNull()
  expect(result.change_percentage_points).toBeNull()
  await expect(page.getByText('Difference unavailable', { exact: true })).toBeVisible()
  await expect(page.getByText('No eligible orders. The rate is unknown, not zero percent.', { exact: true }).first()).toBeVisible()
})

test('service account receives only own-order aggregates with small-cohort warning', async ({ page }) => {
  await prepare(page, 'https://127.0.0.1:9744')
  const result = await compare(page)
  expect(result.scope).toBe('own_orders')
  expect([result.baseline.eligible_orders, result.current.eligible_orders]).toEqual([6, 9])
  expect(result.comparison_status).toBe('small_cohort')
  await expect(page.getByText('Small cohort: fewer than 20 eligible orders. Treat this rate cautiously.', { exact: true }).first()).toBeVisible()
})

test('server rejects forged SQL and scope, then clears analytical data after signout', async ({ page }) => {
  await prepare(page)
  await compare(page)
  const status = await page.evaluate(async () => {
    const base = 'metric=delayed_order_rate&region=SG&group_by=day&baseline_start=2026-09-01&baseline_end=2026-09-08&current_start=2026-09-08&current_end=2026-09-15'
    const forged = await fetch(`/api/analytics/service-metrics?${base}&org_id=syn-org-b`)
    const sql = await fetch(`/api/analytics/service-metrics?${base.replace('delayed_order_rate', 'SELECT%20*%20FROM%20orders')}`)
    const me = await (await fetch('/api/me')).json()
    const logout = await fetch('/api/auth/logout', { method: 'POST', headers: { 'X-CSRF-Token': me.csrf_token } })
    return [forged.status, sql.status, logout.status]
  })
  expect(status).toEqual([422, 422, 200])
  await page.getByRole('button', { name: 'Check session', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Sign in to continue', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Comparison ready', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Compare periods', exact: true })).toHaveCount(0)
})
