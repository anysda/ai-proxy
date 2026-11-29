import { expect, test } from '@playwright/test'
import { resetStub, seedStub, signIn } from './helpers'

const connected = { email: 'owner@example.org', plan: 'plus', status: 'Connected', status_message: null }

test('shows observed limits, zero remaining and independently missing reset times', async ({ page, request }) => {
  await resetStub(request)
  await seedStub(request, { providers: { anthropic: { account: connected, usage: {
    short: { remaining_percent: 0, resets_at: '2026-11-30T03:00:00Z' },
    weekly: { remaining_percent: 63.5, resets_at: null },
    observed_at: '2026-11-29T16:10:00Z'
  } } } })
  await signIn(page)
  const usage = page.getByRole('region', { name: 'Subscription usage' })
  await expect(usage.getByRole('heading', { name: '5h', exact: true })).toBeVisible()
  await expect(usage).toContainText('0% remaining')
  await expect(usage).toContainText('63.5% remaining')
  await expect(usage).toContainText('Resets: Unavailable')
  await expect(usage.locator('time')).toHaveText([/16:10 UTC/, /03:00 UTC/])
  await page.getByRole('link', { name: 'OpenAI' }).click()
  await expect(page.getByText('No account connected')).toBeVisible()
  await expect(usage).toHaveCount(0)
})

test('weekly-only usage appears only for a signed-in account', async ({ page, request }) => {
  await resetStub(request)
  const usage = { short: { remaining_percent: null, resets_at: null }, weekly: { remaining_percent: 33, resets_at: null }, observed_at: null }
  await seedStub(request, { providers: {
    anthropic: { account: connected, usage },
    openai: { account: { ...connected, status: 'Needs sign-in' }, usage }
  } })
  await signIn(page)
  const section = page.getByRole('region', { name: 'Subscription usage' })
  await expect(section).toContainText('33% remaining')
  await expect(section.getByRole('heading', { name: '5h' })).toHaveCount(0)
  await page.getByRole('link', { name: 'OpenAI' }).click()
  await expect(page.getByText('Needs sign-in', { exact: true })).toBeVisible()
  await expect(section).toHaveCount(0)
})

for (const width of [390, 1280]) {
  test(`keeps table actions aligned and separated at ${width}px`, async ({ page, request }) => {
    await resetStub(request)
    await seedStub(request, { providers: { anthropic: { tokens: [{ label: 'Laptop' }] } }, vpnKeys: [{ label: 'Phone' }] })
    await page.setViewportSize({ width, height: 840 })
    await signIn(page)
    for (const [section, action] of [['Anthropic', 'Rotate'], ['VPN', 'Show QR']] as const) {
      await page.getByRole('link', { name: section, exact: true }).click()
      const row = page.locator('tbody tr').first()
      const left = await row.getByRole('button', { name: action }).boundingBox()
      const right = await row.getByRole('button', { name: 'Delete' }).boundingBox()
      const table = await page.getByRole('table').boundingBox()
      expect(right!.x - (left!.x + left!.width)).toBeGreaterThanOrEqual(15)
      expect(right!.x + right!.width).toBeCloseTo(table!.x + table!.width, 0)
      expect(right!.x + right!.width).toBeLessThan(width)
    }
  })
}
