# RaceGreen

<p align="center">
  <img src="docs/assets/hero.svg" alt="Three isolated coding agents converge into a full-suite confirmation gate and produce one reviewable winner" width="100%">
</p>

<p align="center">
  <img src="docs/assets/badges.svg" alt="Python 3.12+, full-suite confirmation, MIT license" width="680">
</p>

**Verification-first coding-agent races for real repositories.** Run several
agents on the same task in isolated Git worktrees, freeze their patches, and
declare a winner only after the configured full test suite confirms it.

[Jump to quick start](#quick-start) · [How it works](#how-it-works) ·
[Full command guide](docs/agent.md)

## Why a gate matters

A plausible diff is not proof of correctness. An agent can claim success, pass
one narrow test, or edit the tests themselves. RaceGreen treats every agent
claim, model response, and test log as untrusted input.

<p align="center">
  <img src="docs/assets/verification-gate.svg" alt="Agent claims, selected tests, and model review cannot declare a winner; only full-suite confirmation with JUnit and baseline comparison can" width="100%">
</p>

- **Full suite or nothing.** Only successful configured full-suite confirmation
  can transition a candidate to `WON`. Selected tests are advisory and off by
  default.
- **Your repository stays yours.** Each agent works in its own RaceGreen-owned
  worktree; verification runs in a disposable clone. Winner declaration and
  application are separate, reviewable operations.
- **Bounded by design.** Concurrency, wall time, tokens, cost, patch size, and
  full-suite runs all have explicit limits. A run with no confirmed candidate
  ends `EXHAUSTED`, never a quiet success.

## How it works

<p align="center">
  <img src="docs/assets/pipeline.svg" alt="Five stages: capture base commit, isolated agents, freeze and hash patches, full-suite gate, review winner" width="100%">
</p>

Every stage writes durable events to SQLite, so a run can be replayed and
audited after the agents are gone.

## Quick start

Install (Python 3.12+, Git; `ripgrep` optional):

```bash
pipx install racegreen
# or, from a checkout:
uv sync --locked && uv run racegreen --help
```

Set a provider through environment variables — **never** in config files,
logs, SQLite, or artifacts:

```bash
# Hosted OpenAI-compatible provider (remote URLs must use HTTPS)
export RACEGREEN_PROVIDER_URL="https://api.example.com"
export RACEGREEN_MODEL="exact-model-id"
export RACEGREEN_API_KEY="your-key"

# Or a local loopback Ollama endpoint (no key needed)
# export RACEGREEN_PROVIDER_URL="http://127.0.0.1:11434"
# export RACEGREEN_MODEL="qwen2.5-coder:7b"
```

Check readiness, then start a bounded race:

```bash
racegreen quickstart
racegreen doctor
racegreen provider-test

racegreen race /path/to/repository "Fix the failing parser test" \
  --agents 2 \
  --verification-command "pytest -q" \
  --dry-run

racegreen race /path/to/repository "Fix the failing parser test" \
  --agents 2 \
  --verification-command "pytest -q" \
  --require-approval
```

Three things to know before the first run: the target checkout must be clean
(unless `--allow-dirty`), the verification command must produce JUnit XML, and
`--dry-run` catches setup problems without starting agents.

<details>
<summary>Non-pytest runners (for example Bun)</summary>

Configure `junit_args` in `.racegreen/config.json` (created with
`racegreen init --repo .`), or repeat `--junit-arg`:

```json
{
  "verification_command": "bun test",
  "junit_args": ["--reporter=junit", "--reporter-outfile={path}"]
}
```

Exactly one `{path}` placeholder is required. `pytest -q` already emits JUnit
XML and needs no extra configuration.

</details>

## Review the winner

Winner declaration and integration are deliberately separate:

```bash
racegreen winner show <run-id>
racegreen winner export <run-id> --output winner.patch
racegreen winner branch <run-id> --repository /path/to/repository
racegreen winner apply <run-id> --repository /path/to/repository
```

`winner export` never touches the target; `winner branch` creates
`racegreen/<run-id>/winner`; `winner apply` re-checks the target HEAD before
applying and asks for confirmation. Nothing commits to your current branch
automatically.

## Inspect and replay

<p align="center">
  <img src="docs/assets/dashboard-preview.svg" alt="Illustrative read-only loopback dashboard showing run status, candidate verification results, and persisted events" width="100%">
</p>

```bash
racegreen runs                       # persisted runs
racegreen run-show <run-id>          # snapshot and evidence
racegreen report <run-id> --output report.html
racegreen dashboard --open           # loopback-only, read-only live viewer
racegreen events list <run-id>       # durable event timeline
racegreen db verify                  # integrity and winner invariants
```

The dashboard binds to loopback and cannot start runs, execute commands, or
apply patches. SQLite is the source of truth; HTML reports and JSONL exports
are derived views. For all commands and options, see [docs/agent.md](docs/agent.md).

## Security boundary

Git worktrees are version-control isolation, **not** an operating-system
sandbox: agent commands run with your user permissions. Use a restricted
container or VM with separate credentials when the repository or test commands
are not trusted. Commands use argument arrays with a minimal environment
allowlist, cancellation terminates the full process tree, and cleanup removes
only RaceGreen-owned directories. See [SECURITY.md](SECURITY.md) for the full
threat model.

## Benchmarks

```bash
uv run python scripts/benchmark.py --split dev --engine pipeline \
  --output .bench/pipeline-dev.jsonl
uv run python scripts/analyze_results.py .bench/pipeline-dev.jsonl
```

The checked-in Tier 1 suite is synthetic and self-contained (`--engine fixture`
for fast protocol checks). The recorded development-split oracle replay covers
336 expected candidates: 215 full-suite runs, 72 rejected before full suite,
49 not submitted, and 0 cancelled after winner, with `false_winner_rate = 0.0`
and **no demonstrated speed gain** (`racegreen` 20.01s vs `single` 18.49s).
That is a pipeline/protocol replay with no model inference, not a live-model
quality result. See [docs/benchmark.md](docs/benchmark.md) for the full
protocol, measurements, and limitations.

## Project status

RaceGreen is alpha software; persisted schemas and benchmark protocols may
still evolve with backward-compatible changes. Known follow-up work is tracked
in [upcoming.md](upcoming.md).

## Documentation and development

- [docs/agent.md](docs/agent.md) — commands, configuration, troubleshooting.
- [docs/benchmark.md](docs/benchmark.md) — protocol and recorded results.
- [docs/traceability.md](docs/traceability.md) — requirement-to-check index.
- [SECURITY.md](SECURITY.md) — security model and deployment guidance.
- [AGENTS.md](AGENTS.md) — engineering requirements.

```bash
uv sync --locked
uv run pytest -q
uv run ruff check . --select E4,E7,E9,F,I
uv run mypy src/racegreen
```

Do not commit `.bench` results, local databases, credentials, or provider
recordings. MIT licensed — see [LICENSE](LICENSE).
