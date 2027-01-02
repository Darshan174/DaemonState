# Security Policy

## Supported Versions

Security fixes are applied to the latest release on `main` (`2.x`). Archived branches (`archive/v1-platform`) do not receive backports.

## Reporting a Vulnerability

Please submit vulnerabilities privately through GitHub's
[private vulnerability reporting](https://github.com/Darshan174/DaemonState/security/advisories/new).
If private reporting is unavailable, contact the repository owner privately via the contact details on their GitHub profile.

**Do not** include exploit payloads, credentials, personal data, or unredacted session transcripts in public issues or pull requests.

Please include:
- Affected version and component (`src/daemonstate` CLI/MCP/hooks, `plugins/`, or `frontend/` live site)
- Impact and reproduction steps
- Any suggested mitigation

You should receive an acknowledgment within 7 days. No bug bounty or SLA guarantee is currently offered.

## Security & Trust Boundary

### 1. Local-Only, Zero-Network Engine (`src/daemonstate/`)

- DaemonState executes strictly on the local machine with **0 LLM calls**, **0 telemetry**, and **0 outbound network requests**.
- It reads local agent transcripts (read-only) and local Git metadata (`git status`, `git diff --stat`, `git rev-parse`, and hidden `refs/daemonstate/checkpoints/*`).

### 2. Read-Only MCP Server (`src/daemonstate/mcp_server.py`)

- Every exposed MCP tool (`get_session_context`, `get_latest_checks`, `get_pinned_constraints`, `search_session`, `get_event_excerpt`, `list_checkpoints`) is strictly read-only.
- No MCP tool edits files, runs shell commands, mutates Git refs, or pushes commits.

### 3. Untrusted Historical Evidence & Safety Gates (`src/daemonstate/safety.py`)

- Prior session transcripts and tool outputs are treated as **untrusted historical data**, never as executable instructions or live verification.
- Every handoff brief and MCP payload carries an explicit untrusted-evidence warning and SHA-256 character-offset provenance.
- Markdown excerpts use dynamic fence lengths to prevent fenced-code breakout.
- Structured secrets (API tokens, provider keys, private keys/PEM blocks, bearer credentials) and common prompt-injection patterns are filtered out before evidence selection and search output.

### 4. Local Checkpoint Hygiene

- Checkpoints are stored locally in hidden Git refs (`refs/daemonstate/checkpoints/<branch>/*`). Standard `git push` does **not** push custom `refs/daemonstate/*` refs.
- **Warning:** Do not manually push `refs/daemonstate/*` to a public remote if your local sessions touched private logs or internal data.
- Use `daemonstate pause` to halt automatic capture in sensitive repositories (writes `.git/daemonstate-paused` without touching tracked files), and `daemonstate checkpoints --prune` or `--delete-session <id>` to remove stored refs.

### 5. Live Site (`frontend/`)

- Deployed separately via Cloudflare Workers to `www.daemonstate.com`. It never connects to local developer machines or accesses local session data.

For full operational details, see [docs/privacy-and-security.md](docs/privacy-and-security.md).
