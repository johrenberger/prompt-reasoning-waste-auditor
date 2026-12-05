# Pre-merge architecture and security review
Scope: static review of audit.py, tests, SKILL.md and experiment reference at 9c7d64227b2783a61e4a8462efc84403800a1df4. Same assistant as author; independent reviewer and runtime verification still required.
## Findings
- High: protection is self-declared in inventory; malicious or mistaken inventory can label mandatory text TESTABLE. Require independently approved immutable inventory and protected-span manifest before empirical execution. Current patch utility is mechanical only.
- High: schedule accepts unbounded dimensions/repetitions and materializes Cartesian products. Enforce typed manifests, run ceilings and budget before allocation.
- Medium: malformed JSON types can produce uncaught exceptions; validate schema and reject booleans as integers, non-string IDs and dependencies.
- Medium: recursive graph traversal can exhaust stack; bound inventory size or use iterative traversal.
- Medium: output paths are caller-controlled; constrain to authorized workspace at integration boundary; use exclusive creation and context managers.
- Medium: current tests do not cover CLI, malformed inputs, cycles or overlapping spans. Expand tests and enforce per-file line coverage.
- Medium: run IDs lack experiment identity, so separate experiments may collide. Namespace by immutable manifest hash.
- Medium: no independent evaluator or statistical implementation yet; block empirical promotion.
- Low: workflow action tags are mutable; pin reviewed action commit SHAs before production use.
## Verdict
Prototype only. Do not authorize paid experiments or production promotion until high findings are addressed and independent review/CI pass. No credentials or external calls are present in reviewed Python code.

## Follow-up review of PR #1

An independent Codex reviewer inspected head `b7a4b36` for issue #8 and
verified the Python 3.10 and 3.12 PR checks. Both reported 100% line and branch
coverage for `scripts/audit.py` and passed the explicit security mutation gate.
The general mutation scores were 315/337 and 312/337, respectively. Both
workflow actions were pinned to commit SHAs.

The reviewer identified schedule-size amplification through repeated labels,
coverage discovery limited to `scripts/`, and overflow in the break-even ratio
for extreme finite costs. The follow-up caps serialized label bytes before run
allocation, checks tracked production Python across the repository, and handles
overflow and underflow using an exact ratio. Tests and CI utilities live in `tests/` and
`tools/`. The feature-branch push checks verify the actual candidate SHA and
the PR checks verify its merge with the base branch.

## Manifest validation follow-up

The local audit and benchmark CLIs interpret JSON objects with unique field
names and reject non-JSON numeric constants and excessive nesting. The audit
schedule entry point checks the required and optional manifest fields before
constructing a schedule. The existing signed protection, file and allocation
limits still apply.

## Final disposition for PR #1

Independent review at `5840ac74f09066385c82abeb61b7bbc334b46448` found
no remaining code blockers. That revision resolved the file coverage
discovery, repeated schedule label allocation, and break-even overflow
and underflow findings. The signed approval binds the baseline and
inventory, and protected spans are checked independently of inventory
labels. Typed inputs, iterative dependency checks, bounded schedule size,
workspace-constrained file opens, and experiment-specific run IDs were
included at the same revision. The subsequent manifest parser hardening
landed in [PR #19](https://github.com/johrenberger/prompt-reasoning-waste-auditor/pull/19).

Both Python 3.10 and 3.12 passed 84 tests at the exact reviewed feature
commit. Each run reached 100% line and branch coverage for
`scripts/audit.py`, killed all 13 designated security mutants, and scored
326/356 (91.57%) on the general mutation gate. The separate pull request
workflow also passed on both versions before the merge. [Exact-head CI](https://github.com/johrenberger/prompt-reasoning-waste-auditor/actions/runs/46810419063)
· [PR CI](https://github.com/johrenberger/prompt-reasoning-waste-auditor/actions/runs/46810426379)

The reviewed workflow pinned `actions/checkout` to
`11d5960a326750d5838078e36cf38b85af677262` and
`actions/setup-python` to `a26af69be951a213d495a4c3e4e4022e16d87065`.
The maintainer merged the reviewed prototype after independent review and
CI. Live host validation and the live self-benchmark remain tracked in
issues #5 and #7. This disposition establishes the prototype's review
outcome and recorded CI evidence. [Merged PR #1](https://github.com/johrenberger/prompt-reasoning-waste-auditor/pull/1)
