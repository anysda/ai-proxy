#!/usr/bin/env node
/**
 * Chrome DevTools HTTP stub for the local development stack.
 *
 * It emulates the three endpoints the panel API uses (`/json/list`,
 * `/json/activate/<id>`, `/json/close/<id>`) and mirrors the app-mode browser:
 * a unit restart replaces every tab with the page in the browser-url file, and
 * the `new-tab<TAB><url>` action on the browser FIFO opens another one.
 */
import { appendFileSync, constants, createReadStream, existsSync, openSync, readFileSync, statSync } from 'node:fs'
import { createServer } from 'node:http'
import { join } from 'node:path'
import { randomBytes } from 'node:crypto'

const root = process.env.ROOT
const port = Number(process.env.PORT ?? 19222)
if (!root) {
  console.error('stub_cdp: ROOT is required')
  process.exit(2)
}

const stateFile = join(root, 'state', 'ai-proxy-browser')
const urlFile = join(root, 'data', 'browser-url')
const actionFile = join(root, 'data', 'browser-action')
const actionLog = join(root, 'log', 'browser-actions.log')

let tabs = []
let lastSignature = ''
let restartTimer = null

function targetId() {
  return randomBytes(16).toString('hex').toUpperCase()
}

function pageTitle(url) {
  try {
    return new URL(url).hostname
  } catch {
    return url
  }
}

function page(url) {
  return { id: targetId(), title: pageTitle(url), url }
}

function readUrl() {
  try {
    return readFileSync(urlFile, 'utf8').trim()
  } catch {
    return ''
  }
}

function syncWithUnit() {
  const active = existsSync(stateFile)
  const signature = active ? `${statSync(stateFile).mtimeMs}:${readUrl()}` : ''
  if (!active) {
    tabs = []
    lastSignature = ''
    return
  }
  if (signature === lastSignature) return
  lastSignature = signature
  const url = readUrl()
  tabs = url ? [page(url)] : []
}

function sendJson(response, status, body) {
  const payload = JSON.stringify(body)
  response.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(payload)
  })
  response.end(payload)
}

function sendText(response, status, text) {
  response.writeHead(status, { 'content-type': 'text/plain; charset=utf-8' })
  response.end(text)
}

const server = createServer((request, response) => {
  const route = new URL(request.url, 'http://127.0.0.1').pathname
  syncWithUnit()
  if (route === '/json/version') {
    sendJson(response, 200, { Browser: 'ai-proxy-stub', 'Protocol-Version': '1.3' })
    return
  }
  if (route === '/json/list') {
    sendJson(
      response,
      200,
      tabs.map((tab) => ({ id: tab.id, type: 'page', title: tab.title, url: tab.url }))
    )
    return
  }
  const match = /^\/json\/(activate|close)\/([0-9A-Fa-f]{32})$/.exec(route)
  if (match === null) {
    sendText(response, 404, 'Not found')
    return
  }
  const [, action, id] = match
  const index = tabs.findIndex((tab) => tab.id.toLowerCase() === id.toLowerCase())
  if (index < 0) {
    sendText(response, 404, `No such target id: ${id}`)
    return
  }
  if (action === 'activate') {
    const [tab] = tabs.splice(index, 1)
    tabs.unshift(tab)
    sendText(response, 200, 'Target activated')
    return
  }
  tabs.splice(index, 1)
  sendText(response, 200, 'Target is closing')
})

function consumeActions() {
  let descriptor
  try {
    // O_RDWR keeps the FIFO readable between independent non-blocking API writes.
    descriptor = openSync(actionFile, constants.O_RDWR | constants.O_NONBLOCK)
  } catch {
    setTimeout(consumeActions, 250)
    return
  }
  const stream = createReadStream('', { fd: descriptor, autoClose: false })
  let buffer = ''
  stream.on('data', (chunk) => {
    buffer += chunk.toString('utf8')
    let end
    while ((end = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, end)
      buffer = buffer.slice(end + 1)
      handleAction(line)
    }
  })
  stream.on('error', () => setTimeout(consumeActions, 250))
}

function handleAction(line) {
  const [action, url] = line.split('\t')
  appendFileSync(actionLog, `${line}\n`)
  if (action !== 'new-tab' || !url || !/^https?:\/\//.test(url)) return
  tabs.unshift(page(url))
}

function watchUnit() {
  syncWithUnit()
  restartTimer = setTimeout(watchUnit, 300)
  restartTimer.unref()
}

watchUnit()
consumeActions()
server.listen(port, '127.0.0.1', () => {
  console.log(`CDP stub on http://127.0.0.1:${port}`)
})
