from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

from racegreen.agent.events import EventStore
from racegreen.verification.config import VerificationConfig
from racegreen.verification.runner import VerificationRunner


def _git(args: list[str], cwd: Path) -> str:
    completed = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return completed.stdout.strip()


def _repo(root: Path) -> Path:
    repo = root / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / ".gitignore").write_text("ignored*.py\n", encoding="utf-8")
    (repo / "bug.py").write_text("def answer():\n    return 1\n", encoding="utf-8")
    (repo / "tests" / "test_bug.py").write_text(
        "from bug import answer\n\ndef test_answer():\n    assert answer() == 1\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_other.py").write_text(
        "def test_other():\n    assert 2 == 2\n", encoding="utf-8"
    )
    _git(["init", "-q"], repo)
    _git(["add", "."], repo)
    _git(
        ["-c", "user.name=Tester", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "base"],
        repo,
    )
    return repo


def _patch(new_line: str) -> bytes:
    return (
        "--- a/bug.py\n"
        "+++ b/bug.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def answer():\n"
        "-    return 1\n"
        f"+    {new_line}\n"
    ).encode("utf-8")


def _verify(repo: Path, root: Path, tag: str, new_line: str) -> tuple[dict, list[dict]]:
    patch_bytes = _patch(new_line)
    return _verify_patch(repo, root, tag, patch_bytes)


def _candidate_patch(
    repo: Path,
    root: Path,
    tag: str,
    *,
    files: dict[str, str],
    edit_bug: bool = False,
) -> bytes:
    candidate = root / f"candidate-work-{tag}"
    _git(["clone", "-q", str(repo), str(candidate)], root)
    for name, content in files.items():
        target = candidate / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    if edit_bug:
        bug = candidate / "bug.py"
        bug.write_text(bug.read_text(encoding="utf-8") + "# candidate edit\n", encoding="utf-8")
    _git(["add", "-A", "-f"], candidate)
    diff = subprocess.run(
        ["git", "diff", "--cached", "--binary", "--no-renames", "HEAD"],
        cwd=candidate,
        capture_output=True,
        check=True,
    )
    return diff.stdout


def _verify_patch(
    repo: Path,
    root: Path,
    tag: str,
    patch_bytes: bytes,
    *,
    config: VerificationConfig | None = None,
) -> tuple[dict, list[dict]]:
    patch_path = root / f"candidate-{tag}.patch"
    patch_path.write_bytes(patch_bytes)
    events = EventStore(root / f"events-{tag}.jsonl")
    cmd = [sys.executable, "-m", "pytest", "-q"]
    verification_config = config or VerificationConfig(
        full_suite_command=cmd,
        test_command=cmd,
        use_selection=True,
        max_retries=0,
    )
    runner = VerificationRunner(events=events, config=verification_config)
    base_commit = _git(["rev-parse", "HEAD"], repo)
    result = runner.verify_candidate(
        repo,
        repo,
        f"cand-{tag}",
        patch_path,
        hashlib.sha256(patch_bytes).hexdigest(),
        base_commit,
        "run-1",
        "agent-1",
    )
    return result, events.replay()


def test_add_only_ignored_file_with_spaces_is_verified(tmp_path):
    repo = _repo(tmp_path)
    patch_bytes = _candidate_patch(
        repo,
        tmp_path,
        "add-only",
        files={"ignored module.py": "VALUE = 1\n"},
    )
    cmd = [sys.executable, "-m", "pytest", "-q"]
    result, replayed = _verify_patch(
        repo,
        tmp_path,
        "add-only",
        patch_bytes,
        config=VerificationConfig(
            full_suite_command=cmd,
            test_command=cmd,
            use_selection=True,
            max_retries=0,
            max_changed_files=1,
        ),
    )

    assert result["status"] == "passed"
    assert result["stage"] == "full"
    assert any(
        event.get("event") == "selection_fallback"
        and event.get("miss_reason") == "unknown_mapping"
        for event in replayed
    )


def test_mixed_add_and_edit_counts_both_changed_files(tmp_path):
    repo = _repo(tmp_path)
    patch_bytes = _candidate_patch(
        repo,
        tmp_path,
        "mixed",
        files={"new_module.py": "VALUE = 1\n"},
        edit_bug=True,
    )
    cmd = [sys.executable, "-m", "pytest", "-q"]
    result, _ = _verify_patch(
        repo,
        tmp_path,
        "mixed",
        patch_bytes,
        config=VerificationConfig(
            full_suite_command=cmd,
            test_command=cmd,
            use_selection=False,
            max_retries=0,
            max_changed_files=1,
        ),
    )

    assert result["status"] == "rejected"
    assert result["reason"] == "too_many_changed_files"
    assert result["changed_files"] == 2


def test_empty_patch_is_still_rejected(tmp_path):
    repo = _repo(tmp_path)
    result, _ = _verify_patch(repo, tmp_path, "empty", b"")

    assert result["status"] == "rejected"
    assert result["reason"] == "patch_does_not_apply"


def test_custom_junit_arguments_cover_baseline_and_full_suite(tmp_path):
    repo = _repo(tmp_path)
    script = (
        "from pathlib import Path; import sys; "
        "name = next(arg.split('=', 1)[1] for arg in sys.argv[1:] "
        "if arg.startswith('--reporter-outfile=')); "
        "Path(name).write_text('<testsuite><testcase name=\"ok\" /></testsuite>', "
        "encoding='utf-8')"
    )
    command = [sys.executable, "-c", script]
    result, _ = _verify_patch(
        repo,
        tmp_path,
        "custom-junit",
        _patch("return 1  # still correct"),
        config=VerificationConfig(
            full_suite_command=command,
            test_command=command,
            use_selection=False,
            max_retries=0,
            junit_args=("--reporter=junit", "--reporter-outfile={path}"),
        ),
    )

    assert result["status"] == "passed"
    assert result["stage"] == "full"


def test_selected_failure_broadens_to_full_suite_instead_of_rejecting_early(tmp_path):
    repo = _repo(tmp_path)
    result, replayed = _verify(repo, tmp_path, "fail", "return 2")
    advisory = [event for event in replayed if event.get("event") == "selection_finished"]
    assert len(advisory) == 1
    assert advisory[0]["status"] == "advisory_failed"
    assert advisory[0]["advisory"] is True
    assert advisory[0]["selected_count"] == 1
    assert result["stage"] == "full"
    assert result["status"] == "rejected"
    assert any(
        event.get("event") == "verification_finished" and event.get("stage") == "full"
        for event in replayed
    )


def test_selection_advises_but_full_suite_confirms_winner(tmp_path):
    repo = _repo(tmp_path)
    result, replayed = _verify(repo, tmp_path, "pass", "return 1  # still correct")
    advisory = [event for event in replayed if event.get("event") == "selection_finished"]
    assert len(advisory) == 1
    assert advisory[0]["status"] == "passed"
    assert result["status"] == "passed"
    assert result["stage"] == "full"
    assert result["evidence"]["complete_full_suite"] is True


def test_event_persistence_failure_prevents_successful_verification(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    append_atomic = EventStore.append_atomic

    def fail_on_full_completion(self, event, **kwargs):
        if event == "verification_finished" and kwargs.get("stage") == "full":
            raise OSError("disk full")
        return append_atomic(self, event, **kwargs)

    monkeypatch.setattr(EventStore, "append_atomic", fail_on_full_completion)

    with pytest.raises(RuntimeError, match="Unable to persist verification event"):
        _verify(repo, tmp_path, "event-error", "return 1  # still correct")
