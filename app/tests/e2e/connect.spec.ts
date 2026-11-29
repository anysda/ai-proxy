import { expect, test, type Locator } from '@playwright/test'
import { resetStub, seedStub, signIn, stubState } from './helpers'

const CONNECTED_ACCOUNT = {
  email: 'owner@example.com',
  plan: 'max',
  status: 'Connected',
  status_message: null
}

test.beforeEach(async ({ request }) => {
  await resetStub(request)
})

async function expectLiveStream(dialog: Locator): Promise<void> {
  const screen = dialog.getByTestId('remote-browser-screen')
  await expect(screen).toBeVisible()
  await expect(screen.locator('canvas')).toHaveJSProperty('width', 1280, { timeout: 15_000 })
  await expect(screen.locator('.remote-overlay')).toBeHidden()
  await expect(dialog.locator('iframe')).toHaveCount(0)
}

async function expectWebsiteOnly(dialog: Locator): Promise<void> {
  await expect(dialog).toHaveClass(/browser-frame/)
  await expect(dialog.getByRole('tab')).toHaveCount(0)
  await expect(dialog.getByRole('button', { name: 'New tab' })).toHaveCount(0)
  await expect(dialog.getByLabel('Address or search')).toHaveCount(0)
  // One rounded website window: no nested dialog, toolbar or panel chrome.
  await expect(dialog.getByRole('dialog')).toHaveCount(0)
  await expect(dialog.locator('.browser-toolbar')).toHaveCount(0)
  const stage = await dialog.locator('.browser-stage').boundingBox()
  expect(stage).not.toBeNull()
  const ratio = stage!.width / stage!.height
  expect(ratio).toBeGreaterThan(1.58)
  expect(ratio).toBeLessThan(1.62)
  const frame = await dialog.evaluate((element) => {
    const style = getComputedStyle(element)
    return {
      radius: Number.parseFloat(style.borderRadius),
      border: style.borderTopWidth,
      shadow: style.boxShadow,
      background: style.backgroundImage,
      padding: style.padding
    }
  })
  expect(frame.radius).toBeGreaterThan(19)
  // The sign-in window is the site itself: no panel border, gradient or shadow.
  expect(frame.border).toBe('0px')
  expect(frame.shadow).toBe('none')
  expect(frame.background).toBe('none')
  expect(frame.padding).toBe('0px')
}

test('connects an account through the website-only browser window', async ({ page, request }) => {
  await seedStub(request, { oauth: { mode: 'done', pendingPolls: 2 }, browser: { readyPolls: 2 } })
  await signIn(page)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()

  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  await expect(dialog.getByText(/Sign in to/)).toHaveCount(0)
  await expect(dialog.getByRole('button', { name: 'Close' })).toHaveCount(0)

  await expectLiveStream(dialog)
  await expectWebsiteOnly(dialog)

  await expect(dialog).toBeHidden({ timeout: 15_000 })
  await expect(page.getByText('owner@example.com')).toBeVisible()
  await expect(page.getByText('Connected', { exact: true })).toBeVisible()
  await expect.poll(() => stubState(request)).toMatchObject({ oauthPending: false, stopRequests: 0 })
})

test('signs in again when the account needs it', async ({ page, request }) => {
  await seedStub(request, {
    providers: { anthropic: { account: { ...CONNECTED_ACCOUNT, status: 'Needs sign-in' } } },
    oauth: { mode: 'done', pendingPolls: 2 },
    browser: { readyPolls: 1 }
  })
  await signIn(page)
  await expect(page.getByText('Needs sign-in')).toBeVisible()
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()

  const dialog = page.getByRole('dialog')
  await expectLiveStream(dialog)
  await expectWebsiteOnly(dialog)
  await expect(dialog).toBeHidden({ timeout: 15_000 })
  await expect(page.getByText('Connected', { exact: true })).toBeVisible()
})

test('opening and closing another panel does not replace an active sign-in browser', async ({ page, context, request }) => {
  await seedStub(request, { oauth: { mode: 'pending' } })
  await signIn(page)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expectLiveStream(page.getByRole('dialog'))
  const before = await stubState(request)
  const second = await context.newPage()
  const acquired = second.waitForResponse(response => new URL(response.url()).pathname === '/api/browser/acquire')
  await second.goto('/panel/vpn')
  expect((await acquired).ok()).toBe(true)
  await second.close({ runBeforeUnload: true })
  await expectLiveStream(page.getByRole('dialog'))
  expect(await stubState(request)).toMatchObject({
    browserState: 'running', tabs: before.tabs, startRequests: before.startRequests, stopRequests: before.stopRequests
  })
})

test('closing the sign-in window preserves existing tabs and focus', async ({ page, request }) => {
  await seedStub(request, { oauth: { mode: 'pending' }, browser: { readyPolls: 1 } })
  await signIn(page)
  await expect.poll(async () => (await stubState(request)).browserState).toBe('running')
  const created = await page.request.post('/api/browser/tabs', { data: { url: 'https://example.org/work' } })
  expect(created.ok()).toBe(true)
  const before = await stubState(request)
  const canvas = page.getByTestId('remote-browser-screen').locator('canvas')
  const originalCanvas = await canvas.evaluateHandle(element => element)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()

  const dialog = page.getByRole('dialog')
  await expectLiveStream(dialog)
  await expectWebsiteOnly(dialog)
  expect(await canvas.evaluate((element, original) => element === original, originalCanvas)).toBe(true)

  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect.poll(() => stubState(request)).toMatchObject({ oauthPending: false, stopRequests: 0 })
  expect(await stubState(request)).toMatchObject({ tabs: before.tabs, activeTab: before.activeTab,
    startRequests: before.startRequests, browserState: 'running' })
})

test('shows an OAuth error inside the window and closes with Escape', async ({ page, request }) => {
  await seedStub(request, { oauth: { mode: 'error', message: 'Sign-in failed' }, browser: { readyPolls: 0 } })
  await signIn(page)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()

  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('Sign-in failed')).toBeVisible()
  await expect(dialog.getByText(/Sign in to/)).toHaveCount(0)
  await expect(dialog.getByRole('button', { name: 'Close' })).toHaveCount(0)
  await expect(dialog.getByRole('button', { name: 'Try again' })).toBeVisible()
  await expect(page).toHaveURL(/\/panel\/anthropic$/)

  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
  await expect.poll(() => stubState(request)).toMatchObject({ oauthPending: false, stopRequests: 0 })
})

test('expires the sign-in link after five minutes', async ({ page, request }) => {
  await page.clock.install()
  await seedStub(request, { oauth: { mode: 'pending' }, browser: { readyPolls: 1 } })
  await signIn(page)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()

  const dialog = page.getByRole('dialog')
  await expect(dialog.getByTestId('remote-browser-screen')).toBeVisible()
  await page.clock.fastForward(5 * 60 * 1000 + 5_000)
  await expect(dialog.getByText('Link expired, start again')).toBeVisible()
  await expect(dialog.getByRole('button', { name: 'Try again' })).toBeVisible()
  await expect(page).toHaveURL(/\/panel\/anthropic$/)
  await expect.poll(() => stubState(request)).toMatchObject({ oauthPending: false, stopRequests: 0 })
})
