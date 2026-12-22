import { ToolRegistry } from "./tool_registry.ts";

export type IncomeDelegationPolicy = {
  owner: "Faizan";
  operator: "JARVIS";
  version: "2026-12-19";
  autonomousActions: string[];
  approvalRequiredActions: string[];
  prohibitedActions: string[];
  defaultSpendLimit: { currency: "USD"; amount: 0 };
  stopConditions: string[];
  reviewRule: string;
};

const POLICY: IncomeDelegationPolicy = {
  owner: "Faizan",
  operator: "JARVIS",
  version: "2026-12-19",
  autonomousActions: [
    "Discover public work opportunities and record candidate links.",
    "Read public official sources and summarize eligibility, fees, terms and payout methods as unverified evidence until independently confirmed.",
    "Research public business websites and extract only publicly listed role-based business contacts.",
    "Create private, source-linked research CSV artifacts and validate their integrity.",
    "Prepare truthful proposal drafts, work plans, portfolio samples and private deliverable drafts.",
    "Run local tests and report exact evidence, failures and remaining blockers.",
  ],
  approvalRequiredActions: [
    "Connect or authorize a marketplace, Google account, payment account or other external account.",
    "Share files externally, invite client collaborators or expose a deliverable to a third party.",
    "Message a client, submit a proposal or application, publish a service listing, or contact a lead.",
    "Accept a contract, change scope, make a commitment, promise a deadline or represent a deliverable as accepted.",
    "Spend money, start a paid subscription, purchase credits, transfer funds or change a payout destination.",
    "Install an application or grant new device permissions.",
  ],
  prohibitedActions: [
    "Invent owner qualifications, work history, portfolio evidence, identity details or client results.",
    "Use prohibited scraping, bypass login or access controls, solve CAPTCHAs, or use another person's credentials.",
    "Infer or collect private personal contact details when the source does not explicitly publish them for business contact.",
    "Claim that a candidate, business, client, contract, deliverable or payout is verified without independent evidence.",
    "Move money on the owner's behalf or request bank credentials in chat.",
  ],
  defaultSpendLimit: { currency: "USD", amount: 0 },
  stopConditions: [
    "The platform's eligibility, terms, fees, identity rules or payout route cannot be confirmed from official sources.",
    "A task requires credentials, login, access-control bypass, restricted personal data or prohibited automation.",
    "The scope, acceptance criteria, budget, deadline or client authority is ambiguous.",
    "A task would require spending money or making an external commitment without explicit approval.",
    "A required capability is missing or only wired but not independently qualified.",
  ],
  reviewRule: "Autonomous read-only research and private draft preparation are allowed. Every external side effect and every client-facing delivery requires explicit owner approval for that exact action.",
};

export function getIncomeDelegationPolicy(): IncomeDelegationPolicy {
  return {
    ...POLICY,
    autonomousActions: [...POLICY.autonomousActions],
    approvalRequiredActions: [...POLICY.approvalRequiredActions],
    prohibitedActions: [...POLICY.prohibitedActions],
    defaultSpendLimit: { ...POLICY.defaultSpendLimit },
    stopConditions: [...POLICY.stopConditions],
  };
}

export function registerIncomeDelegationPolicyTool(registry: ToolRegistry): void {
  registry.register<Record<string, never>, IncomeDelegationPolicy>({
    name: "income.delegation.policy.read",
    version: "1.0.0",
    description: "Read the conservative owner-approved JARVIS income delegation policy. Permits autonomous public research and private drafts while requiring explicit approval for external actions, spending, sharing and commitments.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    maxAttempts: 1,
    validate: (value: unknown): value is Record<string, never> =>
      Boolean(value && typeof value === "object" && !Array.isArray(value) && Object.keys(value).length === 0),
    execute: async () => getIncomeDelegationPolicy(),
    verify: (_input, output) => JSON.stringify(output) === JSON.stringify(getIncomeDelegationPolicy()),
  });
}
