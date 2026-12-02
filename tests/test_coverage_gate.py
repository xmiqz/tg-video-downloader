from pathlib import Path

import pytest

from tools import coverage_gate as gate


def test_measures_entire_checkout_scope_and_core_independently(tmp_path: Path):
    names = (*gate.CORE, "tvd_added.py", "gui.py")
    files = {}
    for name in names:
        (tmp_path / name).touch()
        files[name] = {"summary": {"covered_lines": 8, "num_statements": 10,
                                   "covered_branches": 9, "num_branches": 10}}
    data = {"meta": {"branch_coverage": True}, "files": files}
    backend, core = gate.results(data, tmp_path)
    assert backend == gate.Result(8 * 13, 10 * 13, 80)
    assert core == gate.Result(9 * 12, 10 * 12, 90)
    assert backend.meets_target and core.meets_target
    del files["tvd_added.py"]
    with pytest.raises(ValueError, match="tvd_added.py"):
        gate.results(data, tmp_path)


def test_coverage_requirement_uses_exact_counts_not_rounded_display():
    assert gate.Result(9, 10, 90).meets_target
    assert not gate.Result(8999, 10000, 90).meets_target


def test_rejects_non_branch_report_or_impossible_count(tmp_path):
    with pytest.raises(ValueError, match="branch"):
        gate.results({"meta": {"branch_coverage": False}}, tmp_path)
    with pytest.raises(ValueError, match="invalid"):
        gate.measure({"a.py": {"summary": {"hit": 2, "total": 1}}}, ["a.py"], "hit", "total", 80)
