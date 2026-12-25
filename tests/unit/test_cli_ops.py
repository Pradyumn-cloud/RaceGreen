import json
import shlex
import subprocess
import sys

from typer.testing import CliRunner

from racegreen.cli import app
from racegreen.storage.db import RaceDB


def test_cli_race_to_winner_export_branch_and_apply(tmp_path, monkeypatch):
    repository = tmp_path / "repo"
    repository.mkdir()
    (repository / "bug.py").write_text(
        "def answer():\n    return 0\n", encoding="utf-8"
    )
    tests = repository / "tests"
    tests.mkdir()
    (tests / "test_bug.py").write_text(
        "from bug import answer\n\n\ndef test_answer():\n    assert answer() == 7\n",
        encoding="utf-8",
    )
    _git(repository, "init")
    _git(repository, "add", ".")
    _git(
        repository,
        "-c",
        "user.name=RaceGreen Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "base",
    )

    agent = tmp_path / "deterministic_agent.py"
    agent.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "worktree = Path(os.environ['RACEGREEN_WORKTREE']).resolve(strict=True)\n"
        "source = worktree / 'bug.py'\n"
        "if source.read_text(encoding='utf-8') != 'def answer():\\n    return 0\\n':\n"
        "    raise SystemExit('unexpected fixture contents')\n"
        "source.write_text('def answer():\\n    return 7\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )
    database = tmp_path / "racegreen.db"
    artifacts = tmp_path / "runs"
    result = CliRunner().invoke(
        app,
        [
            "race",
            str(repository),
            "Fix answer to return seven",
            "--agents",
            "1",
            "--max-concurrency",
            "1",
            "--external-agent",
            shlex.join([sys.executable, str(agent)]),
            "--verification-command",
            shlex.join([sys.executable, "-m", "pytest", "-q"]),
            "--junit-arg=--junitxml={path}",
            "--timeout-seconds",
            "60",
            "--require-approval",
            "--no-progress",
            "--artifacts-root",
            str(artifacts),
            "--database",
            str(database),
        ],
    )
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    run_id = summary["run_id"]
    assert summary["state"] == "completed"
    assert summary["approval_required"] is True
    assert summary["winner"]["evidence_complete"] is True
    assert summary["winner"]["evidence"]["complete_full_suite"] is True
    started = RaceDB(database).events(run_id, event_types=["run_started"])
    assert started[0]["junit_args"] == ["--junitxml={path}"]

    runner = CliRunner()
    shown = runner.invoke(
        app, ["winner", "show", run_id, "--database", str(database)]
    )
    assert shown.exit_code == 0, shown.output
    assert json.loads(shown.stdout)["evidence_complete"] is True

    exported_patch = tmp_path / "winner.patch"
    exported = runner.invoke(
        app,
        [
            "winner",
            "export",
            run_id,
            "--output",
            str(exported_patch),
            "--database",
            str(database),
        ],
    )
    assert exported.exit_code == 0, exported.output
    assert exported_patch.is_file()
    assert "return 7" in exported_patch.read_text(encoding="utf-8")

    monkeypatch.setenv("GIT_AUTHOR_NAME", "RaceGreen Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "RaceGreen Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.invalid")
    branch = runner.invoke(
        app,
        ["winner", "branch", run_id, "--repository", str(repository), "--database", str(database)],
    )
    assert branch.exit_code == 0, branch.output
    branch_result = json.loads(branch.stdout)
    assert branch_result["status"] == "ok"
    assert branch_result["branch"] == f"refs/heads/racegreen/{run_id}/winner"

    applied = runner.invoke(
        app,
        [
            "winner",
            "apply",
            run_id,
            "--repository",
            str(repository),
            "--yes",
            "--database",
            str(database),
        ],
    )
    assert applied.exit_code == 0, applied.output
    assert (repository / "bug.py").read_text(encoding="utf-8").endswith("return 7\n")

    refused = runner.invoke(
        app,
        [
            "winner",
            "apply",
            run_id,
            "--repository",
            str(repository),
            "--yes",
            "--database",
            str(database),
        ],
    )
    assert refused.exit_code == 1
    assert json.loads(refused.stdout)["status"] == "dirty_target"


def test_cli_race_exhausts_without_winner_when_candidate_fails_full_suite(tmp_path):
    repository = tmp_path / "repo"
    repository.mkdir()
    (repository / "bug.py").write_text(
        "def answer():\n    return 0\n", encoding="utf-8"
    )
    tests = repository / "tests"
    tests.mkdir()
    (tests / "test_bug.py").write_text(
        "from bug import answer\n\n\ndef test_answer():\n    assert answer() == 7\n",
        encoding="utf-8",
    )
    _git(repository, "init")
    _git(repository, "add", ".")
    _git(
        repository,
        "-c",
        "user.name=RaceGreen Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "base",
    )
    wrong_fix = (
        "from pathlib import Path; "
        "Path('bug.py').write_text('def answer():\\n    return 6\\n', encoding='utf-8')"
    )
    result = CliRunner().invoke(
        app,
        [
            "race",
            str(repository),
            "Fix answer to return seven",
            "--agents",
            "1",
            "--max-concurrency",
            "1",
            "--external-agent",
            shlex.join([sys.executable, "-c", wrong_fix]),
            "--verification-command",
            shlex.join([sys.executable, "-m", "pytest", "-q"]),
            "--timeout-seconds",
            "60",
            "--no-progress",
            "--artifacts-root",
            str(tmp_path / "runs"),
            "--database",
            str(tmp_path / "racegreen.db"),
        ],
    )

    assert result.exit_code == 1, result.output
    summary = json.loads(result.stdout)
    assert summary["state"] == "exhausted"
    assert summary["winner"] is None


def test_init_writes_no_credentials(tmp_path):
    config = tmp_path / "config.json"
    result = CliRunner().invoke(app, ["init", "--config", str(config)])
    assert result.exit_code == 0
    content = config.read_text(encoding="utf-8")
    assert "API_KEY" not in content
    assert json.loads(content)["network_policy"] == "provider-only"


def test_quickstart_keeps_all_generated_config_under_isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    appdata = tmp_path / "appdata"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("RACEGREEN_CONFIG", str(tmp_path / "unused-config.json"))
    monkeypatch.delenv("RACEGREEN_PROVIDER_URL", raising=False)
    monkeypatch.delenv("RACEGREEN_MODEL", raising=False)

    config = tmp_path / "quickstart.json"
    result = CliRunner().invoke(
        app,
        [
            "quickstart",
            "--provider",
            "ollama",
            "--model",
            "smoke-model",
            "--config",
            str(config),
        ],
    )

    assert result.exit_code == 0, result.output
    settings = json.loads(config.read_text(encoding="utf-8"))
    assert settings["model"] == "smoke-model"
    assert "API_KEY" not in config.read_text(encoding="utf-8")
    assert (home / ".racegreen" / "runs").is_dir()
    assert (tmp_path / "unused-config.json").is_file()


def test_doctor_reports_checks(tmp_path, monkeypatch):
    monkeypatch.delenv("RACEGREEN_API_KEY", raising=False)
    monkeypatch.setenv("RACEGREEN_MODEL", "test-model")
    monkeypatch.setenv("RACEGREEN_CONFIG", str(tmp_path / "missing.json"))
    result = CliRunner().invoke(app, ["doctor"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["checks"]["provider_configured"] is False


def _git(repository, *args):
    subprocess.run(
        ["git", "-C", str(repository), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def test_race_dry_run_reports_state_without_starting_agents(tmp_path, monkeypatch):
    repository = tmp_path / "repo"
    repository.mkdir()
    _git(repository, "init")
    (repository / "file.txt").write_text("content\n", encoding="utf-8")
    racegreen_config = repository / ".racegreen"
    racegreen_config.mkdir()
    (racegreen_config / "config.json").write_text(
        json.dumps(
            {
                "junit_args": [
                    "--reporter=junit",
                    "--reporter-outfile={path}",
                ]
            }
        ),
        encoding="utf-8",
    )
    _git(repository, "add", ".")
    _git(
        repository,
        "-c",
        "user.name=RaceGreen Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "base",
    )
    monkeypatch.setenv("RACEGREEN_CONFIG", str(tmp_path / "missing.json"))
    monkeypatch.setenv("RACEGREEN_MODEL", "test-model")

    result = CliRunner().invoke(
        app,
        [
            "race",
            str(repository),
            "task",
            "--dry-run",
            "--verification-command",
            "git --version",
            "--external-agent",
            "git --version",
            "--database",
            str(tmp_path / "racegreen.db"),
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["dry_run"] is True
    assert payload["ok"] is True
    assert payload["dirty"] is False
    assert payload["head"]
    assert payload["verification_command"] == ["git", "--version"]
    assert payload["junit_args"] == [
        "--reporter=junit",
        "--reporter-outfile={path}",
    ]
    assert payload["external_agent_available"] is True
    assert not (tmp_path / "racegreen.db").exists()


def test_race_dry_run_rejects_missing_external_agent(tmp_path, monkeypatch):
    repository = tmp_path / "repo"
    repository.mkdir()
    _git(repository, "init")
    (repository / "file.txt").write_text("content\n", encoding="utf-8")
    _git(repository, "add", ".")
    _git(
        repository,
        "-c",
        "user.name=RaceGreen Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "base",
    )
    monkeypatch.setenv("RACEGREEN_CONFIG", str(tmp_path / "missing.json"))
    monkeypatch.setenv("RACEGREEN_MODEL", "test-model")

    result = CliRunner().invoke(
        app,
        [
            "race",
            str(repository),
            "task",
            "--dry-run",
            "--verification-command",
            "git --version",
            "--external-agent",
            "definitely-not-a-real-racegreen-command",
            "--database",
            str(tmp_path / "racegreen.db"),
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["external_agent_available"] is False


def test_resume_refuses_unknown_run(tmp_path):
    result = CliRunner().invoke(
        app,
        ["resume", "run-does-not-exist", "--database", str(tmp_path / "racegreen.db")],
    )

    assert result.exit_code == 2
    assert "unknown run" in result.output
