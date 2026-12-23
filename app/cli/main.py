from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from app.cli.http import api_request, APIError

DEFAULT_BASE_URL = "http://localhost:8000"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="daemonstate", description="DaemonState CLI.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest_parser = subparsers.add_parser("ingest", help="Ingest files or directories.")
    ingest_parser.add_argument("path", help="File or directory to ingest")
    ingest_parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    ingest_parser.add_argument("--api-key", default=None, help="API key for protected servers")
    ingest_parser.add_argument("--sync", action="store_true", help="Process synchronously")
    ingest_parser.add_argument("--json", action="store_true", dest="json_output")
    ingest_parser.set_defaults(func=run_ingest)

    query_parser = subparsers.add_parser("query", help="Query structured context.")
    query_parser.add_argument("question", help="Question to ask")
    query_parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    query_parser.add_argument("--api-key", default=None, help="API key for protected servers")
    query_parser.add_argument("--workspace-id", default=None)
    query_parser.add_argument(
        "--retrieval-mode", choices=["indexed", "live", "combined"], default="indexed"
    )
    query_parser.add_argument(
        "--live-source", action="append", default=[], choices=["local_repo", "github"]
    )
    query_parser.add_argument("--repo", default=None, help="Active indexed local repo path")
    query_parser.add_argument("--json", action="store_true", dest="json_output")
    query_parser.set_defaults(func=run_query)

    prepare_parser = subparsers.add_parser("prepare", help="Compile a context_pack.v2 for a coding task.")
    prepare_parser.add_argument("objective", help="Coding-agent objective")
    prepare_parser.add_argument("--repo", default=".", help="Repository path to inspect")
    prepare_parser.add_argument("--target-model", default="general-coder", help="Target coding model name")
    prepare_parser.add_argument("--budget", type=int, default=None, help="Context token budget")
    prepare_parser.add_argument("--workspace-id", default=None)
    prepare_parser.add_argument("--out", default=None, help="Write markdown context pack to this path")
    prepare_parser.add_argument("--manifest-out", default=None, help="Write manifest JSON to this path")
    prepare_parser.add_argument(
        "--file-output-only",
        action="store_true",
        help="Do not persist; manifest marks persistence.available=false",
    )
    prepare_parser.add_argument("--json", action="store_true", dest="json_output")
    prepare_parser.set_defaults(func=run_prepare)

    continue_parser = subparsers.add_parser(
        "continue",
        help="Resolve current task state, compile it, and optionally run another coding harness.",
    )
    continue_parser.add_argument(
        "objective",
        nargs="?",
        default=None,
        help="Optional trusted objective; inferred from current task/session when omitted",
    )
    continue_parser.add_argument("--repo", default=".", help="Git repository path")
    continue_parser.add_argument("--workspace-id", required=True)
    continue_parser.add_argument(
        "--checkpoint-id",
        default=None,
        help="Continue one exact durable checkpoint instead of selecting the latest compatible one",
    )
    continue_parser.add_argument(
        "--checkpoint-source-id",
        default=None,
        help="Source-document UUID required for a legacy provider-compaction checkpoint",
    )
    continue_parser.add_argument(
        "--into",
        choices=["codex", "claude", "opencode"],
        default=None,
        help="Run the compiled continuation in this local coding harness",
    )
    continue_parser.add_argument(
        "--target-model",
        default="general-coder",
        help="Context compiler model/profile target",
    )
    continue_parser.add_argument(
        "--provider-model",
        default=None,
        help="Optional model passed to the selected provider CLI",
    )
    continue_parser.add_argument(
        "--provider-effort",
        choices=["low", "medium", "high", "xhigh", "max", "ultra"],
        default=None,
        help="Optional Codex reasoning effort",
    )
    continue_parser.add_argument(
        "--task-mode",
        choices=["change", "diagnose", "review", "report", "plan", "test_only"],
        default=None,
        help="Explicit execution authority mode",
    )
    continue_parser.add_argument("--budget", type=int, default=None)
    continue_parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Do not refresh local Codex, Claude Code, and OpenCode histories first",
    )
    continue_parser.add_argument(
        "--out",
        default=None,
        help="Write the canonical execution prompt to this path",
    )
    continue_parser.add_argument("--output-limit-bytes", type=int, default=32_768)
    continue_parser.add_argument("--command-timeout", type=float, default=3_600.0)
    continue_parser.add_argument("--verification-timeout", type=float, default=900.0)
    continue_parser.add_argument("--json", action="store_true", dest="json_output")
    continue_parser.set_defaults(func=run_continue)

    graph_parser = subparsers.add_parser("graph", help="Get knowledge graph.")
    graph_parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    graph_parser.add_argument("--api-key", default=None, help="API key for protected servers")
    graph_parser.add_argument("--json", action="store_true", dest="json_output")
    graph_parser.set_defaults(func=run_graph)

    repo_parser = subparsers.add_parser("repo", help="Inspect or index a local repository.")
    repo_subparsers = repo_parser.add_subparsers(dest="repo_command", required=True)
    repo_index_parser = repo_subparsers.add_parser("index", help="Index repo files and symbols.")
    repo_index_parser.add_argument("path", nargs="?", default=".")
    repo_index_parser.add_argument("--workspace-id", default=None)
    repo_index_parser.add_argument("--no-persist", action="store_true")
    repo_index_parser.add_argument("--json", action="store_true", dest="json_output")
    repo_index_parser.set_defaults(func=run_repo)

    repo_watch_parser = repo_subparsers.add_parser(
        "watch",
        help="Watch a local repository and persist bounded change evidence.",
    )
    repo_watch_parser.add_argument("path", nargs="?", default=".")
    repo_watch_parser.add_argument("--workspace-id", required=True)
    repo_watch_parser.add_argument("--poll-interval", type=float, default=2.0)
    repo_watch_parser.add_argument("--debounce", type=float, default=0.5)
    repo_watch_parser.add_argument(
        "--once",
        action="store_true",
        help="Run one poll cycle and stop.",
    )
    repo_watch_parser.add_argument(
        "--max-cycles",
        type=int,
        default=None,
        help="Stop after this many poll cycles (primarily for tests/automation).",
    )
    repo_watch_parser.add_argument("--json", action="store_true", dest="json_output")
    repo_watch_parser.set_defaults(func=run_repo)

    eval_parser = subparsers.add_parser("eval", help="Run local quality evals.")
    eval_parser.add_argument(
        "suite", choices=["extraction", "harness"], help="Eval suite to run"
    )
    eval_parser.add_argument(
        "--input",
        default=None,
        help="JSON experiment rows for the harness paired evaluator",
    )
    eval_parser.add_argument(
        "--minimum-directional-tasks",
        type=int,
        default=10,
        help="Minimum complete task triplets before reporting a directional result",
    )
    eval_parser.add_argument("--json", action="store_true", dest="json_output")
    eval_parser.set_defaults(func=run_eval)

    harness_parser = subparsers.add_parser(
        "harness",
        help="Wrap an explicit local coding-agent command and measure observed outcomes.",
    )
    harness_subparsers = harness_parser.add_subparsers(
        dest="harness_command", required=True
    )
    harness_run_parser = harness_subparsers.add_parser(
        "run",
        help="Compile context, run one explicit worker command, and preserve evidence.",
        epilog=(
            "Worker syntax: append `-- executable arg ...`. An exact "
            "`{context_file}` argument is replaced with the generated brief path."
        ),
    )
    harness_run_parser.add_argument("objective", help="Trusted coding task objective")
    harness_run_parser.add_argument("--repo", default=".", help="Git repository path")
    harness_run_parser.add_argument("--workspace-id", required=True)
    harness_run_parser.add_argument(
        "--target-model", default="general-coder", help="Worker model name or profile"
    )
    harness_run_parser.add_argument(
        "--task-mode",
        choices=["change", "diagnose", "review", "report", "plan", "test_only"],
        default=None,
        help="Explicit execution authority mode for the canonical worker contract",
    )
    harness_run_parser.add_argument("--budget", type=int, default=None)
    harness_run_parser.add_argument(
        "--run-key",
        default=None,
        help="Optional workspace-level duplicate guard; generated when omitted",
    )
    harness_run_parser.add_argument(
        "--tool", default="local-harness", help="Worker/tool label stored with the run"
    )
    harness_run_parser.add_argument(
        "--verify",
        action="store_true",
        help="Explicitly run required verification commands from the compiled pack",
    )
    harness_run_parser.add_argument(
        "--output-limit-bytes", type=int, default=32_768
    )
    harness_run_parser.add_argument("--command-timeout", type=float, default=3_600.0)
    harness_run_parser.add_argument(
        "--verification-timeout", type=float, default=900.0
    )
    harness_run_parser.add_argument("--json", action="store_true", dest="json_output")
    harness_run_parser.set_defaults(func=run_harness, worker_command=[])

    harness_report_parser = harness_subparsers.add_parser(
        "report", help="Summarize observed outcomes by model and model profile."
    )
    harness_report_parser.add_argument("--workspace-id", required=True)
    harness_report_parser.add_argument("--json", action="store_true", dest="json_output")
    harness_report_parser.set_defaults(func=run_harness)

    worker_parser = subparsers.add_parser("worker", help="Run local background workers.")
    worker_subparsers = worker_parser.add_subparsers(dest="worker_command", required=True)
    sync_worker_parser = worker_subparsers.add_parser("sync", help="Drain pending connector sync jobs.")
    sync_worker_parser.add_argument("--limit", type=int, default=10)
    sync_worker_parser.add_argument("--watch", action="store_true", help="Keep polling for jobs")
    sync_worker_parser.add_argument("--poll-interval", type=float, default=None)
    sync_worker_parser.add_argument("--lease-seconds", type=int, default=None)
    sync_worker_parser.add_argument("--retry-base-seconds", type=int, default=None)
    sync_worker_parser.add_argument("--retry-max-seconds", type=int, default=None)
    sync_worker_parser.add_argument("--worker-id", default=None)
    sync_worker_parser.add_argument(
        "--redrive-dead-letter",
        action="store_true",
        help="Requeue unfinished source-ingestion dead letters before polling.",
    )
    sync_worker_parser.add_argument("--json", action="store_true", dest="json_output")
    sync_worker_parser.set_defaults(func=run_sync_worker)

    db_parser = subparsers.add_parser("db", help="Manage database migrations.")
    db_subparsers = db_parser.add_subparsers(dest="db_command", required=True)
    db_deploy_parser = db_subparsers.add_parser(
        "deploy",
        help=(
            "Acquire the migration lock, reconcile legacy installations, and "
            "upgrade or stamp the database at the current schema head."
        ),
    )
    db_deploy_parser.add_argument("--database-url", default=None)
    db_deploy_parser.set_defaults(func=run_db)
    db_upgrade_parser = db_subparsers.add_parser("upgrade", help="Run Alembic migrations.")
    db_upgrade_parser.add_argument("revision", nargs="?", default="head")
    db_upgrade_parser.add_argument("--database-url", default=None)
    db_upgrade_parser.set_defaults(func=run_db)
    db_current_parser = db_subparsers.add_parser("current", help="Show current Alembic revision.")
    db_current_parser.add_argument("--database-url", default=None)
    db_current_parser.set_defaults(func=run_db)
    db_history_parser = db_subparsers.add_parser("history", help="Show Alembic revision history.")
    db_history_parser.add_argument("--database-url", default=None)
    db_history_parser.set_defaults(func=run_db)
    db_stamp_parser = db_subparsers.add_parser(
        "stamp-head",
        help="Mark an existing database as current without running migrations.",
    )
    db_stamp_parser.add_argument("--database-url", default=None)
    db_stamp_parser.set_defaults(func=run_db)

    credentials_parser = subparsers.add_parser("credentials", help="Manage stored credentials.")
    credentials_subparsers = credentials_parser.add_subparsers(
        dest="credentials_command",
        required=True,
    )
    credentials_rotate_parser = credentials_subparsers.add_parser(
        "rotate",
        help="Re-encrypt stored connector credentials with the primary ENCRYPTION_KEY.",
    )
    credentials_rotate_parser.add_argument("--database-url", default=None)
    credentials_rotate_parser.set_defaults(func=run_credentials)

    mcp_parser = subparsers.add_parser("mcp", help="Start MCP server.")
    mcp_parser.set_defaults(func=run_mcp)

    init_parser = subparsers.add_parser(
        "init",
        help="Initialize the local database and create or reuse a workspace for a repo.",
    )
    init_parser.add_argument("--repo", default=".", help="Local repository path")
    init_parser.add_argument("--name", default=None, help="Optional workspace display name")
    init_parser.add_argument("--database-url", default=None, help="Optional database URL override")
    init_parser.add_argument("--json", action="store_true", dest="json_output")
    init_parser.set_defaults(func=run_init)

    return parser


def run_init(args: argparse.Namespace) -> int:
    import asyncio

    try:
        payload = asyncio.run(_init_local_workspace(args))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        print(json.dumps(payload, indent=2))
    else:
        status = "created" if payload["created"] else "reused"
        print(f"workspace {status}: {payload['name']} ({payload['slug']})")
        print(f"workspace_id: {payload['workspace_id']}")
        print(f"repo_path: {payload['repo_path']}")
    return 0


async def _init_local_workspace(args: argparse.Namespace) -> dict:
    import re
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.config import settings
    from app.database import create_database_engine
    from app.models import Workspace

    repo_path = Path(args.repo).expanduser().resolve()
    if not repo_path.exists():
        raise ValueError(f"Repository path does not exist: {repo_path}")

    database_url = args.database_url or settings.database_url
    await _deploy_database(database_url=database_url)

    name = (args.name or repo_path.name or "workspace").strip()
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "workspace"

    engine = create_database_engine(database_url, application_name="daemonstate-cli-init")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session:
            existing = await session.scalar(select(Workspace).where(Workspace.slug == slug))
            if existing is not None:
                workspace = existing
                created = False
            else:
                workspace = Workspace(name=name, slug=slug, kind="project")
                session.add(workspace)
                await session.commit()
                created = True
            return {
                "workspace_id": str(workspace.id),
                "name": workspace.name,
                "slug": workspace.slug,
                "repo_path": str(repo_path),
                "created": created,
            }
    finally:
        await engine.dispose()


def run_ingest(args: argparse.Namespace) -> int:
    from app.importers.generic import GenericFileScanner

    scanner = GenericFileScanner()
    source_path = Path(args.path).expanduser()
    ok, err = scanner.validate_source(source_path)
    if not ok:
        print(f"Error: {err}", file=sys.stderr)
        return 1

    documents = list(scanner.ingest(source_path))
    if not documents:
        print("No readable files found.", file=sys.stderr)
        return 1

    payload = {
        "documents": [
            {
                "source_type": "local",
                "external_id": doc.external_id,
                "content": doc.content,
                "author": doc.author,
                "url": doc.source_url,
                "metadata": doc.metadata,
            }
            for doc in documents
        ]
    }

    try:
        suffix = "?sync=true" if args.sync else ""
        if len(payload["documents"]) == 1:
            resp = api_request(
                args.base_url,
                "POST",
                f"/api/sources{suffix}",
                payload=payload["documents"][0],
                api_key=_api_key(args),
            )
        else:
            resp = api_request(
                args.base_url,
                "POST",
                f"/api/sources/bulk{suffix}",
                payload=payload,
                api_key=_api_key(args),
            )
    except APIError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        print(json.dumps(resp, indent=2))
    else:
        count = resp.get("created", 1)
        print(f"Ingested {count} document(s).")
    return 0


def run_query(args: argparse.Namespace) -> int:
    payload = {"question": args.question}
    if args.workspace_id:
        payload["workspace_id"] = args.workspace_id
    if args.retrieval_mode != "indexed":
        payload["retrieval_mode"] = args.retrieval_mode
        payload["live_sources"] = args.live_source
    if args.repo:
        payload["repo_path"] = args.repo
    try:
        resp = api_request(
            args.base_url,
            "POST",
            "/api/query",
            payload=payload,
            api_key=_api_key(args),
        )
    except APIError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        print(json.dumps(resp, indent=2))
    else:
        print(resp.get("answer", "No answer."))
        print(f"confidence: {resp.get('confidence', 0)}")
        for src in resp.get("sources", [])[:3]:
            print(f"  source: {src.get('type', '')} {src.get('url', '')}")
    return 0


def run_prepare(args: argparse.Namespace) -> int:
    import asyncio

    try:
        result = asyncio.run(_compile_prepare(args))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    markdown_path = None
    manifest_path = None
    if args.out:
        markdown_path = str(Path(args.out).expanduser())
        Path(markdown_path).parent.mkdir(parents=True, exist_ok=True)
        Path(markdown_path).write_text(result.markdown, encoding="utf-8")
    if args.manifest_out:
        manifest_path = str(Path(args.manifest_out).expanduser())
        Path(manifest_path).parent.mkdir(parents=True, exist_ok=True)
        Path(manifest_path).write_text(
            json.dumps(result.manifest, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    payload = {
        "context_pack_id": result.context_pack_id,
        "schema_version": result.schema_version,
        "health_score": result.health_score,
        "markdown_path": markdown_path,
        "manifest_path": manifest_path,
        "persistence": result.manifest.get("persistence"),
        "manifest": result.manifest,
    }
    if args.json_output:
        print(json.dumps(payload, indent=2))
    else:
        if markdown_path:
            print(f"wrote markdown: {markdown_path}")
        else:
            print(result.markdown)
        if manifest_path:
            print(f"wrote manifest: {manifest_path}")
        if result.context_pack_id:
            print(f"context_pack_id: {result.context_pack_id}")
        else:
            print("context_pack_id: null (file-output-only)")
    return 0


async def _compile_prepare(args: argparse.Namespace):
    from app.database import AsyncSessionLocal
    from app.services.context_compiler import ContextCompiler

    if args.file_output_only:
        compiler = ContextCompiler(None)
        return await compiler.compile_context_pack(
            args.objective,
            workspace_id=args.workspace_id,
            repo_path=args.repo,
            target_model=args.target_model,
            token_budget=args.budget,
            persist=False,
        )

    async with AsyncSessionLocal() as session:
        compiler = ContextCompiler(session)
        result = await compiler.compile_context_pack(
            args.objective,
            workspace_id=args.workspace_id,
            repo_path=args.repo,
            target_model=args.target_model,
            token_budget=args.budget,
            persist=True,
        )
        await session.commit()
        return result


def run_continue(args: argparse.Namespace) -> int:
    import asyncio

    try:
        data = asyncio.run(_prepare_and_maybe_run_continuation(args))
    except KeyboardInterrupt:
        print("continuation interrupted", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    preparation = (
        data.get("preparation")
        if isinstance(data.get("preparation"), dict)
        else data
    )
    execution_prompt = str(
        preparation.get("execution_prompt")
        or data.get("execution_prompt")
        or ""
    )
    if not execution_prompt:
        print(
            "Error: continuation preparation returned no canonical execution prompt",
            file=sys.stderr,
        )
        return 1
    if args.out:
        output_path = Path(args.out).expanduser()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(execution_prompt, encoding="utf-8")
        data["execution_prompt_path"] = str(output_path)

    if args.json_output:
        print(json.dumps(data, indent=2, default=str))
        return _continuation_exit_code(data, into=args.into)

    task = preparation.get("task") or data.get("task") or {}
    readiness = preparation.get("readiness") or data.get("readiness")
    readiness_status = (
        readiness.get("status") if isinstance(readiness, dict) else readiness
    )
    print(
        "continuation ready: "
        f"task={task.get('id') or task.get('task_id') or 'unavailable'} "
        f"readiness={readiness_status or 'unknown'}"
    )
    if args.out:
        print(f"wrote execution prompt: {data['execution_prompt_path']}")
    elif not args.into:
        print(execution_prompt)
    if data.get("attention"):
        for item in data["attention"]:
            message = item.get("message") if isinstance(item, dict) else str(item)
            print(f"attention: {message}")
    if args.into:
        delivery = data.get("delivery") or {}
        run = data.get("run") or {}
        outcome = data.get("outcome") or _continuation_observed_outcome(run)
        if delivery:
            print(
                f"delivered to {delivery.get('provider', args.into)} "
                f"({delivery.get('mode', 'fresh')}): "
                f"status={run.get('status', 'unknown')} "
                f"outcome={outcome.get('status', 'unknown')} "
                f"run_id={run.get('run_id', 'unavailable')}"
            )
        else:
            print(
                f"not delivered to {args.into}: "
                f"status={run.get('status', 'not_started')} "
                f"reason={run.get('reason', 'continuation is not ready')}"
            )
    return _continuation_exit_code(data, into=args.into)


async def _prepare_and_maybe_run_continuation(args: argparse.Namespace) -> dict:
    from uuid import UUID

    from app.database import AsyncSessionLocal
    from app.models import Workspace
    from app.services.access import AccessScope
    from app.services.continuation import ContinuationService
    from app.services.continuation_runtime import ContinuationRunService

    workspace_id = UUID(str(args.workspace_id))
    async with AsyncSessionLocal() as session:
        if await session.get(Workspace, workspace_id) is None:
            raise ValueError(f"Workspace not found: {workspace_id}")
        if args.into:
            result = await ContinuationRunService(session).run(
                workspace_id=workspace_id,
                access_scope=AccessScope.local(),
                repo_path=args.repo,
                objective=args.objective,
                checkpoint_id=args.checkpoint_id,
                checkpoint_source_id=(
                    UUID(str(args.checkpoint_source_id))
                    if args.checkpoint_source_id
                    else None
                ),
                target_model=args.target_model,
                target_provider=args.into,
                provider_model=args.provider_model,
                provider_effort=getattr(args, "provider_effort", None),
                task_mode=getattr(args, "task_mode", None),
                token_budget=args.budget,
                sync_sessions=not bool(args.no_sync),
                output_limit_bytes=args.output_limit_bytes,
                command_timeout_seconds=args.command_timeout,
                verification_timeout_seconds=args.verification_timeout,
            )
            return result.to_dict()

        prepared = await ContinuationService(session).prepare(
            workspace_id=workspace_id,
            access_scope=AccessScope.local(),
            repo_path=args.repo,
            objective=args.objective,
            checkpoint_id=args.checkpoint_id,
            checkpoint_source_id=(
                UUID(str(args.checkpoint_source_id))
                if args.checkpoint_source_id
                else None
            ),
            task_mode=getattr(args, "task_mode", None),
            target_model=args.target_model,
            token_budget=args.budget,
            sync_sessions=not bool(args.no_sync),
        )
        data = prepared.to_dict() if hasattr(prepared, "to_dict") else dict(prepared)
        await session.commit()
        return data


def _continuation_execution_block(data: dict) -> str | None:
    readiness = data.get("readiness")
    status = (
        str(readiness.get("status") or "").strip().lower()
        if isinstance(readiness, dict)
        else str(readiness or "").strip().lower()
    )
    if status in {"ready", "review_required"}:
        return None
    if status == "blocked":
        return "continuation readiness is blocked and cannot be overridden"
    return "continuation readiness is unknown; execution failed closed"


def _continuation_observed_outcome(run: dict) -> dict[str, object]:
    if str(run.get("status") or "").strip().lower() != "completed":
        return {"status": "execution_failed", "verified": False}
    return {
        "status": "requirements_unproven",
        "verified": False,
    }


def _continuation_exit_code(data: dict, *, into: str | None) -> int:
    if not into:
        return 0
    outcome = data.get("outcome")
    if not isinstance(outcome, dict):
        outcome = _continuation_observed_outcome(data.get("run") or {})
    return 0 if outcome.get("verified") is True else 1


def run_repo(args: argparse.Namespace) -> int:
    import asyncio

    if args.repo_command == "watch":
        try:
            result = asyncio.run(_watch_repo(args))
        except KeyboardInterrupt:
            print("repo watch stopped", file=sys.stderr)
            return 130
        except Exception as exc:
            code = getattr(exc, "code", None)
            prefix = f"Error [{code}]" if code else "Error"
            print(f"{prefix}: {exc}", file=sys.stderr)
            return 1
        if args.json_output:
            print(json.dumps(result.to_dict(), indent=2))
        else:
            print(
                "repo watch complete: "
                f"cycles={result.cycles} "
                f"changes={result.changes_detected} "
                f"events_created={result.events_created} "
                f"stopped={result.stopped_reason}"
            )
        return 0

    try:
        frame = asyncio.run(_index_repo(args))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    data = frame.to_manifest()
    data["indexed_file_count"] = len(frame.indexed_files)
    data["indexed_symbol_count"] = sum(len(item.symbols) for item in frame.indexed_files)
    if args.json_output:
        print(json.dumps(data, indent=2))
    else:
        print(
            "repo index: "
            f"files={data['indexed_file_count']} "
            f"symbols={data['indexed_symbol_count']} "
            f"persistence={data['persistence']['available']}"
        )
    return 0


async def _index_repo(args: argparse.Namespace):
    from app.database import AsyncSessionLocal
    from app.services.repo_indexer import RepoIndexer

    if args.no_persist:
        return await RepoIndexer(None).inspect_repo(
            args.path,
            workspace_id=args.workspace_id,
            persist=False,
        )
    async with AsyncSessionLocal() as session:
        frame = await RepoIndexer(session).inspect_repo(
            args.path,
            workspace_id=args.workspace_id,
            persist=True,
        )
        await session.commit()
        return frame


async def _watch_repo(args: argparse.Namespace):
    from app.database import AsyncSessionLocal
    from app.services.repo_watcher import watch_repository

    def _print_event(event) -> None:
        data = event.to_dict()
        if args.json_output:
            print(json.dumps({"type": "repository_event", **data}), flush=True)
            return
        print(
            "repo change: "
            f"added={data['files_added']} "
            f"changed={data['files_changed']} "
            f"deleted={data['files_deleted']} "
            f"snapshot={data['snapshot_fingerprint'][:12]}",
            flush=True,
        )

    async with AsyncSessionLocal() as session:
        return await watch_repository(
            session,
            repo_path=args.path,
            workspace_id=args.workspace_id,
            poll_interval_seconds=args.poll_interval,
            debounce_seconds=args.debounce,
            once=args.once,
            max_cycles=args.max_cycles,
            on_event=_print_event,
        )


def run_graph(args: argparse.Namespace) -> int:
    try:
        resp = api_request(args.base_url, "GET", "/api/graph", api_key=_api_key(args))
    except APIError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        print(json.dumps(resp, indent=2))
    else:
        models = resp.get("models", [])
        components = resp.get("components", [])
        relationships = resp.get("relationships", [])
        print(f"Models: {len(models)}, Components: {len(components)}, Relationships: {len(relationships)}")
        for m in models:
            print(f"  {m['name']} ({m.get('component_count', 0)} components)")
    return 0


def run_eval(args: argparse.Namespace) -> int:
    if args.suite == "extraction":
        from app.evals.extraction import run_extraction_eval
        report = run_extraction_eval()
    elif args.suite == "harness":
        from app.evals.harness_outcomes import evaluate_paired_experiment

        if not args.input:
            print("Error: --input is required for the harness eval", file=sys.stderr)
            return 1
        raw = json.loads(Path(args.input).expanduser().read_text(encoding="utf-8"))
        rows = raw.get("rows") if isinstance(raw, dict) else raw
        if not isinstance(rows, list):
            print("Error: harness eval input must be a JSON list or {'rows': [...]}", file=sys.stderr)
            return 1
        report = evaluate_paired_experiment(
            rows,
            minimum_directional_tasks=args.minimum_directional_tasks,
        )
    else:
        print(f"Unknown eval suite: {args.suite}", file=sys.stderr)
        return 1

    data = report.to_dict()
    if args.json_output:
        print(json.dumps(data, indent=2))
    elif args.suite == "extraction":
        print(
            f"{args.suite}: {data['passed_count']}/{data['case_count']} passed "
            f"({data['pass_rate']:.0%})"
        )
        for case in data["cases"]:
            status = "PASS" if case["passed"] else "FAIL"
            print(f"  {status} {case['id']}")
            problems = (
                case["warnings"]
                + [f"missing fact type: {item}" for item in case["missing_fact_types"]]
                + [f"missing term: {item}" for item in case["missing_terms"]]
                + [
                    f"missing relationship: {item}"
                    for item in case["missing_relationship_types"]
                ]
            )
            for problem in problems:
                print(f"    - {problem}")
    else:
        print(
            f"harness: paired_tasks={data['task_count']} "
            f"claim_status={data['claim_status']}"
        )
        for condition in data["conditions"]:
            print(
                f"  {condition['label']}: solved={condition['solved_count']}/"
                f"{condition['task_count']} ({condition['solve_rate']:.0%})"
            )
    if args.suite == "extraction":
        return 0 if data["failed_count"] == 0 else 1
    return 0


def run_harness(args: argparse.Namespace) -> int:
    import asyncio

    if args.harness_command == "report":
        try:
            data = asyncio.run(_harness_outcome_report(args))
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        if args.json_output:
            print(json.dumps(data, indent=2))
        else:
            print(
                f"harness outcomes: observed_runs={data['observed_runs']} "
                f"groups={len(data['groups'])}"
            )
            for group in data["groups"]:
                print(
                    f"  {group['model']} / {group['model_profile']}: "
                    f"verified={group['verified_successful_runs']}/"
                    f"{group['observed_runs']}"
                )
        return 0

    worker_command = list(args.worker_command or [])
    if worker_command and worker_command[0] == "--":
        worker_command = worker_command[1:]
    if not worker_command:
        print("Error: provide an explicit worker command after `--`", file=sys.stderr)
        return 1
    try:
        data = asyncio.run(_run_local_harness(args, worker_command))
    except KeyboardInterrupt:
        print("harness run interrupted", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        print(json.dumps(data, indent=2))
    else:
        print(f"harness run: status={data['status']} run_id={data['run_id']}")
        print(f"context_pack_id: {data['context_pack_id']}")
        print(f"changed_files: {len(data['changed_files'])}")
        if not args.verify:
            print("verification: not executed (pass --verify to authorize it)")
        else:
            print(f"verification: {len(data['verification_results'])} command(s) executed")
    return 0 if data["status"] == "completed" else 1


async def _run_local_harness(
    args: argparse.Namespace,
    worker_command: list[str],
) -> dict:
    import asyncio
    from uuid import UUID, uuid4

    from sqlalchemy import select

    from app.database import AsyncSessionLocal
    from app.models import AgentRun, Workspace
    from app.services.access import AccessScope
    from app.services.context_compiler import ContextCompiler
    from app.services.continuation_execution import (
        compile_and_persist_continuation_execution,
    )
    from app.services.local_harness import (
        LocalHarnessRunner,
        capture_repository_snapshot,
    )
    from app.time import utc_now

    workspace_id = UUID(str(args.workspace_id))
    run_key = str(args.run_key or f"local:{uuid4()}")
    access_scope = AccessScope.local()
    if not run_key.strip() or len(run_key) > 255:
        raise ValueError("run_key must contain 1 to 255 characters")

    async with AsyncSessionLocal() as session:
        if await session.get(Workspace, workspace_id) is None:
            raise ValueError(f"Workspace not found: {workspace_id}")
        pack_result = await ContextCompiler(session).compile_context_pack(
            args.objective,
            workspace_id=workspace_id,
            repo_path=args.repo,
            target_model=args.target_model,
            token_budget=args.budget,
            persist=True,
            access_scope=access_scope,
        )
        if not pack_result.context_pack_id:
            raise RuntimeError("context compiler returned no durable context_pack_id")
        pack_id = UUID(str(pack_result.context_pack_id))
        repository_snapshot = await capture_repository_snapshot(args.repo)
        compiled_execution = await compile_and_persist_continuation_execution(
            session,
            access_scope=access_scope,
            workspace_id=workspace_id,
            context_pack_id=pack_id,
            request_verbatim=str(args.objective),
            task_mode=getattr(args, "task_mode", None),
            repository=repository_snapshot.to_dict(),
            restored_checkpoint=None,
            context_manifest=pack_result.manifest,
        )
        existing = await session.scalar(
            select(AgentRun).where(
                AgentRun.workspace_id == workspace_id,
                AgentRun.run_key == run_key,
            )
        )
        if existing is not None:
            raise ValueError(
                f"run_key {run_key!r} already exists in this workspace; "
                "use a new key for a new execution"
            )
        repo_state = pack_result.manifest.get("repo_state") or {}
        run = AgentRun(
            workspace_id=workspace_id,
            context_pack_id=pack_id,
            continuation_execution_id=compiled_execution.execution.id,
            run_key=run_key,
            tool=str(args.tool or "local-harness"),
            model=str(args.target_model),
            objective=str(args.objective),
            branch=repo_state.get("branch"),
            base_commit=repo_state.get("head_commit") or repo_state.get("base_commit"),
            started_at=utc_now(),
            status="running",
        )
        session.add(run)
        await session.commit()
        try:
            result = await LocalHarnessRunner(
                session,
                output_limit_bytes=args.output_limit_bytes,
                command_timeout_seconds=args.command_timeout,
                verification_timeout_seconds=args.verification_timeout,
            ).run(
                context_pack_id=pack_id,
                run_id=run.id,
                repo_path=args.repo,
                command=worker_command,
                verify=bool(args.verify),
                expected_status_fingerprint=(
                    repository_snapshot.status_fingerprint
                ),
                continuation_execution_id=compiled_execution.execution.id,
            )
        except BaseException:
            run.status = "failed"
            run.ended_at = utc_now()
            await asyncio.shield(session.commit())
            raise
        return {
            **result.to_dict(),
            "target_model": args.target_model,
            "continuation_execution_id": str(
                compiled_execution.execution.id
            ),
            "task_mode": compiled_execution.contract.task_mode.value,
            "model_profile": pack_result.manifest.get("target_model", {}).get("profile"),
            "execution_policy": pack_result.manifest.get("execution_policy"),
            "verification_authorized": bool(args.verify),
        }


async def _harness_outcome_report(args: argparse.Namespace) -> dict:
    from uuid import UUID

    from app.database import AsyncSessionLocal
    from app.services.harness_outcomes import HarnessOutcomeService

    async with AsyncSessionLocal() as session:
        report = await HarnessOutcomeService(session).summarize(
            workspace_id=UUID(str(args.workspace_id))
        )
        return report.to_dict()


def run_sync_worker(args: argparse.Namespace) -> int:
    import asyncio
    import logging
    import random
    import signal

    from sqlalchemy import text

    from app.config import settings, validate_runtime_configuration
    from app.database import create_database_engine, schema_is_current
    from app.observability import (
        configure_logging,
        record_sync_worker_result,
    )
    from app.services.credentials import validate_connector_credentials
    from app.services.sync_worker import run_pending_sync_jobs

    configure_logging()
    validate_runtime_configuration()
    logger = logging.getLogger("daemonstate.sync-worker")

    async def _verify_schema() -> None:
        if settings.auto_migrate:
            return
        check_engine = create_database_engine(
            settings.database_url,
            application_name="daemonstate-worker-schema-check",
        )
        try:
            async with check_engine.connect() as conn:
                if not await schema_is_current(conn):
                    raise RuntimeError(
                        "Database schema is not current; run `daemonstate db deploy` first"
                    )
                if settings.environment.strip().lower() == "production":
                    await validate_connector_credentials(conn)
        finally:
            await check_engine.dispose()

    async def _run_once(shutdown_event: asyncio.Event | None = None):
        worker_options = {
            "limit": args.limit,
            "worker_id": args.worker_id,
            "lease_seconds": args.lease_seconds,
            "retry_base_seconds": args.retry_base_seconds,
            "retry_max_seconds": args.retry_max_seconds,
        }
        if shutdown_event is not None:
            worker_options["shutdown_event"] = shutdown_event
        return await run_pending_sync_jobs(
            **worker_options,
        )

    async def _redrive_dead_letters() -> int:
        from app.database import create_database_engine
        from app.services.source_ingestion_worker import (
            redrive_dead_letter_source_ingestion_jobs,
        )
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

        redrive_engine = create_database_engine(
            settings.database_url,
            application_name="daemonstate-source-redrive",
        )
        try:
            factory = async_sessionmaker(
                redrive_engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )
            async with factory() as session:
                count = await redrive_dead_letter_source_ingestion_jobs(session)
                await session.commit()
                return count
        finally:
            await redrive_engine.dispose()

    async def _health_heartbeat(
        stop: asyncio.Event,
        poll_healthy: asyncio.Event,
    ) -> None:
        health_path = Path(settings.sync_worker_health_file)
        health_engine = create_database_engine(
            settings.database_url,
            application_name="daemonstate-worker-health",
        )
        interval = max(1.0, settings.sync_worker_health_interval_seconds)
        try:
            while not stop.is_set():
                if poll_healthy.is_set():
                    try:
                        async with health_engine.connect() as conn:
                            await conn.execute(text("SELECT 1"))
                            schema_current = (
                                True
                                if settings.auto_migrate
                                else await schema_is_current(conn)
                            )
                            if (
                                schema_current
                                and settings.environment.strip().lower()
                                == "production"
                            ):
                                await validate_connector_credentials(conn)
                        if schema_current:
                            health_path.touch()
                    except Exception:
                        logger.warning("sync_worker_health_check_failed")
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                except TimeoutError:
                    pass
        finally:
            await health_engine.dispose()

    async def _run_watch() -> int:
        Path(settings.sync_worker_health_file).unlink(missing_ok=True)
        await _verify_schema()
        poll_interval = (
            args.poll_interval
            if args.poll_interval is not None
            else settings.sync_worker_poll_interval_seconds
        )
        stop = asyncio.Event()
        poll_healthy = asyncio.Event()
        poll_healthy.set()
        loop = asyncio.get_running_loop()
        for handled_signal in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(handled_signal, stop.set)
            except (NotImplementedError, RuntimeError):
                pass

        if settings.sync_worker_metrics_port > 0:
            from prometheus_client import start_http_server

            start_http_server(settings.sync_worker_metrics_port)
            logger.info(
                "worker_metrics_started",
                extra={"metrics_port": settings.sync_worker_metrics_port},
            )

        backoff = 1.0
        logger.info("sync_worker_started")
        health_task = asyncio.create_task(
            _health_heartbeat(stop, poll_healthy),
            name="sync-worker-health",
        )
        try:
            while not stop.is_set():
                try:
                    result = await _run_once(stop)
                except Exception:
                    poll_healthy.clear()
                    logger.exception("sync_worker_poll_failed")
                    delay = min(60.0, backoff) * random.uniform(0.8, 1.2)
                    backoff = min(60.0, backoff * 2)
                else:
                    poll_healthy.set()
                    data = result.to_dict()
                    record_sync_worker_result(data)
                    _print_sync_worker_result(data, json_output=args.json_output)
                    backoff = 1.0
                    delay = max(0.1, poll_interval)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=delay)
                except TimeoutError:
                    pass
        finally:
            stop.set()
            await health_task
        logger.info("sync_worker_stopped")
        return 0

    if args.watch:
        return asyncio.run(_run_watch())

    async def _checked_once():
        await _verify_schema()
        if args.redrive_dead_letter:
            count = await _redrive_dead_letters()
            logger.info("source_ingestion_dead_letters_redriven", extra={"count": count})
        return await _run_once()

    result = asyncio.run(_checked_once())
    data = result.to_dict()
    record_sync_worker_result(data)
    _print_sync_worker_result(data, json_output=args.json_output)
    return 0 if (
        data["failed"] == 0
        and data.get("dead_lettered", 0) == 0
        and data.get("source_failed", 0) == 0
        and data.get("source_dead_lettered", 0) == 0
    ) else 1


def _print_sync_worker_result(data: dict, *, json_output: bool) -> None:
    if json_output:
        print(json.dumps(data, indent=2), flush=True)
        return

    print(
        "sync worker: "
        f"started={data['started']} "
        f"completed={data['completed']} "
        f"retried={data.get('retried', 0)} "
        f"failed={data['failed']} "
        f"dead_lettered={data.get('dead_lettered', 0)} "
        f"sources_completed={data.get('source_completed', 0)} "
        f"sources_retried={data.get('source_retried', 0)} "
        f"sources_dead_lettered={data.get('source_dead_lettered', 0)} "
        f"sources_enqueued={data.get('source_enqueued', 0)}",
        flush=True,
    )


def run_db(args: argparse.Namespace) -> int:
    if args.db_command == "deploy":
        import asyncio

        result = asyncio.run(_deploy_database(args.database_url))
        print(
            "database deployment complete: "
            f"mode={result['mode']} revisions={','.join(result['revisions'])} "
            f"credentials_rotated={result['credentials']['updated']} "
            f"credentials_populated={result['credentials']['populated']}"
        )
        return 0
    config = _alembic_config(args.database_url)
    if args.db_command == "upgrade":
        revision = args.revision or "head"
        _run_alembic_command("upgrade", config, revision)
        print(f"database upgraded to {revision}")
        return 0
    if args.db_command == "current":
        _run_alembic_command("current", config)
        return 0
    if args.db_command == "history":
        _run_alembic_command("history", config)
        return 0
    if args.db_command == "stamp-head":
        _run_alembic_command("stamp", config, "head")
        print("database stamped at head")
        return 0

    print(f"Unknown db command: {args.db_command}", file=sys.stderr)
    return 1


def run_credentials(args: argparse.Namespace) -> int:
    import asyncio
    from app.services.credentials import CredentialStoreError

    if args.credentials_command == "rotate":
        try:
            result = asyncio.run(_rotate_stored_credentials(args.database_url))
        except CredentialStoreError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print(
            "credentials rotated: "
            f"scanned={result['scanned']} "
            f"updated={result['updated']} "
            f"encrypted={result['encrypted']}",
        )
        return 0

    print(f"Unknown credentials command: {args.credentials_command}", file=sys.stderr)
    return 1


async def _rotate_stored_credentials(database_url: str | None = None) -> dict[str, int]:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    from app.config import settings
    from app.database import _ensure_sqlite_parent_dir, _make_async_url
    from app.models import Connector
    from app.services.credentials import credentials_are_encrypted, rotate_credentials

    db_url = _make_async_url(database_url or settings.database_url)
    _ensure_sqlite_parent_dir(db_url)
    engine = create_async_engine(db_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    scanned = 0
    updated = 0
    encrypted = 0
    try:
        async with session_factory() as session:
            connectors = list(await session.scalars(select(Connector)))
            for connector in connectors:
                scanned += 1
                before = connector.credentials_json or "{}"
                after = rotate_credentials(before)
                if after != before:
                    connector.credentials_json = after
                    updated += 1
                if credentials_are_encrypted(after):
                    encrypted += 1
            await session.commit()
    finally:
        await engine.dispose()
    return {"scanned": scanned, "updated": updated, "encrypted": encrypted}


def run_mcp(args: argparse.Namespace) -> int:
    from app.mcp.server import run_mcp_server
    import asyncio
    asyncio.run(run_mcp_server())
    return 0


def _api_key(args: argparse.Namespace) -> str | None:
    return getattr(args, "api_key", None) or os.environ.get("DAEMONSTATE_API_KEY") or None


def _alembic_config(database_url: str | None = None):
    from app.config import settings
    from app.database import build_alembic_config

    return build_alembic_config(database_url or settings.database_url)


async def _deploy_database(database_url: str | None = None) -> dict:
    """Run the one-per-release schema deployment under a database lock.

    Unversioned installations are reconciled through the legacy runtime
    migrator once, then stamped. Versioned databases use immutable Alembic
    revisions from that point forward.
    """
    from alembic import command
    from sqlalchemy import text

    from app.config import settings
    from app.database import (
        create_database_engine,
        current_schema_revisions,
        expected_schema_revisions,
        schema_is_current,
    )
    from app.migrations import run_migrations
    from app.models import Base
    from app.services.credentials import rotate_connector_credentials

    configured_url = database_url or settings.database_url
    migration_engine = create_database_engine(
        configured_url,
        application_name="daemonstate-migrator",
        statement_timeout_ms=settings.migration_statement_timeout_ms,
        lock_timeout_ms=settings.migration_lock_timeout_ms,
    )
    config = _alembic_config(configured_url)
    lock_key = 1_128_618_565
    mode = "upgrade"
    try:
        async with migration_engine.begin() as conn:
            postgres = conn.dialect.name == "postgresql"
            if postgres:
                await conn.execute(
                    text("SELECT pg_advisory_xact_lock(:lock_key)"),
                    {"lock_key": lock_key},
                )
            try:
                revisions = await current_schema_revisions(conn)
                if not revisions:
                    mode = "legacy_reconcile"
                    await conn.run_sync(Base.metadata.create_all)
                    await run_migrations(conn)

                    def _stamp(sync_conn) -> None:
                        config.attributes["connection"] = sync_conn
                        command.stamp(config, "head")

                    await conn.run_sync(_stamp)
                else:
                    def _upgrade(sync_conn) -> None:
                        config.attributes["connection"] = sync_conn
                        command.upgrade(config, "head")

                    await conn.run_sync(_upgrade)
                if not await schema_is_current(conn):
                    raise RuntimeError("Database did not reach the expected schema revision")
                credential_result = await rotate_connector_credentials(conn)
            finally:
                config.attributes.pop("connection", None)
        return {
            "mode": mode,
            "revisions": sorted(expected_schema_revisions()),
            "credentials": credential_result,
        }
    finally:
        await migration_engine.dispose()


def _run_alembic_command(name: str, config, revision: str | None = None) -> None:
    from alembic import command

    if name in {"upgrade", "stamp"}:
        if revision is None:
            raise ValueError(f"{name} requires a revision")
        getattr(command, name)(config, revision)
    else:
        getattr(command, name)(config)


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parse_argv, worker_command = _split_harness_worker_argv(raw_argv)
    args = parser.parse_args(parse_argv)
    if worker_command is not None:
        args.worker_command = worker_command
    try:
        return int(args.func(args))
    except (APIError, Exception) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


def _split_harness_worker_argv(
    argv: list[str],
) -> tuple[list[str], list[str] | None]:
    if argv[:2] != ["harness", "run"]:
        return argv, None
    try:
        separator = argv.index("--", 2)
    except ValueError:
        return argv, []
    return argv[:separator], argv[separator + 1 :]


if __name__ == "__main__":
    raise SystemExit(main())
