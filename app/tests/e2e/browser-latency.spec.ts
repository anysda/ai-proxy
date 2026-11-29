import { execFileSync, spawn } from 'node:child_process'
import { randomInt } from 'node:crypto'
import { once } from 'node:events'
import { existsSync } from 'node:fs'
import { mkdtemp, readFile, realpath, rm, symlink, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { connect } from 'node:net'
import { tmpdir } from 'node:os'
import { basename, join, resolve } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium, expect, test, type Page } from '@playwright/test'
import { PASSWORD } from './constants'
import { resetStub } from './helpers'

// Opt in with the current or baseline start.sh/xstartup directory and AIP_TEST_XTIGERVNC.
const templates = process.env.AIP_TEST_BROWSER_TEMPLATES
const xserver = process.env.AIP_TEST_XTIGERVNC ?? '/usr/bin/Xtigervnc'
const colors = ['#22cc44', '#cc2244', '#4422cc']

async function unusedPort() {
  const server = createServer().listen(0, '127.0.0.1')
  await once(server, 'listening')
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('Missing ephemeral port')
  await new Promise<void>(resolve => server.close(() => resolve()))
  return address.port
}

async function measureFrame(page: Page, event: string, index: number, dispatch: () => Promise<void>): Promise<number> {
  const rgb = colors[index % colors.length]!.match(/\w\w/g)!.map(v => Number.parseInt(v, 16))
  await page.evaluate(({ event, rgb }) => {
    performance.clearMeasures('input-to-frame')
    document.addEventListener(event, () => {
      const start = performance.now()
      function sample() {
        const canvas = document.querySelector<HTMLCanvasElement>('.remote-target canvas')
        if (canvas?.width === 1280) {
          const pixel = canvas.getContext('2d')!.getImageData(640, 400, 1, 1).data
          // Chromium's display profile and Tight JPEG can shift individual channels.
          if (rgb.every((v, i) => Math.abs(v - pixel[i]!) < 65)) {
            performance.measure('input-to-frame', { start, end: performance.now() })
            return
          }
        }
        requestAnimationFrame(sample)
      }
      requestAnimationFrame(sample)
    }, { capture: true, once: true })
  }, { event, rgb })
  await dispatch()
  const handle = await page.waitForFunction(() => performance.getEntriesByName('input-to-frame')[0]?.duration)
  return (await handle.jsonValue())!
}

test('local cold start and input to a changed remote Chromium frame', async ({ page, request, browserName }, info) => {
  test.skip(!templates || browserName !== 'chromium', 'Explicit local TigerVNC latency benchmark')
  const dir = await mkdtemp(join(tmpdir(), 'ai-proxy-frame-'))
  const display = randomInt(2000, 30000)
  const port = await unusedPort()
  const vnc = await unusedPort()
  const web = createServer((_req, res) => res.writeHead(200, { 'content-type': 'text/html' }).end(
    `<body bgcolor="${colors[0]}"><script>let n=0; for(const e of ['click','keydown']) `
    + `addEventListener(e,()=>document.body.bgColor=${JSON.stringify(colors)}[++n%3]);</script></body>`
  )).listen(0, '127.0.0.1')
  let unit: ReturnType<typeof spawn> | undefined
  let exited: Promise<unknown> | undefined
  try {
    await once(web, 'listening')
    const address = web.address()
    if (!address || typeof address === 'string') throw new Error('No local test page')
    expect(existsSync(xserver), 'Set AIP_TEST_XTIGERVNC to the local Xtigervnc binary').toBe(true)
    expect(existsSync(`/tmp/.X11-unix/X${display}`) || existsSync(`/tmp/.X${display}-lock`)).toBe(false)
    expect(port).not.toBe(vnc)
    for (const file of ['start.sh', 'xstartup']) {
      const source = await readFile(join(resolve(templates!), file), 'utf8')
      const script = source.replaceAll('/var/lib/ai-proxy/browser', `${dir}/browser`)
        .replaceAll('/etc/ai-proxy/browser-timezone', `${dir}/timezone`)
        .replaceAll('/opt/ai-proxy/browser', dir).replaceAll('/opt/google/chrome/google-chrome', `${dir}/chrome`)
        .replace('DISPLAY_NUMBER=1', `DISPLAY_NUMBER=${display}`).replace('VNC_PORT=5901', `VNC_PORT=${vnc}`)
        .replace('WEBSOCKET_PORT=8444', `WEBSOCKET_PORT=${port}`).replace('--remote-debugging-port=9222', '--remote-debugging-port=0')
      await writeFile(join(dir, file), script, { mode: 0o700 })
    }
    await symlink(resolve('../infra/templates/browser/russian-keysyms'), join(dir, 'russian-keysyms'))
    await symlink(resolve(xserver), join(dir, 'Xtigervnc'))
    await writeFile(join(dir, 'chrome'), '#!/bin/sh\nexec "$LOCAL_CHROME" --class=google-chrome '
      + '"--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1" "$@"\n', { mode: 0o700 })
    await writeFile(join(dir, 'browser-url'), `http://127.0.0.1:${address.port}/`)
    execFileSync('mkfifo', [join(dir, 'browser-action')])
    const state = { state: 'running', generation: 1, stream_url: `ws://127.0.0.1:${port}/websockify` }
    await resetStub(request)
    expect((await page.request.post('/api/login', { data: { password: PASSWORD } })).ok()).toBe(true)
    let ready = false
    for (const endpoint of ['browser', 'browser/heartbeat']) {
      await page.route(`**/api/${endpoint}`, route => route.fulfill({ json: ready ? state : { ...state, state: 'starting', stream_url: '' } }))
    }
    await page.route('**/api/browser/acquire', async route => {
      if (unit) return route.fulfill({ json: ready ? state : { ...state, state: 'starting', stream_url: '' } })
      unit = spawn(join(dir, 'start.sh'), [], { detached: true, stdio: 'ignore', env: {
        ...process.env, PATH: `${dir}:${process.env.PATH}`, LOCAL_CHROME: chromium.executablePath()
      } })
      exited = once(unit, 'exit')
      // Like the production API, return only after websockify opens its socket.
      await expect.poll(async () => {
        if (unit!.exitCode !== null) throw new Error('Browser supervisor exited')
        return new Promise<boolean>((resolve) => {
          const socket = connect(port, '127.0.0.1')
          socket.once('connect', () => { socket.destroy(); resolve(true) })
          socket.once('error', () => resolve(false))
        })
      }, { intervals: [10] }).toBe(true)
      ready = true
      await route.fulfill({ json: state })
    })
    await page.addInitScript(() => {
      const sample = () => {
        const canvas = document.querySelector<HTMLCanvasElement>('.remote-target canvas')
        if (canvas?.width === 1280) {
          const pixel = canvas.getContext('2d')!.getImageData(640, 400, 1, 1).data
          if (pixel[1]! - pixel[0]! > 70 && pixel[1]! - pixel[2]! > 55) {
            performance.mark('first-remote-frame')
            return
          }
        }
        requestAnimationFrame(sample)
      }
      requestAnimationFrame(sample)
    })
    await page.goto('/panel/browser')
    const cold = await page.waitForFunction(() => performance.getEntriesByName('first-remote-frame')[0]?.startTime)
    const coldMs = await cold.jsonValue()
    const canvas = page.locator('.remote-target canvas')
    const box = await canvas.boundingBox()
    if (!box) throw new Error('Missing real framebuffer')
    const keyMs: number[] = [], clickMs: number[] = []
    for (let i = 0; i < 32; i++) {
      // Avoid phase-locking every event to one animation frame.
      await delay(20 + (i * 31) % 83)
      const click = i % 2 === 0
      if (click) clickMs.push(await measureFrame(page, 'mousedown', i + 1, () => page.mouse.click(box.x + box.width / 2, box.y + box.height / 2)))
      else keyMs.push(await measureFrame(page, 'keydown', i + 1, () => page.keyboard.press('x')))
    }
    await info.attach('local-frame-latency-ms', { contentType: 'application/json', body: JSON.stringify({ coldMs, clickMs, keyMs }) })
  } finally {
    await page.close()
    if (unit?.pid && unit.exitCode === null && unit.signalCode === null) {
      process.kill(-unit.pid, 'SIGTERM')
      await exited
    }
    web.close()
    if (await realpath(dir) === join(await realpath(tmpdir()), basename(dir))) {
      await rm(dir, { recursive: true, force: true })
    }
  }
})
