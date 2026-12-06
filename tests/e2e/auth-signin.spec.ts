import { test, expect } from './runtime'

test.describe('Account sign-in activation and navigation feedback', () => {
  test('one mouse click completes sign-in with a delayed local response', async ({ page }, testInfo) => {
    let requests = 0
    await page.route('**/api/auth/login', async (route) => {
      requests += 1
      await new Promise((resolve) => setTimeout(resolve, 350))
      await route.continue()
    })
    await page.goto('/auth')
    const signIn = page.getByRole('link', { name: 'Sign in', exact: true })
    await expect(signIn).toBeVisible()
    expect((await signIn.boundingBox())?.height).toBeGreaterThanOrEqual(44)
    await signIn.click()
    await expect(page.getByRole('heading', { name: 'You are signed in', exact: true })).toBeVisible()
    expect(requests).toBe(1)
    await page.screenshot({ path: testInfo.outputPath('signed-in.png') })
  })

  test('a no-navigation response keeps visible feedback, prevents duplicates and allows verified recovery', async ({ page }) => {
    type Snapshot = {
      title: string | null
      opening: boolean
      disabled: boolean
      signInLink: boolean
      retry: { x: number; y: number; width: number; height: number } | null
    }
    const observed: Snapshot[] = []
    let requests = 0
    await page.exposeFunction('recordAccountFeedback', (snapshot: Snapshot) => { observed.push(snapshot) })
    await page.route('**/api/auth/login', async (route) => {
      requests += 1
      await route.fulfill({ status: 204, body: '' })
    })
    await page.goto('/auth')
    const signIn = page.getByRole('link', { name: 'Sign in', exact: true })
    await expect(signIn).toBeVisible()
    const area = await signIn.boundingBox()
    if (!area) throw new Error('Sign-in link has no bounds')
    // Observe rendered DOM without issuing navigation-gated page commands.
    await page.evaluate(() => {
      const emit = () => {
        const link = document.querySelector('a[href="/api/auth/login"]')
        const retry = [...document.querySelectorAll('button')].find((item) => item.textContent === 'Check session')
        const bounds = retry?.getBoundingClientRect()
        const state = {
          title: document.querySelector('#auth-title')?.textContent ?? null,
          opening: document.body.innerText.includes('Opening the sign-in page. Please wait.'),
          disabled: link?.getAttribute('aria-disabled') === 'true',
          signInLink: Boolean(link),
          retry: bounds ? { x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height } : null,
        }
        void (window as unknown as { recordAccountFeedback: (snapshot: typeof state) => Promise<void> }).recordAccountFeedback(state)
      }
      new MutationObserver(emit).observe(document.querySelector('.auth-card')!, {
        childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['aria-disabled'],
      })
      emit()
    })
    await page.mouse.click(area.x + area.width / 2, area.y + area.height / 2)
    await expect.poll(() => observed.some((state) => state.opening && state.disabled)).toBe(true)
    await page.mouse.click(area.x + area.width / 2, area.y + area.height / 2)
    expect(requests).toBe(1)
    await expect.poll(() => observed.some((state) => state.title === 'Sign-in did not open' && !state.signInLink && state.retry !== null), { timeout: 10_000 }).toBe(true)
    expect(observed.some((state) => state.title === 'You are signed in')).toBe(false)
    expect(requests).toBe(1)
    const retry = observed.slice().reverse().find((state) => state.title === 'Sign-in did not open')?.retry
    if (!retry) throw new Error('Session recovery button has no bounds')
    await page.mouse.click(retry.x + retry.width / 2, retry.y + retry.height / 2)
    await expect.poll(() => observed.at(-1)?.title).toBe('You are signed out')
    expect(observed.at(-1)?.signInLink).toBe(true)
    expect(requests).toBe(1)
  })

  test('keyboard sign-in survives refresh and sign-out protects direct workbench access', async ({ page, context }) => {
    let requests = 0
    page.on('request', (request) => { if (new URL(request.url()).pathname === '/api/auth/login') requests += 1 })
    await page.goto('/auth')
    const signIn = page.getByRole('link', { name: 'Sign in', exact: true })
    await expect(signIn).toBeVisible()
    await signIn.focus()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('heading', { name: 'You are signed in', exact: true })).toBeVisible()
    expect(requests).toBe(1)
    const cookie = (await context.cookies()).find((item) => item.name === '__Host-opspilot-session')
    expect(Boolean(cookie?.secure && cookie.httpOnly && cookie.sameSite === 'Lax')).toBe(true)
    await page.reload()
    await expect(page.getByRole('heading', { name: 'You are signed in', exact: true })).toBeVisible()
    await page.getByRole('button', { name: 'Sign out', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'You are signed out', exact: true })).toBeVisible()
    await page.goto('/workbench')
    await expect(page.getByRole('heading', { name: 'Sign in to continue', exact: true })).toBeVisible()
    await expect(page.getByRole('textbox', { name: 'Order ID', exact: true })).toHaveCount(0)
  })

  test('reopened workbench separates account navigation from one-click authentication', async ({ page, context }, testInfo) => {
    let loginRequests = 0
    context.on('request', (request) => {
      if (new URL(request.url()).pathname === '/api/auth/login') loginRequests += 1
    })
    await page.goto('/workbench')
    await expect(page.getByRole('heading', { name: 'Sign in to continue', exact: true })).toBeVisible()
    await expect(page.getByRole('textbox', { name: 'Order ID', exact: true })).toHaveCount(0)
    await page.close()

    const reopened = await context.newPage()
    await reopened.goto('/workbench')
    await reopened.getByRole('link', { name: 'Open sign-in page', exact: true }).click()
    await expect(reopened).toHaveURL(/\/auth$/)
    await expect(reopened.getByRole('heading', { name: 'You are signed out', exact: true })).toBeVisible()
    expect(loginRequests).toBe(0)
    await reopened.screenshot({ path: testInfo.outputPath('account-before-signin.png') })

    await reopened.getByRole('link', { name: 'Sign in', exact: true }).click()
    await expect(reopened.getByRole('heading', { name: 'You are signed in', exact: true })).toBeVisible()
    expect(loginRequests).toBe(1)
    await reopened.screenshot({ path: testInfo.outputPath('reopened-tab-signed-in.png') })
    await reopened.close()
  })
})
