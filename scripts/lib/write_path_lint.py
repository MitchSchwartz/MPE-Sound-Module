"""AST lint: persistent writes go to the home dir, the runtime dir or /etc/mpe.

Phase 0.3 of the update plan. In an image the code tree is read-only and is
replaced on every update, so a file written beside the code either fails to
write or silently disappears with the next update. Before this lint, two did:
``patch_browser/shutdown_trace.py`` appended to ``$REPO/logs/``, and the
start scripts compiled into ``native/`` (shell, so out of this lint's reach;
``tests/test_code_root_relocatable.py`` covers them).
Used by ``tests/test_write_path_lint.py``.

**What a write is.** ``open(p, "w"/"a"/"x"/"+")``, ``p.open("w")``,
``p.write_text``, ``p.write_bytes``, ``p.touch``, ``p.mkdir``,
``p.symlink_to``, the destination of ``os.replace``/``os.rename``/``shutil.*``
and of a one-argument ``p.replace``/``p.rename``, ``os.makedirs``/``os.mkdir``,
the ``dir=`` of ``tempfile.mkstemp``/``mkdtemp``/``NamedTemporaryFile``, and
``atomic_write_json``.

**Where it points.** The target expression is traced back through names
assigned in the module (module level and every function, flow-insensitive) to
one of: ``code`` (anything built from ``__file__``), ``home`` (``Path.home()``,
``~``), ``run`` (``run_dir()``), ``volatile`` (``/run``, ``/tmp``, ``/dev``,
``/sys``, ``/proc``), ``etc`` (``/etc/mpe``), ``abs`` (any other absolute
literal), or ``unknown``. ``code`` and ``abs`` are findings. An env override
(``os.environ.get(K, default)``) is judged by its default: the default is what
an appliance gets.

**Deliberately not caught**, so the gaps are written down rather than
rediscovered: a target that arrives as a function argument or an attribute
set elsewhere (``self.path``) is ``unknown`` and passes; within one scope a
name assigned two ways takes the first classification found; class bodies
share the module scope; and shell scripts are not read at all.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Python files whose writes are checked: the patch browser and the scripts.
SEARCH_GLOBS = ("patch_browser/**/*.py", "scripts/**/*.py")

BAD_ORIGINS = frozenset({"code", "abs"})

VOLATILE_PREFIXES = ("/run", "/tmp", "/dev", "/sys", "/proc", "/var/run")
ETC_PREFIXES = ("/etc/mpe",)

#: Calls whose result is a path rooted where their name says.
ORIGIN_CALLS = {
    "home": "home",            # Path.home()
    "expanduser": "home",      # os.path.expanduser / Path.expanduser (of "~..." only; see below)
    "run_dir": "run",
    "gettempdir": "volatile",
    "mkdtemp": "volatile",
}

#: Calls that pass their (first) path argument's origin through unchanged.
PASSTHROUGH_CALLS = frozenset({
    "Path", "PurePath", "PosixPath", "str", "fspath", "abspath", "realpath",
    "normpath", "resolve", "absolute", "expanduser", "with_suffix", "with_name",
    "with_stem", "joinpath", "join", "dirname",
})

WRITE_METHODS = frozenset({"write_text", "write_bytes", "touch", "mkdir", "symlink_to", "hardlink_to"})
DEST_SECOND_ARG = frozenset({
    "os.replace", "os.rename", "shutil.copy", "shutil.copy2", "shutil.copyfile",
    "shutil.copytree", "shutil.move", "os.symlink", "os.link",
})
FIRST_ARG_CALLS = frozenset({"os.makedirs", "os.mkdir", "atomic_write_json"})
TEMPFILE_DIR_CALLS = frozenset({"mkstemp", "mkdtemp", "NamedTemporaryFile", "TemporaryDirectory"})


@dataclass(frozen=True)
class WriteFinding:
    path: str
    line: int
    origin: str
    detail: str


def _dotted(func: ast.AST) -> str:
    parts: list[str] = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(func.id)
    return ".".join(reversed(parts))


def _literal_origin(text: str) -> str:
    if text.startswith("~"):
        return "home"
    if not text.startswith("/"):
        return "unknown"
    if any(text == p or text.startswith(p + "/") for p in VOLATILE_PREFIXES):
        return "volatile"
    if any(text == p or text.startswith(p + "/") for p in ETC_PREFIXES):
        return "etc"
    return "abs"


def _assignments(body_nodes: Iterable[ast.AST], *, descend_functions: bool) -> dict[str, list[ast.AST]]:
    """Name -> assigned values within one scope (not descending into nested
    functions unless asked)."""
    out: dict[str, list[ast.AST]] = {}
    stack = list(body_nodes)
    while stack:
        node = stack.pop()
        if not descend_functions and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        targets: list[ast.AST] = []
        value: ast.AST | None = None
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and node.value is not None:
            targets, value = [node.target], node.value
        elif isinstance(node, ast.NamedExpr):
            targets, value = [node.target], node.value
        for t in targets:
            if isinstance(t, ast.Name) and value is not None:
                out.setdefault(t.id, []).append(value)
        stack.extend(ast.iter_child_nodes(node))
    return out


class _Origins:
    """Resolves a name in the function it is used in, then at module level. A
    function parameter is ``unknown``: its value comes from the caller."""

    def __init__(self, module: ast.Module, func: ast.AST | None = None, parent: "_Origins | None" = None) -> None:
        self.parent = parent
        if func is None:
            self.assigned = _assignments(module.body, descend_functions=False)
            self.params: set[str] = set()
        else:
            self.assigned = _assignments(func.body, descend_functions=False)  # type: ignore[attr-defined]
            a = func.args  # type: ignore[attr-defined]
            self.params = {x.arg for x in [*a.posonlyargs, *a.args, *a.kwonlyargs]}
            if a.vararg:
                self.params.add(a.vararg.arg)
            if a.kwarg:
                self.params.add(a.kwarg.arg)
        self._cache: dict[str, str] = {}

    def _lookup(self, name: str, depth: int) -> str:
        if name in self.params:
            return "unknown"
        if name in self.assigned:
            if name in self._cache:
                return self._cache[name]
            self._cache[name] = "unknown"  # cycle guard
            result = "unknown"
            for value in self.assigned[name]:
                result = self.of(value, depth + 1)
                if result != "unknown":
                    break
            self._cache[name] = result
            return result
        if self.parent is not None:
            return self.parent._lookup(name, depth)
        return "unknown"

    def of(self, node: ast.AST | None, depth: int = 0) -> str:
        if node is None or depth > 25:
            return "unknown"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return _literal_origin(node.value)
        if isinstance(node, ast.JoinedStr):
            first = node.values[0] if node.values else None
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                return _literal_origin(first.value)
            if isinstance(first, ast.FormattedValue):
                return self.of(first.value, depth + 1)
            return "unknown"
        if isinstance(node, ast.Name):
            if node.id == "__file__":
                return "code"
            return self._lookup(node.id, depth)
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, (ast.Div, ast.Add)):
                return self.of(node.left, depth + 1)
            return "unknown"
        if isinstance(node, ast.Attribute):
            # p.parent, p.parents[...] handled via Subscript, Path(...).stem etc.
            return self.of(node.value, depth + 1)
        if isinstance(node, ast.Subscript):
            return self.of(node.value, depth + 1)
        if isinstance(node, ast.BoolOp):
            # `a or b`: an appliance with no override gets the last operand.
            return self.of(node.values[-1], depth + 1)
        if isinstance(node, ast.IfExp):
            return self.of(node.orelse, depth + 1)
        if isinstance(node, ast.Call):
            name = _dotted(node.func)
            short = name.rsplit(".", 1)[-1]
            if name in ("os.environ.get", "os.getenv", "environ.get") and len(node.args) > 1:
                return self.of(node.args[1], depth + 1)
            if short == "expanduser":
                inner = node.args[0] if node.args else (
                    node.func.value if isinstance(node.func, ast.Attribute) else None)
                origin = self.of(inner, depth + 1)
                return origin if origin != "unknown" else "unknown"
            if short in ORIGIN_CALLS:
                return ORIGIN_CALLS[short]
            if short in PASSTHROUGH_CALLS:
                if node.args:
                    return self.of(node.args[0], depth + 1)
                if isinstance(node.func, ast.Attribute):
                    return self.of(node.func.value, depth + 1)
            if isinstance(node.func, ast.Attribute):
                # method on a path (p.resolve(), p.with_suffix(...), ...)
                return self.of(node.func.value, depth + 1) if short in PASSTHROUGH_CALLS else "unknown"
            return "unknown"
        return "unknown"


def _mode_is_write(node: ast.Call, pos: int) -> bool:
    mode: ast.AST | None = node.args[pos] if len(node.args) > pos else None
    for kw in node.keywords:
        if kw.arg == "mode":
            mode = kw.value
    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        return any(c in mode.value for c in "wax+")
    return False


def _write_targets(node: ast.Call) -> list[tuple[ast.AST, str]]:
    name = _dotted(node.func)
    short = name.rsplit(".", 1)[-1]
    out: list[tuple[ast.AST, str]] = []
    if name == "open" and node.args and _mode_is_write(node, 1):
        out.append((node.args[0], "open"))
    elif isinstance(node.func, ast.Attribute):
        base = node.func.value
        if short == "open" and name not in ("os.open", "io.open") and _mode_is_write(node, 0):
            out.append((base, "Path.open"))
        elif short in WRITE_METHODS:
            out.append((base, short))
        elif short in ("replace", "rename") and len(node.args) == 1 and not node.keywords:
            out.append((node.args[0], short))
    if name in DEST_SECOND_ARG and len(node.args) >= 2:
        out.append((node.args[1], name))
    if (name in FIRST_ARG_CALLS or short == "atomic_write_json") and node.args:
        out.append((node.args[0], short))
    if short in TEMPFILE_DIR_CALLS:
        for kw in node.keywords:
            if kw.arg == "dir":
                out.append((kw.value, short))
    return out


def lint_source(source: str, *, path: str = "<string>") -> list[WriteFinding]:
    tree = ast.parse(source, filename=path)
    findings: list[WriteFinding] = []

    def visit(node: ast.AST, scope: _Origins) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, _Origins(tree, child, scope))
                continue
            if isinstance(child, ast.Call):
                for target, detail in _write_targets(child):
                    origin = scope.of(target)
                    if origin in BAD_ORIGINS:
                        findings.append(WriteFinding(path, child.lineno, origin, detail))
            visit(child, scope)

    visit(tree, _Origins(tree))
    return sorted(findings, key=lambda f: f.line)


def discover_modules() -> tuple[str, ...]:
    out: set[str] = set()
    for pattern in SEARCH_GLOBS:
        for p in REPO_ROOT.glob(pattern):
            if "__pycache__" in p.parts:
                continue
            out.add(p.relative_to(REPO_ROOT).as_posix())
    return tuple(sorted(out))


def lint_file(path: Path) -> list[WriteFinding]:
    rel = path.relative_to(REPO_ROOT).as_posix() if path.is_absolute() else str(path)
    return lint_source(path.read_text(encoding="utf-8"), path=rel)


def lint_modules(modules: Iterable[str] | None = None) -> list[WriteFinding]:
    out: list[WriteFinding] = []
    for rel in (discover_modules() if modules is None else modules):
        try:
            out.extend(lint_file(REPO_ROOT / rel))
        except SyntaxError:
            continue
    return out


if __name__ == "__main__":
    for f in lint_modules():
        print(f"{f.path}:{f.line}: {f.origin} <- {f.detail}")
