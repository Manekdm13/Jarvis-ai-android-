# JARVIS Autonomous Income Operator — Acceptance Gates

## User outcome

JARVIS should independently discover suitable work, evaluate whether it is genuine and available to a Pakistan-based applicant, prepare accurate applications, perform accepted digital work, quality-check and deliver it, track earnings, and observe the marketplace's payout to the user's verified account. It must also be able to improve itself by identifying missing capabilities, implementing changes in an isolated qualified environment, testing them, and retaining only verified improvements.

This is an acceptance target, not a claim that the current build can do it.

## Current state

The income branch has public multi-channel discovery and same-provider official-source reading. The Worker also contains a limited PeoplePerHour v3 adapter for project search/detail reads, proposal preparation/submission, WorkStream reads, CSV attachment delivery, invoice creation/read-back and platform balance/earnings reads. PeoplePerHour's official manual (last updated 18 December 2026) now documents its public member-scoped v3 REST API, an official local-stdio MCP server with 12 read-only tools, and a CLI. The MCP toolset is read-only and cannot submit proposals or withdrawals; it is not a hosted Worker integration. A live PPH member API key is a powerful bearer credential that can act as the member, including making payments, so it must remain in a secret manager and never enter prompts, logs or client-visible output. The current JARVIS adapter uses the REST API and remains unqualified until live credentials, least-privilege operational controls, owner identity and real postconditions are independently attested. The official v3 OpenAPI specification documents marketplace, proposals, WorkStreams, invoices, balances and buyer-side payments, but exposes no freelancer withdrawal or payout-destination operation. The app does not currently have a provider-supported payout/withdrawal adapter, verified payout-destination flow, Fiverr official API adapter, or Android app-install action. Invoice totals and platform balances are not evidence of cleared or received funds. Official sources: [PPH Manual](https://www.peopleperhour.com/static/manual), [v3 API reference](https://www.peopleperhour.com/v3/docs), [v3 OpenAPI specification](https://www.peopleperhour.com/v3/openapi.json).

The income assessment bridge now has a separate preparation action, `income.operator.improvement.prepare`, which accepts full listing details (not search snippets), identifies a bounded repository-level software gap, and returns an exact capability-snapshot-bound approval command. The consequential `income.operator.improvement.create` action requires the existing hardware-backed Android owner approval; it persists one canonical D1 mission and Cloudflare Workflow, returns the exact allowed paths and resource limits, and the Android app mirrors that confirmed mission into its encrypted local ledger. This is mission preparation/persistence only: it does not run code, dispatch a host task, contact a client, submit an application, or initiate a payout. The canonical Workflow remains at its approval/host checkpoint. The remaining missing connection is the production host attempt lifecycle: a persistent independently qualified host, pinned owner/receipt/observer authorities, immutable per-attempt snapshot creation and D1 read-back, a fresh owner-signed per-attempt approval, dispatch, host receipt verification, and verified result synchronization. Until that bridge and hardware-backed host are independently qualified, the three-engine mission cannot execute automatically and must report blocked rather than fall back to Termux, GitHub runners, or the Worker runtime.

The Android manifest declares `REQUEST_INSTALL_PACKAGES`, but a permission declaration is not an installer implementation. Android still requires the user to allow installs from the particular source and the system package-installer confirmation.

## Required capabilities

1. **Discovery:** Search global and local opportunities without treating Pakistan as a search boundary; filter eligibility and payouts for Pakistan. Assess work against JARVIS's own verified tools and ability to improve, not the owner's academic CV. Use the owner's authorized profile as the account identity where platform rules permit.
2. **Source verification:** Fetch official provider pages, inspect current content and record evidence for residency, age, fees, payout methods, terms, closing dates and listing state. The current reader extracts public-page evidence but marks it unverified; independent validation of current eligibility and payout details is still required. A search snippet, same-domain URL or extracted excerpt is not proof.
3. **Marketplace integration and service listings:** Use official OAuth/API/MCP scopes only. Create and publish JARVIS capability-backed service offers under the owner's profile only on platforms that permit this model. No password collection, scraping, rate-limit evasion or unauthorized browser automation. Use Faizan's owner-controlled profile for account identity where allowed; do not invent human credentials or conceal AI assistance where disclosure is required. Keep the owner in control of platform authorizations and review requirements.
4. **Contract gate:** Do not begin billable work until the exact contract is active and scope, budget, acceptance criteria and deadline are captured. Never accept a contract, change a rate or agree to scope outside the user's delegated policy.
5. **Work execution:** Run code and files in the dedicated, independently attested Firecracker environment. No Termux, ordinary-host or GitHub-runner fallback for untrusted source-code execution. Every attempt needs provenance, resource limits and a verifiable result receipt.
6. **Artifact production and QA:** Create real deliverables (for example, spreadsheets, research briefs and code), run relevant checks, compare against client acceptance criteria, repair failures, and retain source references.
7. **Delivery:** Submit only through the authorized platform integration, after the required review/approval. Persist the platform's delivery receipt and timestamp; never infer delivery from a generated file.
8. **Earnings and payout evidence:** Read provider invoice and platform-balance data where the API permits. This is not proof of cleared funds, a successful withdrawal, or receipt in the owner's bank or Payoneer account. The official PPH manual directs freelancers to Payments > Withdraw Funds / Actions > View Earnings, describes 3/7/14-calendar-day clearing periods and states requests are normally processed within two working days. The published v3 OpenAPI document has no freelancer withdrawal or payout-destination route; its `/payments` and `/bank-transfers` operations concern buyer-side checkout or registering a transfer already made, not freelancer withdrawals. Withdrawal setup and initiation therefore remain owner-controlled in PPH's interface; do not repurpose buyer payment endpoints as a payout adapter. The owner must verify the exact same-name bank/PayPal/Payoneer destination offered by PPH and country-specific settlement terms.
9. **Payout adapter and destination:** Require two distinct production qualifications: a provider-supported adapter that reads withdrawal options, submits only a fresh owner-biometrically-approved withdrawal, and reconciles provider settlement; and separate owner/destination verification. Invoice totals or a marketplace balance must never be reported as cleared/withdrawable/received money. These tools do not exist yet, so the end-to-end income workflow remains not ready. Never ask for bank credentials in chat or initiate third-party transfers.
10. **App installation:** Discover official app sources, verify package identity/signature and permissions, then hand off to Android's package installer. Preserve Android's per-source unknown-app permission and install confirmation. No silent sideloading or accessibility-based bypass.
11. **Self-improvement:** Evaluator identifies a measured gap; capability growth proposes a bounded change; execution applies it only in a qualified isolated host; tests and independent checks prove it; the three-engine receipt records before/after capability and rollback path.

## Required end-to-end proof

A production acceptance run must use a real, user-authorized platform integration and a real low-risk paid contract (not mocked data). It must demonstrate:

- opportunity search and official-source verification;
- truthful profile/proposal preparation and any platform-required owner review;
- a live active contract before work starts;
- work executed in the qualified host with traceable tool provenance;
- artifact QA against the contract's acceptance criteria;
- successful delivery and a provider-issued receipt;
- earnings and payout status observed from the provider;
- payout reaching the user's verified provider-managed account, without exposing bank credentials to JARVIS or ChatGPT;
- a separate self-improvement cycle that adds and verifies a missing capability without weakening the safety gates.

Mock tests are useful for policy and failure-path coverage but are not production proof. CI passing is not proof of an authenticated marketplace, a persistent host, successful client delivery or a bank payout.

## Delegation and approval model

The owner may establish a standing delegation policy for bounded task categories, spending/earning thresholds, maximum concurrent contracts, approved apps, deadlines and stop conditions. Platform-specific terms still apply. For Upwork, use its official API/MCP authorization rather than scraping or UI automation; AI-generated proposals and messages must receive the review/approval required by the platform's current terms. Contract acceptance and material scope changes require explicit authorization unless the provider and a later owner-approved policy expressly permit otherwise.

## Current readiness tool

`income.operator.readiness` reports registered tool wiring separately from independent qualification evidence. The production Worker supplies no qualification evidence today, so it must report the workflow as not ready. Unit tests may inject synthetic evidence to test the readiness logic; such tests must never be presented as live qualification.
