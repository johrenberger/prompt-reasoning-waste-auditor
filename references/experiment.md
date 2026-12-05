# Shared harness contract
Profiles: exploratory 5×2×2×2=40; expanded 10×2×4×2=160; formal 20×2×4×3=480. Use independent confirmation after adaptive screening. Freeze tasks, models, prompts, evaluator, budget and schedule. Reset workspace and context every run. Randomize paired blocks. Record all attempts and costs; distinguish infrastructure failures from agent failures. External harness must enforce permissions and ceilings.
V0 unchanged; V1 remove generic reasoning cues; V2 remove mandatory alternatives; V3 add bounded execution. Do not combine interventions. Individual attribution requires individual edits.

The harness uses integer cost micros. `harness.plan.preflight` checks the
complete attempt plan against its attempt and spending ceilings.
`harness.ledger.AttemptLedger` binds that plan and budget to a SQLite file in
a supervisor-controlled directory. Reserve an attempt before dispatch. On
restart, reconcile any outstanding reservation against authoritative provider
costs before issuing another attempt. The ledger retains actual costs even
when they exceed a reservation and blocks further reservations in that case.

`harness.offline.run_next_offline` runs explicitly authorized zero-cost
fixtures. The provider and evaluator each get a fresh scratch directory, and
only artifact bytes are passed to the evaluator. These are trusted in-process
callbacks. Real host adapters require supervisor-enforced process isolation.
An exception during provider execution leaves a pending reservation. Once
the provider reports its cost, the receipt is retained even if evaluation fails.
The ledger retains immutable assessment records for evaluated attempts,
provider failures, evaluator failures, and ceiling breaches. A final cost
receipt with no assessment is unresolved evidence, including after a crash
during evaluation. Do not infer success or failure from a missing assessment.

`harness.sandbox.run_next_sandboxed` is the Linux process backend for
zero-cost commands. The supervisor supplies an installed Bubblewrap launcher
and sealed, non-secret root filesystems with `/dev`, `/proc`, `/tmp` and
`/work` mount points. Each command gets a fresh network namespace, a read-only
root, bounded temporary filesystems, and an empty environment. The provider
reads attempt JSON on stdin and emits artifact bytes on stdout. The evaluator
receives a four-byte big-endian metadata length, the supervisor's attempt
JSON, and the artifact bytes. It emits JSON with boolean `verified_success`
and `critical_violation` fields. Commands have a 30-second limit and up to
1 MiB of stdout. The supervisor must independently enforce aggregate CPU,
memory and process limits for resource-intensive workloads. Launcher errors
leave an unresolved reservation for reconciliation.

Run the namespace smoke test on a Linux host with Bubblewrap, permitted user
namespaces and a static C toolchain using
`AUDITOR_RUN_NAMESPACE_SMOKE=1 python -m pytest tests/test_harness_sandbox.py -k real_namespace_smoke`.

For issue #3, `scripts/statistical_evidence.py` joins outcomes to the frozen
schedule by run ID and validates that every variant has an outcome in every
paired task, model and repetition block. Supply an independently verified
success flag, a critical-violation flag and the cost of all attempts for each
scheduled run. `observed_metrics` reports totals and rates for the supplied
arm or model stratum.

`scripts/statistical_acceptance.py` screens a frozen, balanced plan. Each
independent task contributes one paired success difference and one paired
influence value for the cost-per-success contrast. The one-sided Student t
tests use a five-percentage-point noninferiority margin and a zero cost
superiority margin. The larger p-value is the intersection-union p-value.
Holm adjustment covers all frozen candidates, including candidates that fail
other checks. The screen also requires at least 15% observed savings, at most
five points of degradation in each model, and zero critical violations in the
candidate and baseline arms.

Use `screen_experiment(plan, outcomes)` to select candidates for follow-up.
The t approximation can exceed its nominal rejection rate on small samples,
so use `confirm_experiment(discovery_plan, held_out_plan, outcomes,
cost_cap=..., pairing_seed=...)` for confirmatory evidence. Draw the pairing
seed independently before drawing tasks. Freeze the seed, run cost cap,
candidate family and held-out plan before evaluation. The seed randomizes
pairing reproducibly regardless of input row order. The caller must verify
evaluator independence, use stable task IDs, and sample fresh independent
tasks from the same deployment population. Confirmation rejects task IDs seen
during discovery, changed model or repetition designs, and costs above the
frozen cap.

Confirmation uses a fixed mixture of bounded-mean bets. Under the null, each
betting factor has expectation at most one, so the reciprocal of the mixture,
capped at one, gives a finite-sample p-value. For cost superiority, the sign of
`mean(baseline cost) * mean(candidate success) - mean(candidate cost) *
mean(baseline success)` determines which arm has lower cost per verified
success. Products use opposite members of disjoint task pairs, so they estimate
the products of population means while preserving within-task arm pairing.
Confirmation requires an even task count. Both phases require at least 20 tasks
and at least five tasks with a success per arm before inference, and block
degenerate tests and undefined savings. The confirmatory result uses the same
`Comparison` structure. Its `passes_screen` field indicates that the held-out
statistical and operational checks passed. The utility registry owns promotion
and evidence persistence.

Experimental analysis requires NumPy and SciPy. The local audit CLI has no
dependency on either.

Primary metrics: verified success and total cost divided by verified successes, including failures. Record input, cached input, output, reasoning tokens (if exposed), latency and tool calls; avoid double counting. No successes means undefined cost per success. Task is the independent sampling unit. Preserve all paired observations within each task. Provider execution and evidence provenance are handled outside the statistical screen.

### Codex CLI telemetry

`adapters.codex.read_usage` reads recorded `codex exec --json` output for
one fresh invocation and returns normalized token counters. Supply the frozen
model/configuration pin and the effective pin observed by the trusted
supervisor. The JSONL stream carries cumulative thread usage without model or
resume provenance, so the caller must attest that the invocation was fresh.
An all-zero fallback is treated as unavailable telemetry. The adapter returns
counts only, including cache writes when reported.

Reference format and fallback behavior are pinned to the upstream [event
schema](https://github.com/openai/codex/blob/396cf6b0d1c84b426aa6c7b5771d4e111393d12d/codex-rs/exec/src/exec_events.rs)
and [event producer](https://github.com/openai/codex/blob/396cf6b0d1c84b426aa6c7b5771d4e111393d12d/codex-rs/exec/src/event_processor_with_jsonl_output.rs).

### Claude Code and OpenClaw telemetry

`adapters.claude_code.read_usage` reads a recorded single-shot JSON result
from a fresh session. It uses `modelUsage` to account for subagents and
rejects results that report any model other than the frozen model. The
supervisor still verifies the effective configuration and session freshness.
Claude Code reports input, cache reads, and cache writes separately. Thinking
tokens are part of the output total when reported. [Claude Code cost tracking](https://code.claude.com/docs/en/agent-sdk/cost-tracking)

`adapters.openclaw.read_usage` reads the OpenClaw `agent exec` process JSON
envelope. Pin the exact `provider/model` and have the supervisor disable
fallbacks. The result model alone cannot verify which model served all
requests. Unavailable input buckets remain unknown because the aggregate
cannot be reconstructed from only part of the usage. [Pinned OpenClaw result contract](https://github.com/openclaw/openclaw/blob/bbd547f54bfc10efb913b662f6d37e05bba0db19/src/commands/agent-exec-result.ts)

### Supervised host dispatch

`adapters.supervised.HostPlan` freezes one invocation per scheduled run.
Its digest binds the host, executable SHA-256, argument vector, model and
configuration, and prompt digest. Create the ledger with
`manifest_sha256=plan.sha256` on the trusted supervisor side.
`run_next_host` checks plan coverage and the ledger binding before reserving
the next attempt. It sends the trusted supervisor the pinned executable,
argument vector, prompt on stdin, model pin, and attempt cost ceiling. The
supervisor verifies the executable before launch and must enforce isolation, run and
spending ceilings, fresh sessions, pinned effective settings, and output
limits before returning a terminal capture. The host flags alone do not
establish those controls. The ledger records actual cost before parsing
telemetry, including failed invocations and ceiling breaches. Missing cost
receipts block subsequent dispatch until reconciled. Configure a real
supervisor and obtain a run and spending authorization before live use.

For offline fixtures, use `adapters.offline_supervisor.OfflineSupervisor`
with a sealed, credential-free runtime root and the fixture's effective
model pin. It accepts zero-cost attempts, verifies the executable digest,
and runs the pinned command in Bubblewrap without network access. The Linux
namespace CI job exercises all three host formats through this supervisor
using static fixture executables.

### Registry promotion

The utility registry stores provenance references as versioned records.
An independent reviewer signs `registry.promotion.approval_payload` after
verifying the frozen candidate, statistical evidence, and held-out results.
The supervisor provisions a review public key dedicated to the registry and current baseline,
inventory, and policy digests from its trusted configuration. Promotion binds
the signature to the evidence digest and the previous instruction generation.
The registry verifies the signature and context before changing the active
decision, and concurrent decisions for the same generation have one winner.
Active reads recheck the signature and current context. Stale evidence stays
in history and is unavailable for activation under a changed context.
Supply the current `registry.policy.Policy`, exact model ID, and task tags
when reading active evidence. The policy digest must match the trusted
context. The model must appear in its allowlist, and the task must have
every required tag.

Rollback appends a fresh signed generation for a previously approved
decision under the current context. Sign the evidence digest, current
generation, and target generation with `approval_payload(..., rollback_to=...)`.
The rollback and promotion signing formats use separate domains. History
remains intact, and a concurrent generation change rejects the request.
To return to baseline, sign `deactivation_payload` for the instruction and
current generation. Deactivation preserves the prior decisions and evidence
for audit and leaves the instruction with no active candidate.

### Self-benchmark plan

`scripts.benchmark.Benchmark` freezes the original and modular package
digests, two model/configuration pins, two task cohorts, the independent
evaluator, and the schedule and pairing seeds. Each cohort has 20 tasks,
two models, three repeats, and two architectures, yielding 240 runs for
discovery and a separately planned 240-run held-out confirmation. The
held-out cohort uses the statistical engine's minimum sample size. Freeze
and review task content independently and draw the pairing seed before
sampling held-out tasks. The planner checks task IDs and digests for overlap.

Schedule identifiers bind the complete frozen design and cohort. Planning
creates no provider calls or spending authorization. Approve the cohorts
and their budgets separately before executing either schedule.

`scripts.benchmark_report.report_json` joins measurements for both cohorts
to the frozen run IDs and rejects missing, duplicate, or out-of-cohort rows.
Record all attempts in each run's model and tool costs, elapsed time, and
tool calls. Token fields contain inclusive totals and optional breakdowns.
An unavailable token field leaves that aggregate unavailable.

The report hashes the frozen design and canonical measurements, records
the exploratory and held-out results separately, and includes per-model
and per-architecture totals. The frozen held-out run cost cap is used in
the confirmatory test. A validated savings figure requires both phases to
pass and a signature from the trusted independent reviewer over the exact
design and measurements. Reviewers sign `report_approval_payload` after
verifying the run receipts, evaluator and evidence provenance. Synthetic
reports always leave validated savings empty.
The supervisor provisions the independent reviewer key separately from the
measurement bundle. Published observed reports retain the signature and key
fingerprint. Keep the exact design and canonical measurements with any
published claim so readers can recompute its digest and check the signature
using their independently provisioned key.

The held-out cost cap defines an analysis bound. Live dispatch requires
separate approved attempt and monetary ceilings and an enforcing supervisor.

#### File-based benchmark workflow

Run `python -m scripts.benchmark_cli` from the repository root. Paths must
resolve inside the supervisor's `AUDITOR_WORKSPACE`. Use absolute paths
when running from outside that workspace.

1. Write a JSON specification with `discovery`, `confirmation`, and `models`
   arrays, plus `monolithic`, `hybrid`, and `evaluator` entries. Each artifact
   entry has a `label` and a `path`. Supply `seed`, `pairing_seed`, and
   `confirmation_cost_cap_micros` as integers. Task files should contain the
   actual frozen task content. Model files should identify the effective model
   and non-secret configuration. Keep hidden evaluator material in the
   supervisor workspace.
2. Run `python -m scripts.benchmark_cli freeze specification.json frozen.json`.
   This hashes the artifact bytes and emits the design digest and both schedules
   in one document. Keep the specification and its original files so someone
   else can reproduce the freeze. The freeze does not execute the schedule.
3. Place each phase's 240 measurement records in its own JSON array. Use the
   fields of `scripts.benchmark_report.Measurement`. Generate a synthetic
   report with `python -m scripts.benchmark_cli report frozen.json discovery.json
   confirmation.json report.json --synthetic`. For observed evidence, use
   `--signature signature.hex` and supply the independently provisioned public
   key as hex in `AUDITOR_BENCHMARK_REVIEW_KEY`. The raw key and signature files
   stay under supervisor control.

The CLI requires new output files and verifies both frozen schedules before
reporting. Complete the approved live experiment and independent evidence review
before publishing any savings claims.

### Signed live host smoke batch

`adapters.smoke.SmokeBatch` covers exactly one run each for Codex, Claude
Code, and OpenClaw, with no scheduled retries. Set the per-attempt and total
cost ceilings in micros. An operator reviews the frozen host plan and signs
`batch.approval_payload()`. The signature binds the plan, canonical ledger
path, configured supervisor digest, and ceilings. Supply the trusted public
key and effective supervisor digest independently of the signed request.

`run_next_smoke` verifies the grant before opening the ledger. Use the same
supervisor-controlled ledger for the full batch and retain it across restarts.
The supervisor must enforce network and process isolation, bind credentials
to the approved gateway, and enforce hard limits before provider requests.
A signed batch does not configure a gateway. Keep unresolved receipts for
reconciliation before continuing the batch.

#### Reconcile attempts before signing observed results

For each cohort, export the approved `budget`, ordered `attempts`, and
final `receipts` from the supervisor. The bundle is a JSON object with those
three fields. Use the fields of `harness.plan.Budget`, `harness.plan.Attempt`,
and `harness.ledger.Receipt`. Each receipt includes its nested attempt and
integer `cost_micros`.

Run `python -m scripts.benchmark_cli reconcile frozen.json discovery
discovery.json attempt-bundle.json reconciliation.json`. Use the
`confirmation` phase for the held-out bundle. Every planned attempt,
including each retry and unsuccessful attempt, needs a final receipt.
A missing receipt, a ceiling breach, or a mismatch between the sum of
receipts and the measured model plus tool cost blocks reconciliation.

The reconciliation digest binds the frozen phase, approved budget and
attempt order, receipts, and measurements. Retain the source bundle with
the summary for independent review. The reviewer still establishes source
provenance and verifies the split between model and tool costs before
attesting the report.

#### Bind reconciliations to an observed report

To report validated savings, reconcile both cohorts and sign
`report_approval_payload` with a `Reconciliations` value containing the
discovery and confirmation digests. Supply `--discovery-bundle` and
`--confirmation-bundle` together on the report command. The CLI recomputes
both digests from the supplied bundles and measurements before verifying
the signature. It rejects a signature made over another bundle.

Version 2 reports include both digests when available. An older signature
over only the design and measurements still supports a descriptive report.
Validated savings require the receipt-bound signature and passing results
from both phases. Keep both input bundles with the published report for
independent verification.
