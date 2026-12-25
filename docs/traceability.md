# Phase 8 traceability matrix

This matrix is the release audit index. A requirement is not considered
covered by a model claim; it needs an implementation and an executable check.

| Requirement | Implementation | Check |
|---|---|---|
| Worktree ownership and dirty-tree refusal | `workspace/manager.py` | `tests/unit/test_workspace.py` |
| Candidate patch hashing | `agent/candidate.py` | `tests/unit/test_candidate.py` |
| Full-suite winner confirmation | `verification/` and `arbiter/` | `tests/unit/verification/` |
| Atomic winner persistence | `storage/db.py` | `tests/unit/arbiter/test_arbiter_cas.py` |
| SQLite integrity and trace projections | `storage/db.py` | `tests/unit/storage/test_db.py` |
| Loopback-only read-only dashboard and live trace | `dashboard/` | `tests/unit/test_dashboard.py` |
| Artifact path authority | `storage/security.py` | `tests/unit/storage/test_db.py` and `tests/unit/test_dashboard.py` |
| Terminal output sanitization | `storage/security.py` | `tests/unit/storage/test_db.py` |
| Bounded cancellation | `scheduler/cancellation.py` | `tests/unit/scheduler/test_cancellation.py` |
| Provider error handling, explicit User-Agent, bounded retries, quota classification | `agent/provider.py` | `tests/unit/test_provider.py` |
| Strict OpenAI-compatible tool-call message shape | `agent/runner.py`, `agent/provider.py` | `tests/unit/test_agent.py`, `tests/unit/test_provider.py` |
| Auto-snapshot when final response has no tool calls | `agent/runner.py` | `tests/unit/test_agent.py` |
| No-API demonstration | `cli.py` and demo fixtures | `tests/unit/test_demo.py` |
| Clean installation | `.github/workflows/ci.yml` | CI workflow |
| Path authority property checks | `storage/security.py` | `tests/unit/test_release_hardening.py` |
| SQLite sequence and winner recovery checks | `storage/db.py` | `tests/unit/test_release_hardening.py` |
| Benchmark arm interleaving and replay metadata | `scripts/benchmark.py` | `tests/unit/test_benchmark_runner.py` |
| Secret and dependency audit gates | `.github/workflows/ci.yml` | CI workflow |

Known gaps are tracked as issues rather than hidden in this document. Agent
command network isolation is intentionally not claimed: worktrees do not
provide an OS sandbox.
