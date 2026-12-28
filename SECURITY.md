# Security Policy

## Supported versions
Security fixes target the latest `main` branch release.

## Reporting a vulnerability
Please **do not** open a public issue for security problems. Report privately via GitHub Security Advisories ("Report a vulnerability") on `https://github.com/yanzhiti/yanzhiti` or contact the maintainer listed on the GitHub profile.

Include:
- affected version / commit;
- reproduction steps or proof of concept;
- impact assessment;
- suggested mitigation if known.

We aim to acknowledge reports within 72 hours and provide a remediation plan as soon as practical.

## Secrets and local data
- Never commit API keys, tokens, `.env` files, user databases, or logs containing credentials.
- RSI/self-evolution changes must preserve: sandbox-only writes, redline protection, machine verification gates, checkpoints, and rollback.
- If you believe a secret was exposed, rotate it immediately and notify the maintainers.
