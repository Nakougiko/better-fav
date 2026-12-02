# Security

## Reporting a vulnerability

Please do not open a public issue. Report it privately through
[GitHub's security advisories](https://github.com/Nakougiko/better-fav/security/advisories/new),
with the version, what an attacker could do, and how to reproduce it.

You should get an answer within a week. Fixes go into the next release, and the advisory is
published once a fixed version is available.

## Supported versions

Only the latest release receives security fixes.

## Running it safely

- Protect the pages: a password (setup assistant or **Réglages → Accès**), or an
  authenticating proxy in front of Better Fav. Do not expose an instance in open mode.
- Keep `BF_API_TOKEN` secret: it gives access to the API, the MCP server and remote workers.
  Renew it from **Réglages → Connexions** if it leaks.
- Serve it over HTTPS when it is reachable from outside your network.
