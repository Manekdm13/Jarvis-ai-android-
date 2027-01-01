import test from "node:test";
import assert from "node:assert/strict";
import { isOfficialPageReaderEnabled } from "../src/feature_policy.ts";

test("official page reader is disabled unless explicitly enabled", () => {
  assert.equal(isOfficialPageReaderEnabled(undefined), false);
  assert.equal(isOfficialPageReaderEnabled(""), false);
  assert.equal(isOfficialPageReaderEnabled("false"), false);
  assert.equal(isOfficialPageReaderEnabled("TRUE"), false);
  assert.equal(isOfficialPageReaderEnabled("true"), true);
});
