# ai-proxy panel

The static web panel for password or Authentik sign-in, Anthropic and OpenAI accounts, client
tokens, the remote Chrome browser and the AmneziaWG VPN keys. It uses Nuxt 4, Vue 3,
TypeScript, Nuxt UI, Tailwind, zod, `@novnc/novnc` and `uqr`. The production build is a
client-only single-page application served by Caddy.

## Install and run

```bash
pnpm install --frozen-lockfile
pnpm dev
pnpm generate
```

`pnpm dev` has no `/api` proxy. Use `../dev/run_local.sh` for the real API and generated panel,
or run the self-contained test stack:

```bash
pnpm generate
node tests/stub/server.mjs
```

The test address is `http://127.0.0.1:4173`. In production Caddy serves `.output/public` with
the SPA fallback to `index.html`. API calls use same-origin `/api/*` paths and the HttpOnly
session cookie. The RFB address comes from the API's `stream_url`; the panel converts HTTP(S)
to WS(S) without changing its host or path.

## Checks

```bash
pnpm lint
pnpm typecheck
pnpm knip
pnpm test
pnpm generate
pnpm e2e
```

The unit suite covers schemas, formatting, endpoint construction, API errors, stream address
conversion, lifecycle helpers, VPN labels, the key limit and QR rendering. Playwright runs the
generated panel in Chromium, Firefox and WebKit. The test server builds the panel when
`.output/public/index.html` is absent.

`pnpm generate` also runs `tests/check-build.mjs`. The guard requires one complete HTML
document, rejects duplicate documents and trailing payloads, and checks the SPA fallback
files. `nitro.prerender.routes` is empty; the client router handles all product routes.

## Routes and behavior

- `/panel/login` is a centered card. With `oidc.yaml` installed it offers
  "Sign in with Authentik" and hides the password form; an unreachable methods endpoint
  falls back to the password form so an older API cannot lock the owner out. Errors remain in
  the card and the panel stores no session secret in JavaScript.
- `/panel/anthropic` and `/panel/openai` show account state, a copyable endpoint and the token
  table. Sign-in opens the browser window. Token and account dangers require confirmation
  naming the object. Validation and API errors preserve dialog input.
- `/panel/vpn` shows the fixed AmneziaWG endpoint and up to 10 keys. Create accepts a label and
  opens the generated configuration as a QR code only; Show QR, Rotate and Delete name the key
  they act on. At the limit creation is replaced by a muted hint.
- `/panel/browser` starts automatically and shows one rounded window with a tab strip, an
  add-tab button, an address/search field and a 16:10 website frame. Clipboard text works in
  both directions.
- The account menu contains logout and, when password sign-in is enabled, password change.
  The panel uses one light theme. Password change requires the current password and preserves
  the current session while revoking the others.
- `/` redirects to Anthropic when authenticated and to login otherwise. Any API 401 returns to
  login.

The Connect dialog is one rounded window with only the provider website, a spinner while the
browser starts and an error with Try again on failure. The owner signs in to the provider and
the mailbox first in the Browser tab, where the tab strip and the address field are; the dialog
then reuses that Chrome profile and shows the website alone. It polls only its own OAuth state,
closes after success, and expires after five minutes. Closing it stops the browser. The Browser tab sends heartbeats only while active and stops its owned
browser on exit. A lost RFB connection shows a minimal retry overlay; a fatal browser error
shows a message with Try again inside the window.

The endpoint line uses a provider-supplied `endpoint` when present and otherwise constructs it
from `window.location.origin`. Provider pages are never opened by the local browser.

## Test stack

`tests/stub/server.mjs` serves the generated SPA, an in-memory panel API and a
cookie-authenticated `/websockify` endpoint. `tests/stub/rfb-server.mjs` implements the small
RFB 3.8 subset needed by the tests and paints a 1280×800 Chrome-like framebuffer. Its
`createRfbServer` and `attachRfbServer` exports are also used by the local development stack.

Test-only `/__test/*` routes reset and seed accounts, tokens, OAuth states, browser timing,
tabs, password changes and disconnects. The E2E suite covers authentication and revocation,
Authentik-only sign-in and its fallback, provider and token flows, password change, the VPN
key flow and its limit, dialog layout and reduced motion, real RFB painting, tab
strip and address-bar behavior, the 16:10 frame, connection recovery, heartbeat/stop
behavior, bidirectional clipboard, intact generated HTML and the absence of unexpected
third-party requests.

Capture the light-theme views in a new private temporary directory. The script prints the
output path and accepts an optional output directory as its argument.

```bash
node tests/screenshots.mjs
```

The script captures login, both providers, Browser, password change, token dialogs, Connect,
the token limit and confirmations.

## Assets and CSP

Manrope is self-hosted through `@fontsource-variable/manrope`. Lucide icon data and QR codes
are produced locally: `uqr` renders an SVG client side and icons are bundled. The running
panel needs no font, icon or script CDN. Production CSP
allows same-origin API requests and the configured `wss://<IP>:8443` RFB WebSocket; all other
connections remain denied by default.

## Layout

```text
app/
  app.vue, app.config.ts       Nuxt UI shell and zinc theme
  assets/css/main.css          Tailwind, fonts and product components
  components/                  provider/token/VPN UI, account menu, dialogs, RFB canvas
  composables/                 session, API and heartbeat behavior
  layouts/                     default, auth and full-size browser layouts
  middleware/                  session and route redirects
  pages/                       index and panel/{login,anthropic,openai,vpn,browser}
  types/                       noVNC module declarations
  utils/                       zod schemas and API/browser/format/provider/QR helpers
tests/
  stub/                        panel API and standard RFB test servers
  e2e/                         Playwright projects and helpers
  unit/                        Vitest specifications
  check-build.mjs              generated HTML integrity guard
  screenshots.mjs              current light-theme captures
```
