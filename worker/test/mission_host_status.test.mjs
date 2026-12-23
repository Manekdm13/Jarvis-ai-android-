import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";
import { createPairedGatewayHarness } from "./paired_gateway_harness.mjs";

async function requestStatus(paired, bindings = {}) {
  return paired.fetch(new Request("https://jarvis.example/v1/missions/host/status", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  }), bindings);
}

test("host readiness is unavailable until administrator qualification and host identity are configured", async () => {
  const paired = await createPairedGatewayHarness(worker);
  const response = await requestStatus(paired, paired.env());
  const body = await response.json();

  assert.equal(response.status, 200);
  assert.equal(body.ok, true);
  assert.equal(body.host.adminQualificationFlag, false);
  assert.equal(body.host.dispatchEligible, false);
  assert.equal(body.executionEnabled, false);
  assert.match(body.reason, /not been enabled/i);
});

test("admin qualification flag alone cannot open the host dispatch gate", async () => {
  const paired = await createPairedGatewayHarness(worker);
  const response = await requestStatus(paired, paired.env({
    JARVIS_FIRECRACKER_HOST_DEVICE_ID: "jarvis-firecracker-prod",
    JARVIS_FIRECRACKER_HOST_QUALIFIED: "true",
  }));
  const body = await response.json();

  assert.equal(response.status, 200);
  assert.equal(body.host.adminQualificationFlag, true);
  assert.equal(body.host.enrollmentPresent, false);
  assert.equal(body.host.dispatchEligible, false);
  assert.equal(body.executionEnabled, false);
});

test("paired and active host with a fresh broker heartbeat opens only the readiness gate", async () => {
  const paired = await createPairedGatewayHarness(worker);
  const now = new Date().toISOString();
  paired.setHostDeviceRow({
    device_id: "jarvis-firecracker-prod",
    last_seen_at: now,
    paired_at: now,
  });
  const response = await requestStatus(paired, paired.env({
    JARVIS_FIRECRACKER_HOST_DEVICE_ID: "jarvis-firecracker-prod",
    JARVIS_FIRECRACKER_HOST_QUALIFIED: "true",
  }));
  const body = await response.json();

  assert.equal(response.status, 200);
  assert.equal(body.ok, true);
  assert.equal(body.host.deviceId, "jarvis-firecracker-prod");
  assert.equal(body.host.enrollmentPresent, true);
  assert.equal(body.host.pairedKeyPresent, true);
  assert.equal(body.host.heartbeatFresh, true);
  assert.equal(body.host.dispatchEligible, true);
  assert.equal(body.executionEnabled, false);
  assert.match(body.boundary, /root-owned host service independently verifies/i);
});

test("stale or future broker heartbeat keeps dedicated-host dispatch closed", async (t) => {
  for (const [label, lastSeenAt] of [
    ["stale", new Date(Date.now() - 10 * 60 * 1000).toISOString()],
    ["future", new Date(Date.now() + 2 * 60 * 1000).toISOString()],
  ]) {
    await t.test(label, async () => {
      const paired = await createPairedGatewayHarness(worker);
      const now = new Date().toISOString();
      paired.setHostDeviceRow({
        device_id: "jarvis-firecracker-prod",
        last_seen_at: lastSeenAt,
        paired_at: now,
      });
      const response = await requestStatus(paired, paired.env({
        JARVIS_FIRECRACKER_HOST_DEVICE_ID: "jarvis-firecracker-prod",
        JARVIS_FIRECRACKER_HOST_QUALIFIED: "true",
      }));
      const body = await response.json();

      assert.equal(response.status, 200);
      assert.equal(body.host.enrollmentPresent, true);
      assert.equal(body.host.pairedKeyPresent, true);
      assert.equal(body.host.heartbeatFresh, false);
      assert.equal(body.host.dispatchEligible, false);
      assert.equal(body.executionEnabled, false);
    });
  }
});

test("host readiness requires paired-device authentication", async () => {
  const paired = await createPairedGatewayHarness(worker);
  const response = await worker.fetch(new Request("https://jarvis.example/v1/missions/host/status", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  }), paired.env({
    JARVIS_FIRECRACKER_HOST_DEVICE_ID: "jarvis-firecracker-prod",
    JARVIS_FIRECRACKER_HOST_QUALIFIED: "true",
  }));

  assert.equal(response.status, 401);
});
