import test from "node:test";
import assert from "node:assert/strict";
import {
  requireTrustedStaticReviewStatus,
  TRUSTED_REVIEW_CONTEXT,
} from "../../scripts/jarvis_verify_trusted_review_status.mjs";

const status = (state, updated_at, context = TRUSTED_REVIEW_CONTEXT) => ({
  context,
  state,
  updated_at,
});

test("trusted static review accepts the latest successful status for the exact context", () => {
  const latest = requireTrustedStaticReviewStatus({
    statuses: [
      status("failure", "2026-12-20T10:00:00Z"),
      status("success", "2026-12-21T10:00:00Z"),
      status("success", "2026-12-22T10:00:00Z", "ci/other"),
    ],
  });
  assert.equal(latest.state, "success");
  assert.equal(latest.updated_at, "2026-12-21T10:00:00Z");
});

test("trusted static review rejects missing, pending, and failed statuses", () => {
  assert.throws(() => requireTrustedStaticReviewStatus({ statuses: [] }), /missing or not successful/);
  assert.throws(() => requireTrustedStaticReviewStatus({ statuses: [status("pending", "2026-12-22T10:00:00Z")] }), /missing or not successful/);
  assert.throws(() => requireTrustedStaticReviewStatus({ statuses: [status("failure", "2026-12-22T10:00:00Z")] }), /missing or not successful/);
});

test("a newer pending or failed review overrides an older success", () => {
  for (const state of ["pending", "failure", "error"]) {
    assert.throws(() => requireTrustedStaticReviewStatus({
      statuses: [
        status("success", "2026-12-21T10:00:00Z"),
        status(state, "2026-12-22T10:00:00Z"),
      ],
    }), /missing or not successful/);
  }
});

test("trusted static review rejects malformed timestamps instead of trusting an older success", () => {
  assert.throws(() => requireTrustedStaticReviewStatus({
    statuses: [
      status("success", "2026-12-21T10:00:00Z"),
      status("success", "not-a-timestamp"),
    ],
  }), /timestamp is malformed/);
});

test("trusted static review rejects malformed status payloads", () => {
  assert.throws(() => requireTrustedStaticReviewStatus(null), /malformed/);
  assert.throws(() => requireTrustedStaticReviewStatus({ statuses: {} }), /malformed/);
});
