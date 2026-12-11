# JARVIS 3.0 — 21-section system map

The Android app exposes all 21 sections in the **21 Sections** hub. Each section can be opened, presents section-specific starter actions, and routes the shared conversation through a server-owned specialist instruction. The app does not create 21 independent agents or imply that every external data provider is connected.

## Shared system contract

Every section uses the same central conversation, provider gateway, opt-in profile memory, conversation history, and tool boundary. Sections must not create shadow stores of secrets or bypass Android permission prompts. Actions that send, publish, delete, purchase, modify security settings, or disclose personal data require fresh explicit confirmation immediately before execution.

Two implementation states are used:

- **FOUNDATION** — a native app capability or connected app workflow exists (for example voice, encrypted memory, file selection, or phone-action approval). This does not mean every planned enhancement is complete.
- **AI_WORKSPACE** — the section has its own server-owned specialist instruction, starter actions, and routed conversation context through the shared AI gateway. This is a working AI workspace, not a claim that a dedicated external API, live data feed, or autonomous tool has been integrated.

There are **7 foundation sections and 14 AI specialist workspaces**. The 14 workspaces are not blank placeholders: their specialist prompts and request routing are implemented and covered by the Worker contract tests. Domain-specific live integrations remain separate work.

## The 21 sections

| # | Section | Responsibility | Current state |
|---:|---|---|---|
| 1 | Command Centre | Status, overview, quick actions and activity | FOUNDATION |
| 2 | AI Brain | Reasoning and provider orchestration | FOUNDATION |
| 3 | Voice Assistant | Speech input and spoken replies; wake-word controls remain future work | FOUNDATION |
| 4 | Personal Memory | Encrypted conversation history and opt-in profile | FOUNDATION |
| 5 | Autonomous Agent | Multi-step planning, encrypted task ledger and approval checkpoints | AI_WORKSPACE |
| 6 | Phone Control | Permission-gated Android actions and per-action approval | FOUNDATION |
| 7 | Communication | Drafting and assisted communication; sending still needs confirmation | AI_WORKSPACE |
| 8 | Research Lab | Read-only web research and evidence-focused responses | FOUNDATION |
| 9 | Knowledge Centre | Interdisciplinary explanations and learning support | AI_WORKSPACE |
| 10 | Finance & Markets | Financial education and analysis; live market feeds are not yet integrated | AI_WORKSPACE |
| 11 | Health & Medicine | Evidence-based health information with clinical boundaries | AI_WORKSPACE |
| 12 | Fitness & Nutrition | Training, recovery and nutrition planning | AI_WORKSPACE |
| 13 | Food Science | Food safety, quality, processing, formulation and shelf-life support | AI_WORKSPACE |
| 14 | Education | Tutoring, study plans and explanations | AI_WORKSPACE |
| 15 | Scholarship Manager | Eligibility-aware scholarship research and application planning | AI_WORKSPACE |
| 16 | Files & Gallery | User-selected files, gallery access and document workflows | FOUNDATION |
| 17 | Productivity | Task planning, schedules and reminders; external calendar sync is not yet integrated | AI_WORKSPACE |
| 18 | Security Centre | Privacy, permission visibility and defensive security guidance | AI_WORKSPACE |
| 19 | Developer Studio | Code, repository inspection, debugging and test planning | AI_WORKSPACE |
| 20 | Internet & Tools | Tool selection and connected-service guidance; only configured tools can execute | AI_WORKSPACE |
| 21 | Self-Improvement | Durable autonomous engineering loop: inspect, plan, implement, test, repair, checkpoint, and continuously improve within bounded authority | AI_WORKSPACE |

## Self-improvement authority

The standing engineering objective and permission boundaries are defined in [`JARVIS_AUTONOMOUS_ENGINEERING_CHARTER.md`](JARVIS_AUTONOMOUS_ENGINEERING_CHARTER.md). Safe repository work, builds, tests, CI diagnosis, and bounded repairs should run autonomously after mission activation; merge, deployment, production changes, private-data access, external submissions, and releases remain separately gated. This is a target contract, not evidence that the full autonomous loop is already wired.

## Browser and provider integration status

- The Worker source supports Cloudflare Browser Run as the preferred read-only browser route when the `BROWSER` binding is deployed.
- TinyFish is an optional legacy fallback. It requires the `TINYFISH_API_KEY` Worker secret; it is not required when Browser Run is configured.
- The Worker health endpoint reports whether each browser route is configured without exposing secret values.
- Browser tasks are read-only. Sending, submitting, publishing, purchasing, deleting, signing in, or modifying website data remains blocked until an action-specific approval broker exists.
- Finance, health, fitness, food science, education and scholarship workspaces use specialist AI instructions; they do not claim a live domain-specific database or professional service integration unless one is explicitly configured.

## Acceptance criteria

- All 21 sections are visible and individually openable.
- Every section has a unique ID, at least three starter actions, and a distinct specialist instruction.
- Opening a section preserves the shared conversation and sends its specialist ID to the authenticated Worker.
- The Worker accepts only the 21 server-owned specialist IDs and rejects unknown IDs.
- The UI distinguishes native foundations from AI specialist workspaces.
- Browser health reports Cloudflare Browser Run separately from TinyFish configuration.
- Sensitive phone and website actions continue to require explicit, action-specific approval.
- CI builds the app, runs Worker tests/type-check, and runs the Android emulator suite.
- A successful CI run does not replace live Worker verification or physical-device validation on the owner's Redmi Note 13 4G.
