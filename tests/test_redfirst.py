import random
from concurrent.futures import ThreadPoolExecutor

import pytest

from redfirst.bench import make_repo, review_case
from redfirst.cases import CASES
from redfirst.cli import main
from redfirst.inputs import Unsupported, generate, pool
from redfirst.judge import classify, same
from redfirst.review import declared_changes, review
from redfirst.source import git, module_name

BY_NAME = {case[0]: case for case in CASES}


def run_case(tmp_path, name, description=None):
    _, _, text, before, after = BY_NAME[name]
    make_repo(tmp_path, before, after)
    return review(tmp_path, "main", "change", description or text, timeout=4)


@pytest.mark.parametrize(
    ("name", "kind"),
    [("empty-average", "crash"), ("sort-in-place", "mutation"), ("discount-edge", "value")],
)
def test_bugs_come_with_a_proven_test(tmp_path, name, kind):
    result = run_case(tmp_path, name)
    assert kind in {f.kind for f in result.blocking}
    assert "def test_" in result.tests()


def test_hang_is_reported(tmp_path):
    assert {f.kind for f in run_case(tmp_path, "endless-loop").blocking} == {"hang"}


def test_refactor_is_quiet(tmp_path):
    result = run_case(tmp_path, "counter")
    assert result.blocking == [] and result.checked == ["shop.count"]


def test_declared_change_does_not_block_but_undeclared_does(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    declared = run_case(tmp_path / "a", "new-rate")
    assert not declared.blocking and declared.findings[0].declared
    assert run_case(tmp_path / "b", "new-rate", "Tidy up").blocking


def test_changed_constant_reaches_its_callers(tmp_path):
    assert run_case(tmp_path, "helper-constant").blocking


def test_unsupported_code_is_named_not_approved(tmp_path):
    result = run_case(tmp_path, "untyped")
    assert result.verdict == "not checked"
    assert "annotation" in result.skipped["shop.join"]


def test_inputs_are_shrunk(tmp_path):
    result = run_case(tmp_path, "sort-in-place")
    call = next(f.call for f in result.blocking if f.kind == "mutation")
    assert len(call[0]) == 2


def test_cli_exit_codes_and_clean_worktrees(tmp_path, capsys):
    _, _, _, before, after = BY_NAME["falsy-zero"]
    make_repo(tmp_path, before, after)
    tests = tmp_path / "test_out.py"
    args = ["check", "--repo", str(tmp_path), "--base", "main", "--head", "change"]
    assert main([*args, "--tests", str(tests)]) == 1
    assert "limit(0)" in tests.read_text("utf-8")
    assert git(tmp_path, "worktree", "list").count("\n") == 1
    assert main([*args[:-1], "missing-ref"]) == 2
    assert main([*args[:-1], "main"]) == 0


def test_inputs_surround_constants():
    values = pool("int", [500], random.Random(1))
    assert {499, 500, 501} <= set(values)
    assert generate([("x", "int", False)], [500], 20) == generate([("x", "int", False)], [500], 20)
    with pytest.raises(Unsupported):
        pool("Widget", [], random.Random(1))


def test_comparison_rules():
    assert same({"value": "0.30000000000000004"}, {"value": "0.3"})
    assert not same({"value": "1"}, {"value": "True"})
    assert classify({"value": "1", "args": "(1,)"}, {"error": "ValueError"}, (1,)) == "new-error"


def test_small_helpers():
    assert module_name("src/pkg/__init__.py") == "pkg"
    assert declared_changes("x\nBehavior-change: `a.b`, c") == {"a.b", "c"}


def test_parallel_reviews_do_not_disturb_each_other():
    """pytest once scanned the shared temp folder and broke when another run was deleted."""
    cases = [BY_NAME[name] for name in ("strip-both", "missing-key", "falsy-zero")]
    with ThreadPoolExecutor(3) as workers:
        rows = list(workers.map(review_case, cases))
    assert all(row["flagged"] and not row["unproven"] for row in rows), rows
