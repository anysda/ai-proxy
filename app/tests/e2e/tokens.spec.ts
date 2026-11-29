import { expect, test } from '@playwright/test'
import { resetStub, seedStub, signIn } from './helpers'

test.beforeEach(async ({ request }) => {
  await resetStub(request)
})

test('creates a token with its original Cyrillic label and shows the secret once', async ({ page }) => {
  const label = 'Робочий  Токен'
  await signIn(page)
  await page.getByRole('button', { name: 'New token' }).click()

  const form = page.getByRole('dialog')
  await expect(form.getByText('New token')).toBeVisible()
  await expect(form.getByText('1-40 characters: letters, digits, space, - _ .')).toHaveCount(0)
  await form.getByLabel('Label').fill(label)
  await form.getByRole('button', { name: 'Create' }).click()

  const secret = page.getByRole('dialog')
  await expect(secret.getByText('Shown once.')).toBeVisible()
  await expect(secret.getByText(label, { exact: true })).toHaveText(new RegExp(`^${label}$`), { useInnerText: true })
  const token = ((await secret.locator('code').textContent()) ?? '').trim()
  expect(token).toMatch(/^sk-/)

  await secret.getByRole('button', { name: 'Copy' }).click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(token)

  await expect(secret.getByRole('button', { name: 'Close' })).toHaveCount(0)
  await page.mouse.click(5, 5)
  await expect(page.getByRole('dialog')).toBeHidden()
  const row = page.locator('tbody tr').filter({ hasText: label })
  await expect(row.getByRole('cell', { name: label, exact: true }))
    .toHaveText(new RegExp(`^${label}$`), { useInnerText: true })
  await expect(row).toContainText('sk-')
  await expect(page.locator('table')).not.toContainText(token)
})

test('does not restore the one-time secret after leaving the provider', async ({ page }) => {
  await signIn(page)
  await page.getByRole('button', { name: 'New token' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Label').fill('travel')
  await dialog.getByRole('button', { name: 'Create' }).click()
  await expect(dialog.getByText('Shown once.')).toBeVisible()
  const secret = await dialog.locator('code').innerText()
  await page.keyboard.press('Escape')
  await page.getByRole('link', { name: 'OpenAI' }).click()
  await expect(page).toHaveURL(/\/panel\/openai$/)
  await expect(page.getByRole('heading', { name: 'OpenAI', exact: true })).toBeVisible()
  await page.goBack()
  await expect(page).toHaveURL(/\/panel\/anthropic$/)
  await expect(page.getByRole('cell', { name: 'travel' })).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('body')).not.toContainText(secret.trim())
})

test('keeps an invalid label in the dialog with an error', async ({ page }) => {
  await signIn(page)
  await page.getByRole('button', { name: 'New token' }).click()

  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Label').fill('bad/name')
  await dialog.getByRole('button', { name: 'Create' }).click()
  await expect(dialog.getByText('Use Latin or Cyrillic letters, digits, space, - _ .')).toBeVisible()
  await expect(dialog.getByLabel('Label')).toHaveValue('bad/name')
  await expect(dialog).toBeVisible()
})

test('rejects a duplicate name without losing the input', async ({ page, request }) => {
  await seedStub(request, { providers: { anthropic: { tokens: [{ label: 'work' }] } } })
  await signIn(page)
  await page.getByRole('button', { name: 'New token' }).click()

  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Label').fill('WORK')
  await dialog.getByRole('button', { name: 'Create' }).click()
  await expect(dialog.getByText('Name already exists')).toBeVisible()
  await expect(dialog.getByLabel('Label')).toHaveValue('WORK')
})

test('keeps input when the API rejects a token', async ({ page, request }) => {
  await signIn(page)
  await page.getByRole('button', { name: 'New token' }).click()
  await seedStub(request, { providers: { anthropic: { tokens: [{ label: 'work' }] } } })

  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Label').fill('WORK')
  await dialog.getByRole('button', { name: 'Create' }).click()
  await expect(dialog.getByText('Name already exists')).toBeVisible()
  await expect(dialog.getByLabel('Label')).toHaveValue('WORK')
  await expect(dialog).toBeVisible()
})

test('disables creation at the token limit', async ({ page, request }) => {
  await seedStub(request, {
    providers: {
      anthropic: {
        tokens: Array.from({ length: 10 }, (_, index) => ({ label: `device-${index}` }))
      }
    }
  })
  await signIn(page)
  const button = page.getByRole('button', { name: 'Limit reached (10)' })
  await expect(button).toBeVisible()
  await expect(button).toBeDisabled()
})

test('rotates a token after confirmation', async ({ page, request }) => {
  await seedStub(request, { providers: { anthropic: { tokens: [{ label: 'work' }] } } })
  await signIn(page)

  await page.locator('tbody tr').filter({ hasText: 'work' }).getByRole('button', { name: 'Rotate' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('Rotate the token "work"?')).toBeVisible()
  await expect(dialog.getByLabel('Label')).toHaveValue('work')
  await expect(dialog.getByText('1-40 characters: letters, digits, space, - _ .')).toHaveCount(0)
  await dialog.getByLabel('Label').fill('Рабочий-2')
  await dialog.getByRole('button', { name: 'Rotate' }).click()

  const secret = page.getByRole('dialog')
  await expect(secret.getByText('Shown once.')).toBeVisible()
  const token = ((await secret.locator('code').textContent()) ?? '').trim()
  expect(token).toMatch(/^sk-/)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toBeHidden()

  await expect(page.locator('table').getByText('Рабочий-2', { exact: true })).toBeVisible()
  await expect(page.locator('table').getByText('work', { exact: true })).toBeHidden()
})

test('deletes a token only after confirmation', async ({ page, request }) => {
  await seedStub(request, { providers: { anthropic: { tokens: [{ label: 'work' }] } } })
  await signIn(page)

  await page.locator('tbody tr').filter({ hasText: 'work' }).getByRole('button', { name: 'Delete' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('Delete the token "work"?')).toBeVisible()
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toBeHidden()
  await expect(page.getByText('work')).toBeVisible()

  await page.locator('tbody tr').filter({ hasText: 'work' }).getByRole('button', { name: 'Delete' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
  await expect(page.getByRole('dialog')).toBeHidden()
  await expect(page.getByText('No tokens')).toBeVisible()
})
