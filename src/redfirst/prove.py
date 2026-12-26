"""Turn a finding into a pytest test and prove it: green on the old code, red on the new code."""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from .judge import Finding

HEADER = '"""Regression tests written by redfirst. Each one passes on the base revision."""\n'


def write_test(finding: Finding, number: int) -> str:
    module, name = finding.function.rsplit(".", 1)
    args = ", ".join(repr(a) for a in finding.call)
    slug = re.sub(r"\W+", "_", f"{name}_{finding.kind}_{number}").lower()
    lines = [f"def test_{slug}():", f"    from {module} import {name}", ""]
    if "error" in finding.before:
        lines += [
            "    import pytest",
            "",
            "    with pytest.raises(Exception) as caught:",
            f"        {name}({args})",
            f"    assert caught.type.__name__ == {finding.before['error']!r}",
        ]
    elif finding.kind == "mutation":
        lines += [
            f"    args = ({args},)",
            f"    {name}(*args)",
            f"    assert args == ({args},)  # the caller's data must not change",
        ]
    else:
        value = finding.before["value"]
        try:
            parsed = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            lines.append(f"    assert repr({name}({args})) == {value!r}")
        else:
            if isinstance(parsed, float):
                lines += ["    import pytest", ""]
                value = f"pytest.approx({value})"
            operator = "is" if parsed is None or isinstance(parsed, bool) else "=="
            lines.append(f"    assert {name}({args}) {operator} {value}")
    return "\n".join(lines) + "\n"


def run_tests(root: Path, tests: list[str], timeout: float = 60) -> list[str]:
    """Run tests in one pytest process. Each result is 'pass', 'fail' or 'broken'."""
    env = os.environ | {
        "PYTHONPATH": os.pathsep.join([str(root / "src"), str(root)]),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    }
    env.pop("PYTEST_ADDOPTS", None)
    with TemporaryDirectory(prefix="redfirst-test-", ignore_cleanup_errors=True) as private:
        # pytest also lists the parent of its root. Keep that private, because the shared temp
        # directory changes while other runs come and go.
        folder = str(Path(private) / "run")
        os.mkdir(folder)
        # An own ini file stops pytest from adopting the reviewed project's configuration.
        (Path(folder) / "pytest.ini").write_text("[pytest]\n", "utf-8")
        file, report = Path(folder) / "test_redfirst.py", Path(folder) / "report.xml"
        file.write_text(HEADER + "".join(f"\n\n{test}" for test in tests), "utf-8")
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        command += ["-c", str(Path(folder) / "pytest.ini"), "--rootdir", folder]
        command += ["--confcutdir", folder, f"--junitxml={report}", str(file)]
        try:
            subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return ["fail"] * len(tests)
        if not report.exists():
            return ["broken"] * len(tests)
        found = {}
        for case in ElementTree.parse(report).iter("testcase"):
            bad = case.find("failure") is not None or case.find("error") is not None
            found[case.get("name")] = "fail" if bad else "pass"
    names = [re.search(r"def (test_\w+)", test).group(1) for test in tests]
    return [found.get(name, "broken") for name in names]


def prove(findings: list[Finding], base: Path, head: Path, repeats: int = 2) -> None:
    """Mark each finding whose test is green on base and red on head, every time."""
    for number, finding in enumerate(findings, 1):
        finding.test = write_test(finding, number)
    quick = [f for f in findings if f.kind != "hang"]
    groups = [(quick, 60)] if quick else []
    groups += [([f], 8) for f in findings if f.kind == "hang"]
    for group, head_timeout in groups:
        tests = [f.test for f in group]
        with ThreadPoolExecutor(2) as workers:
            old = [workers.submit(run_tests, base, tests) for _ in range(repeats)]
            new = [workers.submit(run_tests, head, tests, head_timeout) for _ in range(repeats)]
            greens = [run.result() for run in old]
            reds = [run.result() for run in new]
        for index, finding in enumerate(group):
            finding.proven = all(run[index] == "pass" for run in greens) and all(
                run[index] == "fail" for run in reds
            )
