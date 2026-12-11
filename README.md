# n8n ChatGPT Web Bridge

Self-hosted Persian dashboard for sending n8n messages to a regular ChatGPT web conversation. Includes a private browser, bundled n8n, an option to connect existing n8n, and a round-trip test. [راهنمای کامل فارسی](docs/FA.md)

On x86_64 Debian or Ubuntu with Docker support, allow about 4 GB RAM and 8 GB disk. Review the installer before running it.

```bash
curl -fsSL https://raw.githubusercontent.com/ermiraghaei-design/n8n-chatgpt-web-bridge/main/install.sh | sudo bash
```

Open the one-time setup link printed by the installer. Create an admin password, connect n8n, sign in to ChatGPT inside the embedded browser, then run the test from the dashboard. Complete MFA or human verification yourself. This unofficial integration depends on the ChatGPT web UI and the availability of your signed-in session.

The default HTTPS port is 8449. The initial certificate is self-signed. Verify its fingerprint before trusting it and install a trusted certificate in Settings for remote integrations. See the [installation and troubleshooting guide](docs/FA.md).
An [experimental desktop adapter](docs/DESKTOP.md) can use a pinned conversation in the official Linux desktop app.
