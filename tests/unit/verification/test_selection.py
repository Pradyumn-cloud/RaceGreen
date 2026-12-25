from __future__ import annotations

from pathlib import Path

import pytest

from racegreen.verification.selection import TestSelector


def _fixture_repo(root: Path) -> Path:
    repo = root / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "pkg" / "answer.py").write_text("def answer(): return 1\n", encoding="utf-8")
    (repo / "pkg" / "other.py").write_text("VALUE = 2\n", encoding="utf-8")
    (repo / "pkg" / "helper.py").write_text("HELP = 3\n", encoding="utf-8")
    (repo / "tests" / "test_answer.py").write_text(
        "from pkg.answer import answer\n\ndef test_answer():\n    assert answer() == 1\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_other.py").write_text(
        "from pkg.other import VALUE\n\ndef test_other():\n    assert VALUE == 2\n",
        encoding="utf-8",
    )
    return repo


def test_maps_changed_module_via_import_and_mirror(tmp_path):
    repo = _fixture_repo(tmp_path)
    result = TestSelector().select(("pkg/answer.py",), checkout=repo)
    assert result.use_full_suite is False
    assert result.selection_method == "pytest_static_map"
    assert result.selected_tests == ("tests/test_answer.py",)
    assert result.total_test_files == 2
    assert result.miss_reason is None


def test_disabled_selector_returns_full_suite(tmp_path):
    repo = _fixture_repo(tmp_path)
    result = TestSelector(use_selection=False).select(("pkg/answer.py",), checkout=repo)
    assert result.use_full_suite is True
    assert result.selection_method == "disabled"
    assert result.miss_reason == "disabled"


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ("README.md", "non_py"),
        ("conftest.py", "conftest"),
        ("pytest.ini", "pytest_config"),
        ("uv.lock", "deps"),
        ("tests/test_answer.py", "test_file_change"),
        ("../escape.py", "unsafe_path"),
        ("/etc/passwd", "unsafe_path"),
        ("pkg/deleted.py", "deleted_or_new_unmapped"),
        ("pkg/helper.py", "unknown_mapping"),
    ],
)
def test_fallback_triggers(tmp_path, changed: str, reason: str):
    repo = _fixture_repo(tmp_path)
    result = TestSelector().select((changed,), checkout=repo)
    assert result.use_full_suite is True
    assert result.miss_reason == reason
    assert result.selected_tests == ()


def test_cost_gate_falls_back(tmp_path):
    repo = _fixture_repo(tmp_path)
    result = TestSelector().select(
        ("pkg/answer.py",), base_duration_s=6.0, full_duration_s=10.0, checkout=repo
    )
    assert result.use_full_suite is True
    assert result.miss_reason == "cost_gate"


def test_missing_checkout_falls_back(tmp_path):
    result = TestSelector().select(("pkg/answer.py",), checkout=tmp_path / "missing")
    assert result.use_full_suite is True
    assert result.miss_reason == "checkout_missing"


def test_symlink_escape_rejected(tmp_path):
    repo = _fixture_repo(tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    (repo / "pkg" / "link.py").symlink_to(outside)
    result = TestSelector().select(("pkg/link.py",), checkout=repo)
    assert result.use_full_suite is True
    assert result.miss_reason == "deleted_or_new_unmapped"


def test_unparseable_test_file_falls_back(tmp_path):
    repo = _fixture_repo(tmp_path)
    (repo / "tests" / "test_broken.py").write_text("def broken(:\n", encoding="utf-8")
    result = TestSelector().select(("pkg/answer.py",), checkout=repo)
    assert result.use_full_suite is True
    assert result.miss_reason == "unparseable_test_file"


def test_fallback_when_selection_not_narrower(tmp_path):
    repo = _fixture_repo(tmp_path)
    (repo / "tests" / "test_answer.py").write_text(
        "from pkg.answer import answer\n\ndef test_answer(): assert answer() == 1\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_other.py").write_text(
        "from pkg.answer import answer\n\ndef test_other(): assert answer() == 1\n",
        encoding="utf-8",
    )
    result = TestSelector().select(("pkg/answer.py",), checkout=repo)
    assert result.use_full_suite is True
    assert result.miss_reason == "selection_not_narrower"
