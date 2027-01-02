"""Git-native checkpoint persistence using hidden Git refs (zero working-tree noise)."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from daemonstate.models import HandoffPack

REF_PREFIX = "refs/daemonstate/checkpoints"


class GitStoreError(RuntimeError):
    """Raised when a Git repository or checkpoint ref operation fails."""


def _run_git(
    repo_path: Path,
    args: list[str],
    *,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            ["git", "-C", str(repo_path), *args],
            input=input_bytes,
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitStoreError(f"git command failed: {exc}") from exc


def resolve_git_root(path: str | Path = ".") -> Path:
    target = Path(path).expanduser().resolve()
    if (target / ".git").is_dir():
        return target
    proc = _run_git(target, ["rev-parse", "--show-toplevel"])
    if proc.returncode != 0:
        raise GitStoreError(f"Not inside a Git repository: {target}")
    return Path(proc.stdout.decode("utf-8").strip())


def current_branch(repo_path: Path) -> str:
    proc = _run_git(repo_path, ["rev-parse", "--abbrev-ref", "HEAD"])
    if proc.returncode != 0:
        return "detached"
    name = proc.stdout.decode("utf-8").strip()
    return name or "detached"


def _safe_branch_slug(branch: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", branch.strip()).strip("-.")
    return slug or "detached"


def save_checkpoint(
    repo_path: str | Path,
    pack: HandoffPack,
    *,
    branch: str | None = None,
) -> dict[str, str]:
    """Store an immutable JSON HandoffPack blob under refs/daemonstate/checkpoints/<branch>."""
    root = resolve_git_root(repo_path)
    branch_name = branch or current_branch(root)
    slug = _safe_branch_slug(branch_name)
    now = datetime.now(UTC)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")

    payload = {
        **pack.to_dict(),
        "saved_at_utc": now.isoformat(),
        "git_branch": branch_name,
        "git_root": str(root),
    }
    raw = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False).encode("utf-8")

    hashed = _run_git(root, ["hash-object", "-w", "--stdin"], input_bytes=raw)
    if hashed.returncode != 0:
        raise GitStoreError(hashed.stderr.decode("utf-8", "replace").strip() or "hash-object failed")
    blob_oid = hashed.stdout.decode("utf-8").strip()

    immutable_ref = f"{REF_PREFIX}/{slug}/{stamp}-{blob_oid[:8]}"
    latest_ref = f"{REF_PREFIX}/{slug}/latest"
    for ref in (immutable_ref, latest_ref):
        upd = _run_git(root, ["update-ref", ref, blob_oid])
        if upd.returncode != 0:
            raise GitStoreError(upd.stderr.decode("utf-8", "replace").strip() or f"update-ref failed: {ref}")

    return {
        "blob_oid": blob_oid,
        "ref": immutable_ref,
        "latest_ref": latest_ref,
        "branch": branch_name,
        "repo_root": str(root),
    }


def load_checkpoint(
    repo_path: str | Path,
    *,
    ref: str | None = None,
    branch: str | None = None,
) -> dict[str, Any] | None:
    """Load a stored checkpoint JSON payload from a hidden Git ref."""
    root = resolve_git_root(repo_path)
    target_ref = ref or f"{REF_PREFIX}/{_safe_branch_slug(branch or current_branch(root))}/latest"
    proc = _run_git(root, ["cat-file", "-p", target_ref])
    if proc.returncode != 0:
        return None
    try:
        data = json.loads(proc.stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise GitStoreError(f"Corrupt checkpoint payload at {target_ref}: {exc}") from exc
    return data if isinstance(data, dict) else None


def _batch_load_blobs(root: Path, oids: list[str]) -> dict[str, dict[str, Any]]:
    """Load multiple checkpoint JSON blobs in one `git cat-file --batch` call."""
    if not oids:
        return {}
    stdin = ("\n".join(oids) + "\n").encode("utf-8")
    proc = _run_git(root, ["cat-file", "--batch"], input_bytes=stdin)
    if proc.returncode != 0:
        return {}
    buf = proc.stdout
    pos = 0
    loaded: dict[str, dict[str, Any]] = {}
    for _ in oids:
        nl = buf.find(b"\n", pos)
        if nl < 0:
            break
        header = buf[pos:nl].decode("utf-8", "replace").strip().split()
        pos = nl + 1
        if len(header) < 3 or header[1] == "missing":
            continue
        oid, _obj_type, size = header[0], header[1], int(header[2])
        raw = buf[pos : pos + size]
        pos += size + 1  # trailing newline after blob payload
        try:
            data = json.loads(raw.decode("utf-8"))
            if isinstance(data, dict):
                loaded[oid] = data
        except (ValueError, UnicodeDecodeError):
            continue
    return loaded


def _list_checkpoint_refs(root: Path, branch: str | None) -> list[tuple[str, str]]:
    pattern = f"{REF_PREFIX}/{_safe_branch_slug(branch)}" if branch else REF_PREFIX
    proc = _run_git(root, ["for-each-ref", "--format=%(refname) %(objectname)", pattern])
    if proc.returncode != 0:
        return []
    pairs: list[tuple[str, str]] = []
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and not parts[0].endswith("/latest"):
            pairs.append((parts[0], parts[1]))
    # Ref leaf starts with UTC stamp YYYYMMDDTHHMMSSZ-xxxxxxxx -> newest first without reading blobs
    pairs.sort(key=lambda item: item[0].rsplit("/", 1)[-1], reverse=True)
    return pairs


def list_checkpoints(
    repo_path: str | Path,
    *,
    branch: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """List saved hidden-ref checkpoints for a branch (or all branches when branch is None)."""
    root = resolve_git_root(repo_path)
    pairs = _list_checkpoint_refs(root, branch)[: max(limit * 2, 20)]
    blobs = _batch_load_blobs(root, [oid for _ref, oid in pairs])
    entries: list[dict[str, Any]] = []
    for ref_name, oid in pairs:
        data = blobs.get(oid)
        if not data:
            continue
        entries.append({
            "ref": ref_name,
            "blob_oid": oid,
            "saved_at_utc": data.get("saved_at_utc"),
            "branch": data.get("git_branch"),
            "provider": data.get("provider"),
            "session_id": data.get("session_id"),
            "boundary_sequence": data.get("boundary_sequence"),
            "estimated_tokens": data.get("estimated_tokens"),
            "markdown_sha256": data.get("markdown_sha256"),
        })
    entries.sort(key=lambda item: str(item.get("saved_at_utc") or ""), reverse=True)
    return entries[:limit]


def load_recent_checkpoints(
    repo_path: str | Path,
    *,
    branch: str | None = None,
    limit: int = 5,
    exclude_session_id: str | None = None,
) -> list[dict[str, Any]]:
    """Load the newest distinct-session checkpoints on a branch for cross-day memory rollup."""
    root = resolve_git_root(repo_path)
    target_branch = branch or current_branch(root)
    pairs = _list_checkpoint_refs(root, target_branch)[: max(limit * 6, 24)]
    blobs = _batch_load_blobs(root, [oid for _ref, oid in pairs])
    ordered = sorted(
        (blobs[oid] for _ref, oid in pairs if oid in blobs),
        key=lambda d: str(d.get("saved_at_utc") or ""),
        reverse=True,
    )
    seen_sessions: set[str] = set()
    if exclude_session_id:
        seen_sessions.add(exclude_session_id)
    loaded: list[dict[str, Any]] = []
    for payload in ordered:
        sid = str(payload.get("session_id") or "")
        if sid and sid in seen_sessions:
            continue
        if sid:
            seen_sessions.add(sid)
        loaded.append(payload)
        if len(loaded) >= limit:
            break
    return loaded


def prune_checkpoints(
    repo_path: str | Path,
    *,
    branch: str | None = None,
    keep: int = 10,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Delete old or session-specific hidden Git-ref checkpoints and refresh `latest`."""
    root = resolve_git_root(repo_path)
    target_branch = branch or current_branch(root)
    slug = _safe_branch_slug(target_branch)
    all_items = list_checkpoints(root, branch=target_branch, limit=500)
    to_delete: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []
    for idx, item in enumerate(all_items):
        if session_id is not None:
            (to_delete if item.get("session_id") == session_id else remaining).append(item)
        else:
            (remaining if idx < max(0, keep) else to_delete).append(item)

    deleted_refs: list[str] = []
    for item in to_delete:
        proc = _run_git(root, ["update-ref", "-d", item["ref"]])
        if proc.returncode == 0:
            deleted_refs.append(item["ref"])

    latest_ref = f"{REF_PREFIX}/{slug}/latest"
    if deleted_refs:
        if remaining:
            _run_git(root, ["update-ref", latest_ref, remaining[0]["blob_oid"]])
        else:
            _run_git(root, ["update-ref", "-d", latest_ref])
    return {"branch": target_branch, "deleted": deleted_refs, "remaining": len(remaining)}
