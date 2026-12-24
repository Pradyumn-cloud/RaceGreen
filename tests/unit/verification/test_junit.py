from pathlib import Path

import pytest

from racegreen.verification.artifacts import write_bounded
from racegreen.verification.junit import parse_junit, with_junit_output


def test_parse_junit_counts_cases_and_failures(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(
        """<?xml version="1.0"?>
<testsuite tests="2" failures="1" errors="0" skipped="0">
  <testcase classname="tests.test_app" name="test_ok" />
  <testcase classname="tests.test_app" name="test_bad">
    <failure message="assertion failed">trace</failure>
  </testcase>
</testsuite>
""",
        encoding="utf-8",
    )

    summary = parse_junit(path)

    assert summary.tests == 2
    assert summary.failures == 1
    assert summary.errors == 0
    assert summary.passed == 1
    assert [case["status"] for case in summary.cases] == ["passed", "failed"]


def test_parse_junit_nested_suites_counts_each_case_once(tmp_path: Path) -> None:
    path = tmp_path / "nested.xml"
    path.write_text(
        """<?xml version="1.0"?>
<testsuites tests="5" failures="2" errors="1" skipped="1">
  <testsuite name="parent" tests="5" failures="2" errors="1" skipped="1">
    <testsuite name="child" tests="5" failures="2" errors="1" skipped="1">
      <testcase name="passed" />
      <testcase name="failed"><failure message="failed" /></testcase>
      <testcase name="errored"><error message="errored" /></testcase>
      <testcase name="skipped"><skipped /></testcase>
      <testcase name="failure-takes-priority">
        <failure message="failed" /><error message="errored" /><skipped />
      </testcase>
    </testsuite>
  </testsuite>
</testsuites>
""",
        encoding="utf-8",
    )

    summary = parse_junit(path)

    assert (
        summary.tests,
        summary.failures,
        summary.errors,
        summary.skipped,
        summary.passed,
    ) == (
        5,
        2,
        1,
        1,
        1,
    )
    assert summary.tests == (
        summary.failures + summary.errors + summary.skipped + summary.passed
    )


def test_parse_junit_summary_only_sums_outermost_suites(tmp_path: Path) -> None:
    path = tmp_path / "summary-only.xml"
    path.write_text(
        """<testsuites tests="7" failures="2">
  <testsuite tests="5" failures="1">
    <testsuite tests="3" failures="1" />
  </testsuite>
  <testsuite tests="2" failures="1" />
</testsuites>
""",
        encoding="utf-8",
    )

    summary = parse_junit(path)

    assert summary.tests == 7
    assert summary.failures == 2
    assert summary.passed == 5


def test_parse_junit_ignores_malformed_and_oversized_files(tmp_path: Path) -> None:
    malformed = tmp_path / "malformed.xml"
    malformed.write_text("<testsuite", encoding="utf-8")
    assert parse_junit(malformed).tests == 0

    oversized = tmp_path / "oversized.xml"
    oversized.write_bytes(b"<testsuite tests='1'/>" + b" " * (10 * 1024 * 1024 + 1))
    assert parse_junit(oversized).tests == 0


def test_parse_junit_rejects_dtd_entities(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(
        '<!DOCTYPE testsuite [<!ENTITY x "boom">]>'
        '<testsuite tests="1"><testcase name="&x;" /></testsuite>',
        encoding="utf-8",
    )

    assert parse_junit(path).tests == 0


def test_parse_junit_tolerates_invalid_numeric_attributes(tmp_path: Path) -> None:
    path = tmp_path / "junit.xml"
    path.write_text(
        '<testsuite tests="many" failures="-2" errors="x"><testcase name="x" /></testsuite>',
        encoding="utf-8",
    )

    summary = parse_junit(path)

    assert summary.tests == 1
    assert summary.failures == 0
    assert summary.errors == 0
    assert summary.passed == 1


def test_with_junit_output_replaces_existing_output_argument() -> None:
    command = ["pytest", "-q", "--junitxml=old.xml", "--junitxml", "other.xml"]
    result = with_junit_output(command, Path("new.xml"))

    assert result == ["pytest", "-q", "--junitxml=new.xml"]


def test_with_junit_output_uses_configured_arguments_without_pytest_rewriting() -> None:
    command = ["bun", "test", "--junitxml=caller.xml"]

    result = with_junit_output(
        command,
        Path("selected.xml"),
        ("--reporter=junit", "--reporter-outfile={path}"),
    )

    assert result == [
        "bun",
        "test",
        "--junitxml=caller.xml",
        "--reporter=junit",
        "--reporter-outfile=selected.xml",
    ]


def test_with_junit_output_rejects_invalid_templates_and_paths() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        with_junit_output(["bun", "test"], Path("junit.xml"), ("--reporter=junit",))
    with pytest.raises(ValueError, match="relative filename"):
        with_junit_output(["bun", "test"], Path("../junit.xml"), ("{path}",))
    with pytest.raises(ValueError, match="exactly one"):
        with_junit_output(["bun", "test"], Path("junit.xml"), ("--output=/tmp/{path}",))
    with pytest.raises(ValueError, match="relative filename"):
        with_junit_output(["bun", "test"], Path("C:report.xml"), ("{path}",))


def test_write_bounded_never_exceeds_limit(tmp_path: Path) -> None:
    path = tmp_path / "artifact.bin"
    for limit in (1, 8, 32):
        write_bounded(path, b"x" * 10_000, limit)
        assert path.stat().st_size <= limit

