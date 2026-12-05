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
