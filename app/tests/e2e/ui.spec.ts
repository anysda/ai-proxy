import { expect, test, type Locator, type Page } from '@playwright/test'
import { resetStub, signIn } from './helpers'

test.beforeEach(async ({ request }) => {
  await resetStub(request)
})

const PANEL_RADIUS = '22px'

interface PanelStyle {
  radius: string
  borderWidth: string
  background: string
  shadow: string
}

async function panelStyle(panel: Locator): Promise<PanelStyle> {
  return panel.evaluate((element) => {
    const style = getComputedStyle(element)
    return {
      radius: style.borderRadius,
      borderWidth: style.borderTopWidth,
      background: style.backgroundImage,
      shadow: style.boxShadow
    }
  })
}

function expectPanelStyle(style: PanelStyle): void {
  expect(style.radius).toBe(PANEL_RADIUS)
  expect(style.borderWidth).toBe('1px')
  expect(style.background).toContain('linear-gradient')
  expect(style.shadow).toContain('24px 48px')
}

async function openAccountMenu(page: Page): Promise<Locator> {
  await signIn(page)
  await page.getByRole('button', { name: 'Account menu @admin' }).click()
  const menu = page.getByRole('menu')
  await expect(menu).toBeVisible()
  return menu
}

test('account menu is a rounded panel with both actions', async ({ page }) => {
  const menu = await openAccountMenu(page)
  await expect(menu.getByRole('menuitem', { name: 'Change password' })).toBeVisible()
  await expect(menu.getByRole('menuitem', { name: 'Log out' })).toBeVisible()
  expectPanelStyle(await panelStyle(menu))
})

test('change-password dialog uses the same rounded panel and closes', async ({ page }) => {
  const menu = await openAccountMenu(page)
  await menu.getByRole('menuitem', { name: 'Change password' }).click()

  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('heading', { name: 'Change password' })).toBeVisible()
  await expect(dialog.getByLabel('Current password')).toBeVisible()
  expectPanelStyle(await panelStyle(dialog))

  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toBeHidden()

  await page.getByRole('button', { name: 'Account menu @admin' }).click()
  await page.getByRole('menuitem', { name: 'Change password' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toBeHidden()
})

test('reduced motion does not delay menus, dialogs and tabs', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await signIn(page)

  await page.getByRole('button', { name: 'Account menu @admin' }).click()
  const menu = page.getByRole('menu')
  await expect(menu).toBeVisible({ timeout: 1000 })

  await menu.getByRole('menuitem', { name: 'Change password' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible({ timeout: 1000 })
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()

  await page.getByRole('link', { name: 'OpenAI' }).click()
  await expect(page).toHaveURL(/\/panel\/openai$/)
  await expect(page.getByRole('heading', { name: 'OpenAI', exact: true })).toBeVisible({ timeout: 1000 })
})
