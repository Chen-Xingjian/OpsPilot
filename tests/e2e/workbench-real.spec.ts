import { createHash } from 'node:crypto'
import { mkdirSync, mkdtempSync, readFileSync, realpathSync } from 'node:fs'
import { dirname, resolve, sep } from 'node:path'
import { test, expect } from './runtime'
import type { Page } from './runtime'

const question = 'delivery delay promised_at follow-up hours'

async function signIn(page: Page, origin = 'https://127.0.0.1:8443') {
  await page.goto(`${origin}/workbench`)
  await expect(page.getByRole('heading', { name: 'Sign in to continue' })).toBeVisible()
  await page.getByRole('link', { name: 'Open sign-in page', exact: true }).click()
  await page.getByRole('link', { name: /Sign in|Start local rehearsal/, exact: true }).click()
  await expect(page.getByRole('heading', { name: 'You are signed in' })).toBeVisible()
  await page.goto(`${origin}/workbench`)
  await expect(page.getByText('Your session is active', { exact: true })).toBeVisible()
}

async function submit(page: Page, orderId: string) {
  await page.getByRole('textbox', { name: 'Order ID', exact: true }).fill(orderId)
  await page.getByRole('textbox', { name: 'Policy question', exact: true }).fill(question)
  const response = page.waitForResponse((item) => item.url().includes(`/api/orders/${orderId}/evidence`))
  await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
  return response
}

test.describe('Real HTTPS browser, synthetic local identity provider and PostgreSQL', () => {
  test('signs in and follows a keyboard-operated citation to matching original source', async ({ page, context }) => {
    await signIn(page)
    const cookies = await context.cookies()
    const session = cookies.find((cookie) => cookie.name === '__Host-opspilot-session')
    expect(Boolean(session?.secure && session.httpOnly && session.sameSite === 'Lax')).toBe(true)
    expect(await page.evaluate(() => document.cookie.includes('__Host-opspilot-session'))).toBe(false)
    await page.keyboard.press('Tab')
    await expect(page.getByRole('link', { name: 'Skip to content' })).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(page.locator('main')).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(page.getByRole('button', { name: 'Check session', exact: true })).toBeFocused()
    await page.keyboard.press('Tab')
    await expect(page.getByRole('textbox', { name: 'Order ID', exact: true })).toBeFocused()
    await page.keyboard.type('syn-order-000101')
    await page.keyboard.press('Tab')
    await expect(page.getByRole('textbox', { name: 'Policy question', exact: true })).toBeFocused()
    await page.keyboard.type(question)
    await page.keyboard.press('Tab')
    await expect(page.getByRole('button', { name: 'Find evidence', exact: true })).toBeFocused()
    const pending = page.waitForResponse((item) => item.url().includes('/api/orders/syn-order-000101/evidence'))
    await page.keyboard.press('Enter')
    const response = await pending
    expect(response.status()).toBe(200)
    const body = await response.json()
    expect(body.order.id).toBe('syn-order-000101')
    expect(body.identity).toEqual({ user_id: 'syn-actor-a-01', org_id: 'syn-org-a', role: 'service' })
    expect(body.generation_status).toBe('not_run')
    const passage = body.passages[0]
    expect([passage.document_id, passage.version, passage.citation_location]).toEqual(['syn-policy-a-01', 2, 'P01'])
    expect(passage.source_path).toBe('policies/syn-policy-a-01-v2.md')
    const source = readFileSync(resolve('../data/processed/n05/policies/syn-policy-a-01-v2.md'))
    expect(`sha256:${createHash('sha256').update(source).digest('hex')}`).toBe(passage.source_sha256)
    const sourceLines = source.toString('utf8').split(/\r?\n/)
    // The frozen fixture's P01 is independently specified, not located by response fields.
    expect(sourceLines[8]).toBe('## P01')
    expect(sourceLines[12]).toBe('## P02')
    expect([passage.source_start_line, passage.source_end_line]).toEqual([9, 11])
    const original = sourceLines.slice(8, 11).join('\n')
    expect(passage.content).toBe(original)
    await expect(page.getByRole('heading', { name: 'Order evidence ready', exact: true })).toBeVisible()
    const link = page.getByRole('link', { name: 'Read passage 1', exact: true })
    await link.focus()
    await page.keyboard.press('Enter')
    const target = page.locator('#policy-passage-1')
    await expect(target).toBeFocused()
    await expect(target).toContainText('Version 2 · P01')
    await expect(target).toContainText(passage.content)
    await target.getByText('Verification details for passage 1', { exact: true }).click()
    await expect(target).toContainText(passage.source_sha256)
    await expect(target).toContainText(passage.source_path)
  })

  test('derives the policy region from the authorized Malaysia order', async ({ page }) => {
    await signIn(page)
    const response = await submit(page, 'syn-order-000035')
    expect(response.status()).toBe(200)
    const body = await response.json()
    expect(body.order.region).toBe('MY')
    expect(body.passages.length).toBeGreaterThan(0)
    expect(body.passages.every((passage: { region: string }) => passage.region === 'MY')).toBe(true)
    await expect(page.getByRole('heading', { name: 'Order evidence ready', exact: true })).toBeVisible()
  })

  for (const [description, orderId] of [
    ['another owner in the same organization', 'syn-order-000001'],
    ['another organization', 'syn-order-000002'],
    ['an unknown order', 'syn-order-999999'],
  ]) {
    test(`returns the same safe unavailable state for ${description}`, async ({ page }) => {
      await signIn(page)
      const response = await submit(page, orderId!)
      expect(response.status()).toBe(404)
      await expect(page.getByRole('heading', { name: 'Order unavailable', exact: true })).toBeVisible()
      await expect(page.getByRole('link', { name: 'Read passage 1', exact: true })).toHaveCount(0)
    })
  }

  test('the real backend rejects an analyst even for an owned order', async ({ page }) => {
    await signIn(page, 'https://127.0.0.1:8444')
    const response = await submit(page, 'syn-order-000553')
    expect(response.status()).toBe(403)
    await expect(page.getByRole('heading', { name: 'Access not permitted', exact: true })).toBeVisible()
    await expect(page.getByRole('link', { name: 'Read passage 1', exact: true })).toHaveCount(0)
  })

  test('missing cookies cause actual endpoint 401 and clear previously rendered evidence', async ({ page, context }) => {
    await signIn(page)
    await submit(page, 'syn-order-000101')
    await expect(page.getByRole('heading', { name: 'Order evidence ready', exact: true })).toBeVisible()
    await context.clearCookies()
    const denial = await page.evaluate(async () => {
      const response = await fetch('/api/orders/syn-order-000101/evidence?q=delivery')
      return { status: response.status, code: (await response.json()).code }
    })
    expect(denial).toEqual({ status: 401, code: 'UNAUTHENTICATED' })
    await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Sign in to continue' })).toBeVisible()
    await expect(page.getByRole('link', { name: 'Read passage 1', exact: true })).toHaveCount(0)
  })
})

test('selected desktop and 320-pixel reflow checks with sanitized visual evidence', async ({ page }) => {
  const qaRoot = realpathSync(resolve('../qa'))
  const requested = process.env.OPSPILOT_BROWSER_EVIDENCE_DIR
  let evidenceDirectory: string
  if (requested) {
    const destination = resolve(requested)
    const parent = realpathSync(dirname(destination))
    if (!(parent === qaRoot || parent.startsWith(`${qaRoot}${sep}`))) {
      throw new Error('Browser evidence must remain beneath the project QA directory')
    }
    mkdirSync(destination) // Refuse to overwrite any existing evidence directory.
    evidenceDirectory = destination
  } else {
    evidenceDirectory = mkdtempSync(resolve(qaRoot, 'browser-evidence-'))
  }
  await signIn(page)
  await submit(page, 'syn-order-000101')
  await expect(page.getByRole('heading', { name: 'Order evidence ready', exact: true })).toBeVisible()
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path: resolve(evidenceDirectory, 'workbench-desktop.png') })
  await page.locator('#policy-passage-1').screenshot({ path: resolve(evidenceDirectory, 'workbench-citation.png') })
  await page.setViewportSize({ width: 320, height: 780 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1)).toBe(true)
  await expect(page.getByRole('textbox', { name: 'Order ID', exact: true })).toBeVisible()
  await page.evaluate(() => window.scrollTo(0, 0))
  await page.screenshot({ path: resolve(evidenceDirectory, 'workbench-mobile.png') })
  await page.getByRole('link', { name: 'Read passage 1', exact: true }).click()
  await expect(page.locator('#policy-passage-1')).toBeFocused()
  await page.locator('#policy-passage-1').screenshot({ path: resolve(evidenceDirectory, 'workbench-mobile-citation.png') })
})
