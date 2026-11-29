import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { createServer } from 'node:http'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium, expect, test, type Browser, type Page } from '@playwright/test'
import { resetStub, seedStub, signIn, stubState } from './helpers'

test.beforeEach(async ({ request }) => {
  await resetStub(request)
})

async function openBrowser(page: Page): Promise<void> {
  await signIn(page)
  await page.getByRole('link', { name: 'Browser' }).click()
  await expect(page).toHaveURL(/\/panel\/browser$/)
}

async function expectRunning(page: Page): Promise<void> {
  const screen = page.getByTestId('remote-browser-screen')
  await expect(screen).toBeVisible({ timeout: 15_000 })
  await expect(screen.locator('canvas')).toHaveJSProperty('width', 1280, { timeout: 15_000 })
  await expect(screen.locator('.remote-overlay')).toBeHidden()
  for (const label of ['Start', 'Restart', 'Stop', 'Fullscreen']) {
    await expect(page.getByRole('button', { name: label, exact: true })).toHaveCount(0)
  }
  for (const text of [
    'Running',
    'Starting Chrome',
    'Stopped manually',
    'Browser stopped because of an error',
    'The browser session ended',
    'The browser failed to start'
  ]) {
    await expect(page.getByText(text, { exact: true })).toHaveCount(0)
  }
}

test('keeps remote tabs and heartbeat across panel navigation', async ({ page, request }) => {
  await page.clock.install()
  const leases = new Set<string>()
  page.on('request', req => {
    if (new URL(req.url()).pathname === '/api/browser/acquire') leases.add(req.postDataJSON().document_id)
  })
  await openBrowser(page)
  await expectRunning(page)
  await page.getByRole('button', { name: 'New tab' }).click()
  await expect(page.getByRole('tab')).toHaveCount(2)
  const before = await stubState(request)

  await page.getByRole('link', { name: 'Anthropic' }).click()
  await expect(page.getByRole('heading', { name: 'Account' })).toBeVisible()
  const renewed = page.waitForResponse(response => new URL(response.url()).pathname === '/api/browser/acquire')
  await page.clock.fastForward(30_000)
  expect((await renewed).ok()).toBe(true)
  await page.getByRole('link', { name: 'Browser' }).click()
  await expectRunning(page)
  await expect(page.getByRole('tab')).toHaveCount(2)
  expect(leases.size).toBe(1)
  expect((await stubState(request)).startRequests).toBe(1)
  expect(await stubState(request)).toMatchObject({ tabs: before.tabs, activeTab: before.activeTab, stopRequests: 0 })
})

test('shows the cold toolbar and preserves an address draft when the real tab arrives', async ({ page, request }) => {
  let release!: () => void
  const hold = new Promise<void>((resolve) => { release = resolve })
  await page.route('**/api/browser/acquire', async (route) => { await hold; await route.continue() })
  const address = page.getByLabel('Address or search')
  try {
    await openBrowser(page)
    await expect(page.getByRole('tab', { name: /DuckDuckGo.*Starting/ })).toBeDisabled()
    await expect(page.getByTestId('remote-browser-screen')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Reload' })).toBeDisabled()
    await expect(address).toHaveValue('https://duckduckgo.com/')
    await address.fill('example.org')
    await address.press('Enter')
    await address.blur()
  } finally {
    release()
  }
  await expect(page.getByRole('tab', { selected: true })).toBeEnabled()
  await expect(address).toHaveValue('example.org')
  expect((await stubState(request)).navigateRequests).toBe(0)
  await address.press('Enter')
  await expect(address).toHaveValue('https://example.org')
})

test('paints the RFB website even while tab metadata is unavailable', async ({ page }, testInfo) => {
  await signIn(page)
  await page.route('**/api/browser/tabs', (route) => route.fulfill({ json: { tabs: [], active: null } }))
  await page.getByRole('link', { name: 'Browser' }).evaluate((link) => {
    link.addEventListener('click', () => performance.mark('browser-click'), { once: true })
  })
  await page.getByRole('link', { name: 'Browser' }).click()
  const sample = await page.waitForFunction(() => {
    const canvas = document.querySelector<HTMLCanvasElement>('.remote-target canvas')
    const pixel = canvas?.getContext('2d')?.getImageData(100, 145, 1, 1).data
    if (pixel?.[1] !== 220 || pixel[3] !== 255) return false
    return performance.measure('browser-click-to-RFB-pixels', 'browser-click').duration
  })
  await testInfo.attach('click-to-stub-frame-ms', { body: String(await sample.jsonValue()), contentType: 'text/plain' })
})

test('shows the active tab and adds tabs through the API', async ({ page, request }) => {
  await openBrowser(page)
  await expectRunning(page)

  const tabs = page.getByRole('tab')
  await expect(tabs).toHaveCount(1)
  await expect(tabs.first()).toHaveAttribute('aria-selected', 'true')
  await expect(tabs.first()).toContainText('duckduckgo.com')

  await page.getByRole('button', { name: 'New tab' }).click()
  await expect.poll(async () => (await stubState(request)).addTabRequests).toBe(1)
  await expect(tabs).toHaveCount(2)
  await expect(tabs.nth(1)).toHaveAttribute('aria-selected', 'true')

  await tabs.first().click()
  await expect.poll(async () => (await stubState(request)).activateTabRequests).toBe(1)
  await expect(tabs.first()).toHaveAttribute('aria-selected', 'true')
})

test('opens each shortcut in a new remote tab without contacting its site locally', async ({ page, context }) => {
  const external: string[] = []
  const origin = new URL(test.info().project.use.baseURL!).origin
  await context.route(/^https?:\/\//, (route) => {
    if (new URL(route.request().url()).origin === origin) return route.continue()
    external.push(route.request().url())
    return route.abort()
  })
  await openBrowser(page)
  const tabs = page.getByRole('tab')
  const address = page.getByLabel('Address or search')
  let count = 1
  for (const [name, url] of [['Gmail', 'https://mail.google.com/'], ['Claude', 'https://claude.ai/'], ['ChatGPT', 'https://chatgpt.com/']] as const) {
    const button = page.getByRole('button', { name, exact: true })
    await expect(button.locator('img')).toHaveJSProperty('complete', true)
    expect(await button.locator('img').evaluate((img) => img.naturalWidth)).toBeGreaterThan(0)
    await button.click()
    await expect(tabs).toHaveCount(++count)
    await expect(page.getByRole('tab', { selected: true })).toHaveAttribute('title', url)
    await expect(address).toHaveValue(url)
  }
  const widths = await page.locator('.btab').evaluateAll((items) => items.map((el) => el.getBoundingClientRect().width))
  expect(new Set(widths).size).toBe(1)
  await tabs.first().click()
  await expect(address).toHaveValue('https://duckduckgo.com/')
  expect(context.pages()).toHaveLength(1)
  expect(external).toEqual([])
})

test('keeps shortcuts at the right above Back, Reload and the address', async ({ page }) => {
  await openBrowser(page)
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 800 })
    const button = (name: string) => page.getByRole('button', { name, exact: true })
    const [tabs, add, gmail, chatgpt, back, reload, address] = await Promise.all([
      page.getByRole('tablist'), button('New tab'), button('Gmail'), button('ChatGPT'), button('Back'), button('Reload'), page.getByLabel('Address or search')
    ].map((item) => item.evaluate((el) => el.getBoundingClientRect().toJSON() as DOMRect)))
    expect(add!.left).toBeGreaterThanOrEqual(tabs!.right)
    expect(gmail!.left).toBeGreaterThan(add!.right)
    expect(chatgpt!.top).toBe(add!.top)
    expect(chatgpt!.right).toBeCloseTo(address!.right, 0)
    expect(back!.top).toBeGreaterThan(add!.bottom)
    expect(back!.right).toBeLessThan(reload!.left)
    expect(reload!.right).toBeLessThan(address!.left)
  }
})

test('goes back and reloads the active remote tab without leaving the panel', async ({ page }) => {
  await openBrowser(page)
  await expect(page.getByRole('tab', { selected: true })).toBeEnabled()
  const address = page.getByLabel('Address or search')
  await address.fill('example.com')
  await address.press('Enter')
  await expect(address).toHaveValue('https://example.com')
  await page.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(address).toHaveValue('https://duckduckgo.com/')
  const [response] = await Promise.all([
    page.waitForResponse((res) => res.url().endsWith('/api/browser/reload') && res.request().method() === 'POST'),
    page.getByRole('button', { name: 'Reload', exact: true }).click()
  ])
  expect(response.ok()).toBe(true)
  await expect(address).toHaveValue('https://duckduckgo.com/')
  await expect(page).toHaveURL(/\/panel\/browser$/)
})

test('a late poll cannot switch back after a tab action', async ({ page }) => {
  await openBrowser(page)
  const tabs = page.getByRole('tab')
  await expect(page.getByRole('tab', { selected: true })).toBeEnabled()
  let release!: () => void
  const hold = new Promise<void>((resolve) => { release = resolve })
  let sampled!: () => void
  const captured = new Promise<void>((resolve) => { sampled = resolve })
  await page.route('**/api/browser/tabs', async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    const response = await route.fetch()
    sampled()
    await hold
    await route.fulfill({ response })
  })
  await captured
  try {
    await page.getByRole('button', { name: 'New tab' }).click()
    await expect(tabs.nth(1)).toHaveAttribute('aria-selected', 'true')
  } finally {
    release()
  }
  await page.waitForLoadState('networkidle')
  expect(await tabs.count()).toBe(2)
  expect(await tabs.nth(1).getAttribute('aria-selected')).toBe('true')
})

test('navigates to a bare domain over https', async ({ page, request }) => {
  await openBrowser(page)
  await expectRunning(page)

  const address = page.getByLabel('Address or search')
  await address.fill('example.com')
  await address.press('Enter')
  await expect.poll(async () => (await stubState(request)).lastNavigatedUrl).toBe('https://example.com')
  await expect(address).toHaveValue('https://example.com')
})

test('searches for text that is not a domain', async ({ page, request }) => {
  await openBrowser(page)
  await expectRunning(page)

  const address = page.getByLabel('Address or search')
  await address.fill('hello world')
  await address.press('Enter')
  await expect.poll(async () => (await stubState(request)).lastNavigatedUrl).toBe(
    'https://duckduckgo.com/?q=hello%20world'
  )
})

test('restores the current address on Escape', async ({ page }) => {
  await openBrowser(page)
  await expectRunning(page)

  const address = page.getByLabel('Address or search')
  await expect(address).toHaveValue('https://duckduckgo.com/')
  await address.fill('something else')
  await address.press('Escape')
  await expect(address).toHaveValue('https://duckduckgo.com/')
})

test('closes a tab and replaces the last one with a new active DuckDuckGo target', async ({ page, request }) => {
  await openBrowser(page)
  await expectRunning(page)
  await page.getByRole('button', { name: 'New tab' }).click()
  await expect(page.getByRole('tab')).toHaveCount(2)

  await page.getByRole('button', { name: /Close/ }).nth(1).click()
  await expect.poll(async () => (await stubState(request)).closeTabRequests).toBe(1)
  await expect(page.getByRole('tab')).toHaveCount(1)
  const address = page.getByLabel('Address or search')
  await address.fill('example.org')
  await address.press('Enter')
  await expect(address).toHaveValue('https://example.org')
  const old = (await stubState(request)).activeTab
  await page.getByRole('button', { name: /Close/ }).click()
  await expect(address).toHaveValue('https://duckduckgo.com/')
  const state = await stubState(request)
  expect(state.closeTabRequests).toBe(2)
  expect(state.activeTab).not.toBe(old)
  expect(state.tabs.map(({ id }) => id)).toEqual([state.activeTab])
  await expect(page.getByRole('tab', { selected: true })).toHaveAttribute('title', 'https://duckduckgo.com/')
})

test('retries after the RFB connection is lost', async ({ page, request }) => {
  await openBrowser(page)
  await expectRunning(page)
  await request.post('/__test/disconnect-stream')

  const screen = page.getByTestId('remote-browser-screen')
  await expect(screen.getByText('Connection lost')).toBeVisible()
  await screen.getByRole('button', { name: 'Retry' }).click()
  await expect(screen.getByText('Connection lost')).toBeHidden()
  await expect(screen.locator('canvas')).toHaveJSProperty('width', 1280)
})

test('restarts silently when the browser session ends', async ({ page, request }) => {
  await openBrowser(page)
  await expectRunning(page)
  await request.post('/__test/seed', { data: { browserState: { state: 'stopped' } } })
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))

  await expectRunning(page)
  expect((await stubState(request)).startRequests).toBe(2)
})

test('keeps the website stage at a fixed 16:10 aspect ratio', async ({ page }) => {
  await openBrowser(page)
  await expectRunning(page)

  for (const size of [
    { width: 1440, height: 900 },
    { width: 1280, height: 800 },
    { width: 720, height: 1100 }
  ]) {
    await page.setViewportSize(size)
    const box = await page.locator('.browser-stage').boundingBox()
    expect(box).not.toBeNull()
    const ratio = box!.width / box!.height
    expect(ratio).toBeGreaterThan(1.58)
    expect(ratio).toBeLessThan(1.62)
  }
})

const russian = 'абвгдеёжзийклмнопрстуфхцчшщъыьэюя'
const mixedText = `${russian} ${russian.toUpperCase()} Latin`

test('sends the entire Russian alphabet as RFB keysyms without swallowing р or Р', async ({ page, request }) => {
  await openBrowser(page)
  await expectRunning(page)
  await page.locator('.remote-target canvas').evaluate((canvas, text) => {
    for (const key of text) {
      for (const type of ['keydown', 'keyup']) {
        canvas.dispatchEvent(new KeyboardEvent(type, { key, code: 'KeyH', bubbles: true, cancelable: true }))
      }
    }
  }, mixedText)
  const koi8 = new TextDecoder('koi8-r') // X11 Cyrillic symbols use the KOI8-R low byte.
  await expect.poll(async () => (await stubState(request)).keyEvents.filter((e) => e.down).map(({ keysym }) =>
    keysym < 128 ? String.fromCharCode(keysym) : koi8.decode(Uint8Array.of(keysym & 0xff))
  ).join('')).toBe(mixedText)
})

test('copies text in both directions over RFB', async ({ page, request }) => {
  await openBrowser(page)
  await expectRunning(page)
  const localText = `${mixedText} local`
  await page.evaluate((value) => navigator.clipboard.writeText(value), localText)
  await page.getByTestId('remote-browser-screen').click()
  await page.keyboard.press('Control+V')
  await expect.poll(async () => (await stubState(request)).lastClipboardText).toBe(localText)

  const remoteText = `${mixedText} remote`
  await request.post('/__test/send-clipboard', { data: { text: remoteText } })
  // Firefox permits a user paste, but not an unattended clipboard read.
  await page.evaluate(() => {
    const input = document.createElement('textarea')
    input.id = 'clipboard-probe'
    document.body.append(input)
  })
  const probe = page.locator('#clipboard-probe')
  await expect.poll(async () => {
    await probe.fill('')
    await probe.press('Control+v')
    return probe.inputValue()
  }).toBe(remoteText)
})

test('forwards a dispatched paste event to the remote browser', async ({ page, request }) => {
  await openBrowser(page)
  await expectRunning(page)
  await page.getByTestId('remote-browser-screen').click()
  await page.evaluate(() => {
    const data = new DataTransfer()
    data.setData('text/plain', 'dispatched-paste-text')
    const event = new ClipboardEvent('paste', { bubbles: true, cancelable: true })
    // Firefox ignores clipboardData in the event init; define it on the instance.
    Object.defineProperty(event, 'clipboardData', { value: data })
    document.querySelector('.paste-area')?.dispatchEvent(event)
  })
  await expect.poll(async () => (await stubState(request)).lastClipboardText).toBe('dispatched-paste-text')
})

test('reads the clipboard when no paste event follows the keydown', async ({ page, request }) => {
  await openBrowser(page)
  await expectRunning(page)
  const text = 'fallback-clipboard-text'
  await page.evaluate((value) => navigator.clipboard.writeText(value), text)
  await page.getByTestId('remote-browser-screen').click()
  await page.evaluate(() => {
    const canvas = document.querySelector('[data-testid="remote-browser-screen"] canvas')
    canvas?.dispatchEvent(new KeyboardEvent('keydown', { key: 'м', code: 'KeyV', ctrlKey: true, bubbles: true, cancelable: true }))
  })
  await expect.poll(async () => (await stubState(request)).lastClipboardText).toBe(text)
  // The forwarded text is followed by a remote Ctrl+V key sequence.
  await expect.poll(async () => (await stubState(request)).keyEvents).toEqual([
    { keysym: 0xffe3, down: true },
    { keysym: 0x76, down: true },
    { keysym: 0x76, down: false },
    { keysym: 0xffe3, down: false }
  ])
})

test('releases on VPN reload, prewarms again, and releases on document unload', async ({ page, request, browserName }) => {
  await signIn(page, 'VPN')
  await expect.poll(async () => (await stubState(request)).browserState).toBe('running')
  const acquired = page.waitForResponse(response => new URL(response.url()).pathname === '/api/browser/acquire')
  await page.reload()
  expect((await acquired).ok()).toBe(true)
  await expect.poll(async () => (await stubState(request)).browserState).toBe('running')
  // Closing the final automated Firefox/WebKit tab can discard queued beacons.
  // A cross-document navigation exercises actual pagehide on those engines.
  if (browserName === 'chromium') await page.close({ runBeforeUnload: true })
  else await page.goto('about:blank')
  await expect.poll(async () => (await stubState(request)).browserState).toBe('stopped')
})

test('releases the document while its initial browser acquisition is pending', async ({ page, request }) => {
  await seedStub(request, { browser: { startDelayMs: 2_000 } })
  await signIn(page, 'VPN')
  await expect.poll(async () => (await stubState(request)).browserState).toBe('starting')
  await page.goto('about:blank')
  await expect.poll(async () => (await stubState(request)).browserState).toBe('stopped')
})

type PopupState = {
  cdpPort: number
  actions: string[]
  active: string | null
  tabs: Array<{ id: string; url: string }>
}

// The helper runs the production manager against real Chrome under Xvfb. Its
// stdout is a stream of tab snapshots; the FIFO consumer mirrors start.sh.
const POPUP_HELPER = String.raw`
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, "src")
from ai_proxy_api.browser import BrowserManager
from ai_proxy_api.cdp import CdpClient
from ai_proxy_api.settings import Settings

chrome, gmail_url = sys.argv[1:]
running = True

def stop(*_args):
    global running
    running = False

signal.signal(signal.SIGTERM, stop)

class Systemctl:
    active = False
    def restart(self, _unit):
        self.active = True
    def stop(self, _unit):
        self.active = False
    def is_active(self, _unit):
        return self.active
    def result(self, _unit):
        return "success"

class Probe:
    def wait_ready(self, _host, _port, _timeout):
        return True

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    profile = root / "profile"
    settings = Settings.from_env({
        "AI_PROXY_IP": "127.0.0.1",
        "AI_PROXY_DB": str(root / "panel.db"),
        "AI_PROXY_BROWSER_URL_FILE": str(root / "browser-url"),
    })
    os.mkfifo(settings.browser_action_file)
    # Match Playwright's CI-friendly process settings; production Chrome keeps its sandbox.
    base = [
        chrome,
        "--no-sandbox",
        "--disable-dev-shm-usage",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--no-proxy-server",
        "--host-resolver-rules=MAP *.fixture 127.0.0.1",
        "--remote-debugging-port=0",
        "--remote-debugging-address=127.0.0.1",
        "--window-size=1280,800",
    ]
    process = subprocess.Popen(base + [f"--app={gmail_url}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    actions = []

    def consume_actions():
        descriptor = os.open(settings.browser_action_file, os.O_RDWR)
        buffer = b""
        while True:
            buffer += os.read(descriptor, 4096)
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                action, url = line.decode().split("\t", 1)
                if action == "new-tab":
                    actions.append(url)
                    subprocess.Popen(base + [f"--app={url}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    threading.Thread(target=consume_actions, daemon=True).start()
    manager = None
    try:
        deadline = time.monotonic() + 15
        while True:
            try:
                cdp_port = int((profile / "DevToolsActivePort").read_text().splitlines()[0])
                break
            except (OSError, IndexError, ValueError):
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Chrome did not publish its DevTools port")
                time.sleep(0.05)
        manager = BrowserManager(settings, Systemctl(), Probe(), CdpClient(f"http://127.0.0.1:{cdp_port}"))
        manager.start(gmail_url)
        previous = ""
        while running:
            view = manager.tabs()
            state = {
                "cdpPort": cdp_port,
                "actions": actions,
                "active": view.active,
                "tabs": [{"id": tab.id, "url": tab.url} for tab in view.tabs],
            }
            encoded = json.dumps(state)
            if encoded != previous:
                print(encoded, flush=True)
                previous = encoded
            time.sleep(0.05)
    finally:
        if manager is not None:
            manager.stop()
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
`

test('opens Gmail target=_blank and window.open links as active app tabs in real Chrome', async ({ browserName }) => {
  test.skip(browserName !== 'chromium', 'This backend regression launches Chromium directly')
  let fixturePort = 0
  const fixture = createServer((request, response) => {
    response.setHeader('content-type', 'text/html; charset=utf-8')
    if (request.url?.startsWith('/gmail')) {
      response.end(`<!doctype html><title>Gmail</title>
        <base href="http://anthropic.fixture:${fixturePort}/">
        <main aria-label="Inbox"><article aria-label="Anthropic notification">
        <a href="http://anthropic.fixture:${fixturePort}/anthropic" target="_blank" rel="noreferrer">Open Anthropic</a>
        <button id="window-open">Open Anthropic settings</button>
        <script>document.querySelector('#window-open').addEventListener('click', () => {
          window.open('anthropic-settings', '_blank')
        })</script></article></main>`)
      return
    }
    response.end('<!doctype html><title>Anthropic</title><h1>Anthropic</h1>')
  })
  await new Promise<void>((resolve) => fixture.listen(0, '127.0.0.1', resolve))
  const address = fixture.address()
  if (address === null || typeof address === 'string') throw new Error('Gmail fixture did not start')
  fixturePort = address.port
  const gmailUrl = `http://gmail.fixture:${fixturePort}/gmail`
  const anthropicUrl = `http://anthropic.fixture:${fixturePort}/anthropic`
  const windowUrl = `http://anthropic.fixture:${fixturePort}/anthropic-settings`
  const repo = fileURLToPath(new URL('../../..', import.meta.url))
  const localPython = join(repo, 'api/.venv/bin/python')
  const python = existsSync(localPython) ? localPython : 'python'
  const helper = spawn('xvfb-run', ['-a', python, '-u', '-c', POPUP_HELPER, chromium.executablePath(), gmailUrl], {
    cwd: join(repo, 'api'),
    stdio: ['ignore', 'pipe', 'pipe']
  })
  const helperExit = new Promise<void>((resolve) => helper.once('exit', () => resolve()))
  let latest: PopupState | undefined
  let stdout = ''
  let helperErrors = ''
  helper.stderr.on('data', (chunk) => { helperErrors += String(chunk) })
  helper.stdout.on('data', (chunk) => {
    stdout += String(chunk)
    const lines = stdout.split('\n')
    stdout = lines.pop() ?? ''
    for (const line of lines) if (line) latest = JSON.parse(line) as PopupState
  })
  let remote: Browser | undefined
  try {
    await expect.poll(() => latest?.cdpPort ?? null, { timeout: 15_000 }).not.toBeNull()
    remote = await chromium.connectOverCDP(`http://127.0.0.1:${latest!.cdpPort}`)
    const pages = () => remote!.contexts().flatMap((context) => context.pages())
    await expect.poll(() => pages().some((page) => page.url() === gmailUrl)).toBe(true)
    const gmail = pages().find((page) => page.url() === gmailUrl)!

    await gmail.getByRole('link', { name: 'Open Anthropic' }).click()
    await expect.poll(() => latest?.actions ?? []).toEqual([anthropicUrl])
    await expect.poll(() => latest?.tabs.find((tab) => tab.id === latest.active)?.url).toBe(anthropicUrl)
    expect(latest!.tabs.map((tab) => tab.url)).toEqual([gmailUrl, anthropicUrl])

    await gmail.bringToFront()
    await gmail.reload()
    await gmail.getByRole('button', { name: 'Open Anthropic settings' }).click()
    await expect.poll(() => latest?.actions ?? []).toEqual([anthropicUrl, windowUrl])
    await expect.poll(() => latest?.tabs.find((tab) => tab.id === latest.active)?.url).toBe(windowUrl)
    expect(latest!.tabs.map((tab) => tab.url)).toEqual([gmailUrl, anthropicUrl, windowUrl])
  } catch (error) {
    throw new Error(`${error instanceof Error ? error.message : String(error)}\n${JSON.stringify(latest)}\n${helperErrors}`, { cause: error })
  } finally {
    helper.kill()
    await helperExit
    fixture.closeAllConnections()
    await new Promise<void>((resolve) => fixture.close(() => resolve()))
  }
})
