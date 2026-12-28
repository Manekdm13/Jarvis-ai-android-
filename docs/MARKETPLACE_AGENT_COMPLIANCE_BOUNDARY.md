# Marketplace agent access and compliance boundary

Reviewed against the official platform materials linked below on 21 December 2026. This document defines the access model JARVIS must enforce before it can operate a marketplace account. It is not legal advice or evidence that any account, app, API key, OAuth client, or scope has been approved.

## Non-negotiable design

- Use provider-authorized APIs, OAuth, or MCP connections only. A user installing a marketplace app or granting Android Accessibility permission does not authorize JARVIS to scrape, extract, or automate that marketplace.
- Never use browser cookies, exported session tokens, passwords, OTPs, CAPTCHA solving, headless browsing, OCR, screen scraping, macros, or UI automation to get around a provider's approved integration boundary.
- Keep each provider's credentials and tokens in the Worker-side secret/token store, encrypted at rest. Request least-privilege scopes, support disconnect/revocation, rate limits, bounded pagination, and auditable action provenance.
- Read-only discovery and private draft preparation may run autonomously only through permitted sources. Messages, proposals, invitations, service listings, contract acceptance, external sharing, deliverable submission, withdrawals, and payout changes require the provider's permitted API scope and the JARVIS owner-approval gate.
- A marketplace account is the owner's account, not a transferable bot identity. Preserve the owner's truthful identity and comply with platform disclosure, verification, client communication, payment, and subcontracting rules.
- Never infer provider authorization from a connected app, installed app, API key alone, mock test, or successful CI run. Record the exact provider approval, OAuth scopes, account identity, API route, and postcondition evidence.

## Upwork

Upwork's current automation guidance says bots and automated tools require an approved API key/use case; unauthorized automation can result in account restrictions. The API & MCP terms also prohibit scraping, crawling, headless browsing, OCR or interface-based extraction, and combining official API content with non-official UI-extracted content. API credentials do not grant blanket automation rights: the approved scope and use case remain controlling.

Implementation rule:
- Do not use Android Accessibility, browser automation, OCR, or public-page scraping to read or act on Upwork.
- Do not build an Upwork connector until the application/use case has been approved and the owner has authorized the exact scopes.
- Once approved, implement only the documented API/MCP tools and limits. Keep proposal/message actions subject to platform rules and owner approval. Never fan out requests across credentials or accounts to evade limits.

Official sources:
- https://support.upwork.com/hc/en-us/articles/43342677368467-Use-bots-and-other-automation-properly
- https://upwork.pactsafe.io/versions/6aee3ae4b081bf43cecf8f43.pdf

## Fiverr

Fiverr's Terms prohibit unauthorized automation software, bots, crawlers, scraping, and systematic data extraction. Section 8.11 addresses third-party AI integrations: automated access is permitted only through connections Fiverr expressly authorizes. This is not a blanket permission for arbitrary AI agents or Android UI automation. Fiverr can monitor, limit, block, or revoke an AI connection.

Implementation rule:
- Do not use Android Accessibility, browser automation, OCR, or scraping to read Fiverr inboxes, orders, gigs, or buyer data.
- Use only a Fiverr-approved AI/API connection with the specific OAuth scopes and endpoints Fiverr authorizes for the registered application and the owner's consent.
- Treat seller profile, inbox, order requirements, gig reads, order acceptance, delivery, earnings, and payouts as separate capabilities. A read scope or an order-requirements endpoint does not imply permission to accept orders, deliver work, publish gigs, or withdraw funds.
- Keep outbound messages and other client-facing actions behind the exact-action owner approval gate and preserve Fiverr's on-platform communication and payment requirements.

Official sources:
- https://www.fiverr.com/legal-portal/legal-terms/terms-of-service
- https://help.fiverr.com/hc/en-us/articles/360010639617-A-freelancer-s-guide-to-the-Fiverr-order-process
- https://www.fiverr.com/docs

## PeoplePerHour

JARVIS has a provider-specific PeoplePerHour v3 adapter in the Worker. It is the current first marketplace integration candidate, but code presence does not prove live credentials, account authorization, current API scope, or successful production postconditions.

Implementation rule:
- Use the official v3 API with the owner's authorized member API key stored only as a Worker secret.
- Keep the current lifecycle: account status and proposal-credit checks; project discovery and official detail reads; proposal preparation; exact-action device-credential approval for proposal submission; wait for accepted proposal, active WorkStream, and required prefunding before work; prepare deliverable; owner approval; submit through the WorkStream; retain provider receipt; read invoice/earnings/balance.
- Do not begin billable work merely because a proposal was submitted or a listing looked suitable.
- Do not report an invoice or platform balance as cleared funds, withdrawable funds, or money received.
- The current adapter has no qualified withdrawal/destination-verification route. Payout setup and withdrawals stay in the owner's provider interface unless PeoplePerHour documents and grants a supported API route and that route is independently qualified.

## Cross-platform acceptance tests

Before a provider can be marked production-qualified, tests and independent live evidence must establish:
1. Provider app/client approval and owner consent for the exact scopes.
2. Account identity and eligibility are verified by the provider.
3. Each API operation maps to a documented endpoint and approved scope.
4. Read/write separation, rate limits, pagination bounds, token refresh/revocation, and error reconciliation work.
5. External actions require a fresh owner approval bound to the exact provider, action, resource, and payload.
6. A real low-risk contract reaches active status before work begins.
7. Work is executed in the separately qualified isolated host, checked against contract acceptance criteria, and delivered through the provider-supported route.
8. The provider returns a delivery receipt and separately verifiable earnings/payout state.
9. Payout destination ownership and settlement are independently verified; bank credentials never enter JARVIS or ChatGPT.
10. Failure, duplicate, timeout, expired-token, revoked-scope, rate-limit, and ambiguous-write outcomes fail closed and are reconciled before retry.

Mocks, CI, a connected dashboard, a visible app, or a tool registered in the Worker are not production qualification evidence.
