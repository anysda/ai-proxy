/**
 * Stand-in for the panel API during panel tests.
 *
 * Serves the generated SPA from `.output/public` on one origin together with the
 * HTTP API from the Lead contract, so the panel runs exactly as it does behind
 * Caddy. Test-only `/__test/*` endpoints seed and inspect the stub state.
 */
import { execFileSync } from 'node:child_process'
import { createReadStream, existsSync } from 'node:fs'
import path from 'node:path'
import http from 'node:http'
import { fileURLToPath } from 'node:url'
import { attachRfbServer, closeRfbConnections, sendRfbClipboard } from './rfb-server.mjs'

const HERE = path.dirname(fileURLToPath(import.meta.url))
export const PANEL_DIR = path.resolve(HERE, '..', '..')
export const PUBLIC_DIR = path.join(PANEL_DIR, '.output', 'public')

export const PASSWORD = process.env.STUB_PASSWORD ?? 'TestPassword1234567890123'

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.txt': 'text/plain; charset=utf-8'
}

const DEFAULT_OAUTH = { mode: 'done', pendingPolls: 1, message: 'Sign-in failed' }
const DEFAULT_BROWSER = { startDelayMs: 400, readyPolls: 1 }
const DEFAULT_TAB_URL = 'https://duckduckgo.com/'

// Fixed Reality stand-ins from the contract: the panel only embeds them in the
// vless link, so test values are enough and no real key material is involved.
const VPN_IP = '203.0.113.10'
const VPN_PORT = 443
const VPN_PUBLIC_KEY = 'cHVia2V5LXN0dWItZm9yLXBhbmVsLXRlc3RzLW9ubHkAAA'
const VPN_SHORT_ID = '0123456789abcdef'

/** The API response shape: the UUID lives only inside the vless link. */
function publicVpnKey(key) {
  return {
    id: key.id,
    label: key.label,
    created_at: key.created_at,
    rotated_at: key.rotated_at
  }
}

function vpnConfig(uuid) {
  const query = [
    'encryption=none',
    'security=reality',
    'sni=www.nvidia.com',
    'fp=chrome',
    `pbk=${VPN_PUBLIC_KEY}`,
    `sid=${VPN_SHORT_ID}`,
    'type=tcp'
  ].join('&')
  return `vless://${uuid}@${VPN_IP}:${VPN_PORT}?${query}#ai-proxy`
}

export function createState() {
  return {
    sessions: new Set(),
    sessionSeq: 0,
    password: PASSWORD,
    providers: {
      anthropic: { account: null, tokens: [] },
      openai: { account: null, tokens: [] }
    },
    tokenSeq: 0,
    oauth: null,
    oauthSeq: 0,
    scenario: {
      oauth: { ...DEFAULT_OAUTH },
      browser: { ...DEFAULT_BROWSER }
    },
    browser: { state: 'stopped', readyPolls: 0, generation: 0 },
    documents: new Set(),
    released: new Set(),
    panelGeneration: null,
    panelReady: null,
    vpnKeys: [],
    vpnKeySeq: 0,
    tabs: [],
    activeTab: null,
    tabSeq: 0,
    lastNavigatedUrl: null,
    lastClipboardText: '',
    keyEvents: [],
    counters: { start: 0, stop: 0, heartbeat: 0, password: 0, tabAdd: 0, tabActivate: 0, tabClose: 0, navigate: 0 }
  }
}

export const stub = createState()

export function resetState() {
  closeRfbConnections()
  Object.assign(stub, createState())
}

export function seedState(seed) {
  if (seed.oauth) stub.scenario.oauth = { ...stub.scenario.oauth, ...seed.oauth }
  if (seed.browser) stub.scenario.browser = { ...stub.scenario.browser, ...seed.browser }
  if (seed.browserState) stub.browser = { ...stub.browser, ...seed.browserState }
  if (seed.vpnKeys) {
    stub.vpnKeys = seed.vpnKeys.map((key) => ({
      id: ++stub.vpnKeySeq,
      label: key.label,
      uuid: key.uuid ?? crypto.randomUUID(),
      created_at: key.created_at ?? new Date().toISOString(),
      rotated_at: key.rotated_at ?? null
    }))
  }
  if (seed.providers) {
    for (const provider of ['anthropic', 'openai']) {
      const incoming = seed.providers[provider]
      if (!incoming) continue
      if (incoming.account !== undefined) stub.providers[provider].account = incoming.account
      if (incoming.usage) stub.providers[provider].usage = incoming.usage
      if (incoming.tokens) {
        stub.providers[provider].tokens = incoming.tokens.map((token) => ({
          id: ++stub.tokenSeq,
          label: token.label,
          prefix: token.prefix ?? `sk-${provider.slice(0, 3)}-${randomSuffix()}`,
          created_at: token.created_at ?? new Date().toISOString(),
          rotated_at: token.rotated_at ?? null
        }))
      }
    }
  }
}

function randomSuffix() {
  return Math.random().toString(36).slice(2, 10)
}

function tokenSecret(token, origin) {
  return {
    id: token.id,
    prefix: token.prefix,
    token: `sk-${token.id}-${randomSuffix()}${randomSuffix()}`,
    endpoint: `${origin}/${token.provider === 'openai' ? 'openai/v1' : 'anthropic'}`
  }
}

export function resetStub() {
  resetState()
}

function readBody(request) {
  return new Promise((resolve) => {
    const chunks = []
    request.on('data', (chunk) => chunks.push(chunk))
    request.on('end', () => {
      if (chunks.length === 0) return resolve({})
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString('utf8')))
      } catch {
        resolve({})
      }
    })
  })
}

function sendJson(response, status, body, headers = {}) {
  const payload = JSON.stringify(body)
  response.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'content-length': Buffer.byteLength(payload),
    ...headers
  })
  response.end(payload)
}

function sendEmpty(response, status, headers = {}) {
  response.writeHead(status, headers)
  response.end()
}

function cookieValue(request, name) {
  const header = request.headers.cookie ?? ''
  for (const part of header.split(';')) {
    const [key, ...rest] = part.trim().split('=')
    if (key === name) return rest.join('=')
  }
  return null
}

function isAuthenticated(request) {
  const token = cookieValue(request, 'ai_proxy_session')
  return token !== null && stub.sessions.has(token)
}

function originOf(request) {
  return `http://${request.headers.host ?? '127.0.0.1'}`
}

function browserView(request) {
  return {
    state: stub.browser.state,
    stream_url: `${originOf(request)}/websockify`,
    generation: stub.browser.generation
  }
}

function tabTitle(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return ''
  }
}

function makeTab(url) {
  return { id: `tab-${++stub.tabSeq}`, title: tabTitle(url), url, history: [] }
}

function resetTabs() {
  stub.tabs = [makeTab(DEFAULT_TAB_URL)]
  stub.activeTab = stub.tabs[0].id
}

function clearTabs() {
  stub.tabs = []
  stub.activeTab = null
}

function finishOAuth() {
  stub.oauth = null
  if (!stub.documents.size && stub.panelGeneration === stub.browser.generation) {
    stub.counters.stop += 1
    stub.browser.state = 'stopped'
    stub.panelGeneration = null
    clearTabs()
  }
}

function tabsView() {
  return { active: stub.activeTab, tabs: stub.tabs.map(({ id, title, url }) => ({ id, title, url })) }
}

function isHttpUrl(value) {
  if (typeof value !== 'string') return false
  try {
    const url = new URL(value)
    return url.protocol === 'http:' || url.protocol === 'https:'
  } catch {
    return false
  }
}

function unauthorized(response) {
  sendJson(response, 401, { error: 'unauthorized', message: 'Unauthorized' })
}

function notFound(response) {
  sendJson(response, 404, { error: 'not_found', message: 'Not found' })
}

function providerOf(request, response) {
  const segments = new URL(request.url, originOf(request)).pathname.split('/')
  const provider = segments[3]
  if (provider !== 'anthropic' && provider !== 'openai') {
    notFound(response)
    return null
  }
  return provider
}

function publicToken(token) {
  return {
    id: token.id,
    label: token.label,
    prefix: token.prefix,
    created_at: token.created_at,
    rotated_at: token.rotated_at
  }
}

function validateLabel(label) {
  if (typeof label !== 'string') return 'Use 1-40 characters: letters, digits, space, - _ .'
  if (label.length < 1 || label.length > 40) return 'Use 1-40 characters: letters, digits, space, - _ .'
  if (label.trim() !== label) return 'No leading or trailing spaces'
  if (!/^[A-Za-z0-9 ._-]+$/.test(label)) return 'Use letters, digits, space, - _ .'
  return null
}

function duplicateLabel(provider, label, ignoreId = null) {
  const lower = label.toLowerCase()
  return stub.providers[provider].tokens.some(
    (token) => token.label.toLowerCase() === lower && token.id !== ignoreId
  )
}

const ACCOUNT_EMAIL = 'owner@example.com'

function connectAccount(provider) {
  stub.providers[provider].account = {
    email: ACCOUNT_EMAIL,
    plan: provider === 'anthropic' ? 'max' : 'plus',
    status: 'Connected',
    status_message: null
  }
}

async function handleApi(request, response, url) {
  const { pathname } = url
  const method = request.method ?? 'GET'

  if (pathname === '/api/login' && method === 'POST') {
    const body = await readBody(request)
    if (body.password !== stub.password) {
      sendJson(response, 401, { error: 'wrong_password', message: 'Wrong password' })
      return
    }
    const session = `session-${++stub.sessionSeq}`
    stub.sessions.add(session)
    sendJson(response, 200, { authenticated: true }, {
      'set-cookie': `ai_proxy_session=${session}; HttpOnly; SameSite=Lax; Path=/`
    })
    return
  }

  if (pathname === '/api/logout' && method === 'POST') {
    const token = cookieValue(request, 'ai_proxy_session')
    if (token !== null) stub.sessions.delete(token)
    stub.oauth = null
    stub.browser.state = 'stopped'
    clearTabs()
    sendJson(response, 200, { authenticated: false }, {
      'set-cookie': 'ai_proxy_session=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0'
    })
    return
  }

  if (pathname === '/api/session' && method === 'GET') {
    sendJson(response, 200, { authenticated: isAuthenticated(request) })
    return
  }

  if (pathname === '/api/browser/auth' && method === 'GET') {
    if (!isAuthenticated(request)) {
      sendEmpty(response, 401)
      return
    }
    sendEmpty(response, 200)
    return
  }

  if (!isAuthenticated(request)) {
    unauthorized(response)
    return
  }

  const segments = pathname.split('/')

  if (pathname === '/api/password' && method === 'POST') {
    const body = await readBody(request)
    if (body.current_password !== stub.password) {
      sendJson(response, 401, { error: 'wrong_password', message: 'Wrong password' })
      return
    }
    if (
      typeof body.new_password !== 'string' ||
      body.new_password.length < 12 ||
      !/[A-Z]/.test(body.new_password) ||
      !/[a-z]/.test(body.new_password) ||
      !/[0-9]/.test(body.new_password)
    ) {
      sendJson(response, 400, { error: 'invalid_password', message: 'Password does not meet the policy' })
      return
    }
    stub.password = body.new_password
    const current = cookieValue(request, 'ai_proxy_session')
    stub.sessions = new Set(current === null ? [] : [current])
    stub.counters.password += 1
    sendJson(response, 200, { authenticated: true })
    return
  }

  if (pathname === '/api/browser' && method === 'GET') {
    if (stub.browser.state === 'starting') {
      if (stub.browser.readyPolls > 0) {
        stub.browser.readyPolls -= 1
      } else {
        stub.browser.state = 'running'
      }
    }
    sendJson(response, 200, browserView(request))
    return
  }

  if (method === 'POST' && ['/api/browser/acquire', '/api/browser/release'].includes(pathname)) {
    const { document_id: id } = await readBody(request)
    if (typeof id !== 'string' || !/^[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/i.test(id)) {
      sendJson(response, 400, { error: 'invalid_body', message: 'Invalid document ID' })
      return
    }
    if (pathname === '/api/browser/release') {
      stub.released.add(id)
      if (stub.documents.delete(id) && !stub.documents.size && !stub.oauth && stub.panelGeneration === stub.browser.generation) {
        stub.counters.stop += 1
        stub.browser.state = 'stopped'
        stub.panelGeneration = null
        clearTabs()
      }
      sendJson(response, 200, { ok: true })
      return
    }
    if (!stub.released.has(id)) {
      stub.counters.heartbeat += 1
      if (!['running', 'starting'].includes(stub.browser.state)) {
        const generation = ++stub.browser.generation
        stub.documents.clear()
        stub.panelGeneration = generation
        stub.counters.start += 1
        stub.browser.state = 'starting'
        resetTabs()
        const browser = stub.browser
        stub.panelReady = new Promise(resolve => setTimeout(resolve, stub.scenario.browser.startDelayMs)).then(() => {
          if (stub.browser === browser && stub.panelGeneration === generation) browser.state = 'running'
        })
      }
      stub.documents.add(id)
      await stub.panelReady
    }
    sendJson(response, 200, browserView(request))
    return
  }

  if (pathname === '/api/browser/start' && method === 'POST') {
    await readBody(request)
    if (stub.browser.state !== 'running') {
      stub.counters.start += 1
      stub.browser.generation += 1
      stub.browser.state = 'starting'
      resetTabs()
      await new Promise((resolve) => setTimeout(resolve, stub.scenario.browser.startDelayMs))
      stub.browser.state = 'running'
    }
    sendJson(response, 200, browserView(request))
    return
  }

  if (pathname === '/api/browser/stop' && method === 'POST') {
    const body = await readBody(request)
    if (typeof body.generation === 'number' && body.generation !== stub.browser.generation) {
      sendJson(response, 200, browserView(request))
      return
    }
    stub.counters.stop += 1
    stub.browser.state = 'stopped'
    clearTabs()
    sendJson(response, 200, browserView(request))
    return
  }

  if (pathname === '/api/browser/heartbeat' && method === 'POST') {
    await readBody(request)
    stub.counters.heartbeat += 1
    sendJson(response, 200, browserView(request))
    return
  }

  if (pathname === '/api/browser/tabs' && method === 'GET') {
    sendJson(response, 200, tabsView())
    return
  }

  if (stub.oauth && method !== 'GET' && /^\/api\/browser\/(tabs|navigate|back|reload)\b/.test(pathname)) {
    sendJson(response, 409, { error: 'oauth_busy', message: 'Sign-in is in progress' })
    return
  }

  if (pathname === '/api/browser/tabs' && method === 'POST') {
    const body = await readBody(request)
    if (stub.browser.state !== 'running') {
      sendJson(response, 409, { error: 'browser_stopped', message: 'Browser is not running' })
      return
    }
    const url = body.url === undefined ? DEFAULT_TAB_URL : body.url
    if (!isHttpUrl(url)) {
      sendJson(response, 400, { error: 'invalid_url', message: 'Only http and https URLs are allowed' })
      return
    }
    stub.counters.tabAdd += 1
    const tab = makeTab(url)
    stub.tabs.push(tab)
    stub.activeTab = tab.id
    sendJson(response, 200, tabsView())
    return
  }

  const tabRoute = pathname.match(/^\/api\/browser\/tabs\/([^/]+)(\/activate)?$/)
  if (tabRoute) {
    const tab = stub.tabs.find((item) => item.id === tabRoute[1])
    if (!tab) {
      notFound(response)
      return
    }
    if (stub.browser.state !== 'running') {
      sendJson(response, 409, { error: 'browser_stopped', message: 'Browser is not running' })
      return
    }
    if (tabRoute[2] === '/activate' && method === 'POST') {
      stub.counters.tabActivate += 1
      stub.activeTab = tab.id
      sendJson(response, 200, tabsView())
      return
    }
    if (tabRoute[2] === undefined && method === 'DELETE') {
      if (stub.tabs.length === 1) stub.tabs.push(makeTab(DEFAULT_TAB_URL))
      stub.counters.tabClose += 1
      const index = stub.tabs.indexOf(tab)
      stub.tabs.splice(index, 1)
      if (stub.activeTab === tab.id) stub.activeTab = stub.tabs[Math.max(0, index - 1)].id
      sendJson(response, 200, tabsView())
      return
    }
  }

  if (method === 'POST' && ['/api/browser/navigate', '/api/browser/back', '/api/browser/reload'].includes(pathname)) {
    const body = await readBody(request)
    const tab = stub.tabs.find((item) => item.id === stub.activeTab)
    if (!tab || stub.browser.state !== 'running') {
      sendJson(response, 409, { error: 'browser_stopped', message: 'Browser is not running' })
      return
    }
    if (pathname === '/api/browser/navigate') {
      if (!isHttpUrl(body.url)) {
        sendJson(response, 400, { error: 'invalid_url', message: 'Only http and https URLs are allowed' })
        return
      }
      stub.counters.navigate += 1
      stub.lastNavigatedUrl = body.url
      tab.history.push(tab.url)
      tab.url = body.url
    } else if (pathname === '/api/browser/back') {
      tab.url = tab.history.pop() ?? tab.url
    }
    tab.title = tabTitle(tab.url)
    sendJson(response, 200, tabsView())
    return
  }

  if (pathname === '/api/vpn' && method === 'GET') {
    sendJson(response, 200, {
      endpoint: `${VPN_IP}:${VPN_PORT}`,
      keys: stub.vpnKeys.map(publicVpnKey)
    })
    return
  }

  if (pathname === '/api/vpn/keys' && method === 'POST') {
    const body = await readBody(request)
    const problem = validateLabel(body.label)
    if (problem) {
      sendJson(response, 400, { error: 'invalid_name', message: problem })
      return
    }
    if (stub.vpnKeys.length >= 10) {
      sendJson(response, 409, { error: 'limit_reached', message: 'Limit reached (10)' })
      return
    }
    const key = {
      id: ++stub.vpnKeySeq,
      label: body.label,
      uuid: crypto.randomUUID(),
      created_at: new Date().toISOString(),
      rotated_at: null
    }
    stub.vpnKeys.push(key)
    sendJson(response, 200, { key: publicVpnKey(key), config: vpnConfig(key.uuid) })
    return
  }

  const vpnRoute = pathname.match(/^\/api\/vpn\/keys\/(\d+)$/)
  if (vpnRoute) {
    const key = stub.vpnKeys.find((item) => item.id === Number(vpnRoute[1]))
    if (!key) {
      notFound(response)
      return
    }
    if (method === 'GET') {
      sendJson(response, 200, { key: publicVpnKey(key), config: vpnConfig(key.uuid) })
      return
    }
    if (method === 'DELETE') {
      stub.vpnKeys.splice(stub.vpnKeys.indexOf(key), 1)
      sendJson(response, 200, { ok: true })
      return
    }
  }

  if (segments[2] === 'providers' && segments.length >= 4) {
    const provider = providerOf(request, response)
    if (provider === null) return
    const rest = segments.slice(4)

    if (rest.length === 0 && method === 'GET') {
      sendJson(response, 200, {
        account: stub.providers[provider].account,
        usage: stub.providers[provider].usage ?? {
          short: { remaining_percent: null, resets_at: null },
          weekly: { remaining_percent: null, resets_at: null },
          observed_at: null
        },
        tokens: stub.providers[provider].tokens.map((token) => publicToken(token))
      })
      return
    }

    if (rest[0] === 'oauth' && rest[1] === 'start' && method === 'POST') {
      await readBody(request)
      stub.oauthSeq += 1
      if (stub.oauth) {
        sendJson(response, 409, { error: 'oauth_busy', message: 'Another sign-in is in progress.' })
        return
      }
      if (stub.browser.state === 'stopped') {
        stub.panelGeneration = ++stub.browser.generation
        stub.browser.state = 'running'
        resetTabs()
        stub.counters.start += 1
      }
      stub.oauth = {
        provider,
        state: `state-${stub.oauthSeq}`,
        mode: stub.scenario.oauth.mode,
        pendingPolls: stub.scenario.oauth.pendingPolls,
        message: stub.scenario.oauth.message,
        polls: 0,
        settled: false
      }
      sendJson(response, 200, { state: stub.oauth.state, generation: stub.browser.generation })
      return
    }

    if (rest[0] === 'oauth' && rest[1] === 'cancel' && method === 'POST') {
      const { state } = await readBody(request)
      if (stub.oauth?.provider === provider && stub.oauth.state === state) finishOAuth()
      sendJson(response, 200, { ok: true })
      return
    }

    if (rest[0] === 'oauth' && rest[1] === 'status' && method === 'POST') {
      const { state } = await readBody(request)
      if (!state) {
        sendJson(response, 400, { error: 'invalid_body', message: 'Missing state' })
        return
      }
      if (stub.oauth === null || stub.oauth.provider !== provider || stub.oauth.state !== state) {
        sendJson(response, 200, { status: 'error', message: 'OAuth state not found' })
        return
      }
      stub.oauth.polls += 1
      if (stub.oauth.mode === 'error') {
        sendJson(response, 200, { status: 'error', message: stub.oauth.message })
        finishOAuth()
        return
      }
      if (stub.oauth.mode === 'pending') {
        sendJson(response, 200, { status: 'pending' })
        return
      }
      if (stub.oauth.polls > stub.oauth.pendingPolls) {
        finishOAuth()
        connectAccount(provider)
        sendJson(response, 200, { status: 'done' })
        return
      }
      sendJson(response, 200, { status: 'pending' })
      return
    }

    if (rest[0] === 'account' && rest[1] === 'logout' && method === 'POST') {
      await readBody(request)
      stub.providers[provider].account = null
      stub.providers[provider].tokens = []
      sendJson(response, 200, { ok: true })
      return
    }

    if (rest[0] === 'tokens' && method === 'POST' && rest.length === 1) {
      const body = await readBody(request)
      const label = body.label
      const problem = validateLabel(label)
      if (problem) {
        sendJson(response, 400, { error: 'invalid_name', message: problem })
        return
      }
      if (stub.providers[provider].tokens.length >= 10) {
        sendJson(response, 409, { error: 'limit_reached', message: 'Limit reached (10)' })
        return
      }
      if (duplicateLabel(provider, label)) {
        sendJson(response, 409, { error: 'duplicate_name', message: 'Name already exists' })
        return
      }
      const token = {
        id: ++stub.tokenSeq,
        provider,
        label,
        prefix: `sk-${provider.slice(0, 3)}-${randomSuffix()}`,
        created_at: new Date().toISOString(),
        rotated_at: null
      }
      stub.providers[provider].tokens.push(token)
      sendJson(response, 200, tokenSecret(token, originOf(request)))
      return
    }

    if (rest[0] === 'tokens' && rest[2] === 'rotate' && method === 'POST' && rest.length === 3) {
      const body = await readBody(request)
      const token = stub.providers[provider].tokens.find((item) => item.id === Number(rest[1]))
      if (!token) {
        notFound(response)
        return
      }
      const label = body.label ?? token.label
      const problem = validateLabel(label)
      if (problem) {
        sendJson(response, 400, { error: 'invalid_name', message: problem })
        return
      }
      if (duplicateLabel(provider, label, token.id)) {
        sendJson(response, 409, { error: 'duplicate_name', message: 'Name already exists' })
        return
      }
      token.label = label
      token.prefix = `sk-${provider.slice(0, 3)}-${randomSuffix()}`
      token.rotated_at = new Date().toISOString()
      sendJson(response, 200, tokenSecret(token, originOf(request)))
      return
    }

    if (rest[0] === 'tokens' && method === 'DELETE' && rest.length === 2) {
      const index = stub.providers[provider].tokens.findIndex((item) => item.id === Number(rest[1]))
      if (index === -1) {
        notFound(response)
        return
      }
      stub.providers[provider].tokens.splice(index, 1)
      sendJson(response, 200, { ok: true })
      return
    }
  }

  notFound(response)
}

async function handleTest(request, response, url) {
  const { pathname } = url
  const method = request.method ?? 'GET'

  if (pathname === '/__test/reset' && method === 'POST') {
    resetStub()
    sendJson(response, 200, { ok: true })
    return
  }
  if (pathname === '/__test/seed' && method === 'POST') {
    seedState(await readBody(request))
    sendJson(response, 200, { ok: true })
    return
  }
  if (pathname === '/__test/revoke' && method === 'POST') {
    stub.sessions.clear()
    sendJson(response, 200, { ok: true })
    return
  }

  if (pathname === '/__test/send-clipboard' && method === 'POST') {
    const body = await readBody(request)
    sendRfbClipboard(String(body.text ?? ''))
    sendJson(response, 200, { ok: true })
    return
  }
  if (pathname === '/__test/disconnect-stream' && method === 'POST') {
    closeRfbConnections()
    sendJson(response, 200, { ok: true })
    return
  }
  if (pathname === '/__test/state' && method === 'GET') {
    sendJson(response, 200, {
      authenticated: isAuthenticated(request),
      browserState: stub.browser.state,
      oauthPending: stub.oauth !== null,
      tabs: tabsView().tabs,
      activeTab: stub.activeTab,
      lastNavigatedUrl: stub.lastNavigatedUrl,
      lastClipboardText: stub.lastClipboardText,
      keyEvents: stub.keyEvents.map((event) => ({ ...event })),
      startRequests: stub.counters.start,
      stopRequests: stub.counters.stop,
      heartbeats: stub.counters.heartbeat,
      addTabRequests: stub.counters.tabAdd,
      activateTabRequests: stub.counters.tabActivate,
      closeTabRequests: stub.counters.tabClose,
      navigateRequests: stub.counters.navigate,
      passwordChanges: stub.counters.password,
      vpnKeys: stub.vpnKeys.map((key) => ({ ...key })),
      accounts: {
        anthropic: stub.providers.anthropic.account,
        openai: stub.providers.openai.account
      },
      tokens: {
        anthropic: stub.providers.anthropic.tokens.map((token) => ({
          id: token.id,
          label: token.label,
          prefix: token.prefix
        })),
        openai: stub.providers.openai.tokens.map((token) => ({
          id: token.id,
          label: token.label,
          prefix: token.prefix
        }))
      }
    })
    return
  }
  notFound(response)
}

function serveStatic(request, response, url) {
  const relative = decodeURIComponent(url.pathname)
  const candidate = path.resolve(PUBLIC_DIR, `.${relative}`)
  let file = candidate
  if (!file.startsWith(PUBLIC_DIR)) {
    sendEmpty(response, 403)
    return
  }
  if (!existsSync(file) || !path.extname(file)) {
    file = path.join(PUBLIC_DIR, 'index.html')
  }
  if (!existsSync(file)) {
    sendEmpty(response, 404)
    return
  }
  response.writeHead(200, {
    'content-type': MIME_TYPES[path.extname(file)] ?? 'application/octet-stream',
    'cache-control': 'no-store'
  })
  createReadStream(file).pipe(response)
}

function handler(request, response) {
  const url = new URL(request.url ?? '/', originOf(request))
  const { pathname } = url

  if (pathname.startsWith('/__test/')) {
    void handleTest(request, response, url)
    return
  }
  if (pathname.startsWith('/api/')) {
    void handleApi(request, response, url)
    return
  }
  if (request.method === 'GET' || request.method === 'HEAD') {
    serveStatic(request, response, url)
    return
  }
  sendEmpty(response, 404)
}

export function createStubServer() {
  const server = http.createServer(handler)
  attachRfbServer(
    server,
    isAuthenticated,
    (text) => {
      stub.lastClipboardText = text
    },
    (keysym, down) => {
      if (stub.keyEvents.length < 256) stub.keyEvents.push({ keysym, down })
    }
  )
  return server
}

function ensureBuild() {
  if (existsSync(path.join(PUBLIC_DIR, 'index.html'))) return
  console.log('stub: generated panel missing, running pnpm generate')
  execFileSync('pnpm', ['generate'], { cwd: PANEL_DIR, stdio: 'inherit', env: process.env })
}

function main() {
  ensureBuild()
  const port = Number(process.env.PORT ?? 4173)
  const server = createStubServer()
  server.listen(port, '127.0.0.1', () => {
    console.log(`stub: panel and API on http://127.0.0.1:${port}`)
  })
  for (const signal of ['SIGINT', 'SIGTERM']) {
    process.on(signal, () => {
      server.close(() => process.exit(0))
    })
  }
}

const invokedDirectly =
  process.argv[1] !== undefined && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)
if (invokedDirectly) main()
