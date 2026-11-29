import { expect, test } from '@playwright/test'
import { resetStub, seedStub, signIn, stubState } from './helpers'

const READ_PATHS = ['/api/providers/anthropic', '/api/providers/openai', '/api/vpn']

test.beforeEach(async ({ request }) => {
  await resetStub(request)
})

test('prefetches panel data and prewarms Browser on VPN after sign-in', async ({ page, request }) => {
  const reads: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (request.method() === 'GET' && READ_PATHS.includes(path)) reads.push(path)
  })

  await signIn(page, 'VPN')

  for (const path of READ_PATHS) {
    await expect.poll(() => reads.filter((read) => read === path).length).toBe(1)
  }
  await expect.poll(async () => (await stubState(request)).browserState).toBe('running')
  expect((await stubState(request)).startRequests).toBe(1)
  const canvas = page.getByTestId('remote-browser-screen').locator('canvas')
  await expect(canvas).toHaveJSProperty('width', 1280)
  await expect.poll(() => canvas.evaluate((el) => el.getContext('2d')!.getImageData(100, 145, 1, 1).data[1])).toBe(220)
  await expect(canvas).toBeHidden()
  const vpnLink = page.getByRole('link', { name: 'VPN' })
  await vpnLink.focus()
  await canvas.evaluate(el => el.focus())
  await expect(vpnLink).toBeFocused()
  const tab = page.getByRole('tab', { includeHidden: true, selected: true })
  await expect(tab).toHaveAttribute('title', 'https://duckduckgo.com/')
  const originalTab = await tab.evaluateHandle(el => el)
  const originalCanvas = await canvas.evaluateHandle(el => el)

  for (const visit of [() => page.getByRole('link', { name: 'Browser' }).click(), () => page.goBack()]) {
    await visit()
    await expect(page.getByRole('link', { name: 'Browser' })).toHaveAttribute('aria-current', 'page')
    expect(await canvas.isVisible()).toBe(true)
    expect(await canvas.evaluate((el, original) => el === original, originalCanvas)).toBe(true)
    expect(await tab.evaluate((el, original) => el === original, originalTab)).toBe(true)
    expect(await page.locator('.browser-window .animate-spin').count()).toBe(0)
    await page.getByRole('link', { name: 'VPN' }).click()
    await expect(canvas).toBeHidden()
  }
})

test('shows cached VPN keys on a revisit and refetches after delete', async ({ page, request }) => {
  await seedStub(request, { vpnKeys: [{ label: 'phone' }] })
  await signIn(page)
  await page.getByRole('link', { name: 'VPN', exact: true }).click()
  const row = page.locator('tbody tr').filter({ hasText: 'phone' })
  await expect(row).toBeVisible()
  await page.getByRole('link', { name: 'Anthropic', exact: true }).click()

  let releaseRefresh = () => {}
  const refreshReleased = new Promise<void>((resolve) => { releaseRefresh = resolve })
  let refreshRequested = false
  let backgroundReads = 0
  await page.route('**/api/vpn', async (route) => {
    backgroundReads += 1
    if (backgroundReads > 1) {
      await route.continue()
      return
    }
    const staleResponse = await route.fetch()
    refreshRequested = true
    await refreshReleased
    await route.fulfill({ response: staleResponse })
  })

  let staleReleased = false
  const staleRead = page.waitForEvent('requestfinished', (request) =>
    staleReleased && new URL(request.url()).pathname === '/api/vpn'
  )
  try {
    await page.getByRole('link', { name: 'VPN', exact: true }).click()
    await expect.poll(() => refreshRequested).toBe(true)
    await expect(row).toBeVisible()

    await row.getByRole('button', { name: 'Delete' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
    await expect.poll(async () => (await stubState(request)).vpnKeys).toHaveLength(0)
    await expect(page.getByText('No keys')).toBeVisible()
  } finally {
    staleReleased = true
    releaseRefresh()
    await staleRead
  }

  await expect(page.getByText('No keys')).toBeVisible()
  await expect.poll(() => backgroundReads).toBe(2)
})
