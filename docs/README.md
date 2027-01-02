# DaemonState Documentation

Everything you need to install, wire, operate, and understand DaemonState v2.

## Guides

| Guide | What it covers |
| --- | --- |
| **[Quickstart & Harness Setup](./quickstart.md)** | Install DaemonState, connect Antigravity, Claude Code, Cursor, Codex, or OpenCode, and verify zero-touch continuity with `daemonstate doctor`. |
| **[CLI Reference](./cli.md)** | Every subcommand (`init`, `handoff`, `status`, `search`, `checkpoints`, `pause`, `resume`, `install-hooks`, `hook`, `doctor`, `mcp`), flags, `--json` scripting, and `NO_COLOR`. |
| **[MCP Server & Plugins](./mcp-and-plugins.md)** | All 6 read-only MCP tools, the progressive disclosure drill-down loop, native plugin bundles (`claude`, `antigravity`, `cursor`), and the 4 slash-skills. |
| **[Architecture & Design](./architecture.md)** | How the zero-LLM deterministic compiler links async polls, rejects piped `exit 0` masks, supersedes checks across 6 runners, resolves mid-session overrides, and stores checkpoints in hidden Git refs. |
| **[Privacy & Security](./privacy-and-security.md)** | Local-only threat model, read-only MCP boundary, untrusted evidence framing, secret/injection filtering, `pause`/`resume`, checkpoint pruning, and Git-ref hygiene. |
| **[Troubleshooting](./troubleshooting.md)** | Fixes for Antigravity MCP reloads, worktree drift warnings, stale checks, sandbox permissions, and empty session discovery. |

## Benchmarks & Research

- **[Benchmarks Overview](./benchmarks/README.md)** — Reproducible offline 5-case benchmark (`scripts/bench_handoff.py`) and blinded real-session evaluations:
  - [Held-out v2 Comprehension (2026-10-17)](./benchmarks/heldout-comprehension-2026-10-17.md)
  - [Brutal Held-out Evaluation (2026-10-18)](./benchmarks/brutal-heldout-2026-10-18.md)
  - [Continue Handoff Regression (2026-11-25)](./benchmarks/continue-handoff-2026-11-25.md)
  - [Local LLM Extractor Negative Result (2026-10-16)](./benchmarks/llm-extractor-negative-result-2026-10-16.md)

## Repository Policies

- [Contributing Guide](../CONTRIBUTING.md)
- [Security Policy](../SECURITY.md)
- [Changelog](../CHANGELOG.md)
