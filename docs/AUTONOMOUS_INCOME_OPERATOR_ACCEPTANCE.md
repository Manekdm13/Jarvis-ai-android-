# JARVIS Autonomous Income Operator — Acceptance Gates

## User outcome

JARVIS should independently discover suitable work, evaluate whether it is genuine and available to a Pakistan-based applicant, prepare accurate applications, perform accepted digital work, quality-check and deliver it, track earnings, and observe the marketplace's payout to the user's verified account. It must also be able to improve itself by identifying missing capabilities, implementing changes in an isolated qualified environment, testing them, and retaining only verified improvements.

This is an acceptance target, not a claim that the current build can do it.

## Current state

The income branch has public multi-channel discovery and same-provider official-source reading. The Worker also contains a limited PeoplePerHour v3 adapter for project search/detail reads, proposal preparation/submission, WorkStream reads, CSV attachment delivery, invoice creation/read-back and platform balance/earnings reads. These tools remain unqualified until live credentials, allowed scopes, owner identity and real postconditions are independently attested. The app does not currently have a provider-supported payout/withdrawal adapter, verified payout-destination flow, Fiverr official API adapter, or Android app-install action. Invoice totals and platform balances are not evidence of cleared or received funds.

The Android manifest declares `REQUEST_INSTALL_PACKAGES`, but a permission declaration is not an installer implementation. Android still requires the user to allow installs from the particular source and the system package-installer confirmation.

## Required capabilities

1. **Discovery:** Search global and local opportunities without treating Pakistan as a search boundary; filter eligibility and payouts for Pakistan. Assess work against JARVIS's own verified tools and ability to improve, not the owner's academic CV. Use the owner's authorized profile as the account identity where platform rules permit.
2. **Source verification:** Fetch official provider pages, inspect current content and record evidence for residency, age, fees, payout methods, terms, closing dates and listing state. The current reader extracts public-page evidence but marks it unverified; independent validation of current eligibility and payout details is still required. A search snippet, same-domain URL or extracted excerpt is not proof.
3. **Marketplace integration and service listings:** Use official OAuth/API/MCP scopes only. Create and publish JARVIS capability-backed service offers under the owner's profile only on platforms that permit this model. No password collection, scraping, rate-limit evasion or unauthorized browser automation. Use Faizan's owner-controlled profile for account identity where allowed; do not invent human credentials or conceal AI assistance where disclosure is required. Keep the owner in control of platform authorizations and review requirements.
4. **Contract gate:** Do not begin billable work until the exact contract is active and scope, budget, acceptance criteria and deadline are captured. Never accept a contract, change a rate or agree to scope outside the user's delegated policy.
5. **Work execution:** Run code and files in the dedicated, independently attested Firecracker environment. No Termux, ordinary-host or GitHub-runner fallback for untrusted source-code execution. Every attempt needs provenance, resource limits and a verifiable result receipt.
6. **Artifact production and QA:** Create real deliverables (for example, spreadsheets, research briefs and code), run relevant checks, compare against client acceptance criteria, repair failures, and retain source references.
7. **Delivery:** Submit only through the authorized platform integration, after the required review/approval. Persist the platform's delivery receipt and timestamp; never infer delivery from a generated file.
8. **Earnings and payout evidence:** Read invoice and balance information only where the live provider API actually supports it. Keep invoice totals, approved earnings, cleared funds, pending withdrawal, provider-approved withdrawal and destination receipt as distinct states. PPH's current public v3 OpenAPI does not define a freelancer withdrawal endpoint; its `POST /bank-transfers` registers a transfer already made and must not be used to simulate a wallet withdrawal. The official PPH Manual sends users to the Payments / View Earnings interface for withdrawals. Pakistan is explicitly listed as a slow-to-pay destination for international bank transfers; payout availability and timing for an individual's PayPal/Payoneer/bank account must be checked in that account's own settings.
9. **Payout adapter and destination:** Require two distinct production qualifications: a genuinely documented provider-supported adapter that reads withdrawal options, submits only a fresh owner-biometrically-approved withdrawal, and reconciles provider settlement; and separate owner/destination verification. Do not invent undocumented payout endpoints or treat a bank-transfer registration API as a withdrawal API. Invoice totals or a marketplace balance must never be reported as cleared/withdrawable/received money. These tools do not exist for PPH, so the end-to-end income workflow remains not ready. Never ask for bank credentials in chat or initiate third-party transfers.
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
