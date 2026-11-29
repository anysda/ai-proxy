import { expect, test } from '@playwright/test'
import { ORIGIN } from './constants'
import { resetStub, seedStub, signIn, stubState } from './helpers'

test.beforeEach(async ({ request }) => {
  await resetStub(request)
})

test('keeps Account the same height with a sign-in action or a plan', async ({ page, request }, testInfo) => {
  await seedStub(request, { providers: {
    anthropic: { account: { email: null, plan: null, status: 'Needs sign-in', status_message: null } },
    openai: { account: { email: 'owner@example.org', plan: 'prolite', status: 'Connected', status_message: null } }
  } })
  await signIn(page)
  const card = page.locator('.provider-card')
  await expect(card.getByText('No email')).toBeVisible()
  const signInHeight = await card.evaluate(el => el.offsetHeight)
  await page.getByRole('link', { name: 'OpenAI' }).click()
  await expect(card.getByText('prolite')).toBeVisible()
  const connectedHeight = await card.evaluate(el => el.offsetHeight)
  await testInfo.attach('account-heights', { body: `${signInHeight}px / ${connectedHeight}px`, contentType: 'text/plain' })
  expect(connectedHeight).toBe(signInHeight)
})

test('shows an empty Anthropic account and the copyable endpoint', async ({ page }) => {
  await signIn(page)
  await expect(page.getByText('No account connected')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Sign in', exact: true })).toBeVisible()
  await expect(page.getByText('Subscription account and client access')).toHaveCount(0)
  await expect(page.getByText(`${ORIGIN}/anthropic`)).toBeVisible()

  await page.getByRole('button', { name: 'Copy' }).click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(`${ORIGIN}/anthropic`)
})

test('shows a connected OpenAI account with its tokens', async ({ page, request }) => {
  await seedStub(request, {
    providers: {
      openai: {
        account: {
          email: 'owner@example.com',
          plan: 'plus',
          status: 'Connected',
          status_message: null
        },
        tokens: [{ label: 'codex-cli' }]
      }
    }
  })
  await signIn(page)
  await page.getByRole('link', { name: 'OpenAI' }).click()
  await expect(page).toHaveURL(/\/panel\/openai$/)
  await expect(page.getByRole('link', { name: 'OpenAI' })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByText('owner@example.com')).toBeVisible()
  await expect(page.getByText('plus')).toBeVisible()
  await expect(page.getByText('Connected', { exact: true })).toBeVisible()
  await expect(page.getByText('codex-cli')).toBeVisible()
  await expect(page.getByText('Subscription account and client access')).toHaveCount(0)
  await expect(page.getByText(`${ORIGIN}/openai/v1`)).toBeVisible()
  await page.getByRole('button', { name: 'Copy' }).click()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(`${ORIGIN}/openai/v1`)
  await expect(page.getByRole('button', { name: 'Reconnect' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Disconnect' })).toHaveCount(0)
})

test('shows the Needs sign-in status', async ({ page, request }) => {
  await seedStub(request, {
    providers: {
      anthropic: {
        account: {
          email: 'owner@example.com',
          plan: null,
          status: 'Needs sign-in',
          status_message: 'Please sign in again'
        },
        tokens: []
      }
    }
  })
  await signIn(page)
  await expect(page.getByText('Needs sign-in')).toBeVisible()
  await expect(page.getByText('Please sign in again')).toBeVisible()
  await expect(page.getByText('owner@example.com')).toBeVisible()
})

test('does not show redundant account actions', async ({ page, request }) => {
  await seedStub(request, {
    providers: {
      openai: {
        account: {
          email: 'owner@example.com',
          plan: 'plus',
          status: 'Connected',
          status_message: null
        },
        tokens: [{ label: 'codex-cli' }]
      }
    }
  })
  await signIn(page)
  await page.getByRole('link', { name: 'OpenAI' }).click()
  await expect(page.getByText('owner@example.com')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Reconnect' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Disconnect' })).toHaveCount(0)
  expect((await stubState(request)).tokens.openai.length).toBe(1)
})
