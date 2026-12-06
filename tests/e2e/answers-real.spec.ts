import { createHash } from 'node:crypto'
import { mkdtempSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { test, expect } from './runtime'
import type { Page } from './runtime'

const origin = 'https://127.0.0.1:9543'
const question = 'Why is my delivery delayed?'
async function signIn(page: Page, base = origin) {
  await page.goto(`${base}/auth`)
  await page.getByRole('link', { name: /Sign in|Start local rehearsal/, exact: true }).click()
  await expect(page.getByRole('heading', { name: 'You are signed in' })).toBeVisible()
  await page.goto(`${base}/workbench`)
  await expect(page.getByText('Your session is active', { exact: true })).toBeVisible()
}
async function explain(page: Page, id = 'syn-order-000101', query = question) {
  await page.getByRole('textbox', { name: 'Order ID', exact: true }).fill(id)
  await page.getByRole('textbox', { name: 'Policy question', exact: true }).fill(query)
  const response = page.waitForResponse((item) => item.url().includes(`/api/orders/${id}/answer`))
  await page.getByRole('button', { name: 'Explain delivery status', exact: true }).click()
  return response
}

test('real authorized finding, citation provenance, keyboard focus and reflow', async ({ page }) => {
  await signIn(page)
  const response = await explain(page)
  expect(response.status()).toBe(200)
  const body = await response.json()
  expect(body.finding.code).toBe('follow_up_available')
  expect(body.finding.threshold_seconds).toBe(43200)
  expect(body.model_draft.status).toBe('not_requested')
  expect(body.effects_performed).toBe(false)
  expect(body.evidence.map((item: { document_id: string; version: number; citation_location: string }) => [item.document_id, item.version, item.citation_location])).toEqual([['syn-policy-a-01', 2, 'P01'], ['syn-policy-a-01', 2, 'P02']])
  const source = readFileSync(resolve('../data/processed/n05/policies/syn-policy-a-01-v2.md'))
  expect(body.evidence[0].source_sha256).toBe(`sha256:${createHash('sha256').update(source).digest('hex')}`)
  expect(body.evidence[0].content).toBe(source.toString('utf8').split(/\r?\n/).slice(8, 11).join('\n'))
  await expect(page.getByRole('heading', { name: 'Delivery explanation ready', exact: true })).toBeFocused()
  await expect(page.getByRole('heading', { name: 'Follow-up can be proposed', exact: true })).toBeVisible()
  const citation = page.getByRole('navigation', { name: 'Rule finding citations' }).getByRole('link').first()
  await citation.focus()
  await page.keyboard.press('Enter')
  await expect(page.locator('#answer-passage-1')).toBeFocused()
  await expect(page.locator('#answer-passage-1')).toContainText('Version 2 · P01')
  const folder = mkdtempSync(resolve('../qa/n14-browser-evidence-'))
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path: resolve(folder, 'answer-desktop.png'), fullPage: true })
  await page.setViewportSize({ width: 320, height: 780 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1)).toBe(true)
  await page.screenshot({ path: resolve(folder, 'answer-mobile.png'), fullPage: true })
  console.log(`Sanitized N14 screenshots: ${folder}`)
})

test('requested draft stays honestly unconfigured and old evidence remains available', async ({ page }) => {
  await signIn(page)
  await page.getByRole('checkbox', { name: 'Include model-assisted draft' }).check()
  const response = await explain(page)
  expect((await response.json()).model_draft.status).toBe('not_configured')
  await expect(page.getByRole('heading', { name: 'Model draft is not configured', exact: true })).toBeVisible()
  const oldResponse = page.waitForResponse((item) => item.url().includes('/api/orders/syn-order-000101/evidence'))
  await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
  expect((await (await oldResponse).json()).generation_status).toBe('not_run')
  await expect(page.getByRole('heading', { name: 'Order evidence ready', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Delivery explanation ready', exact: true })).toHaveCount(0)
})

test('unsupported question gives an explicit gap without a model or action', async ({ page }) => {
  await signIn(page)
  await page.getByRole('checkbox', { name: 'Include model-assisted draft' }).check()
  const response = await explain(page, 'syn-order-000101', 'Refund this payment now')
  const body = await response.json()
  expect(body.finding.code).toBe('insufficient_evidence')
  expect(body.evidence).toEqual([])
  expect(body.model_draft.status).toBe('skipped')
  await expect(page.getByRole('heading', { name: 'More evidence is needed' })).toBeVisible()
  await expect(page.getByText('No ticket was created, no refund was issued and no customer action was performed.', { exact: true })).toBeVisible()
})

test('real backend denies foreign orders and analyst capability', async ({ page }) => {
  await signIn(page)
  expect((await explain(page, 'syn-order-000002')).status()).toBe(404)
  await expect(page.getByRole('heading', { name: 'Order unavailable', exact: true })).toBeVisible()
  await signIn(page, 'https://127.0.0.1:9544')
  expect((await explain(page, 'syn-order-000553')).status()).toBe(403)
  await expect(page.getByRole('heading', { name: 'Access not permitted', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Server template', exact: true })).toHaveCount(0)
})

test('invalid CSRF and client clock cannot produce an answer; lost session clears it', async ({ page, context }) => {
  await signIn(page)
  await explain(page)
  const rejected = await page.evaluate(async () => {
    const me = await (await fetch('/api/me')).json()
    const invalidCsrf = await fetch('/api/orders/syn-order-000101/answer?q=delivery', { method: 'POST', headers: { 'X-CSRF-Token': '0'.repeat(64) } })
    const clientTime = await fetch('/api/orders/syn-order-000101/answer?q=delivery&as_of=2020-01-01', { method: 'POST', headers: { 'X-CSRF-Token': me.csrf_token } })
    return [invalidCsrf.status, clientTime.status]
  })
  expect(rejected).toEqual([403, 422])
  await context.clearCookies()
  await page.getByRole('button', { name: 'Check session', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Sign in to continue', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Server template', exact: true })).toHaveCount(0)
})
