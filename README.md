# ai-proxy

Use Claude Code and Codex CLI with your own Anthropic and OpenAI subscriptions through one private server. The panel lets you connect accounts, see the quotas each provider reports and revoke access for an individual device. It also provides a remote browser for sign-in and an optional full-tunnel VLESS Reality VPN. The gateway is for one owner, not for public registration, resale or token sharing.

## Install on your VPS

Use a clean clone on Debian 13 or Ubuntu 26.04 (amd64) with a public IPv4 address, root SSH access, Git, at least 1 vCPU, 2 GiB RAM and 20 GiB disk. Make TCP ports 22 (SSH), 80 (certificate issuance), 443 (VPN) and 8443 (panel, browser and AI clients) available. No domain, Docker or public UDP port is needed.

```bash
git clone https://github.com/anysda/ai-proxy && cd ai-proxy
./install.sh
```

The installer verifies the release artifacts, obtains a trusted Let's Encrypt certificate for the IP address and prints the panel URL and password. Save the password when shown; the server keeps only its hash. Open `https://<IP>:8443/` directly, replacing `<IP>` here and below with your server's public IPv4 address.

### Use Authentik instead of a password

Before running the installer, register `https://<IP>:8443/api/auth/oidc/callback` as the redirect URI in Authentik. Allow outbound HTTPS from the VPS to the issuer. In the clone, create a private, untracked `oidc.yaml` with your provider settings:

```yaml
issuer: https://authentik.example/application/o/ai-proxy/
client_id: ai-proxy
client_secret: <client secret>
redirect_url: https://<IP>:8443/api/auth/oidc/callback
allowed_subs:
  - <owner's Authentik subject ID>
```

With Authentik configured, only the listed subjects can sign in; there is no panel password. To switch back, remove the configuration from both the clone and `/etc/ai-proxy/oidc.yaml`, then rerun `./install.sh` to generate a password.

## Connect an account and a device

1. Sign in to the panel and open **Browser**. Sign in to the provider and, if needed, your mailbox in this remote browser. Its profile keeps the session between visits.
2. On the **Anthropic** or **OpenAI** card, select **Sign in** and finish authorization in the provider window. It uses the same remote profile. Repeat for the other provider if needed.
3. Create a token on the provider card for each device (up to ten per provider). Save it when shown. Rotating a token immediately invalidates the old one.

**Claude Code:** Add the following entries to `~/.claude/settings.json`. Use the device's Anthropic token, not your panel password.

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://<IP>:8443/anthropic",
    "ANTHROPIC_AUTH_TOKEN": "<Anthropic device token>"
  }
}
```

**Codex CLI:** Set `OPENAI_API_KEY` in the client's environment to its OpenAI device token, and add the following to `~/.codex/config.toml`. Available models depend on the connected account.

```toml
model_provider = "aiproxy"

[model_providers.aiproxy]
name = "ai-proxy"
base_url = "https://<IP>:8443/openai/v1"
env_key = "OPENAI_API_KEY"
wire_api = "responses"
```

**VPN:** In **VPN**, create a key and scan its QR code with an Xray-compatible app. The profile appears as `ai-proxy`. Use a separate key for each client (up to ten). **Show QR** displays the current profile for the same key. If an older import fails to connect after an update, scan the QR code again; no replacement key is needed. Deleting the key revokes it. Treat the QR code like a password.

## Maintenance and security

Close the remote browser before an update, then run `git pull && ./install.sh` on the server. Updates and repairs preserve connected accounts, tokens, sign-in settings, the browser profile and VPN keys. If the verified panel image is not yet available, wait and retry rather than using development mode. The installer keeps the three newest snapshots.

- `./install.sh status` shows the panel address, service state and token and VPN key counts without revealing secrets.
- `./install.sh doctor` checks the installation. Run it after an interrupted update.
- `./install.sh reset-password` issues a new password, revokes all panel sessions and stops Chrome. It is unavailable while Authentik is configured.

Panel sessions expire after 24 hours. Five failed sign-ins from one address block further attempts for 15 minutes. AI request bodies and secrets are not logged, but the server still holds sensitive data: provider sessions in Chrome, readable device tokens in the relay configuration and reusable VPN keys in the database and its snapshots. Protect root access, backups and client settings accordingly.

Providers see the VPS address and may require extra checks, restrict subscription use or block the account. Complete sign-in challenges yourself; passkey-only Google accounts cannot use this sign-in flow.

## License

[MIT](LICENSE).
