import { mkdtempSync } from 'node:fs'
import { resolve } from 'node:path'
import { test, expect } from './runtime'
import type { Page } from './runtime'

async function prepare(page: Page) {
  await page.goto('/auth')
  await page.getByRole('link', { name: /Sign in|Start local rehearsal/, exact: true }).click()
  await expect(page.getByRole('heading', { name: 'You are signed in' })).toBeVisible()
  await page.goto('/workbench')
  await expect(page.getByText('Your session is active', { exact: true })).toBeVisible()
  await page.getByRole('textbox', { name: 'Order ID', exact: true }).fill('syn-order-000101')
  await page.getByRole('textbox', { name: 'Policy question', exact: true }).fill('Why is my delivery delayed?')
  await page.getByRole('button', { name: 'Prepare simulated follow-up', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Prepare the simulated ticket draft', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Preview exact ticket', exact: true })).toBeEnabled()
  return page.getByRole('textbox', { name: 'Saved run ID', exact: true }).inputValue()
}
async function preview(page: Page, summary = 'Review this synthetic delayed delivery.') {
  await page.getByRole('textbox', { name: 'Ticket summary', exact: true }).fill(summary)
  const response = page.waitForResponse((value) => value.url().includes('/draft?'))
  await page.getByRole('button', { name: 'Preview exact ticket', exact: true }).click()
  const result = await response
  expect(result.status()).toBe(200)
  await expect(page.getByRole('heading', { name: 'Review the exact simulated ticket', exact: true })).toBeFocused()
  return result.json()
}
async function outcome(page: Page, runId: string) {
  return page.evaluate(async (id) => (await fetch(`/api/agent/runs/${id}/action`)).json(), runId)
}

test('explicit keyboard confirmation commits a persisted ticket and survives page reload', async ({ page }) => {
  const runId = await prepare(page)
  const proposal = await preview(page)
  expect(proposal.payload.order_id).toBe('syn-order-000101')
  expect(proposal.evidence.citation_ids).toEqual(['policy:syn-policy-a-01:2:P01', 'policy:syn-policy-a-01:2:P02'])
  expect((await outcome(page, runId)).ticket_id).toBeNull()
  const folder = mkdtempSync(resolve('../qa/n16-browser-evidence-'))
  await page.screenshot({ path: resolve(folder, 'proposal-desktop.png'), fullPage: true })
  await page.setViewportSize({ width: 320, height: 780 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1)).toBe(true)
  await page.screenshot({ path: resolve(folder, 'proposal-mobile.png'), fullPage: true })
  const confirm = page.getByRole('button', { name: 'Confirm simulated ticket', exact: true })
  await confirm.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'Simulated ticket committed', exact: true })).toBeVisible()
  const saved = await outcome(page, runId)
  expect(saved.status).toBe('committed')
  expect(saved.ticket_id).toMatch(/^ticket-[a-f0-9]{32}$/)
  await expect(page.locator('.ticket-committed')).toContainText(saved.ticket_id)
  await page.screenshot({ path: resolve(folder, 'committed-mobile.png'), fullPage: true })
  await page.reload()
  await expect(page.getByText('Your session is active', { exact: true })).toBeVisible()
  await page.getByRole('textbox', { name: 'Saved run ID', exact: true }).fill(runId)
  await page.getByRole('button', { name: 'Check saved outcome', exact: true }).click()
  await expect(page.locator('.ticket-committed')).toContainText(saved.ticket_id)
  expect(await page.evaluate(() => [localStorage.length, sessionStorage.length])).toEqual([0, 0])
  console.log(`Sanitized N16 screenshots: ${folder}`)
})

test('edited draft needs fresh approval and the server rejects the superseded grant', async ({ page }) => {
  const runId = await prepare(page)
  const old = await preview(page)
  await page.getByRole('textbox', { name: 'Ticket summary', exact: true }).fill('A changed synthetic follow-up summary.')
  await expect(page.getByRole('button', { name: 'Confirm simulated ticket', exact: true })).toHaveCount(0)
  await preview(page, 'A changed synthetic follow-up summary.')
  const rejected = await page.evaluate(async (draft) => {
    const me = await (await fetch('/api/me')).json()
    const query = new URLSearchParams({ draft_id: draft.draft_id, payload_hash: draft.payload_hash })
    return (await fetch(`/api/agent/runs/${draft.run_id}/confirm?${query}`, { method: 'POST', headers: { 'X-CSRF-Token': me.csrf_token, 'X-Confirmation-Token': draft.confirmation_token, 'X-Idempotency-Key': 'browser-stale-draft' } })).status
  }, old)
  expect(rejected).toBe(409)
  expect((await outcome(page, runId)).ticket_id).toBeNull()
  await page.getByRole('button', { name: 'Confirm simulated ticket', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Simulated ticket committed', exact: true })).toBeVisible()
})

test('lost confirmation response is recovered from stored outcome without resubmission', async ({ page }) => {
  const runId = await prepare(page)
  await preview(page)
  let submissions = 0
  await page.route('**/api/agent/runs/*/confirm?*', async (route) => {
    submissions += 1
    const response = await route.fetch()
    expect(response.status()).toBe(202)
    await route.abort('connectionfailed')
  })
  await page.getByRole('button', { name: 'Confirm simulated ticket', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('server outcome is unknown')
  await page.getByRole('button', { name: 'Check saved outcome', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Simulated ticket committed', exact: true })).toBeVisible()
  expect(submissions).toBe(1)
  expect((await outcome(page, runId)).status).toBe('committed')
})

test('a preview and cancelled run create no committed outcome', async ({ page }) => {
  const runId = await prepare(page)
  await preview(page)
  expect((await outcome(page, runId)).status).toBe('proposal')
  await page.getByRole('button', { name: 'Cancel this run', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Run cancelled', exact: true })).toBeVisible()
  const value = await outcome(page, runId)
  expect(value.status).toBe('cancelled')
  expect(value.ticket_id).toBeNull()
})
