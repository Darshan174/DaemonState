"""Conservative identities and monotonic scope coverage for verification checks."""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
import shlex
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class CheckIdentity:
    family: str | None
    command: str
    cwd: str
    targets: tuple[str, ...]
    selection_flags: tuple[str, ...]
    environment: tuple[str, ...]
    piped: bool
    verification: bool
    display: str
    key: str


_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PYTHON = re.compile(r"python(?:\d+(?:\.\d+)*)?")
_SHELL_OPERATORS = {"&&", "||", ";", "|", "|&", "&", "(", ")", "<", ">", ">>", "<<", ">&", "<&"}
_PYTEST_IGNORED = {"--quiet", "--verbose", "--disable-warnings", "--no-header", "-x", "--exitfirst"}
_PYTEST_DISPLAY_VALUES = {"--tb", "--color", "--code-highlight"}
_PYTEST_BOOLEAN = {
    "--lf", "--last-failed", "--ff", "--failed-first", "--nf", "--new-first",
    "--collect-only", "--co", "--stepwise", "--sw", "--stepwise-skip", "--sw-skip",
    "--strict-markers", "--strict-config", "--strict", "--pyargs", "--doctest-modules",
    "--continue-on-collection-errors", "--runxfail", "--keep-duplicates", "--noconftest",
}
_JS_IGNORED = {"--silent", "--verbose", "--color", "--no-color", "--run", "--watch=false"}
_JS_DISPLAY_VALUES = {"--reporter", "--reporters"}
_RUFF_IGNORED = {"--quiet", "-q", "--verbose", "-v", "--no-cache", "--statistics"}
_RUFF_DISPLAY_VALUES = {"--output-format"}


def _output_stage(words: list[str]) -> bool:
    if not words:
        return False
    executable = posixpath.basename(words[0])
    args = words[1:]
    if executable in {"tail", "head"}:
        return (
            not args
            or (len(args) == 1 and bool(re.fullmatch(r"-\d+|-n\d+|--lines=\d+", args[0])))
            or (len(args) == 2 and args[0] in {"-n", "--lines"} and args[1].isdigit())
        )
    if executable == "tee":
        if args and args[0] in {"-a", "--append"}:
            args = args[1:]
        if args and args[0] == "--":
            args = args[1:]
        return bool(args) and all(
            not item.startswith("-") and item not in _SHELL_OPERATORS for item in args
        )
    return False


def _strip_output(words: list[str]) -> list[str]:
    while words:
        if words[-3:] == ["2", ">&", "1"]:
            words = words[:-3]
            continue
        pipes = [i for i, w in enumerate(words) if w in {"|", "|&"}]
        if pipes and _output_stage(words[pipes[-1] + 1 :]):
            words = words[: pipes[-1]]
            continue
        break
    return words


def _target(value: str, cwd: str) -> str:
    path, sep, node = value.partition("::")
    path = posixpath.normpath(path)
    if cwd and posixpath.isabs(cwd) and posixpath.isabs(path):
        rel = posixpath.relpath(path, cwd)
        if rel != ".." and not rel.startswith("../"):
            path = rel
    return path + sep + node


def _pytest_arguments(args: list[str], cwd: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    targets: list[str] = []
    selection: list[str] = []
    expressions: dict[str, str] = {}
    i, positional = 0, False
    while i < len(args):
        word = args[i]
        i += 1
        if positional or not word.startswith("-"):
            targets.append(_target(word, cwd))
            continue
        if word == "--":
            positional = True
            continue
        if word == "-r":
            if i < len(args) and not args[i].startswith("-"):
                i += 1
            continue
        if word in _PYTEST_IGNORED or re.fullmatch(r"-[qv]+", word) or word.startswith("-r"):
            continue
        name, eq, val = word.partition("=")
        if name in _PYTEST_DISPLAY_VALUES:
            if not eq and i < len(args):
                i += 1
            continue
        if word == "-p" and i < len(args) and args[i] == "no:cacheprovider":
            i += 1
            continue
        if word == "-pno:cacheprovider":
            continue
        if name in {"-k", "-m"}:
            if not eq and i < len(args):
                val = args[i]
                i += 1
            expressions[name] = val
            continue
        if word.startswith(("-k", "-m")) and len(word) > 2:
            expressions[word[:2]] = word[2:]
            continue
        selection.append(word)
        if not eq and word not in _PYTEST_BOOLEAN and i < len(args) and not args[i].startswith("-"):
            selection.append(args[i])
            i += 1
    exprs = [item for name, val in sorted(expressions.items()) for item in (name, val)]
    return tuple(sorted(set(targets or ["."]))), tuple([*exprs, *selection])


def _js_test_arguments(args: list[str], cwd: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    rest = args[1:] if args[:1] == ["run"] else list(args)
    targets, other, filters, i = [], [], {}, 0
    while i < len(rest):
        word, i = rest[i], i + 1
        if not word.startswith("-"):
            targets.append(_target(word, cwd))
        elif word in _JS_IGNORED:
            continue
        else:
            name, eq, val = word.partition("=")
            if name in _JS_DISPLAY_VALUES:
                i += int(not eq and i < len(rest))
            elif name in {"-t", "--testNamePattern", "--test-name-pattern"}:
                if not eq and i < len(rest):
                    val, i = rest[i], i + 1
                filters["-t"] = val
            else:
                other.append(word)
                if not eq and i < len(rest) and not rest[i].startswith("-"):
                    other.append(rest[i])
                    i += 1
    return tuple(sorted(set(targets or ["."]))), tuple([*(x for kv in sorted(filters.items()) for x in kv), *other])


def _ruff_arguments(args: list[str], cwd: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    targets, selection, i = [], [], 0
    while i < len(args):
        word, i = args[i], i + 1
        if not word.startswith("-"):
            targets.append(_target(word, cwd))
        elif word in _RUFF_IGNORED:
            continue
        else:
            name, eq, _ = word.partition("=")
            if name in _RUFF_DISPLAY_VALUES:
                i += int(not eq and i < len(args))
            else:
                selection.append(word)
                if not eq and i < len(args) and not args[i].startswith("-"):
                    selection.append(args[i])
                    i += 1
    return tuple(sorted(set(targets or ["."]))), tuple(selection)


def _cargo_arguments(args: list[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    sub, rest = (args[0], args[1:]) if args else ("test", [])
    if sub != "test":
        return (sub,), tuple(rest)
    filters, other, i = [], [], 0
    while i < len(rest):
        word, i = rest[i], i + 1
        if word == "--":
            other.extend(rest[i:])
            break
        if not word.startswith("-"):
            filters.extend(["--filter", word])
            continue
        name, eq, val = word.partition("=")
        if name in {"-p", "--package", "--test", "--bin"}:
            if not eq and i < len(rest):
                val, i = rest[i], i + 1
            filters.extend([name, val])
        elif word in {"--lib", "--doc"}:
            filters.extend([word, "1"])
        elif word not in {"-q", "--quiet", "-v", "--verbose"}:
            other.append(word)
    return ("test",), tuple([*filters, *other])


def _go_arguments(args: list[str], cwd: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    sub, rest = (args[0], args[1:]) if args else ("test", [])
    if sub != "test":
        return (sub,), tuple(rest)
    targets, filters, other, i = [], [], [], 0
    while i < len(rest):
        word, i = rest[i], i + 1
        if not word.startswith("-"):
            targets.append(word if word.endswith("/...") or word == "./..." else _target(word, cwd))
        elif word in {"-v", "-count=1"}:
            continue
        else:
            name, eq, val = word.partition("=")
            if name == "-run":
                if not eq and i < len(rest):
                    val, i = rest[i], i + 1
                filters.extend(["-run", val])
            else:
                other.append(word)
                if not eq and i < len(rest) and not rest[i].startswith("-"):
                    other.append(rest[i])
                    i += 1
    return tuple(sorted(set(targets or ["."]))), tuple([*filters, *other])


def _family(words: list[str]) -> str | None:
    if not words:
        return None
    name = words[0]
    if name in {"pytest", "vitest", "jest", "tsc"}:
        return name
    if name == "ruff" and len(words) > 1 and words[1] == "check":
        return "ruff"
    if name == "swift" and len(words) > 1 and words[1] in {"test", "build"}:
        return "swift"
    if name == "cargo" and len(words) > 1 and words[1] in {"test", "check", "build", "clippy"}:
        return "cargo"
    if name == "go" and len(words) > 1 and words[1] in {"test", "build", "vet"}:
        return "go"
    if name in {"npm", "pnpm", "yarn", "bun"}:
        args = words[1:]
        if args[:1] == ["run"]:
            args = args[1:]
        if args and re.fullmatch(r"(?:test|lint|check|typecheck|type-check|build)(?::[\w.-]+)?", args[0]):
            return "npm"
    return None


@lru_cache(maxsize=512)
def parse_check_command(command: str, cwd: str | None = None) -> CheckIdentity:
    """Normalize a verification command without executing shell code."""
    directory = posixpath.normpath(cwd) if cwd else ""
    environment: tuple[str, ...] = ()
    targets: tuple[str, ...] = ()
    selection: tuple[str, ...] = ()
    family = None
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        words = list(lexer)
    except ValueError:
        words = [command.strip()]
    piped = any(w in {"|", "|&"} for w in words)
    words = _strip_output(words)
    if len(words) >= 4 and words[0] == "cd" and words[2] == "&&":
        directory = posixpath.normpath(posixpath.join(directory, words[1]))
        words = words[3:]
    compound = (
        "\n" in command
        or any(w and set(w) <= set(";&|()<>") for w in words)
        or "$(" in command
        or "`" in command
    )
    display_words = words
    if compound:
        segments: list[list[str]] = [[]]
        for w in words:
            if w in {"&&", "||", ";", "|", "|&"}:
                segments.append([])
            else:
                segments[-1].append(w)
        checks = (
            [parse_check_command(shlex.join(seg), directory) for seg in segments if seg]
            if len(segments) > 1
            else []
        )
        families = {c.family for c in checks if c.verification}
        if len(families) == 1:
            family = families.pop()
    else:
        if words[:1] == ["env"]:
            words = words[1:]
        variables: dict[str, str] = {}
        while words and _ASSIGNMENT.match(words[0]):
            name, val = words.pop(0).split("=", 1)
            variables[name] = val
        environment = tuple(f"{k}={v}" for k, v in sorted(variables.items()))
        if words[:2] in (["uv", "run"], ["poetry", "run"], ["pipenv", "run"]):
            words = words[2:]
            if words[:1] == ["--"]:
                words = words[1:]
        if words[:1] == ["npx"]:
            words = words[1:]
            if words[:1] in (["--no-install"], ["--yes"], ["-y"]):
                words = words[1:]
        elif words[:2] in (["pnpm", "exec"], ["yarn", "exec"], ["bun", "x"]):
            words = words[2:]
        if len(words) >= 3 and _PYTHON.fullmatch(posixpath.basename(words[0])) and words[1] == "-m":
            if words[2] in {"pytest", "ruff"}:
                words = words[2:]
        if words:
            exe = posixpath.basename(words[0])
            if exe in {
                "pytest", "py.test", "ruff", "vitest", "jest", "tsc",
                "swift", "cargo", "go", "npm", "pnpm", "yarn", "bun",
            }:
                words[0] = "pytest" if exe == "py.test" else exe
        family = _family(words)
        if family == "pytest":
            targets, selection = _pytest_arguments(words[1:], directory)
            words = ["pytest", *targets, *selection]
        elif family in {"vitest", "jest"}:
            targets, selection = _js_test_arguments(words[1:], directory)
            words = [family, *targets, *selection]
        elif family == "ruff":
            targets, selection = _ruff_arguments(words[2:], directory)
            words = ["ruff", "check", *targets, *selection]
        elif family == "cargo":
            targets, selection = _cargo_arguments(words[1:])
        elif family == "go":
            targets, selection = _go_arguments(words[1:], directory)
        display_words = words
        words = [*environment, *words]
    normalized = shlex.join(words)
    display = shlex.join(display_words)
    key = hashlib.sha256(json.dumps([directory, normalized], ensure_ascii=False).encode()).hexdigest()
    return CheckIdentity(
        family, normalized, directory, targets, selection, environment,
        piped, family is not None and not compound, display, key,
    )


def _covers_target(later: str, earlier: str) -> bool:
    if later == earlier:
        return True
    if later in {".", "./..."}:
        return not posixpath.isabs(earlier) and earlier != ".." and not earlier.startswith("../")
    if later.endswith("/..."):
        prefix = later[:-4].lstrip("./")
        clean = earlier.lstrip("./")
        return clean == prefix or clean.startswith(prefix + "/")
    if "::" in later:
        return earlier.startswith(later + "::")
    return earlier.startswith(later + "::") or earlier.startswith(later.rstrip("/") + "/")


_FILTER_FLAGS_BY_FAMILY = {
    "pytest": frozenset({"-k", "-m"}),
    "vitest": frozenset({"-t"}),
    "jest": frozenset({"-t"}),
    "cargo": frozenset({"--filter", "-p", "--package", "--test", "--bin", "--lib", "--doc"}),
    "go": frozenset({"-run"}),
    "ruff": frozenset(),
}


def covers_check(later: CheckIdentity, earlier: CheckIdentity) -> bool:
    """Whether a later successful check scope conservatively covers an earlier target."""
    if not later.verification or not earlier.verification:
        return False
    if later.family != earlier.family or later.family not in _FILTER_FLAGS_BY_FAMILY:
        return False
    if (later.cwd, later.environment) != (earlier.cwd, earlier.environment):
        return False
    allowed = _FILTER_FLAGS_BY_FAMILY[later.family]
    earlier_only_filters = len(earlier.selection_flags) % 2 == 0 and all(
        flag in allowed for flag in earlier.selection_flags[::2]
    )
    if later.selection_flags != earlier.selection_flags and not (
        not later.selection_flags and earlier_only_filters
    ):
        return False
    if not later.targets or not earlier.targets:
        return False
    return all(any(_covers_target(new, old) for new in later.targets) for old in earlier.targets)
