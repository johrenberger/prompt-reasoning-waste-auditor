# Prompt Reasoning Waste Auditor v1.1 prototype
Portable skill and local deterministic utilities. Copy the directory into the skill location supported by your host, or instruct the host to read SKILL.md. Host-specific discovery and execution adapters are not implemented or tested. Python 3.10+. Signed patch verification requires cryptography; tests require pytest.
Run `python -m pytest -q tests` from the package root.
Inventory JSON: {"baseline_sha256":"SHA256 of UTF-8 baseline", "instructions":[{"id":"I1","start":0,"end":13,"text":"Think deeply.","status":"TESTABLE","dependencies":[]}]}. Spans are zero-based Unicode character offsets, end exclusive. Inventory completeness and semantic protection require independent review. Edits JSON: [{"id":"I1","replacement":""}]. Patch output must not already exist. Original baseline is retained.
Schedule manifest JSON: {"tasks":["T01"],"models":["A","B"],"variants":["V0","V1"],"reps":2,"seed":42}. Run `python scripts/audit.py schedule manifest.json schedule.json`.
Economics: `python scripts/audit.py economics 100 4 3` (costs per verified success except total audit cost).
Self-benchmark: freeze original auditor and package hashes, select 20 independent audit tasks with hidden required findings and protected constraints, use two pinned models and three repetitions per condition (240 runs for two architectures). Measure all loaded context, tool costs, correctness and latency. Use external harness and unseen-task confirmation. No model benchmark has been run.

Patch approval must be signed by an independent authority using Ed25519 over UTF-8 JSON with sorted keys, compact separators and ensure_ascii=False. Approval contains baseline_sha256, inventory_sha256 (same canonical JSON encoding), and protected_spans (zero-based half-open character offsets). The trusted supervisor provisions AUDITOR_TRUSTED_PUBLIC_KEY as raw 32-byte public key hex; signature.hex contains the signature hex. Never allow the proposing agent to choose the trusted key or modify the verifier. File-based CLI commands require POSIX descriptor-relative opens with no-follow support. The supervisor must provision a private workspace and control its parent directories and mounts. The CLI rejects non-regular and multiply linked files and creates outputs exclusively with owner-only permissions. Process isolation and runtime budget enforcement remain pending. Scheduling is planning only and grants no authority to spend.

Patch results are limited to 8 MiB of UTF-8, and signed approvals may contain
up to 10,000 protected spans. The verifier checks overlapping and nested
protected spans and measures the final output before assembling it.
The scheduler caps the combined JSON representation of task, model and variant
labels across all planned runs at 16 MiB, including escaping and repeated labels.

CI requires complete mutation progress, XML, and results evidence for the
same run. Suspicious mutants count against the score. Timed-out, skipped, or
inconsistent results fail the gate. Each explicit security mutant must
trigger the expected failure in its designated regression test.

<!-- CI timing sample -->
