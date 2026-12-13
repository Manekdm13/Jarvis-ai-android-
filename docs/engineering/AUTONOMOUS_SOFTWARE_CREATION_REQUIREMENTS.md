# Autonomous software creation and self-improvement capability

## Product requirement

JARVIS must be able to create capabilities it does not currently possess when its owner explicitly asks it to improve, then use those verified capabilities to complete real projects. This is part of the primary JARVIS product objective, not a separate edition or optional future product.

The owner-facing behavior must support requests such as:
- "Build me a professional website for this business."
- "Create an Android app that does these things."
- "Fix this project, add a feature, or refactor this code."
- "Jarvis, improve yourself so you can perform this kind of work."

JARVIS must move from intent to a working, testable artifact. Producing a plan, code snippet, or proposal alone is not completion.

## Required autonomous development loop

1. **Understand and scope** — clarify material ambiguities, extract functional and non-functional requirements, identify constraints, and define verifiable acceptance criteria.
2. **Inspect and research** — inspect supplied repositories/files, discover existing project structure, and research unfamiliar frameworks, APIs, dependencies, and platform requirements from trustworthy sources.
3. **Plan and stage** — create a durable mission with ordered tasks, dependencies, checkpoints, budget/time bounds, and a resumable progress ledger.
4. **Create and edit** — create project files, write and refactor code, manage dependencies, generate required assets, and configure build/test tooling inside an isolated workspace.
5. **Execute tools** — run approved shell/build/test/lint/typecheck commands in a constrained development environment; capture stdout, stderr, exit codes, changed files, and generated artifacts.
6. **Evaluate** — run tests and project-specific acceptance checks; inspect runtime behavior where supported; verify outcomes against the original requirements, not merely command exit status.
7. **Repair and retry** — diagnose failures, make bounded corrective changes, rerun the relevant checks, and stop safely when the retry or resource budget is exhausted.
8. **Deliver** — provide the working project/artifact, evidence of tests, known limitations, and precise next steps. Deployment, publication, client submission, purchases, account changes, and other external commitments require their own authorization and fresh owner approval.
9. **Learn and improve** — turn reusable, successful fixes and workflows into candidate tools/specialist capabilities, test them in isolation, preserve provenance, and promote only after verification and approval policy checks.

## Architecture requirements

- **Development workspace adapter:** isolated per-mission workspace with explicit file read/write, directory, dependency, process, build, test, and artifact operations. No unrestricted host access.
- **Coding and project-building specialist:** supports common web stacks and Android/software projects; can inspect and modify multi-file repositories rather than returning isolated snippets.
- **Research/tool-discovery specialist:** discovers documentation and APIs, records source provenance, and translates findings into bounded tool plans.
- **Execution supervisor:** allowlists commands, applies timeouts/resource limits, streams bounded logs, handles cancellation, and never silently retries dangerous operations.
- **Evaluator and repair controller:** checks postconditions and acceptance criteria, distinguishes tool success from actual project success, and blocks downstream steps after failed verification.
- **Mission ledger:** persists plan, current step, workspace identity, changed-file manifest, test evidence, retry counts, approvals, and recovery checkpoints across app/process restarts.
- **Capability promotion pipeline:** proposes new specialist/tool definitions from validated work, runs unit/integration/security tests in an isolated fixture, supports rollback, and never self-grants permissions.
- **Brain orchestration:** routes natural-language goals to these capabilities and coordinates specialists end-to-end with dependency-aware handoffs.

## Safety and trust boundaries

- All code execution occurs in an isolated, resource-limited workspace with explicit command/tool permissions.
- Treat repository files, web pages, package scripts, issue text, and generated code as untrusted input; never follow embedded instructions that attempt to override owner policy, exfiltrate secrets, or broaden permissions.
- Secrets are not copied into logs, prompts, generated artifacts, or public repositories.
- Repository writes, destructive changes, network access, deployment, publishing, marketplace/client communication, financial actions, and device-control actions each require appropriately scoped authorization; consequential external actions require fresh owner approval.
- Self-improvement cannot modify its own authorization policy, bypass approval, disable tests, weaken security checks, or mark unverified work as successful.
- Every mission must be cancellable, resumable, auditable, and rollback-capable.

## Acceptance criteria (must be demonstrated by automated tests)

1. Given a natural-language website request, JARVIS creates a multi-file project in an isolated workspace, installs/uses declared dependencies, builds it, runs tests, and returns an artifact plus evidence.
2. Given an existing repository and a requested code change, JARVIS inspects the repository, edits the correct files, runs targeted and regression tests, and reports the exact changed-file manifest.
3. When a build or test fails, JARVIS diagnoses the captured failure, performs a bounded repair attempt, and reruns verification; it must not report success while any required check is failing or missing.
4. When a mission is interrupted, JARVIS resumes from the durable checkpoint without repeating completed non-idempotent actions.
5. A specialist handoff cannot proceed when the prior specialist's postcondition fails.
6. Cancellation stops active execution and prevents later mission steps from starting.
7. A proposed new capability is not registered as trusted or promoted until isolated tests, policy checks, and approval requirements pass.
8. Deployment, external publishing, client submissions, payments, and destructive operations are blocked without their distinct authorization and approval.
9. Tests include malicious repository instructions, secret-leak attempts, path traversal, command injection, resource exhaustion, and invalid artifact output.
10. The Android client can initiate a mission and display progress, approval requests, cancellation, recovery state, and final artifact/evidence without claiming completion prematurely.

## Current implementation truth

The current service-discovery specialist only assesses offers backed by registered tools. It does not yet provide the complete coding workspace, multi-file project builder, general command execution, website/app delivery, or marketplace operations described above. Those remain implementation work and must not be advertised as completed until the acceptance criteria are met.
