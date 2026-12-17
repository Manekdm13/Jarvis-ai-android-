// @ts-ignore -- Node test runner types are supplied at runtime by the built-in test harness.
import test from "node:test";
// @ts-ignore -- Node test runner types are supplied at runtime by the built-in test harness.
import assert from "node:assert/strict";
import { sanitizeBrowserObservation } from "./browser_observation.ts";

test("browser observation keeps useful form structure without input values", () => {
  const result = sanitizeBrowserObservation({
    title: "  Apply now  ",
    text: "  Public page content  ",
    cookies: "must-not-escape",
    forms: [{
      action: "https://example.com/apply?token=private",
      method: "POST",
      fields: [
        { tag: "input", type: "text", name: "cover_letter", label: "Cover letter", required: true, value: "private text" },
        { tag: "input", type: "password", name: "password", value: "secret" },
        { tag: "input", type: "hidden", name: "csrf", value: "token" },
        { tag: "textarea", type: "textarea", name: "message", label: "Message", value: "private message" },
        { tag: "select", type: "select-one", name: "category", options: ["Design", "Writing"] },
      ],
      buttons: [{ text: "Submit proposal", type: "submit", disabled: false }],
    }],
  });

  assert.equal(result.title, "Apply now");
  assert.equal(result.text, "Public page content");
  assert.equal(result.forms[0].action, "https://example.com/apply");
  assert.equal(result.forms[0].method, "post");
  assert.deepEqual(result.forms[0].fields.map(field => field.name), ["cover_letter", "message", "category"]);
  assert.deepEqual(result.forms[0].fields[2].options, ["Design", "Writing"]);
  assert.equal(result.forms[0].buttons[0].text, "Submit proposal");
  assert.equal(JSON.stringify(result).includes("private"), false);
  assert.equal(JSON.stringify(result).includes("secret"), false);
  assert.equal(JSON.stringify(result).includes("csrf"), false);
});

test("browser observation rejects malformed objects and bounds untrusted arrays", () => {
  assert.deepEqual(sanitizeBrowserObservation(null), { title: "", text: "", forms: [] });
  const result = sanitizeBrowserObservation({
    forms: Array.from({ length: 25 }, () => ({ fields: Array.from({ length: 50 }, () => ({ tag: "input", type: "text" })) })),
  });
  assert.equal(result.forms.length, 20);
  assert.equal(result.forms[0].fields.length, 40);
});
