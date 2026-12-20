import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { registerServiceBusinessTools } from "../src/service_business_tools.ts";

function registerCapability(registry, name) {
  registry.register({
    name,
    version: "1.0.0",
    description: "Acceptance fixture for an implemented capability.",
    requiredScopes: /^(?:google|marketplace)\\./.test(name) && /\\.(?:create|write|share|submit)$/.test(name)
      ? ["owner:approval"] : [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input !== null && typeof input === "object" && !Array.isArray(input),
    execute: async () => ({ ready: true }),
  });
}

test("business service discovery drafts only offers backed by registered specialist tools", async () => {
  const registry = new ToolRegistry();
  registerCapability(registry, "research.run");
  registerCapability(registry, "research.compare");
  registerCapability(registry, "food.calculate");
  registerCapability(registry, "business.research.deliver");
  registerCapability(registry, "google.sheets.create");
  registerCapability(registry, "google.sheets.write");
  registerCapability(registry, "google.sheets.share");
  registerCapability(registry, "owner.session.verify");
  registerCapability(registry, "income.delegation.policy.read");
  registerCapability(registry, "artifacts.create");
  registerCapability(registry, "artifacts.validate");
  registerCapability(registry, "marketplace.deliverables.submit");
  registerCapability(registry, "freelance.evaluate");
  registerCapability(registry, "freelance.proposal.draft");
  registerServiceBusinessTools(registry);

  const result = await registry.execute("business.services.discover", {
    ownerName: "Faizan",
    targetMarket: "international freelance marketplaces",
  }, { grantedScopes: [], requestId: "business-service-acceptance" });

  assert.equal(result.ok, true);
  assert.equal(registry.list().find((tool) => tool.name === "business.services.discover").hasPostconditionVerifier, true);
  assert.equal(result.data.owner, "Faizan");
  assert.equal(result.data.executionOperator, "JARVIS");
  assert.equal(result.data.capabilityAssessmentBasis, "verified_registered_jarvis_tools_not_owner_qualifications");
  assert.equal(result.data.platformDisclosurePolicy, "follow_platform_identity_and_ai_assistance_rules");
  assert.equal(result.data.offers.length, 5);
  assert.ok(result.data.offers.every((offer) => offer.listingStatus === "draft_for_owner_review"));
  assert.ok(result.data.offers.every((offer) => offer.capabilityTools.length > 0));
  assert.ok(result.data.offers.every((offer) => offer.ownerApprovalRequired.length > 0));
  assert.match(result.data.operatingBoundary, /No listing is published/);
  assert.ok(result.data.notYetSellable.some((gap) => /Website and app development/.test(gap)));
});

test("business service discovery never advertises a capability whose specialist is missing", async () => {
  const registry = new ToolRegistry();
  registerCapability(registry, "research.run");
  registerServiceBusinessTools(registry);

  const result = await registry.execute("business.services.discover", {
    ownerName: "Faizan",
    targetMarket: "freelance marketplaces",
  }, { grantedScopes: [], requestId: "business-service-gap-acceptance" });

  assert.equal(result.ok, true);
  assert.deepEqual(result.data.offers.map((offer) => offer.id), ["research-briefs"]);
  assert.ok(result.data.notYetSellable.length >= 3);
});


test("lead-generation service is not advertised until Google Sheets delivery is connected", async () => {
  const registry = new ToolRegistry();
  registerCapability(registry, "business.research.deliver");
  registerServiceBusinessTools(registry);
  const result = await registry.execute("business.services.discover", {
    ownerName: "Faizan",
    targetMarket: "international freelance marketplaces",
  }, { grantedScopes: [], requestId: "business-service-sheets-gap" });
  assert.equal(result.ok, true);
  assert.ok(!result.data.offers.some((offer) => offer.id === "business-lead-generation"));
});

test("lead-generation service is not advertised with Sheets alone when owner auth and delivery are missing", async () => {
  const registry = new ToolRegistry();
  for (const name of [
    "business.research.deliver",
    "google.sheets.create",
    "google.sheets.write",
    "google.sheets.share",
  ]) registerCapability(registry, name);
  registerServiceBusinessTools(registry);
  const result = await registry.execute("business.services.discover", {
    ownerName: "Faizan",
    targetMarket: "international freelance marketplaces",
  }, { grantedScopes: [], requestId: "business-service-owner-auth-gap" });
  assert.equal(result.ok, true);
  assert.ok(!result.data.offers.some((offer) => offer.id === "business-lead-generation"));
});

test("business service discovery rejects malformed owner and market inputs", async () => {
  const registry = new ToolRegistry();
  registerServiceBusinessTools(registry);

  const result = await registry.execute("business.services.discover", {
    ownerName: "",
    targetMarket: "x",
  }, { grantedScopes: [], requestId: "business-service-invalid-input" });

  assert.equal(result.ok, false);
  assert.match(result.error, /schema validation/i);
});


test("service discovery rejects a cached offer that exaggerates its registered capability", async () => {
  let cached = null;
  const store = {
    async get() { return cached; },
    async put(_key, value) { cached = value; },
  };
  const registry = new ToolRegistry(store);
  registerCapability(registry, "research.run");
  registerServiceBusinessTools(registry);
  const input = { ownerName: "Faizan", targetMarket: "freelance marketplaces" };
  const options = { grantedScopes: [], idempotencyKey: "service-offer-replay" };

  const first = await registry.execute("business.services.discover", input, options);
  assert.equal(first.ok, true);
  cached.result.offers[0].title = "Full website and Android app development";
  const replay = await registry.execute("business.services.discover", input, options);
  assert.equal(replay.ok, false);
  assert.match(replay.error, /cached tool output failed verification/i);
});
