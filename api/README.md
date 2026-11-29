# ai-proxy: Python API

Panel API, installer CLI and diagnostics for ai-proxy. Python 3.13, FastAPI,
SQLite. The package is deployed from source: the installer copies `api/src` to
`/opt/ai-proxy/api/src` and runs it with
`PYTHONPATH=/opt/ai-proxy/api/src /opt/ai-proxy/venv/bin/python`.

## Layout

```
pyproject.toml            project metadata, ruff/mypy/vulture/pytest config
requirements.lock         runtime dependencies with SHA-256 hashes (pip-tools)
src/ai_proxy_api/
  __main__.py             CLI dispatcher
  app.py                  FastAPI factory: middleware, error mapping, lifespan
  routes.py               panel HTTP contract
  service.py              accounts, tokens, OAuth flow, browser business rules
  auth.py                 password policy/Argon2id, sessions, login attempts
  db.py                   SQLite access, migration journal and history checks
  store.py                account and token rows
  settings.py             env settings and installed-tree paths
  relay.py                CLIProxyAPI /v8/management client
  browser.py              browser unit, app-window tabs, URL rules, idle watcher
  cdp.py                  loopback Chrome DevTools Protocol client
  render.py               Caddyfile, api.env, browser.env and relay YAML
  provision.py            `init` / `reset-password` / installer sessions
  snapshot.py             database and config snapshots
  status.py               `status` and `doctor`
  migrations/*.sql        schema, applied in file order and journaled by SHA-256
tests/                    pytest suite (fake relay, browser, systemd and clock)
```

## Run from source (local development)

```bash
cd api
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.lock
.venv/bin/pip install -e ".[dev]"
```

Prepare a throw-away installation and start the API:

```bash
export AI_PROXY_IP=127.0.0.1
export AI_PROXY_ETC=/tmp/ai-proxy/etc
export AI_PROXY_DATA=/tmp/ai-proxy/data
export AI_PROXY_OPT=/tmp/ai-proxy/opt
export AI_PROXY_DB=/tmp/ai-proxy/data/panel.db

# creates the database, secrets and rendered config; prints PASSWORD=<value> once
PYTHONPATH=src python -m ai_proxy_api init

export AI_PROXY_PANEL_ORIGIN=http://127.0.0.1:4901   # the panel dev server
export AI_PROXY_COOKIE_SECURE=0                       # plain HTTP in development
export AI_PROXY_ALLOWED_HOSTS=127.0.0.1,127.0.0.1:4901,127.0.0.1:8090
export AI_PROXY_CLAUDE_RELAY_URL=http://127.0.0.1:18317
export AI_PROXY_OPENAI_RELAY_URL=http://127.0.0.1:18318
export AI_PROXY_BROWSER_URL_FILE=/tmp/ai-proxy/data/browser-url
PYTHONPATH=src python -m ai_proxy_api serve
```

`serve` listens on `AI_PROXY_HOST` (default `127.0.0.1`) `AI_PROXY_PORT`
(default `8090`); those two variables are development-only and are not rendered
into `/etc/ai-proxy/api.env`. It refuses to start when the database is missing or
when the migration journal does not match the files: run `init` or `migrate`
first.

Panel requests to mutating `/api/*` methods must carry
`Origin: $AI_PROXY_PANEL_ORIGIN`, and every `/api/*` request needs a `Host` from
`AI_PROXY_ALLOWED_HOSTS`. Without a relay, `GET /api/providers/...` still works
(it reports the cached/error account state); OAuth and token mutations answer
`502 relay_unavailable`. `POST /api/password` requires the current password and
a new password of at least 12 characters; it revokes every other session and
shares the per-client-IP failure limit with login.

## Commands

| Command | Behaviour |
|---|---|
| `migrate` | apply pending migrations (creates the database if missing) |
| `migrate --check` | exit 0 only when the applied history matches the files |
| `init` | create/repair database, secrets and every rendered file; prints `PASSWORD=<25 chars>` only when it generates a new panel password |
| `reset-password` | stop the browser, set a new password, delete every session, print `PASSWORD=<value>` |
| `snapshot` | snapshot database + configs into `<AI_PROXY_DATA>/snapshots/<UTC>`, keep 3, print the path |
| `restore <path>` | restore database and configs from a snapshot |
| `status` | address, version, certificate, services, token counters (no secrets) |
| `doctor` | `OK`/`FAIL` line per diagnostic, exit non-zero on any failure |
| `verify-session` | create a 10-minute session for the installer, print `SESSION=<token>` |
| `verify-session --revoke` | delete every session created by `verify-session` |
| `serve` | run the HTTP API |

`init` is idempotent and offline: it keeps the existing password hash, relay
secrets and relay client keys. Relay config is rendered from the current token rows; plaintext client
keys are carried over from the previous relay YAML (matched by SHA-256) and
`init` fails rather than silently dropping them if that file is unreadable.

## Gates

Run from `api/`:

```bash
ruff check src tests
ruff format --check src tests   # optional formatting gate
mypy --strict src
vulture
pytest -q                       # whole suite stays far below 5 minutes
```

## Adding a migration

1. Create `src/ai_proxy_api/migrations/000N_short_name.sql` (`0001` is the
   initial schema; versions must stay contiguous, four digits, sorted by file
   name).
2. Put plain SQL in the file. Do not edit an already released migration: the
   journal stores its SHA-256 and both `migrate` and `serve` refuse to continue
   when the history differs.
3. Run `PYTHONPATH=src python -m ai_proxy_api migrate` against a scratch
   database, then `migrate --check` (exit 0) and the test suite
   (`test_migrations.py` covers history drift).
4. Add a pytest that exercises the new behaviour.

## Notes

- Secrets: the panel password hash (Argon2id 64 MiB/3 iterations/4 threads),
  session tokens and client tokens are stored in SQLite; session and client
  tokens are SHA-256 only. `/etc/ai-proxy/api.env` and the relay secrets are
  root-only. `status`/`doctor` never print them and nothing logs request bodies
  or token values.
- The browser unit is controlled through `systemctl`; the API writes the first
  page URL to `AI_PROXY_BROWSER_URL_FILE`, restarts the unit and waits up to 30 s
  for the loopback websockify listener. The start URL file is root-owned and
  lives at `/var/lib/ai-proxy/browser-url` (0644). Chrome runs in app mode, one
  window per panel tab, with its DevTools HTTP endpoint on `127.0.0.1:9222`
  (`AI_PROXY_BROWSER_CDP_URL`). A new tab is a `new-tab<TAB><url>` line on
  `/var/lib/ai-proxy/browser-action`, a root:browser 0660 FIFO consumed inside
  the browser unit; the API waits up to 10 s for the new Chrome target and
  keeps the tab order stable. Tab ids are Chrome target ids, and only public
  http(s) URLs without user information are accepted. Browser responses expose
  `state`, the `generation` of the current start and the `/websockify` stream
  URL; a stop request may carry that generation and is ignored when a newer
  start has happened, so a delayed page beacon cannot kill a new browser. Tab
  responses expose `active` and the tab list. The idle watcher stops the unit
  after `AI_PROXY_BROWSER_IDLE_SECONDS` without a start or heartbeat.
- Provider sign-in uses one temporary fullscreen window in the running Chrome
  profile. `POST /api/providers/{provider}/oauth/start` returns `state` and
  `generation`, not the provider URL. Poll `POST .../oauth/status` or dismiss
  with `POST .../oauth/cancel`, both with a JSON `state` body. Existing panel
  tabs stay intact and their active target is restored on completion,
  cancellation or expiry. While signing in, other clients share the same
  framebuffer; they do not have a separate display or browser profile.
- `requirements.lock` is generated with pip-tools:
  `pip-compile --generate-hashes --output-file=requirements.lock pyproject.toml`.
