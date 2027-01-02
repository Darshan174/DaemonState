---
name: pause
description: Pause or resume automatic DaemonState checkpointing for this repository (for private or scratch work).
---

# Pause / Resume DaemonState Capture

To pause automatic `PreCompact` / `Stop` checkpointing in this repository (stored locally inside `.git/daemonstate-paused`, zero working-tree noise):

```bash
daemonstate pause
```

To resume automatic checkpointing:

```bash
daemonstate resume
```

To remove scratch checkpoints from hidden Git refs:

```bash
daemonstate checkpoints --prune --keep 5
```
