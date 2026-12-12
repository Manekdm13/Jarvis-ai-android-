# JARVIS 21-Specialist Implementation Contract

## Product rule

The 21 sections are one conversational JARVIS system, not 21 disconnected button screens. The orchestrator selects specialist workflows from the user's intent; users can also explicitly name a specialist. Every specialist must have real domain behavior, relevant tools/data integrations where needed, persistent task state where appropriate, automated evaluations, and device-level acceptance where it touches Android.

A section title, starter prompt, or system instruction is not a completed implementation. Do not mark a specialist complete until its acceptance checks pass. Missing provider credentials or external account connections must be shown as a precise dependency, never simulated.

## Canonical specialist IDs

The IDs and names below match `JarvisSections.kt` and the Worker gateway's specialist allowlist.

| ID | Specialist | Minimum functional implementation and acceptance |
|---|---|---|
| `command` | Command Centre | Aggregate live app, gateway, task, permission, and specialist health; distinguish current, stale, unavailable, and failed status; never invent background activity. |
| `brain` | AI Brain | Intent classification, multi-domain decomposition, risk/freshness assessment, provider selection/fallback, structured plans, and response synthesis. Regression tests must cover ambiguous, mixed-domain, and tool-required requests. |
| `voice` | Voice Assistant | Streaming speech turns, Urdu and English recognition, interruption/barge-in, TTS voice selection, robust lifecycle recovery, and privacy-visible wake-word controls. Wake word is not complete until Redmi Note 13 4G battery and false-wake tests pass. |
| `memory` | Personal Memory | Encrypted searchable conversation history, explicit opt-in profile memory, provenance, correction/export/deletion flows, retention controls, and tests proving secrets/sensitive data are not silently retained. |
| `agent` | Autonomous Agent | Durable multi-step plans, dependency scheduling, tool selection, checkpoints, cancellation, process-death/reboot recovery, bounded retries, and approval gates. Verify end-to-end recovery after force-stop and reboot. |
| `phone` | Phone Control | Permission-aware Android tool registry for text entry, navigation, scrolling, app intents, and supported multi-step UI workflows; per-action risk classification and fresh approval for consequential actions. Test on Redmi Note 13 4G. |
| `communication` | Communication | Draft, review, and (only after explicit confirmation) send workflows for supported messaging/email apps; recipient/channel verification, preview, delivery result, and no duplicate sends after retry. |
| `research` | Research Lab | Current web and scientific-paper retrieval, source ranking, citation metadata, dates, extraction, contradiction handling, and source-grounded synthesis. Test fabricated-citation resistance. |
| `knowledge` | Knowledge Centre | Structured knowledge retrieval and explanation across disciplines, source/provenance tracking, concept links, and calibrated uncertainty. Test grounded answers against known reference sets. |
| `finance` | Finance & Markets | Configured market/FX data integrations with timestamps, currency, market, delay indicators, historical series, company fundamentals, transparent calculations, and financial-risk boundaries. No invented live data. |
| `health` | Health & Medicine | Evidence retrieval from reputable medical references, health-record/file understanding only when supplied, uncertainty and emergency escalation, privacy protections, and non-diagnostic clinical boundaries. |
| `fitness` | Fitness & Nutrition | Constraint-aware training, recovery, and nutrition plans; progress tracking only with consent; safety screening; measurable plans and evaluation tests. |
| `food` | Food Science | Food formulation/processing calculations, HACCP hazard and CCP reasoning, quality analysis, shelf-life study design, standards/source retrieval, and explicit assumptions. Test domain calculations and safety boundaries. |
| `education` | Education | Curriculum/skill mapping, adaptive tutoring, quizzes, spaced review, progress tracking, and learning-outcome evaluations. |
| `scholarships` | Scholarship Manager | Official-source discovery, nationality/degree/field/date eligibility filtering, funding coverage, deadline tracking, document checklists, and application drafting. Test exclusion of ineligible awards. |
| `library` | Files & Gallery | Permission-scoped gallery/file discovery, document parsing and OCR where supported, citations to file/page/region, safe exports, and explicit selection before accessing user content. |
| `productivity` | Productivity | Durable tasks, reminders, calendar scheduling, recurrence/time-zone handling, notifications, and conflict detection. Never report a reminder as scheduled without provider confirmation. |
| `security` | Security Centre | Permission inventory, privacy/security diagnostics, secure-storage checks, audit history, threat explanations, and defensive-only remediation. Test least privilege and secret redaction. |
| `developer` | Developer Studio | Repository indexing, architecture/dependency understanding, issue decomposition, code edits in isolated worktrees, test/build execution, repair loops, diff review, and verified evidence. |
| `tools` | Internet & Tools | Typed tool registry, schema validation, authorization scopes, timeouts, rate limits, provenance, retries/idempotency, connector health, and accurate unavailable-tool handling. |
| `improvement` | Self-Improvement | Repository intelligence, measurable evaluation, multi-task engineering plans, isolated implementation, dynamic validation, bounded repair, durable resume, regression protection, and transparent human review. |

## Delivery sequence

### Stage A — shared core
1. Brain: intent/risk/freshness router and typed specialist selection.
2. Memory: encrypted context, provenance, user controls, and safe retrieval.
3. Command Centre: truthful system/task/provider health.
4. Voice: reliable streaming turn lifecycle and multilingual speech.

### Stage B — autonomy and Android execution
5. Agent: durable dependency-aware plan execution and recovery.
6. Tools: typed, permission-scoped tool registry used by every specialist.
7. Phone Control: Android action adapters with explicit approval.
8. Communication: draft/preview/confirm/send with idempotency.
9. Productivity: persistent reminders/tasks/calendar.
10. Files & Gallery: permission-scoped document pipeline.

### Stage C — evidence and knowledge
11. Research Lab: web/scientific retrieval and citations.
12. Knowledge Centre: grounded cross-domain retrieval and explanations.
13. Security Centre: privacy and defensive diagnostics.

### Stage D — personal and technical specialists
14. Finance & Markets.
15. Health & Medicine.
16. Fitness & Nutrition.
17. Food Science.
18. Education.
19. Scholarship Manager.
20. Developer Studio.

### Stage E — autonomous improvement
21. Self-Improvement: operate the engineering loop across all earlier systems and continuously close verified gaps.

The sequence is dependency-aware, not a promise that all work is complete in one release. A specialist can be developed in parallel only when its shared dependencies and safety contracts are ready.

## Completion gate for every specialist

- Real implementation exists in the Android/Worker/service layer as appropriate; prompt text alone does not count.
- At least one real end-to-end workflow succeeds with the configured integration.
- Domain-specific unit and integration tests pass, including failure and unavailable-provider paths.
- Safety, privacy, authorization, and approval tests pass.
- The specialist is reachable through normal conversational routing without requiring a dedicated feature button.
- Its capability and dependency status are truthful in Command Centre.
- Relevant emulator tests pass; physical-device checks pass for Android/voice/action behavior on Redmi Note 13 4G.
- Evidence is attached to the task/PR and tied to the exact tested commit.

## Current implementation truth

The repository already contains the 21 section IDs, starter actions, and domain instruction strings. Those are routing/context scaffolding, not proof that all 21 specialists are operational. The next work must connect real workflows and tools, then prove each one against the gates above. Offline AI, wake-word, unrestricted phone control, and live domain providers must remain marked unavailable until their own implementations and tests exist.
