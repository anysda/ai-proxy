import { expect, test, type Page } from '@playwright/test'
import { PASSWORD } from './constants'
import { resetStub, signIn, stubState } from './helpers'

test.beforeEach(async ({ request }) => {
  await resetStub(request)
})

test('sends a visitor without a session to sign in', async ({ page }) => {
  await page.goto('/panel/anthropic')
  await expect(page).toHaveURL(/\/panel\/login$/)
  await expect(page.getByLabel('Password')).toBeVisible()
})

test('rejects a wrong password and keeps the form', async ({ page }) => {
  await page.goto('/panel/login')
  await page.getByLabel('Password').fill('wrong-password')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByText('Wrong password')).toBeVisible()
  await expect(page).toHaveURL(/\/panel\/login$/)
  await expect(page.getByLabel('Password')).toBeVisible()
})

test('signs in with the right password and opens VPN as the first tab', async ({ page }) => {
  await page.goto('/panel/login')
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/panel\/vpn$/)
  await expect(page.getByRole('navigation', { name: 'Sections' }).getByRole('link').first()).toHaveText('VPN')
  await expect(page.getByRole('link', { name: 'VPN' })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('link', { name: 'OpenAI' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Browser' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Account menu @admin' })).toBeVisible()
  await expect(page.locator('header').getByRole('button', { name: 'Log out' })).toHaveCount(0)
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
})

test('redirects the root to the VPN tab', async ({ page }) => {
  await signIn(page)
  await page.goto('/')
  await expect(page).toHaveURL(/\/panel\/vpn$/)
})

test('logs out from the account menu and releases the prewarmed browser', async ({ page, request }) => {
  await signIn(page)
  const canvas = page.getByTestId('remote-browser-screen').locator('canvas')
  await expect(canvas).toHaveJSProperty('width', 1280)
  await page.getByRole('button', { name: 'Account menu @admin' }).click()
  await page.getByRole('menuitem', { name: 'Log out' }).click()
  await expect(page).toHaveURL(/\/panel\/login$/)
  await expect(canvas).toHaveCount(0)
  expect((await stubState(request)).browserState).toBe('stopped')
  await page.goto('/panel/anthropic')
  await expect(page).toHaveURL(/\/panel\/login$/)
})

test('changes the password and keeps input after a server error', async ({ page, request }) => {
  await signIn(page)
  await page.getByRole('button', { name: 'Account menu @admin' }).click()
  await page.getByRole('menuitem', { name: 'Change password' }).click()

  const dialog = page.getByRole('dialog')
  await expect(dialog.getByText('Other sessions will be signed out. This session stays active.')).toHaveCount(0)
  await expect(dialog.getByText('At least 12 characters with uppercase, lowercase and a digit')).toHaveCount(0)
  await dialog.getByLabel('Current password').fill('wrong-password')
  await dialog.getByLabel('New password', { exact: true }).fill('NewPassword12345')
  await dialog.getByLabel('Repeat new password').fill('NewPassword12345')
  await dialog.getByRole('button', { name: 'Change password' }).click()
  await expect(dialog.getByText('Wrong password')).toBeVisible()
  await expect(dialog.getByLabel('New password', { exact: true })).toHaveValue('NewPassword12345')

  await dialog.getByLabel('Current password').fill(PASSWORD)
  await dialog.getByRole('button', { name: 'Change password' }).click()
  await expect(dialog).toBeHidden()
  await expect.poll(async () => (await stubState(request)).passwordChanges).toBe(1)
  await expect(page.getByRole('link', { name: 'Anthropic' })).toHaveAttribute('aria-current', 'page')
})

test('uses only the light theme without a theme switch', async ({ page }) => {
  await signIn(page)
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.getByRole('button', { name: 'Account menu @admin' }).click()
  await expect(page.getByRole('menuitemcheckbox')).toHaveCount(0)
})

test('sends the user to sign in when an API call answers 401', async ({ page, request }) => {
  await signIn(page, 'VPN')
  const canvas = page.getByTestId('remote-browser-screen').locator('canvas')
  await expect(canvas).toHaveJSProperty('width', 1280)
  await request.post('/__test/revoke')
  await expect(page).toHaveURL(/\/panel\/login$/)
  await expect(canvas).toHaveCount(0)
})

async function stubMethods(page: Page, methods: Record<string, unknown>): Promise<void> {
  await page.route('**/api/auth/methods', (route) => route.fulfill({ json: methods }))
}

test('offers OIDC sign-in and hides the password form when OIDC is on', async ({ page }) => {
  await stubMethods(page, { password: false, oidc: true, oidc_label: 'OIDC' })
  await page.goto('/panel/login')

  const sso = page.getByRole('link', { name: 'Sign in with OIDC' })
  await expect(sso).toBeVisible()
  await expect(sso).toHaveAttribute('href', '/api/auth/oidc/start')
  await expect(page.getByLabel('Password')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Sign in' })).toHaveCount(0)
  await expect(page.getByText('or password')).toHaveCount(0)
})

test('keeps the password form next to the OIDC button', async ({ page }) => {
  await stubMethods(page, { password: true, oidc: true, oidc_label: 'OIDC' })
  await page.goto('/panel/login')

  await expect(page.getByRole('link', { name: 'Sign in with OIDC' })).toBeVisible()
  await expect(page.getByText('or password')).toBeVisible()
  await expect(page.getByLabel('Password')).toBeVisible()
})

test('shows the error of a failed OIDC callback', async ({ page }) => {
  await stubMethods(page, { password: false, oidc: true, oidc_label: 'OIDC' })
  await page.goto('/panel/login?error=sso_not_allowed')

  await expect(page.getByRole('alert')).toContainText('not allowed to sign in')
  await expect(page.getByLabel('Password')).toHaveCount(0)
})

test('does not flash the password form while the methods load', async ({ page }) => {
  await page.route('**/api/auth/methods', async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 800))
    await route.fulfill({ json: { password: false, oidc: true, oidc_label: 'OIDC' } })
  })
  await page.goto('/panel/login')

  await expect(page.getByLabel('Password')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Sign in with OIDC' })).toBeVisible()
  await expect(page.getByLabel('Password')).toHaveCount(0)
})


test('falls back to the password form when the methods endpoint is unavailable', async ({ page }) => {
  await page.route('**/api/auth/methods', (route) =>
    route.fulfill({ status: 500, json: { error: 'internal_error', message: 'Internal error' } })
  )
  await page.goto('/panel/login')

  await expect(page.getByLabel('Password')).toBeVisible()
  await expect(page.getByRole('link', { name: 'Sign in with OIDC' })).toHaveCount(0)
})
