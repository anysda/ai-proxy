/**
 * Captures the panel at a fixed viewport for layout comparison.
 *
 * Usage: node tests/screenshots.mjs [output directory]
 */
import { chromium } from '@playwright/test'
import { mkdirSync, mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { createStubServer, PASSWORD, PUBLIC_DIR, resetState, seedState } from './stub/server.mjs'

const OUTPUT = process.argv[2] ?? mkdtempSync(path.join(tmpdir(), 'ai-proxy-panel-shots-'))
const PORT = 4174
const ORIGIN = `http://127.0.0.1:${PORT}`
const VIEWPORT = { width: 1280, height: 800 }

const CONNECTED_ACCOUNT = {
  email: 'owner@example.com',
  plan: 'max',
  status: 'Connected',
  status_message: null
}

async function shot(page, name) {
  await page.waitForTimeout(300)
  await page.screenshot({ path: path.join(OUTPUT, `${name}.png`) })
  console.log(`shot ${name}.png`)
}

async function signIn(page) {
  await page.goto(`${ORIGIN}/panel/login`)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.waitForURL(/\/panel\/vpn$/)
  await page.getByRole('link', { name: 'Anthropic', exact: true }).click()
}

async function main() {
  mkdirSync(OUTPUT, { recursive: true, mode: 0o700 })
  const server = createStubServer()
  await new Promise((resolve) => server.listen(PORT, '127.0.0.1', resolve))

  const browser = await chromium.launch()
  const context = await browser.newContext({
    viewport: VIEWPORT,
    permissions: ['clipboard-read', 'clipboard-write']
  })
  const page = await context.newPage()

  resetState()
  await page.goto(`${ORIGIN}/panel/login`)
  await page.getByLabel('Password').waitFor()
  await shot(page, '01-login')

  await page.getByLabel('Password').fill('wrong-password')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.getByText('Wrong password').waitFor()
  await shot(page, '02-login-wrong-password')

  resetState()
  seedState({
    providers: {
      anthropic: {
        account: CONNECTED_ACCOUNT,
        tokens: [{ label: 'work laptop' }, { label: 'home desktop' }, { label: 'claude-code' }]
      },
      openai: {
        account: { email: 'owner@example.com', plan: 'plus', status: 'Connected', status_message: null },
        tokens: [{ label: 'codex-cli' }]
      }
    }
  })
  await signIn(page)
  await page.reload()
  await page.waitForLoadState('networkidle')
  await shot(page, '03-anthropic')

  await page.getByRole('button', { name: 'New token' }).click()
  await page.getByRole('dialog').getByLabel('Label').fill('new device')
  await shot(page, '04-new-token-dialog')
  await page.getByRole('dialog').getByRole('button', { name: 'Create' }).click()
  await page.getByText('Shown once.').waitFor()
  await shot(page, '05-token-secret')
  await page.keyboard.press('Escape')

  await page.getByRole('link', { name: 'OpenAI' }).click()
  await page.waitForURL(/\/panel\/openai$/)
  await shot(page, '06-openai')

  await page.getByRole('button', { name: 'Account menu @admin' }).click()
  await page.getByRole('menuitem', { name: 'Change password' }).click()
  await page.getByRole('dialog').getByLabel('Current password').fill(PASSWORD)
  await page.getByRole('dialog').getByLabel('New password', { exact: true }).fill('NewPassword12345')
  await page.getByRole('dialog').getByLabel('Repeat new password').fill('NewPassword12345')
  await page.getByRole('dialog').click({ position: { x: 24, y: 24 } })
  await shot(page, '07-password-change')
  await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()

  resetState()
  seedState({
    providers: { anthropic: { account: { ...CONNECTED_ACCOUNT, status: 'Needs sign-in' }, tokens: [] } },
    oauth: { mode: 'pending', pendingPolls: 100 },
    browser: { readyPolls: 2 }
  })
  await signIn(page)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('dialog').waitFor()
  await shot(page, '09-connect-starting')
  await page.getByRole('dialog').getByTestId('remote-browser-screen').locator('canvas').waitFor()
  await page.waitForFunction(() => document.querySelector('[data-testid="remote-browser-screen"] canvas')?.width === 1280)
  await shot(page, '10-connect-stream')
  await page.keyboard.press('Escape')

  resetState()
  seedState({ providers: { anthropic: { account: CONNECTED_ACCOUNT, tokens: [] } } })
  await signIn(page)
  await page.goto(`${ORIGIN}/panel/browser`)
  await page.getByRole('tab').first().waitFor()
  await page.getByTestId('remote-browser-screen').locator('canvas').waitFor()
  await page.waitForFunction(() => document.querySelector('[data-testid="remote-browser-screen"] canvas')?.width === 1280)
  await shot(page, '11-browser')

  resetState()
  seedState({
    providers: {
      anthropic: {
        tokens: Array.from({ length: 10 }, (_, index) => ({ label: `device-${index + 1}` }))
      }
    }
  })
  await signIn(page)
  await page.reload()
  await page.waitForLoadState('networkidle')
  await shot(page, '12-limit')

  await browser.close()
  await new Promise((resolve) => server.close(resolve))
  console.log(`screenshots in ${OUTPUT} (served ${PUBLIC_DIR})`)
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
