# Fiverr seller MCP integration boundary

Checked against Fiverr's official freelancer guidance on 19 December 2026.

## Supported documented seller actions

The official Fiverr MCP seller guidance documents:

- Reading the seller's Fiverr inbox and pending conversations.
- Drafting and sending replies through the connected agent, with the seller reviewing each message before it is sent.
- Using the owner's Fiverr sign-in and explicit consent; no Fiverr password or API key is collected by JARVIS.

Official guidance: https://help.fiverr.com/hc/en-us/articles/53902507852561-Using-Fiverr-MCP-as-a-freelancer
Official endpoint: https://mcp.fiverr.com/mcp

## Explicitly not implied by this connection

Inbox access does not prove that JARVIS can create or publish Gigs, search private buyer requests, accept orders, agree to custom offers, submit deliveries, approve revisions, read earnings, or inspect payout status. Each requires a separately documented official API/MCP capability, granted scope, live provider test and independent qualification evidence.

Fiverr's API integration requires an approved application and OAuth 2.0 token: https://www.fiverr.com/docs/build-with-ai. No application approval, token, account session or live seller connection is assumed by this code.

## Readiness contract

The Worker readiness inventory exposes fiverr_seller_inbox only when all three registered tool names exist:

- marketplace.fiverr.mcp.status
- marketplace.fiverr.inbox.read
- marketplace.fiverr.message.reply

It reports wired_unqualified until fiverrSellerInboxQualified is independently supplied. The production Worker currently supplies no qualification evidence. The new requirement is non-income-critical: it does not falsely claim that inbox access completes the income workflow.

## Safety boundary

- Owner signs in through Fiverr's official authorization flow.
- No password, one-time code, or payment credential is requested in chat.
- Every outbound message requires the owner's review and confirmation.
- No off-platform payment or contact diversion.
- No contract acceptance, pricing commitment, order delivery, payout changes or money movement through this inbox capability.
