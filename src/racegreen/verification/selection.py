"""Conservative, advisory pytest test selection.

Selection is a hint only: it never declares a winner and never rejects a
candidate. Full-suite confirmation remains mandatory. Whenever the mapping is
ambiguous or unsupported, ``select`` falls back to the full suite with an
explicit ``miss_reason``.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

FALLBACK_TRIGGERS = (
    "non_py",
    "conftest",
    "pytest_config",
    "tox_config",
    "setup_cfg",
    "pyproject_pytest",
    "deps",
    "deleted_or_new_unmapped",
    "generated",
    "testmon_missing_or_stale",
)

CONFIG_FILES = {
    "pytest.ini": "pytest_config",
    "tox.ini": "tox_config",
    "setup.cfg": "setup_cfg",
    "pyproject.toml": "pyproject_pytest",
    "requirements.txt": "deps",
    "requirements-dev.txt": "deps",
    "Pipfile": "deps",
    "Pipfile.lock": "deps",
    "poetry.lock": "deps",
    "uv.lock": "deps",
}
IGNORED_DIRS = frozenset(
    {".git", ".venv", ".tox", ".nox", ".pytest_cache", "__pycache__", ".bench"}
)
MAX_TEST_FILES = 400
MAX_TEST_FILE_BYTES = 256 * 1024
COST_GATE_RATIO = 0.5


@dataclass
class SelectionResult:
    use_full_suite: bool
    selected_tests: tuple[str, ...] = ()
    selection_method: str = "none"
    miss_reason: str | None = None
    total_test_files: int = 0


def _normalize_changed_path(raw: str) -> str | None:
    """Return a safe repository-relative POSIX path, or None if invalid."""
    if not raw or ":" in raw or raw.startswith("/") or raw.startswith("\\"):
        return None
    normalized = raw.replace("\\", "/")
    parts = PurePosixPath(normalized).parts
    if not parts or any(part in {"", ".", ".."} for part in parts):
        return None
    return normalized


def _is_test_path(path: str) -> bool:
    name = PurePosixPath(path).name
    return name.startswith("test_") or name.endswith("_test.py")


def _module_name(path: str) -> str | None:
    if not path.endswith(".py"):
        return None
    stem = path[:-3].replace("/", ".")
    if stem.startswith("src."):
        stem = stem[4:]
    if not stem or stem.endswith(".__init__") or stem == "__init__":
        return None
    return stem


def _imported_modules(source: str) -> set[str]:
    tree = ast.parse(source)
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


class TestSelector:
    """Map changed Python modules to pytest files via mirrors and AST imports."""

    __test__ = False

    def __init__(self, use_selection: bool = True) -> None:
        self.use_selection = use_selection

    def select(
        self,
        changed_paths: tuple[str, ...],
        base_duration_s: float | None = None,
        full_duration_s: float | None = None,
        *,
        checkout: Path | None = None,
    ) -> SelectionResult:
        if not self.use_selection:
            return SelectionResult(True, (), "disabled", "disabled")
        if not changed_paths:
            return SelectionResult(True, (), "fallback", "no_changed_paths")

        normalized: list[str] = []
        for raw in changed_paths:
            path = _normalize_changed_path(raw)
            if path is None:
                return SelectionResult(True, (), "fallback", "unsafe_path")
            name = PurePosixPath(path).name
            if name in CONFIG_FILES:
                return SelectionResult(True, (), "fallback", CONFIG_FILES[name])
            if name == "conftest.py":
                return SelectionResult(True, (), "fallback", "conftest")
            if not path.endswith(".py"):
                return SelectionResult(True, (), "fallback", "non_py")
            if _is_test_path(path):
                return SelectionResult(True, (), "fallback", "test_file_change")
            if name == "__init__.py" or "test" in PurePosixPath(path).parts:
                return SelectionResult(True, (), "fallback", "unsupported_layout")
            normalized.append(path)

        if (
            base_duration_s is not None
            and full_duration_s is not None
            and full_duration_s > 0
            and base_duration_s >= full_duration_s * COST_GATE_RATIO
        ):
            return SelectionResult(True, (), "fallback", "cost_gate")

        if checkout is None or not checkout.is_dir():
            return SelectionResult(True, (), "fallback", "checkout_missing")
        root = checkout.resolve()
        for path in normalized:
            target = root / path
            if target.is_symlink() or not target.is_file():
                return SelectionResult(True, (), "fallback", "deleted_or_new_unmapped")
            try:
                if not target.resolve().is_relative_to(root):
                    return SelectionResult(True, (), "fallback", "unsafe_path")
            except OSError:
                return SelectionResult(True, (), "fallback", "unsafe_path")

        test_files = self._discover_test_files(root)
        if not test_files:
            return SelectionResult(True, (), "fallback", "no_tests_found")
        if len(test_files) > MAX_TEST_FILES:
            return SelectionResult(True, (), "fallback", "too_many_test_files")

        imports_by_test = self._parse_test_imports(root, test_files)
        if imports_by_test is None:
            return SelectionResult(True, (), "fallback", "unparseable_test_file")

        selected: set[str] = set()
        for path in normalized:
            module = _module_name(path)
            if module is None:
                return SelectionResult(True, (), "fallback", "unknown_mapping")
            mapped = self._matching_tests(path, module, test_files, imports_by_test)
            if not mapped:
                return SelectionResult(True, (), "fallback", "unknown_mapping")
            selected.update(mapped)

        if len(selected) >= len(test_files):
            return SelectionResult(True, (), "fallback", "selection_not_narrower")
        return SelectionResult(
            False,
            tuple(sorted(selected)),
            "pytest_static_map",
            None,
            total_test_files=len(test_files),
        )

    @staticmethod
    def _discover_test_files(root: Path) -> list[str]:
        found: list[str] = []
        for pattern in ("test_*.py", "*_test.py"):
            for candidate in root.rglob(pattern):
                rel_parts = candidate.relative_to(root).parts
                if any(part in IGNORED_DIRS or part.startswith(".") for part in rel_parts[:-1]):
                    continue
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                try:
                    if not candidate.resolve().is_relative_to(root):
                        continue
                except OSError:
                    continue
                found.append(candidate.relative_to(root).as_posix())
        return sorted(set(found))

    @staticmethod
    def _parse_test_imports(
        root: Path, test_files: list[str]
    ) -> dict[str, set[str]] | None:
        imports_by_test: dict[str, set[str]] = {}
        for rel in test_files:
            path = root / rel
            try:
                data = path.read_bytes()
                if len(data) > MAX_TEST_FILE_BYTES:
                    return None
                imports_by_test[rel] = _imported_modules(data.decode("utf-8"))
            except (OSError, UnicodeDecodeError, SyntaxError):
                return None
        return imports_by_test

    @staticmethod
    def _matching_tests(
        changed_path: str,
        module: str,
        test_files: list[str],
        imports_by_test: dict[str, set[str]],
    ) -> set[str]:
        stem = PurePosixPath(changed_path).stem
        parent = PurePosixPath(changed_path).parent.as_posix()
        mirror_dirs = {"tests", "test", parent, f"tests/{parent}", f"test/{parent}", f"src/{parent}"}
        candidates: set[str] = set()
        for rel in test_files:
            test_stem = PurePosixPath(rel).stem
            mirrored = (
                test_stem == f"test_{stem}"
                and PurePosixPath(rel).parent.as_posix() in mirror_dirs
            )
            imported = any(
                name == module or name.startswith(f"{module}.")
                for name in imports_by_test[rel]
            )
            if mirrored or imported:
                candidates.add(rel)
        return candidates
