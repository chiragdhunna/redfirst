"""Find the functions a change touched, using git worktrees and the syntax tree."""

from __future__ import annotations

import ast
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8"
    )
    if done.returncode:
        raise RuntimeError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout


@contextmanager
def checkouts(repo: Path, base: str, head: str):
    """Check out both revisions side by side without touching the working tree."""
    with TemporaryDirectory(prefix="redfirst-", ignore_cleanup_errors=True) as folder:
        paths = Path(folder) / "base", Path(folder) / "head"
        try:
            for path, ref in zip(paths, (base, head), strict=True):
                commit = git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()
                git(repo, "worktree", "add", "--detach", str(path), commit)
            yield paths
        finally:
            for path in paths:
                subprocess.run(
                    ["git", "-C", str(repo), "worktree", "remove", "--force", str(path)],
                    capture_output=True,
                )


@dataclass
class Changed:
    path: str
    module: str
    name: str
    params: list[tuple[str, str | None, bool]]  # name, annotation, has default
    constants: list
    base_source: str
    head_source: str
    skip: str | None = None

    @property
    def label(self) -> str:
        return f"{self.module}.{self.name}"


def module_name(path: str) -> str:
    parts = list(Path(path).with_suffix("").parts)
    if parts[0] == "src":
        parts = parts[1:]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _functions(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    found = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found[node.name] = node
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                    found[f"{node.name}.{item.name}"] = item
    return found


def _fingerprint(node: ast.AST) -> str:
    node = ast.parse(ast.unparse(node)).body[0]
    if ast.get_docstring(node):
        node.body = node.body[1:] or [ast.Pass()]
    return ast.dump(node)


def _callers(name: str, functions: dict[str, ast.FunctionDef]) -> set[str]:
    return {
        other
        for other, node in functions.items()
        for item in ast.walk(node)
        if isinstance(item, ast.Name) and item.id == name and other != name
    }


def changed_functions(base: Path, head: Path) -> list[Changed]:
    """Changed functions, plus direct callers when a helper or module constant changed."""
    result = []
    for file in sorted(head.rglob("*.py")):
        relative = file.relative_to(head).as_posix()
        parts = Path(relative).parts
        if any(p.startswith((".", "test")) for p in parts) or "conftest" in parts[-1]:
            continue
        old_file = base / relative
        if not old_file.exists():
            continue
        new_text, old_text = file.read_text("utf-8"), old_file.read_text("utf-8")
        if new_text == old_text:
            continue
        new_tree, old_tree = ast.parse(new_text), ast.parse(old_text)
        new, old = _functions(new_tree), _functions(old_tree)
        touched = {n for n in new if n in old and _fingerprint(new[n]) != _fingerprint(old[n])}
        fresh = {n for n in new if n not in old}
        plain = lambda tree: {  # noqa: E731
            t.id: ast.dump(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign)
            for t in node.targets
            if isinstance(t, ast.Name)
        }
        before, after = plain(old_tree), plain(new_tree)
        moved = {name for name in after if before.get(name) != after[name]}
        for name in list(touched | fresh | moved):
            touched |= {caller for caller in _callers(name, new) if caller in old}
        for name in sorted(touched):
            node = new[name]
            args = node.args
            names = [*args.posonlyargs, *args.args]
            optional = len(names) - len(args.defaults)
            params = [
                (a.arg, ast.unparse(a.annotation) if a.annotation else None, i >= optional)
                for i, a in enumerate(names)
            ]
            constants = [
                item.value
                for tree in (
                    old[name],
                    node,
                    *(n for n in new_tree.body if isinstance(n, ast.Assign)),
                )
                for item in ast.walk(tree)
                if isinstance(item, ast.Constant) and isinstance(item.value, int | float | str)
            ]
            skip = None
            if "." in name:
                skip = "methods need an instance"
            elif isinstance(node, ast.AsyncFunctionDef):
                skip = "async functions are not supported"
            elif any(a.arg for a in args.kwonlyargs):
                skip = "keyword-only parameters are not supported"
            result.append(
                Changed(
                    relative,
                    module_name(relative),
                    name,
                    params,
                    constants,
                    ast.unparse(old[name]),
                    ast.unparse(node),
                    skip,
                )
            )
    return result
