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
    patch_path = root / f"candidate-{tag}.patch"
    patch_path.write_bytes(patch_bytes)
    events = EventStore(root / f"events-{tag}.jsonl")
    cmd = [sys.executable, "-m", "pytest", "-q"]
    config = VerificationConfig(
        full_suite_command=cmd,
        test_command=cmd,
        use_selection=True,
        max_retries=0,
    )
    runner = VerificationRunner(events=events, config=config)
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
