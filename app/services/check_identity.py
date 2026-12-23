"""Conservative identities for captured verification commands.

Only shell syntax whose effect on the check is understood is discarded.  In
particular an arbitrary compound command is not evidence for any single check.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import posixpath
import re
import shlex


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


def _output_stage(words: list[str]) -> bool:
    if not words:
        return False
    executable = posixpath.basename(words[0])
    args = words[1:]
    if executable in {"tail", "head"}:
        return (not args or len(args) == 1 and bool(re.fullmatch(r"-\d+|-n\d+|--lines=\d+", args[0]))
                or len(args) == 2 and args[0] in {"-n", "--lines"} and args[1].isdigit())
    if executable == "tee":
        if args and args[0] in {"-a", "--append"}:
            args = args[1:]
        if args and args[0] == "--":
            args = args[1:]
        return bool(args) and all(not item.startswith("-") and item not in _SHELL_OPERATORS for item in args)
    return False


def _strip_output(words: list[str]) -> list[str]:
    """Remove only trailing output transformations, before compound detection."""
    while words:
        if words[-3:] == ["2", ">&", "1"]:
            words = words[:-3]
            continue
        pipes = [index for index, word in enumerate(words) if word in {"|", "|&"}]
        if pipes and _output_stage(words[pipes[-1] + 1:]):
            words = words[:pipes[-1]]
            continue
        break
    return words


def _target(value: str, cwd: str) -> str:
    path, separator, node = value.partition("::")
    path = posixpath.normpath(path)
    if cwd and posixpath.isabs(cwd) and posixpath.isabs(path):
        relative = posixpath.relpath(path, cwd)
        if relative != ".." and not relative.startswith("../"):
            path = relative
    return path + separator + node


def _pytest_arguments(args: list[str], cwd: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    targets: list[str] = []
    selection: list[str] = []
    expressions: dict[str, str] = {}
    index = 0
    positional = False
    while index < len(args):
        word = args[index]
        index += 1
        if positional or not word.startswith("-"):
            targets.append(_target(word, cwd))
            continue
        if word == "--":
            positional = True
            continue
        if word == "-r":
            if index < len(args) and not args[index].startswith("-"):
                index += 1
            continue
        if word in _PYTEST_IGNORED or re.fullmatch(r"-[qv]+", word) or word.startswith("-r"):
            continue
        name, equal, value = word.partition("=")
        if name in _PYTEST_DISPLAY_VALUES:
            if not equal and index < len(args):
                index += 1
            continue
        if word == "-p" and index < len(args) and args[index] == "no:cacheprovider":
            index += 1
            continue
        if word == "-pno:cacheprovider":
            continue
        if name in {"-k", "-m"}:
            if not equal and index < len(args):
                value = args[index]
                index += 1
            expressions[name] = value
            continue
        if word.startswith(("-k", "-m")) and len(word) > 2:
            expressions[word[:2]] = word[2:]
            continue
        selection.append(word)
        # Unknown options are retained along with their possible value.  Do not
        # interpret a plugin option's argument as a target covered by a suite.
        if not equal and word not in _PYTEST_BOOLEAN and index < len(args) and not args[index].startswith("-"):
            selection.append(args[index])
            index += 1
    expressions_in_order = [item for name, value in sorted(expressions.items()) for item in (name, value)]
    return tuple(sorted(set(targets or ["."]))), tuple([*expressions_in_order, *selection])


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


def parse_check_command(command: str, cwd: str | None = None) -> CheckIdentity:
    """Describe a check without executing shell code or guessing compound state."""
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
    piped = any(word in {"|", "|&"} for word in words)
    words = _strip_output(words)
    if len(words) >= 4 and words[0] == "cd" and words[2] == "&&":
        directory = posixpath.normpath(posixpath.join(directory, words[1]))
        words = words[3:]
    # Newlines and shell expansion can hide additional commands.  They are
    # deliberately not promoted to a verification identity.
    compound = ("\n" in command or any(word and set(word) <= set(";&|()<>") for word in words)
                or "$(" in command or "`" in command)
    display_words = words
    if compound:
        # A wrapper's exit code is not the test's result, but a recognizable
        # check inside it still identifies which output summaries to parse.
        # Keep the whole compound as its key and never give it coverage.
        segments: list[list[str]] = [[]]
        for word in words:
            if word in {"&&", "||", ";", "|", "|&"}:
                segments.append([])
            else:
                segments[-1].append(word)
        checks = ([parse_check_command(shlex.join(segment), directory) for segment in segments if segment]
                  if len(segments) > 1 else [])
        families = {check.family for check in checks if check.verification}
        if len(families) == 1:
            family = families.pop()
    if not compound:
        if words[:1] == ["env"]:
            words = words[1:]
        variables: dict[str, str] = {}
        while words and _ASSIGNMENT.match(words[0]):
            name, value = words.pop(0).split("=", 1)
            variables[name] = value
        environment = tuple(f"{name}={value}" for name, value in sorted(variables.items()))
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
            executable = posixpath.basename(words[0])
            if executable in {"pytest", "py.test", "ruff", "vitest", "jest", "tsc", "swift", "cargo", "go", "npm", "pnpm", "yarn", "bun"}:
                words[0] = "pytest" if executable == "py.test" else executable
        family = _family(words)
        if family == "pytest":
            targets, selection = _pytest_arguments(words[1:], directory)
            words = ["pytest", *targets, *selection]
        display_words = words
        words = [*environment, *words]
    normalized = shlex.join(words)
    display = shlex.join(display_words)
    key = hashlib.sha256(json.dumps([directory, normalized], ensure_ascii=False).encode()).hexdigest()
    return CheckIdentity(family, normalized, directory, targets, selection, environment, piped,
                         family is not None and not compound, display, key)


def _covers_target(later: str, earlier: str) -> bool:
    if later == earlier:
        return True
    if later == ".":
        return not posixpath.isabs(earlier) and earlier != ".." and not earlier.startswith("../")
    if "::" in later:
        return earlier.startswith(later + "::")
    return earlier.startswith(later + "::") or earlier.startswith(later.rstrip("/") + "/")


def covers_check(later: CheckIdentity, earlier: CheckIdentity) -> bool:
    """Whether a later successful pytest scope includes every earlier target.

    The caller must establish chronology and a successful result.  Equal
    selections are required unless the later run is unfiltered and the earlier
    run used only -k/-m filters. A passing filtered run cannot clear an
    unfiltered failure, even when its target directory is broader.
    """
    if not later.verification or not earlier.verification or later.family != "pytest" or earlier.family != "pytest":
        return False
    if (later.cwd, later.environment) != (earlier.cwd, earlier.environment):
        return False
    earlier_only_filters = (len(earlier.selection_flags) % 2 == 0
                            and all(flag in {"-k", "-m"} for flag in earlier.selection_flags[::2]))
    if (later.selection_flags != earlier.selection_flags
            and not (not later.selection_flags and earlier_only_filters)):
        return False
    return all(any(_covers_target(new, old) for new in later.targets) for old in earlier.targets)
