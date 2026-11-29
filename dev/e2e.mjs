#!/usr/bin/env node
// Exercise the local API and panel and save screenshots under the stack directory.
// Run: ./dev/run_local.sh --e2e
import { createRequire } from 'node:module'
import { mkdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

const repo = process.env.REPO ?? process.cwd()
const root = process.env.ROOT
if (!root) throw new Error('ROOT must name the directory created by dev/run_local.sh')
const require = createRequire(join(repo, 'app') + '/')
const { chromium } = require('@playwright/test')

const PANEL = process.env.AIP_PANEL_URL ?? 'http://127.0.0.1:4901'
const STUB_CLAUDE = 'http://127.0.0.1:8317'
const STUB_OPENAI = 'http://127.0.0.1:8318'
const SHOTS = join(root, 'screenshots')
const password = readFileSync(join(root, 'password'), 'utf8').trim()

mkdirSync(SHOTS, { recursive: true })
let step = 0
function shot(name) {
  step += 1
  return page.screenshot({ path: join(SHOTS, `${String(step).padStart(2, '0')}-${name}.png`), fullPage: true })
}

async function stubState(base) {
  const response = await fetch(`${base}/__stub__/state`)
  return response.json()
}

async function completeOauth(base, payload) {
  const state = await stubState(base)
  const pending = Object.keys(state.oauth).filter((key) => state.oauth[key].status === 'wait')
  if (pending.length === 0) throw new Error(`no pending oauth session on ${base}`)
  for (const key of pending) {
    await fetch(`${base}/__stub__/oauth/complete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ state: key, ...payload })
    })
  }
}

async function waitStream(timeout = 30000) {
  const screen = page.locator('[data-testid="remote-browser-screen"]').last()
  await screen.locator('canvas').waitFor({ timeout })
  await screen.locator('.remote-overlay').waitFor({ state: 'detached', timeout })
  const painted = await screen.locator('canvas').evaluate((canvas) => {
    const box = canvas.getBoundingClientRect()
    return box.width > 200 && box.height > 200
  })
  if (!painted) throw new Error('the remote stream canvas has invalid dimensions')
  await page.waitForTimeout(500)
}

async function waitText(text, timeout = 30000) {
  await page.getByText(text, { exact: false }).first().waitFor({ timeout })
}

async function waitBrowserAction(action) {
  const deadline = Date.now() + 5000
  while (Date.now() < deadline) {
    const actions = readFileSync(join(root, 'log', 'browser-actions.log'), 'utf8')
    if (actions.split('\n').some((line) => line === action || line.startsWith(`${action}\t`))) return
    await page.waitForTimeout(100)
  }
  throw new Error(`browser action was not delivered: ${action}`)
}

const browser = await chromium.launch()
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, ignoreHTTPSErrors: true })
const page = await context.newPage()
page.on('console', (message) => {
  if (message.type() === 'error') console.log('panel console error:', message.text())
})
page.on('pageerror', (error) => console.log('panel page error:', error.message))
const externalRequests = []
const allowedPrefixes = [
  PANEL,
  'https://127.0.0.1:8444',
  'ws://127.0.0.1:8444',
  'https://127.0.0.1:18454',
  'http://127.0.0.1:8317',
  'http://127.0.0.1:8318',
  'data:',
  'blob:'
]
page.on('request', (request) => {
  const url = request.url()
  if (allowedPrefixes.some((prefix) => url.startsWith(prefix))) return
  externalRequests.push(url)
})

try {
  console.log('== login')
  await page.goto(`${PANEL}/`)
  await page.waitForURL('**/panel/login')
  await page.getByRole('button', { name: 'Sign in' }).waitFor()
  await shot('login-empty')

  await page.getByLabel('Password').fill('definitely-wrong')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await waitText('Wrong password')
  await shot('login-wrong-password')

  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.waitForURL('**/panel/anthropic')
  await waitText('No account connected')
  await shot('anthropic-no-account')

  console.log('== connect anthropic')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.locator('[data-testid="remote-browser-screen"]').waitFor({ timeout: 30000 })
  await waitStream()
  await shot('connect-modal-stream')
  await completeOauth(STUB_CLAUDE, { email: 'owner@example.com' })
  await page.locator('[data-testid="remote-browser-screen"]').waitFor({ state: 'detached', timeout: 30000 })
  await waitText('owner@example.com')
  await shot('anthropic-connected')

  console.log('== token lifecycle')
  await page.getByRole('button', { name: 'New token' }).click()
  await page.getByLabel('Label').fill('MacBook')
  await page.getByRole('button', { name: 'Create', exact: true }).click()
  await waitText('Shown once.')
  const token = (await page.locator('code').filter({ hasText: /^[A-Za-z0-9_-]{40,}$/ }).first().innerText()).trim()
  await shot('token-created')
  await page.getByRole('button', { name: 'Close' }).click()
  await waitText('MacBook')
  await shot('anthropic-token-list')

  await page.getByRole('button', { name: 'Rotate' }).click()
  await page.getByRole('button', { name: 'Rotate', exact: true }).last().click()
  await waitText('Shown once.')
  const rotated = (await page.locator('code').filter({ hasText: /^[A-Za-z0-9_-]{40,}$/ }).first().innerText()).trim()
  if (rotated === token) throw new Error('rotation did not produce a new secret')
  await page.getByRole('button', { name: 'Close' }).click()

  await page.getByRole('button', { name: 'Delete' }).click()
  await waitText('Delete the token "MacBook"?')
  await shot('confirm-delete')
  await page.getByRole('button', { name: 'Delete', exact: true }).last().click()
  await waitText('No tokens')

  console.log('== openai')
  await page.getByRole('link', { name: 'OpenAI' }).click()
  await page.waitForURL('**/panel/openai')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.locator('[data-testid="remote-browser-screen"]').waitFor({ timeout: 30000 })
  await completeOauth(STUB_OPENAI, { email: 'owner@example.com', plan: 'plus' })
  await page.locator('[data-testid="remote-browser-screen"]').waitFor({ state: 'detached', timeout: 30000 })
  await waitText('owner@example.com')
  await waitText('Connected')
  await shot('openai-connected')

  console.log('== browser tab')
  await page.getByRole('link', { name: 'Browser' }).click()
  await page.waitForURL('**/panel/browser')
  await page.locator('[data-testid="remote-browser-screen"]').waitFor({ timeout: 30000 })
  await waitStream()
  await page.getByRole('tab').first().waitFor({ timeout: 20000 })
  await shot('browser-tab')

  console.log('== browser tabs and address')
  await page.getByRole('button', { name: 'New tab' }).click()
  await page.waitForFunction(() => document.querySelectorAll('[role="tab"]').length === 2, undefined, { timeout: 15000 })
  await waitBrowserAction('new-tab')
  const address = page.getByLabel('Address or search')
  await address.fill('example.com')
  await address.press('Enter')
  await page.waitForFunction(
    () => document.querySelector('[aria-label="Address or search"]')?.value === 'https://example.com',
    undefined,
    { timeout: 20000 }
  )
  await shot('browser-navigate')
  await page.locator('[data-testid="remote-browser-screen"]').click()
  await page.getByRole('button', { name: /^Close / }).last().click()
  await page.waitForFunction(() => document.querySelectorAll('[role="tab"]').length === 1, undefined, { timeout: 15000 })

  console.log('== password change')
  await page.getByRole('button', { name: 'Account menu @admin' }).click()
  await page.getByRole('menuitem', { name: 'Change password' }).click()
  await page.getByLabel('Current password').fill(password)
  await page.getByLabel('New password', { exact: true }).fill('NewLocalPassword123')
  await page.getByLabel('Repeat new password').fill('NewLocalPassword123')
  await shot('password-change')
  await page.getByRole('dialog').getByRole('button', { name: 'Change password' }).click()
  await page.getByRole('dialog').waitFor({ state: 'detached' })

  console.log('== logout')
  await page.getByRole('button', { name: 'Account menu @admin' }).click()
  await page.getByRole('menuitem', { name: 'Log out' }).click()
  await page.waitForURL('**/panel/login')
  await shot('login-after-logout')

  if (externalRequests.length > 0) {
    throw new Error(`unexpected external requests: ${[...new Set(externalRequests)].join(', ')}`)
  }
  console.log(`done; screenshots in ${SHOTS}`)
} finally {
  await browser.close()
}
