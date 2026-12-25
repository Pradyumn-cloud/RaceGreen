# RaceGreen benchmark protocol

## Quick start

```bash
uv run python scripts/benchmark.py --split dev --engine pipeline \
  --output .bench/pipeline-dev.jsonl
uv run python scripts/analyze_results.py .bench/pipeline-dev.jsonl
```

By default this is an **offline oracle replay** of checked-in patches, not a
model-quality measurement. Add `--responses responses.jsonl` to replay recorded
provider patches. Write results under `.bench/` (gitignored), never commit them.

The Tier 1 suite is synthetic and legally redistributable. It has 24 repair
tasks and 6 controls, with no network or third-party checkout required.
Repair metadata covers easy, medium, and hard difficulty plus flaky,
unrelated-failure, and broad-change cases. Controls include unsolvable,
weak-visible, already-passing, and tempting-test-edit cases.

## Layout and safety

* `benchmarks/manifest.schema.json` is the versioned manifest contract.
* `benchmarks/manifests/*.yaml` contains one manifest per task. Each file uses
  JSON syntax, which is valid YAML, so the dependency-free validator parses it
  with the standard library.
* `benchmarks/tier1/tasks.jsonl` is generated compatibility output.
* `benchmarks/tier1/generate.py` regenerates manifests, oracle patches, and
  deterministic synthetic checkouts.
* `.bench/` is the only location for clones, worktrees, caches, and results.
  It is ignored by Git and must never be committed.

`scripts/validate_task.py` accepts either one YAML manifest or the manifest
directory. For synthetic tasks it invokes the materializer, creates a local Git
base, and applies that task's committed oracle patch in an isolated clone.
Commands are JSON arrays passed directly to `subprocess.run`; shell strings are
rejected. The validator does not install dependencies.

## Required measurements

Validation records JSONL events containing environment fingerprints and command
outcomes. It performs pristine checks, oracle-fix validation, three baseline
runs for flakiness, and held-out discrimination. Controls explicitly set
`control: true`; they are baseline measurements and are never counted as
discriminating repair tasks.

The flaky task uses Python's standard-library `secrets` source and is
nondeterministic across runs. Its `known_flaky` manifest flag is reported
alongside observed flakiness. For unrelated pre-existing failures, validation
uses F2P/P2P semantics: a repair is accepted when the target tests pass and
the oracle preserves the identical baseline failure signature (F2P), or when
the complete suite passes (P2P). It never treats a changed failure as
acceptable.

`scripts/analyze_results.py` summarizes fake or real JSONL data. Selected tests
are advisory only: they never reject a candidate or declare a winner, and every
candidate still requires full-suite confirmation. Analysis tags the measurement
mode (`oracle-replay`, `provider`, or `unknown`) so replay results cannot be
presented as model-quality or speed results.

The protocol strata are: easy, medium, hard, flaky, unrelated pre-existing
failure, and broad-change. Tasks 1–18 are the development split and the
remainder are held-out test tasks; every manifest contains the frozen task-list
hash. Tier 2 external repository tasks remain pending until their licenses,
commits, setup locks, and reproducible fixtures are reviewed. Analysis includes
deterministic bootstrap confidence intervals, per-stratum rates, and a
solved-by-time curve. Provider cost and regret against the fastest resolved
task are not yet reported by the offline replay harness.

## Development-split replay results (offline oracle replay)

The earlier development-split replay is stored at `.bench/pipeline-dev-final.jsonl`
(192 records: 24 development tasks across eight arms, including 144 repair
records and 48 controls). Every arm resolved all 18 repair tasks per arm
(`resolved_rate = 1.0`, bootstrap 95% CI `[1.0, 1.0]`) with
`false_winner_rate = 0.0`, and the overall median duration was 10.98 seconds.

That result validates the pipeline, event, confirmation, and arbitration
protocols against checked-in oracle and control patches. It is an
`offline-replay`/`oracle-replay` run with **no model inference or provider
latency**: `false_winner_rate = 0.0` is a pipeline check, **not** a model-quality
measurement, and the arm medians are **not** a speed result. In particular, the
`racegreen` median was 11.67 seconds versus 10.70 seconds for `single`
(`+0.97` seconds); no speed gain is demonstrated.

The earlier file also reported `full_suite_runs_avoided` (145 across the run;
27 for `racegreen`). That aggregate is **withdrawn**: it was computed as nominal
candidates minus observed full-suite runs and conflated post-winner cancellation,
early rejections, and control tasks with no submitted candidate (for example,
all 6 `single` "avoided" runs were patchless controls). The old JSONL lacks the
event-level detail needed to attribute those counts, so no breakdown can be
backfilled from it.

Current `task_result_schema: 2` output replaces that aggregate with
`expected_candidates`, `candidates_submitted`, `full_suite_runs`,
`full_suite_runs_skipped = {cancelled_after_winner, rejected_before_full,
not_submitted}`, and `selection_events = {advisory_runs, advisory_failures,
fallbacks}`, derived from the event trace. `no_selection` and `racegreen` now
differ only in advisory selection (`use_selection`); both still require the
configured full suite.

The regenerated attributed replay is `.bench/pipeline-dev-v2.jsonl` (192
records, 0 errors, `measurement_mode = oracle-replay`), produced with:

```bash
uv run python scripts/benchmark.py --split dev --engine pipeline \
  --repeats 1 --output .bench/pipeline-dev-v2.jsonl
uv run python scripts/analyze_results.py .bench/pipeline-dev-v2.jsonl
```

Every record satisfies
`full_suite_runs + sum(full_suite_runs_skipped) == expected_candidates`. Across
the run: `expected_candidates = 336`, `candidates_submitted = 256`,
`full_suite_runs = 215`, and
`full_suite_runs_skipped = {cancelled_after_winner: 0, rejected_before_full: 72,
not_submitted: 49}`. The old "runs avoided" was therefore **not** cancellation:
skips came from early rejections and unsubmitted control candidates. All 144
repair records resolved (`resolved_rate = 1.0`, bootstrap 95% CI `[1.0, 1.0]`,
`false_winner_rate = 0.0`), and no winner was declared without a full-suite run.

Advisory selection fired on 8 candidates (`advisory_failures = 0`,
`fallbacks = 143`), all on `tier1-13`, the only Tier 1 fixture with two visible
test files; other single-test-file fixtures fall back with
`selection_not_narrower`. Overall median duration was 19.42 seconds, with
`racegreen` at 20.01 seconds versus `single` at 18.49 seconds
(`+1.53` seconds). This is harness overhead only: replay has no model latency,
no provider cost, and demonstrates **no speed gain**. Old and new full-run
counts are not directly comparable because the harness changed between the two
replays; the withdrawn aggregate is not backfilled.

Do not present a replay as a live-model result. `oracle_pass_count` and
`held_out_discrimination_count` are `null` because pipeline records do not
contain validator-only fields. `full_suite_only` and `wait_all_no_cancel` remain
partially overlapping protocol arms. Docker verification was unit-tested but was
not exercised against a live Docker daemon in this benchmark. The development
split is not the held-out test split; do not present these numbers as a
generalization claim.


## Phase 8 benchmark sequence

Run a pilot on the development split before hardening. The development split
contains 18 repair tasks plus six controls, so the harness emits 24 tasks:

```bash
uv run python scripts/benchmark_budget.py --arms 8 --tasks 24 --repeats 1
```

Use the estimate to reserve provider capacity before launching the pilot. The
final run must record the provider, exact model ID, run date, protocol version,
task-list hash, response-recording policy, latency, failures, and cost. Freeze
the code and protocol before the final test-split run; any code change after
the freeze invalidates its results.

The executable harness is `scripts/benchmark.py`. It runs the eight protocol
arms in interleaved task/repeat order and writes one JSONL result per
arm/task/repeat:

```bash
uv run python scripts/benchmark.py --split dev --repeats 1 \
  --output .bench/pilot.jsonl
uv run python scripts/analyze_results.py .bench/pilot.jsonl
```

By default the harness replays the checked-in oracle and control patches. This
checks the benchmark pipeline, not LLM quality. A provider adapter may export
recorded responses as JSONL with `task_id`, `arm`, and `patch` fields, then
replay them with `--responses`. Keep response recordings private when they
contain repository or provider data.

Validator results also record a dependency-free differential mutation check:
the oracle implementation is changed to return a wrong value and the visible
test must kill that mutant. `mutation_status` reports `killed`, `survived`, or
`not-run`; this is a lightweight strength signal, not a substitute for a full
mutation-testing tool.
