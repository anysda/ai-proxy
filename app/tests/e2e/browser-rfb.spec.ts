import { execFileSync, spawn } from 'node:child_process'
import { once } from 'node:events'
import { existsSync } from 'node:fs'
import { mkdtemp, rmdir, unlink } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { chromium, expect, test } from '@playwright/test'
import { resetStub, signIn } from './helpers'

const xserver = process.env.AIP_TEST_XTIGERVNC ?? '/usr/bin/Xtigervnc'

test('Russian typing, paste and copy survive the real X11 selection and focused Chromium field', async ({ page, request, browserName }) => {
  test.skip(browserName !== 'chromium' || !existsSync(xserver), 'Requires the browser unit’s TigerVNC package')
  const dir = await mkdtemp(join(tmpdir(), 'ai-proxy-rfb-'))
  const socketPath = join(dir, 'rfb.sock')
  // Auto-allocate an X display; expose RFB only inside the private fixture directory.
  const server = spawn(xserver, ['-displayfd', '1', '-geometry', '1280x800', '-depth', '24', '-nolisten', 'tcp',
    '-rfbport', '-1', '-rfbunixpath', socketPath, '-SecurityTypes', 'None', '-RawKeyboard=0', '-SendPrimary=0', '-noreset'],
  { stdio: ['ignore', 'pipe', 'inherit'] })
  const exited = once(server, 'exit')
  try {
    const display = await Promise.race([once(server.stdout, 'data').then(([line]) => String(line).trim()),
      exited.then(() => { throw new Error('TigerVNC exited before creating its private display') })])
    if (!/^\d+$/.test(display)) throw new Error('Missing X11 display number')
    execFileSync('xmodmap', ['-display', `:${display}`, '../infra/templates/browser/russian-keysyms'])
    const probe = createServer()
    probe.listen(0, '127.0.0.1')
    await once(probe, 'listening')
    const address = probe.address()
    if (!address || typeof address === 'string') throw new Error('Missing port')
    await new Promise<void>((resolve) => probe.close(() => resolve()))
    const bridge = spawn('websockify', [`--unix-target=${socketPath}`, `127.0.0.1:${address.port}`])
    const bridgeExit = once(bridge, 'exit')
    const env = { ...process.env, DISPLAY: `:${display}` }
    const wm = spawn('matchbox-window-manager', ['-use_titlebar', 'no'], { env, stdio: 'ignore' })
    const wmExit = once(wm, 'exit')
    try {
      const remote = await chromium.launch({ headless: false, env, args: ['--ozone-platform=x11', '--kiosk'] })
      try {
        const site = await remote.newPage({ viewport: null })
        await site.setContent('<textarea aria-label="Message" style="position:fixed;inset:0;width:100%;height:100%;background:#24c848"></textarea>')
        const field = site.getByLabel('Message')
        await site.bringToFront()
        await page.route('**/api/browser{,/*}', async (route) => {
          const response = await route.fetch()
          const body = await response.json()
          if ('stream_url' in body) body.stream_url = `ws://127.0.0.1:${address.port}/websockify`
          await route.fulfill({ response, json: body })
        })
        await resetStub(request)
        await signIn(page)
        await page.getByRole('link', { name: 'Browser' }).click()
        const canvas = page.locator('.remote-target canvas')
        await expect(canvas).toHaveJSProperty('width', 1280)
        await expect(page.locator('.remote-overlay')).toBeHidden()
        // A DOM focus call does not give Chrome's native X11 window keyboard focus.
        // Click through the live framebuffer just as the owner does before typing.
        // Connection/geometry alone can be ready while the desktop is still blank.
        await expect.poll(() => canvas.evaluate((el) => {
          const frame = el as HTMLCanvasElement
          const [r, g, b] = frame.getContext('2d')!.getImageData(frame.width / 2, frame.height / 2, 1, 1).data
          return g! > 150 && g! - r! > 70 && g! - b! > 55
        })).toBe(true)
        await canvas.click()
        await expect(field).toBeFocused()
        await canvas.press('x')
        await expect(field).toHaveValue('x')
        await canvas.press('Backspace')
        const russian = 'абвгдеёжзийклмнопрстуфхцчшщъыьэюя'
        const text = `${russian} ${russian.toUpperCase()} Latin`
        await canvas.evaluate((el, value) => {
          for (const key of value) {
            for (const type of ['keydown', 'keyup']) {
              el.dispatchEvent(new KeyboardEvent(type, { key, code: 'KeyH', bubbles: true, cancelable: true }))
            }
          }
        }, text)
        await expect(field).toHaveValue(text)
        await canvas.press('Control+a')
        await canvas.press('Control+c')
        await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(text)
        const pasted = `${text}\n${text}`
        await page.evaluate((value) => navigator.clipboard.writeText(value), pasted)
        await canvas.press('Control+v')
        await expect(field).toHaveValue(pasted)

        // One large local wheel event must deliver multiple remote notches, not one.
        await site.setContent('<main style="height:10000px"></main>')
        await canvas.hover()
        await page.mouse.wheel(0, 300)
        await expect.poll(() => site.evaluate(() => window.scrollY)).toBeGreaterThan(200)
      } finally {
        await remote.close()
      }
    } finally {
      bridge.kill()
      wm.kill()
      await Promise.all([bridgeExit, wmExit])
    }
  } finally {
    server.kill()
    await exited
    if (existsSync(socketPath)) await unlink(socketPath)
    await rmdir(dir)
  }
})
