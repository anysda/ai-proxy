import { expect, test, type Page } from '@playwright/test'
import { resetStub, seedStub, signIn, stubState } from './helpers'

const ENDPOINT = '203.0.113.10:443'

const qrDialog = (page: Page) => page.locator('[role="dialog"]:has(.vpn-qr)')

test.beforeEach(async ({ request }) => {
  await resetStub(request)
})

test('shows the VPN tab with the Reality endpoint before Browser', async ({ page }) => {
  await signIn(page)
  await page.goto('/panel/vpn')

  const tabs = page.getByRole('navigation', { name: 'Sections' }).getByRole('link')
  await expect(tabs).toHaveText(['VPN', 'Anthropic', 'OpenAI', 'Browser'])
  await expect(page.getByRole('link', { name: 'VPN' })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('heading', { level: 1, name: 'VPN' })).toBeVisible()
  await expect(page.locator('.endpoint-value')).toContainText(ENDPOINT)
  await expect(page.getByText('VLESS Reality')).toBeVisible()
  await expect(page.locator('.tokens-table th')).toHaveText(['Label', 'Created', 'Actions'])
})

test('creates a key with its original Cyrillic label and shows only its QR code', async ({ page, request }) => {
  const label = 'Домашний  Ключ'
  await signIn(page)
  await page.goto('/panel/vpn')

  await page.getByRole('button', { name: 'Create key' }).click()
  const form = page.getByRole('dialog')
  await expect(form.getByText('New VPN key')).toBeVisible()
  await expect(form.getByText('1-40 characters: letters, digits, space, - _ .')).toHaveCount(0)
  await form.getByLabel('Label').fill(label)
  await form.getByRole('button', { name: 'Create' }).click()

  const qr = qrDialog(page)
  await expect(qr).toBeVisible()
  await expect(qr.getByRole('heading', { name: 'Key configuration' })).toBeVisible()
  await expect(qr.getByRole('img', { name: `QR code for ${label}` }).locator('svg')).toBeVisible()
  await expect(qr.getByText(label, { exact: true })).toHaveText(new RegExp(`^${label}$`), { useInnerText: true })
  await expect(qr).toContainText(ENDPOINT)
  await expect(qr.getByText('Scan this code with an Xray-compatible app (VLESS Reality).')).toHaveCount(0)
  await expect(qr.getByRole('button', { name: /download|copy/i })).toHaveCount(0)
  await expect(qr.locator('code, pre')).toHaveCount(0)

  await expect(qr.getByRole('button', { name: 'Close' })).toHaveCount(0)
  await page.mouse.click(5, 5)
  await expect(qr).toBeHidden()

  const cell = page.getByRole('cell', { name: label, exact: true })
  await expect(cell).toHaveText(new RegExp(`^${label}$`), { useInnerText: true })
  const { vpnKeys } = await stubState(request)
  expect(vpnKeys).toHaveLength(1)
  // The UUID is the client credential: it lives inside the QR link, not on the page.
  await expect(page.getByText(vpnKeys[0]!.uuid)).toHaveCount(0)
})

test('keeps the create dialog with a label error', async ({ page }) => {
  await signIn(page)
  await page.goto('/panel/vpn')

  await page.getByRole('button', { name: 'Create key' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByRole('button', { name: 'Create' }).click()
  await expect(dialog.getByText('Enter a label')).toBeVisible()
  await expect(dialog).toBeVisible()
})

test('shows the QR code of an existing key', async ({ page, request }) => {
  await seedStub(request, { vpnKeys: [{ label: 'phone' }] })
  await signIn(page)
  await page.goto('/panel/vpn')

  const row = page.locator('tbody tr').filter({ hasText: 'phone' })
  await expect(row.locator('.table-actions')).toHaveCount(1)
  await expect(row.getByRole('button', { name: 'Rotate' })).toHaveCount(0)
  await row.getByRole('button', { name: 'Show QR' }).click()
  const qr = qrDialog(page)
  await expect(qr).toBeVisible()
  await expect(qr.locator('.vpn-qr svg')).toBeVisible()
  await expect(qr.getByRole('heading', { name: 'Key configuration' })).toBeVisible()
  await expect(qr).toContainText('phone')
  await expect(qr).toContainText(ENDPOINT)
  await expect(qr.getByRole('button', { name: 'Close' })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(qr).toBeHidden()
})

test('deletes a key only after confirmation', async ({ page, request }) => {
  await seedStub(request, { vpnKeys: [{ label: 'work' }] })
  await signIn(page)
  await page.goto('/panel/vpn')

  const row = page.locator('tbody tr').filter({ hasText: 'work' })
  await row.getByRole('button', { name: 'Delete' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('Delete the key "work"?')
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toBeHidden()
  await expect(row).toBeVisible()
  expect((await stubState(request)).vpnKeys).toHaveLength(1)

  await row.getByRole('button', { name: 'Delete' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
  await expect(page.getByText('No keys')).toBeVisible()
  expect((await stubState(request)).vpnKeys).toHaveLength(0)
})

test('hides creation at ten keys', async ({ page, request }) => {
  await seedStub(request, {
    vpnKeys: Array.from({ length: 10 }, (_, index) => ({ label: `device-${index}` }))
  })
  await signIn(page)
  await page.goto('/panel/vpn')

  await expect(page.locator('.endpoint-value')).toContainText(ENDPOINT)
  await expect(page.getByRole('button', { name: 'Create key' })).toHaveCount(0)
  await expect(page.getByText('All 10 keys are in use. Delete a key to create another one.')).toBeVisible()
  await expect(page.locator('tbody tr')).toHaveCount(10)
})
