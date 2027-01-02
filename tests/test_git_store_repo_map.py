"""Tests for Git-native hidden-ref checkpoint store and AST repo symbol map."""

from __future__ import annotations

import subprocess
from pathlib import Path

from daemonstate.compiler import compile_handoff
from daemonstate.git_store import list_checkpoints, load_checkpoint, save_checkpoint
from daemonstate.models import SessionEvent, SessionTranscript
from daemonstate.repo_map import build_repo_map


def _init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-b", "main", str(path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test User"], check=True, capture_output=True)
    (path / "cache.py").write_text(
        "class LRUCache:\n    def get(self, key):\n        return None\n\ndef evict_oldest(items):\n    return items[1:]\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(path), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(path), "commit", "-m", "initial"], check=True, capture_output=True)


def test_hidden_git_ref_checkpoint_leaves_working_tree_clean(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)

    transcript = SessionTranscript(
        provider="codex",
        session_id="s-git-1",
        cwd=str(repo),
        events=(
            SessionEvent("u1", 1, "user_request", "user", "Fix LRUCache eviction in cache.py. Never push."),
            SessionEvent("c1", 2, "command_result", "tool", "1 failed in 0.2s", payload={"command": "pytest tests/test_cache.py", "cwd": str(repo), "exit_code": 1}),
        ),
    )
    pack = compile_handoff(transcript, repo_path=repo)
    saved = save_checkpoint(repo, pack)

    assert saved["ref"].startswith("refs/daemonstate/checkpoints/main/")
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True, check=True)
    assert status.stdout.strip() == ""

    loaded = load_checkpoint(repo)
    assert loaded is not None
    assert loaded["markdown_sha256"] == pack.markdown_sha256
    assert loaded["session_id"] == "s-git-1"

    listed = list_checkpoints(repo)
    assert len(listed) == 1
    assert listed[0]["ref"] == saved["ref"]


def test_repo_map_extracts_python_and_ts_symbols_for_dirty_files(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    (repo / "cache.py").write_text(
        "class LRUCache:\n    def get(self, key):\n        return key\n    def put(self, key, val):\n        pass\n",
        encoding="utf-8",
    )
    (repo / "worker.ts").write_text("export async function syncQueue(id: string) { return id; }\n", encoding="utf-8")

    rmap = build_repo_map(repo)
    assert rmap["branch"] == "main"
    assert rmap["dirty_count"] == 2
    by_path = {entry["path"]: entry for entry in rmap["symbol_map"]}
    assert "class LRUCache(get, put)" in by_path["cache.py"]["symbols"]
    assert "syncQueue" in by_path["worker.ts"]["symbols"]
