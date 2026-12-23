"""Check identities must unify reruns without clearing unrelated failures."""

import pytest

from app.services.check_identity import covers_check, parse_check_command


@pytest.mark.parametrize("command", [
    "pytest tests/test_api/test_graph.py -q",
    "python -m pytest -v tests/test_api/test_graph.py --tb=short",
    "python3 -m pytest tests/test_api/test_graph.py -x --tb=line 2>&1 | tail -50",
    "python3.12 -m pytest tests/test_api/test_graph.py --tb short -ra --no-header -p no:cacheprovider",
    ".venv/bin/python3.13 -m pytest tests/test_api/test_graph.py -vv -r a -pno:cacheprovider",
    "uv run pytest tests/test_api/test_graph.py -q 2>&1 | tee /tmp/pytest.log | head -n 50",
    "poetry run python3 -m pytest tests/test_api/test_graph.py --color yes --disable-warnings",
    "pipenv run pytest tests/test_api/test_graph.py | tail --lines=50",
])
def test_pytest_reruns_ignore_presentation_wrappers(command):
    identity = parse_check_command(command, "/repo")
    baseline = parse_check_command("pytest tests/test_api/test_graph.py", "/repo")
    assert identity.key == baseline.key
    assert identity.command == "pytest tests/test_api/test_graph.py"
    assert identity.display == "pytest tests/test_api/test_graph.py"
    assert identity.family == "pytest"
    assert identity.verification


def test_target_order_and_selection_option_order_do_not_split_reruns():
    a = parse_check_command("pytest tests/b.py tests/a.py -k 'api or graph' -m slow -q")
    b = parse_check_command("pytest -m=slow -k 'api or graph' tests/a.py tests/b.py -v")
    assert a.key == b.key
    assert a.targets == ("tests/a.py", "tests/b.py")
    assert a.selection_flags == ("-k", "api or graph", "-m", "slow")


@pytest.mark.parametrize("command", [
    "pytest tests/a.py -k graph",
    "pytest tests/a.py -m slow",
    "pytest tests/a.py --collect-only",
    "pytest tests/a.py --lf",
    "pytest tests/a.py -p custom_plugin",
    "pytest tests/a.py --custom-plugin-option some-value",
    "PYTEST_ADDOPTS=-kgraph pytest tests/a.py",
    "pytest tests/b.py",
])
def test_semantic_options_environment_and_targets_remain_distinct(command):
    assert parse_check_command(command).key != parse_check_command("pytest tests/a.py").key


def test_cwd_and_environment_participate_in_identity():
    a = parse_check_command("cd /repo && A=one B=two python3 -m pytest ./tests/a.py", "/")
    b = parse_check_command("env B=two A=one pytest /repo/tests/a.py", "/repo")
    assert a.key == b.key
    assert a.key != parse_check_command("A=one B=two pytest tests/a.py", "/other").key
    assert a.key != parse_check_command("A=different B=two pytest tests/a.py", "/repo").key


@pytest.mark.parametrize("later,earlier", [
    ("pytest tests/a.py", "pytest tests/a.py::TestApi::test_graph"),
    ("pytest tests/a.py::TestApi", "pytest tests/a.py::TestApi::test_graph"),
    ("pytest tests/", "pytest tests/api/test_graph.py"),
    ("pytest tests/api", "pytest tests/api/test_graph.py::test_one"),
    ("pytest", "pytest tests/a.py tests/b.py"),
    ("pytest .", "pytest tests/a.py"),
    ("pytest tests/a.py tests/b.py", "pytest tests/b.py"),
    ("pytest tests", "pytest tests/a.py -k bad_case"),
    ("pytest tests", "pytest tests/a.py -m slow"),
    ("pytest tests/a.py", "pytest tests/a.py -k bad_case -m slow"),
])
def test_passing_parent_scope_covers_earlier_failures(later, earlier):
    assert covers_check(parse_check_command(later), parse_check_command(earlier))


@pytest.mark.parametrize("later,earlier", [
    ("pytest tests/a.py::test_one", "pytest tests/a.py"),
    ("pytest tests/a.py", "pytest tests"),
    ("pytest tests/api", "pytest tests/api_other/test_graph.py"),
    ("pytest tests/a.py", "pytest tests/a.py tests/b.py"),
    ("pytest tests -k api", "pytest tests/a.py"),
    ("pytest tests --collect-only", "pytest tests/a.py"),
    ("pytest tests --lf", "pytest tests/a.py"),
    ("pytest tests", "pytest tests/a.py -k bad_case --lf"),
    ("pytest tests", "pytest tests/a.py -m slow --collect-only"),
    ("pytest tests", "pytest tests/a.py --custom-selection bad_case"),
    ("pytest tests -m slow", "pytest tests/a.py -k bad_case"),
    ("pytest", "pytest /elsewhere/tests/a.py"),
    ("pytest", "pytest ../tests/a.py"),
    ("MODE=one pytest tests", "MODE=two pytest tests/a.py"),
    ("git stash && pytest tests/a.py && git stash pop", "pytest tests/a.py"),
])
def test_narrow_or_different_scope_cannot_clear_failure(later, earlier):
    assert not covers_check(parse_check_command(later), parse_check_command(earlier))


@pytest.mark.parametrize("command", [
    "ps aux", "pgrep -fl 'swift-test|swift test|DaemonStateOverlayPackageTests' | head -n 40",
    "kill 123", "git status", "osascript -e 'get name'", "log show --last 1m",
    "curl localhost:8000/health", "ls tests", "rg pytest tests", "sleep 3; curl localhost:8000",
    "sleep 3;pytest tests/a.py", "pytest tests/a.py && pytest tests/b.py", "npm install",
    "pytest tests/a.py | grep failed", "pytest tests/a.py; echo done", "echo pytest",
])
def test_only_unambiguous_verification_commands_are_pinned(command):
    assert not parse_check_command(command).verification


@pytest.mark.parametrize("command,family", [
    ("ruff check app tests", "ruff"), ("python3.12 -m ruff check app", "ruff"),
    ("npm test", "npm"), ("npm run test:unit -- --run", "npm"),
    ("pnpm lint", "npm"), ("yarn typecheck", "npm"), ("bun run build", "npm"),
    ("npx vitest run tests/api.test.ts", "vitest"), ("pnpm exec jest tests/api.test.ts", "jest"),
    ("tsc --noEmit", "tsc"), ("swift test --filter Graph", "swift"),
    ("swift build", "swift"), ("cargo test", "cargo"), ("cargo clippy", "cargo"),
    ("go test ./...", "go"), ("go vet ./...", "go"),
])
def test_recognizes_verification_families(command, family):
    result = parse_check_command(command)
    assert result.family == family
    assert result.verification


def test_real_compound_stash_check_can_parse_failure_but_cannot_clear_working_tree():
    result = parse_check_command(
        "git stash && python3 -m pytest tests/test_api/test_graph.py::test_workspace_graph_endpoint "
        "-x 2>&1 | tail -15 && git stash pop",
    )
    assert result.family == "pytest"
    assert result.piped
    assert not result.verification
    assert not covers_check(result, parse_check_command("pytest tests/test_api/test_graph.py"))


def test_adjacent_shell_operators_and_unknown_pipeline_are_conservative():
    result = parse_check_command("sleep 3;pytest tests/a.py")
    assert result.family == "pytest"
    assert not result.verification
    result = parse_check_command("pytest tests/a.py | grep passed")
    assert result.family == "pytest"
    assert result.piped
    assert not result.verification


def test_same_family_compound_retains_summary_parser_without_pinning_or_coverage():
    result = parse_check_command("pytest tests/a.py; pytest tests/b.py")
    assert result.family == "pytest"
    assert not result.verification
    assert not covers_check(result, parse_check_command("pytest tests/a.py"))
    assert not covers_check(parse_check_command("pytest"), result)
    assert parse_check_command("pytest tests/a.py; ruff check app").family is None


@pytest.mark.parametrize("command", [
    "pytest tests/a.py $(echo extra)", "pytest tests/a.py `echo extra`", "pytest tests/a.py\npytest tests/b.py",
])
def test_shell_expansion_and_multiline_commands_are_not_checks(command):
    assert not parse_check_command(command).verification


def test_display_names_actual_targets_without_environment_or_first_last_elision():
    result = parse_check_command("API_MODE=test python3 -m pytest tests/test_api/test_graph.py --tb=short | tail -50")
    assert result.display == "pytest tests/test_api/test_graph.py"
    assert result.piped
