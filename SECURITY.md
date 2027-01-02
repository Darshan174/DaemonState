# Security policy

## Supported versions

Security fixes are applied to the latest release on `main`. This project is in
active development; older releases and archived branches (`archive/v1-platform`)
do not receive backports.

## Reporting a vulnerability

Please use the repository's
[private vulnerability report](https://github.com/Darshan174/DaemonState/security/advisories/new).
If GitHub reports that private reporting is unavailable, contact the
repository owner privately through the contact method on their GitHub profile.
Do not include exploit details, credentials, personal data, or unredacted logs
in a public issue.

Include the affected version, component (`src/daemonstate` CLI/MCP or `frontend`
live site), impact, reproduction steps, and any suggested mitigation. You should
receive an acknowledgment within seven days. No bounty or response-time
guarantee is currently offered.

## Security boundary

- **DaemonState CLI & MCP server (`src/daemonstate/`):** Local-only, zero-LLM,
  and zero-network. No MCP tool edits files, runs shell commands, pushes
  commits, or sends data to external services. Structured secrets and
  prompt-injection patterns are filtered before handoff selection, and every
  excerpt is emitted as untrusted historical data with SHA-256 provenance.
- **Live site (`frontend/`):** Deployed separately via Cloudflare Workers to
  `www.daemonstate.com` in waitlist-only mode; it does not expose local session
  data or connect to local developer machines.
