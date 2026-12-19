# Fiverr official API integration boundary

Checked against Fiverr's public API documentation on 19 December 2026.

## Access and authentication

Fiverr's Public REST API is a confidential-client OAuth 2.0 API with mandatory PKCE for user authorization. Fiverr must approve/register the application and issue its client ID and secret; there is no self-service or dynamic registration. User access requires explicit consent. Access tokens last one hour; refresh tokens last 30 days and rotate on every use, so the replacement token must be persisted atomically.

Official documentation:
- API overview: https://www.fiverr.com/docs
- OAuth and scopes: https://www.fiverr.com/docs/authentication
- Inbox endpoints: https://www.fiverr.com/docs/inbox
- Seller endpoints: https://www.fiverr.com/docs/sellers

## Currently documented seller capabilities

The API documentation identifies seller profile reads (seller_read), inbox reads and messages (inbox_read, inbox_write), seller order reads (order_read), order requirements actions (order_write), and Gig reads (gig_read). Each route must be separately implemented, permission-scoped, rate-limited and live-qualified.

## Important write boundary

The currently documented seller Gig endpoints are GET-only. Do not claim JARVIS can create or publish a Fiverr Gig through this API. The documented seller order write route in the current endpoint index is skipping order requirements; it does not imply authority to accept an order, submit a delivery or complete a contract. Earnings and payout endpoints are not established by the seller endpoint index. Keep these functions blocked until Fiverr documents and grants the required route and scopes.

## Production requirements

- Fiverr app approval and registered redirect URI.
- OAuth authorization-code flow with PKCE, cryptographically random state and strict redirect validation.
- Keep client secret and token encryption key in Worker secrets, never source code or client app.
- Encrypt refresh tokens at rest, rotate on every refresh, serialize refresh operations, and revoke/clear credentials on disconnect.
- Request least-privilege scopes only; user must consent.
- Validate all provider responses, enforce timeouts, bounded pagination and 429 backoff.
- Human approval before outbound messages; never move conversation or payment off Fiverr.
- Live sandbox/production qualification evidence before any capability is marked qualified.

## Readiness contract

The readiness inventory lists separate expected adapters for OAuth status, seller profile, inbox read/write, seller orders and Gig reads. All six are required, along with independent qualification evidence, before the Fiverr API capability is considered qualified. This capability is not itself sufficient to mark the income operator production-ready.

No OAuth client credentials, user token, account login or marketplace action is assumed by this branch.
