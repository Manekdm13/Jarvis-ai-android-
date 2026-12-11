import test from "node:test";
import assert from "node:assert/strict";
import { routeBrainIntent } from "../src/brain-router.ts";

test("routes an unlabelled food safety request to Food Science", () => {
  const route = routeBrainIntent("Assess this HACCP hazard and identify the CCP.");
  assert.equal(route.primary, "food");
  assert.equal(route.risk, "routine");
});

test("detects multiple domains and preserves the strongest domain", () => {
  const route = routeBrainIntent("Find fully funded scholarships for a food science master's degree.");
  assert.equal(route.primary, "scholarships");
  assert.ok(route.supporting.includes("food"));
  assert.equal(route.multiDomain, true);
});

test("explicit section selection overrides automatic primary routing", () => {
  const route = routeBrainIntent("Analyze this HACCP hazard.", "research");
  assert.equal(route.primary, "research");
  assert.ok(route.supporting.includes("food"));
});

test("marks time-sensitive information as requiring fresh data", () => {
  const route = routeBrainIntent("Find the latest scholarship deadlines available today.");
  assert.equal(route.requiresFreshData, true);
  assert.equal(route.freshness, "time_sensitive");
  assert.equal(route.risk, "read_only");
});

test("marks consequential intent for a separate approval gate", () => {
  const route = routeBrainIntent("Send this WhatsApp message to my professor.");
  assert.equal(route.primary, "communication");
  assert.equal(route.risk, "consequential");
});

test("uses general knowledge routing when no specialist signal is present", () => {
  const route = routeBrainIntent("What is the meaning of life?");
  assert.equal(route.primary, "knowledge");
  assert.deepEqual(route.supporting, []);
});
