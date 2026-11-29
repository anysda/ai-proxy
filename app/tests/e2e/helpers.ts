import { expect, type APIRequestContext, type Page } from '@playwright/test'
import { PASSWORD } from './constants'

export async function resetStub(request: APIRequestContext): Promise<void> {
  const response = await request.post('/__test/reset')
  expect(response.ok()).toBeTruthy()
}

export async function seedStub(
  request: APIRequestContext,
  seed: Record<string, unknown>
): Promise<void> {
  const response = await request.post('/__test/seed', { data: seed })
  expect(response.ok()).toBeTruthy()
}

export interface StubTab {
  id: string
  title: string
  url: string
}

export async function stubState(request: APIRequestContext): Promise<{
  authenticated: boolean
  browserState: 'starting' | 'running' | 'stopped' | 'error'
  tabs: StubTab[]
  activeTab: string | null
  lastNavigatedUrl: string | null
  lastClipboardText: string
  keyEvents: Array<{ keysym: number; down: boolean }>
  startRequests: number
  stopRequests: number
  heartbeats: number
  addTabRequests: number
  activateTabRequests: number
  closeTabRequests: number
  navigateRequests: number
  passwordChanges: number
  vpnKeys: Array<{ id: number; label: string; uuid: string; rotated_at: string | null }>
  accounts: { anthropic: unknown; openai: unknown }
  tokens: { anthropic: Array<{ id: number; label: string; prefix: string }>; openai: unknown[] }
}> {
  const response = await request.get('/__test/state')
  return response.json()
}

export async function signIn(page: Page, tab: 'Anthropic' | 'VPN' = 'Anthropic'): Promise<void> {
  await page.goto('/panel/login')
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/panel\/vpn$/)
  await expect(page.getByRole('heading', { name: 'VPN', exact: true })).toBeVisible()
  if (tab === 'VPN') return
  // Most existing provider fixtures exercise Anthropic; open it explicitly.
  await page.getByRole('link', { name: 'Anthropic', exact: true }).click()
  // The URL changes before the panel renders; wait for it so locators never
  // resolve against the login page that is still being replaced.
  await expect(page.getByRole('heading', { name: 'Account' })).toBeVisible()
}
