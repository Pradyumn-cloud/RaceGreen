"""JUnit XML parsing."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

_MAX_JUNIT_BYTES = 10 * 1024 * 1024
_MAX_JUNIT_ARGS = 16
_MAX_JUNIT_ARG_LENGTH = 1024
_MAX_JUNIT_ARGS_LENGTH = 4096
_JUNIT_PATH_PLACEHOLDER = "{path}"


def validate_junit_args(args: tuple[str, ...]) -> None:
    """Validate a configured argument array with one confined output path."""
    if not args or len(args) > _MAX_JUNIT_ARGS:
        raise ValueError(f"junit_args must contain 1 to {_MAX_JUNIT_ARGS} arguments")
    if any(
        not isinstance(arg, str)
        or not arg
        or "\0" in arg
        or len(arg) > _MAX_JUNIT_ARG_LENGTH
        for arg in args
    ):
        raise ValueError(
            f"each junit_args entry must be a non-empty string of at most "
            f"{_MAX_JUNIT_ARG_LENGTH} characters"
        )
    if sum(map(len, args)) > _MAX_JUNIT_ARGS_LENGTH:
        raise ValueError(
            f"junit_args must not exceed {_MAX_JUNIT_ARGS_LENGTH} characters in total"
        )

    path_args = [
        arg
        for arg in args
        if _JUNIT_PATH_PLACEHOLDER in arg
    ]
    if (
        len(path_args) != 1
        or path_args[0].count(_JUNIT_PATH_PLACEHOLDER) != 1
        or not (
            path_args[0] == _JUNIT_PATH_PLACEHOLDER
            or (
                re.fullmatch(
                    r"--[A-Za-z0-9][A-Za-z0-9_-]*=\{path\}", path_args[0]
                )
                is not None
            )
        )
    ):
        raise ValueError(
            "junit_args must contain exactly one {path} as an argument or "
            "as the value of a --option={path} argument"
        )


def _safe_junit_filename(junit_path: Path) -> str:
    name = str(junit_path)
    if (
        not name
        or name in {".", ".."}
        or "\0" in name
        or "/" in name
        or "\\" in name
        or Path(name).is_absolute()
        or PureWindowsPath(name).drive
    ):
        raise ValueError("JUnit output path must be a safe relative filename")
    return name


def with_junit_output(
    command: list[str],
    junit_path: Path,
    junit_args: tuple[str, ...] | None = None,
) -> list[str]:
    """Append configured JUnit arguments, preserving the pytest default."""
    filename = _safe_junit_filename(junit_path)
    if junit_args is not None:
        validate_junit_args(junit_args)
        return command + [
            arg.replace(_JUNIT_PATH_PLACEHOLDER, filename) for arg in junit_args
        ]

    cleaned: list[str] = []
    skip = False
    for part in command:
        if skip:
            skip = False
            continue
        if part == "--junitxml":
            skip = True
            continue
        if part.startswith("--junitxml="):
            continue
        cleaned.append(part)
    return cleaned + [f"--junitxml={filename}"]


def _int_attr(element: ET.Element, name: str) -> int:
    try:
        return max(0, int(element.attrib.get(name, 0) or 0))
    except (TypeError, ValueError):
        return 0


@dataclass
class JUnitSummary:
    tests: int = 0
    failures: int = 0
    errors: int = 0
    skipped: int = 0
    passed: int = 0
    cases: list[dict] = None  # type: ignore

    def __post_init__(self) -> None:
        if self.cases is None:
            self.cases = []


def parse_junit(path: Path) -> JUnitSummary:
    try:
        if path.stat().st_size > _MAX_JUNIT_BYTES:
            return JUnitSummary()
        raw = path.read_bytes()
        # JUnit reports are untrusted test output. Reject DTD/entity payloads
        # instead of allowing parser-side entity expansion.
        upper = raw.upper()
        if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
            return JUnitSummary()
        root = ET.fromstring(raw)
    except (OSError, ET.ParseError, ValueError):
        return JUnitSummary()
    summary = JUnitSummary()
    for testcase in root.iter("testcase"):
        name = testcase.attrib.get("name", "")
        classname = testcase.attrib.get("classname", "")
        status = "passed"
        message = ""
        failure = testcase.find("failure")
        error = testcase.find("error")
        if failure is not None:
            status = "failed"
            message = (failure.attrib.get("message") or failure.text or "").strip()
        elif error is not None:
            status = "error"
            message = (error.attrib.get("message") or error.text or "").strip()
        elif testcase.find("skipped") is not None:
            status = "skipped"
        summary.cases.append(
            {
                "name": name,
                "classname": classname,
                "status": status,
                "message": message[:500],
            }
        )
    if summary.cases:
        summary.tests = len(summary.cases)
        for case in summary.cases:
            status = case["status"]
            if status == "failed":
                summary.failures += 1
            elif status == "error":
                summary.errors += 1
            elif status == "skipped":
                summary.skipped += 1
            else:
                summary.passed += 1
        return summary

    parents = {child: parent for parent in root.iter() for child in parent}
    outermost_suites = []
    for testsuite in root.iter("testsuite"):
        parent = parents.get(testsuite)
        while parent is not None and parent.tag != "testsuite":
            parent = parents.get(parent)
        if parent is None:
            outermost_suites.append(testsuite)
    if not outermost_suites and root.tag == "testsuites":
        outermost_suites.append(root)
    for testsuite in outermost_suites:
        summary.tests += _int_attr(testsuite, "tests")
        summary.failures += _int_attr(testsuite, "failures")
        summary.errors += _int_attr(testsuite, "errors")
        summary.skipped += _int_attr(testsuite, "skipped")
    summary.passed = max(
        0, summary.tests - summary.failures - summary.errors - summary.skipped
    )
    return summary
