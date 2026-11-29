import { expect, test } from '@playwright/test'
import { ORIGIN } from './constants'
import { resetStub, signIn } from './helpers'

test.beforeEach(async ({ request }) => {
  await resetStub(request)
})

test('serves one intact HTML document', async ({ request }) => {
  const response = await request.get('/')
  expect(response.ok()).toBeTruthy()
  const html = await response.text()

  expect(html.split('</html>').length - 1).toBe(1)
  expect(html.split('</body>').length - 1).toBe(1)
  expect(html.split('id="__NUXT_DATA__"').length - 1).toBe(1)
  expect(html.trimEnd().endsWith('</html>')).toBe(true)
  expect(html).not.toContain('</html>enderedAt')
})

test('keeps every request on the panel origin', async ({ page }) => {
  const external: string[] = []
  page.on('request', (request) => {
    if (!request.url().startsWith(ORIGIN)) external.push(request.url())
  })

  await signIn(page)
  await page.getByRole('button', { name: 'New token' }).click()
  await page.getByRole('dialog').getByLabel('Label').fill('offline-device')
  await page.getByRole('dialog').getByRole('button', { name: 'Create' }).click()
  await expect(page.getByText('Shown once.')).toBeVisible()
  await page.keyboard.press('Escape')

  await page.getByRole('link', { name: 'Browser' }).click()
  const screen = page.getByTestId('remote-browser-screen')
  await expect(screen.locator('canvas')).toHaveJSProperty('width', 1280, { timeout: 15_000 })
  await expect(page.locator('iframe')).toHaveCount(0)

  expect(external).toEqual([])
})
