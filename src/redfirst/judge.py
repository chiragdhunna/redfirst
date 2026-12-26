"""Run old and new code on the same inputs, then keep only differences a test can prove."""

from __future__ import annotations

import ast
import json
import math
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from . import worker
from .inputs import Unsupported, generate, suggest
from .source import Changed

# A new ValueError is often deliberate validation. These are almost never deliberate.
CRASHES = {
    "AttributeError", "IndexError", "KeyError", "NameError", "RecursionError", "TypeError",
    "UnboundLocalError", "ZeroDivisionError", "AssertionError", "UnicodeDecodeError",
    "UnicodeEncodeError", "OverflowError",
}  # fmt: skip


@dataclass
class Finding:
    function: str
    path: str
    kind: str  # crash | hang | value | mutation | new-error
    call: tuple
    before: dict
    after: dict
    declared: bool = False
    test: str = ""
    proven: bool = False

    @property
    def summary(self) -> str:
        shown = ", ".join(repr(a) for a in self.call)
        if self.kind == "mutation":
            return f"{self.function}({shown}): now changes its arguments to {self.after['args']}"
        return f"{self.function}({shown}): was {describe(self.before)}, now {describe(self.after)}"


def describe(record: dict) -> str:
    if "value" in record:
        return record["value"][:120]
    return f"{record['error']}" + (f" ({record['message']})" if record.get("message") else "")


def execute(root: Path, module: str, name: str, calls: list[tuple], timeout: float) -> list[dict]:
    """Call the function in a child process. A hang is recorded and the rest continues."""
    records: list[dict] = []
    env = {
        k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME")
    }
    env |= {"PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    with TemporaryDirectory(prefix="redfirst-run-") as folder:
        job, out = Path(folder) / "job.json", Path(folder) / "out.jsonl"
        hangs = 0
        while len(records) < len(calls) and hangs < 3:
            payload = {
                "path": [str(root / "src"), str(root)],
                "module": module,
                "name": name,
                "calls": [repr(c) for c in calls],
                "start": len(records),
            }
            job.write_text(json.dumps(payload), "utf-8")
            out.write_text("", "utf-8")
            hung = False
            try:
                subprocess.run(
                    [sys.executable, worker.__file__, str(job), str(out)],
                    cwd=root,
                    env=env,
                    timeout=timeout,
                    capture_output=True,
                )
            except subprocess.TimeoutExpired:
                hung = True
            fresh = [json.loads(line) for line in out.read_text("utf-8").splitlines()]
            if fresh and "fatal" in fresh[0]:
                raise ImportError(fresh[0]["fatal"])
            records += fresh
            if len(records) < len(calls):
                hangs += 1
                reason = "Timeout" if hung else "ProcessExit"
                records.append({"error": reason, "message": f"no result within {timeout:g} s"})
    return records


def same(left: dict, right: dict) -> bool:
    if ("error" in left) or ("error" in right):
        return left.get("error") == right.get("error")
    return _equal(left["value"], right["value"])


def _equal(left: str, right: str) -> bool:
    if left == right:
        return True
    try:
        a, b = ast.literal_eval(left), ast.literal_eval(right)
    except (ValueError, SyntaxError):
        return False
    return _close(a, b)


def _close(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)
    if type(a) is not type(b):
        return False
    if isinstance(a, list | tuple):
        return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_close(a[k], b[k]) for k in a)
    return a == b


def classify(before: dict, after: dict, call: tuple) -> str | None:
    if not same(before, after):
        if "error" in after and "value" in before:
            if after["error"] in ("Timeout", "ProcessExit"):
                return "hang"
            return "crash" if after["error"] in CRASHES else "new-error"
        return "value"
    if "args" in before and "args" in after:
        if before["args"] == repr(call) != after["args"]:
            return "mutation"
    return None


def smaller(call: tuple):
    """Yield simpler versions of a failing input."""
    for index, value in enumerate(call):
        options = []
        if isinstance(value, list | str | tuple) and value:
            options = [value[: len(value) // 2], value[1:], value[:-1]]
            if isinstance(value, list):
                options += [
                    [*value[:i], v, *value[i + 1 :]] for i, x in enumerate(value) for v in _less(x)
                ]
        elif isinstance(value, dict) and value:
            options = [{k: v for k, v in value.items() if k != drop} for drop in value]
        else:
            options = _less(value)
        for option in options:
            if option != value and type(option) is type(value):
                yield (*call[:index], option, *call[index + 1 :])


def _less(value) -> list:
    if type(value) is int and value not in (0, 1):
        return [0, 1, value // 2] if value > 0 else [-1, 0]
    if type(value) is float and value not in (0.0, 1.0):
        return [0.0, 1.0, float(round(value))]
    return []


def examine(
    change: Changed, base: Path, head: Path, declared: set[str], *,
    count: int = 150, timeout: float = 10, model: str | None = None, description: str = "",
) -> tuple[list[Finding], str | None]:  # fmt: skip
    """Return findings for one changed function, or the reason it could not be checked."""
    if change.skip:
        return [], change.skip
    try:
        calls = generate(change.params, change.constants, count)
    except Unsupported as error:
        return [], str(error)
    if model:
        calls = suggest(change, description, model) + calls

    def both(batch):
        with ThreadPoolExecutor(2) as workers:
            runs = [
                workers.submit(execute, root, change.module, change.name, batch, timeout)
                for root in (base, head)
            ]
            return tuple(run.result() for run in runs)

    try:
        old, new = both(calls)
        again = execute(base, change.module, change.name, calls, timeout)
    except ImportError as error:
        return [], f"the module does not import: {error}"
    if any(not same(a, b) for a, b in zip(old, again, strict=True)):
        return [], "the original function is not deterministic"
    if all("error" in record for record in old):
        return [], "no generated input was accepted by the original function"
    found: dict[str, Finding] = {}
    for call, before, after in zip(calls, old, new, strict=False):
        kind = classify(before, after, call)
        if kind and kind not in found:
            is_declared = change.label in declared or change.name in declared
            found[kind] = Finding(change.label, change.path, kind, call, before, after, is_declared)
    for finding in found.values():
        if finding.kind != "hang":
            _shrink(finding, both)
    return list(found.values()), None


def _shrink(finding: Finding, both, rounds: int = 6) -> None:
    for _ in range(rounds):
        options = list(smaller(finding.call))[:60]
        if not options:
            return
        old, new = both(options)
        for call, before, after in zip(options, old, new, strict=True):
            if classify(before, after, call) == finding.kind:
                finding.call, finding.before, finding.after = call, before, after
                break
        else:
            return
