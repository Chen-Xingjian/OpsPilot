import { createHash } from 'node:crypto'
import { test, expect } from './runtime'
import type { Page, Route } from './runtime'

const endpoint = '**/api/orders/*/evidence?*'
const question = 'delivery delay promised_at follow-up hours'

async function ready(page: Page) {
  await page.goto('/api/auth/login')
  await expect(page.getByRole('heading', { name: 'You are signed in' })).toBeVisible()
  await page.goto('/workbench')
  await expect(page.getByText('Your session is active', { exact: true })).toBeVisible()
  await page.getByRole('textbox', { name: 'Order ID', exact: true }).fill('syn-order-000101')
  await page.getByRole('textbox', { name: 'Policy question', exact: true }).fill(question)
}

async function realBody(route: Route) {
  const response = await route.fetch()
  expect(response.status()).toBe(200)
  return response.json()
}

test.describe('Real Chromium rendering with explicitly intercepted API fault responses', () => {
  test('shows unconfigured access without a business query or invented session', async ({ page }) => {
    await page.route('**/api/auth/status', (route) => route.fulfill({ json: { mode: 'unconfigured' } }))
    await page.goto('/workbench')
    await expect(page.getByRole('heading', { name: 'Sign-in is not configured' })).toBeVisible()
    await expect(page.getByRole('textbox', { name: 'Order ID', exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Check session' })).toBeVisible()
  })

  test('announces session loading and recovers from a safe session error', async ({ page }) => {
    let held: Route | undefined
    await page.route('**/api/auth/status', (route) => { held = route })
    await page.goto('/workbench')
    await expect(page.getByRole('heading', { name: 'Checking your session' })).toBeVisible()
    await expect.poll(() => Boolean(held)).toBe(true)
    await held!.fulfill({ status: 503, json: { message: 'postgres://private-host/internal-detail' } })
    await expect(page.getByRole('heading', { name: 'Session unavailable' })).toBeVisible()
    await expect(page.locator('body')).not.toContainText('private-host')
    await page.unroute('**/api/auth/status')
    await page.getByRole('button', { name: 'Check session' }).click()
    await expect(page.getByRole('heading', { name: 'Sign in to continue' })).toBeVisible()
  })

  test('keeps a valid order but states that empty policy evidence is unknown', async ({ page }) => {
    await ready(page)
    await page.route(endpoint, async (route) => {
      const body = await realBody(route)
      body.passages = []
      await route.fulfill({ json: body })
    })
    await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Order evidence ready', exact: true })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'No policy passages found' })).toBeVisible()
    await expect(page.getByRole('link', { name: 'Read passage 1', exact: true })).toHaveCount(0)
  })

  test('renders HTML, Markdown and dangerous links only as inert source text', async ({ page }) => {
    await ready(page)
    const hostile = '<img src=x onerror="window.unsafeExecuted=true"><script>window.unsafeExecuted=true</script> [Open](javascript:alert(1)) [External](https://example.invalid/collect)'
    await page.route(endpoint, async (route) => {
      const body = await realBody(route)
      body.passages = [body.passages[0]]
      body.passages[0].title = '<svg onload="window.unsafeExecuted=true">'
      body.passages[0].content = hostile
      body.passages[0].content_sha256 = createHash('sha256').update(hostile).digest('hex')
      await route.fulfill({ json: body })
    })
    const external: string[] = []
    page.on('request', (request) => {
      if (new URL(request.url()).hostname === 'example.invalid') external.push(request.url())
    })
    await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
    const passage = page.locator('#policy-passage-1')
    await expect(passage).toContainText(hostile)
    await expect(passage.locator('img, script, svg, a[href^="javascript:"], a[href^="https:"]')).toHaveCount(0)
    expect(await page.evaluate(() => 'unsafeExecuted' in window)).toBe(false)
    expect(external).toEqual([])
  })

  test('suppresses duplicate browser clicks, announces loading and returns focus on cancel', async ({ page }) => {
    await ready(page)
    let requests = 0
    await page.route(endpoint, () => { requests += 1 })
    await page.getByRole('button', { name: 'Find evidence', exact: true }).click({ clickCount: 2 })
    await expect(page.getByRole('button', { name: 'Finding evidence…', exact: true })).toBeDisabled()
    await expect.poll(() => requests).toBe(1)
    await page.getByRole('textbox', { name: 'Order ID', exact: true }).press('Enter')
    expect(requests).toBe(1)
    const cancel = page.getByRole('button', { name: 'Cancel request', exact: true })
    await cancel.focus()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('heading', { name: 'Request cancelled', exact: true })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Request cancelled', exact: true })).toBeFocused()
    await expect(page.getByRole('link', { name: 'Read passage 1', exact: true })).toHaveCount(0)
    await page.unroute(endpoint)
    await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Order evidence ready', exact: true })).toBeVisible()
  })

  test('times out a stalled request and permits a deliberate retry', async ({ page }) => {
    // Exercise the actual 30-second application deadline, with time for setup, rendering and retry.
    test.setTimeout(45_000)
    await ready(page)
    await page.route(endpoint, () => undefined)
    await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Request timed out', exact: true })).toBeVisible({ timeout: 35_000 })
    await expect(page.getByRole('link', { name: 'Read passage 1', exact: true })).toHaveCount(0)
    await page.unroute(endpoint)
    await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Order evidence ready', exact: true })).toBeVisible()
  })

  test('hides backend-sensitive failure bodies and recovers on retry', async ({ page }) => {
    await ready(page)
    await page.route(endpoint, (route) => route.fulfill({ status: 503, json: { message: 'SQL SELECT secrets FROM private_schema; postgres://private-host' } }))
    await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
    await expect(page.getByRole('alert')).toBeVisible()
    await expect(page.locator('body')).not.toContainText('private_schema')
    await expect(page.locator('body')).not.toContainText('private-host')
    await page.unroute(endpoint)
    await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Order evidence ready', exact: true })).toBeVisible()
  })

  test('rejects mismatched order evidence instead of displaying a partial result', async ({ page }) => {
    await ready(page)
    await page.route(endpoint, async (route) => {
      const body = await realBody(route)
      body.order.id = 'syn-order-000002'
      await route.fulfill({ json: body })
    })
    await page.getByRole('button', { name: 'Find evidence', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Response could not be verified', exact: true })).toBeVisible()
    await expect(page.getByRole('link', { name: 'Read passage 1', exact: true })).toHaveCount(0)
  })
})
