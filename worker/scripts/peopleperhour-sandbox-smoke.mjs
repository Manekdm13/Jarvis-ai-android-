import assert from "node:assert/strict";
import { PeoplePerHourClient } from "../src/peopleperhour_tools.ts";

function requireRecord(value, label) {
  assert.ok(value && typeof value === "object" && !Array.isArray(value), label + " must be an object");
  return value;
}

function requireId(value, label) {
  assert.ok(Number.isSafeInteger(value) && value > 0, label + " must expose a positive numeric id");
  return value;
}

const client = new PeoplePerHourClient({ PPH_SANDBOX_ENABLED: "true" });
assert.equal(client.mode, "sandbox");
assert.equal(client.configured, true);

// PeoplePerHour states that sandbox records are fictional and simulated writes
// never persist or contact a payment provider or send real messages.
const reads = await Promise.all([
  client.request("GET", "/projects", { query: { q: "design", limit: 5, page: 1, open: true } }),
  client.request("GET", "/projects/201"),
  client.request("GET", "/workstreams"),
  client.request("GET", "/workstreams/301"),
  client.request("GET", "/proposals/401"),
  client.request("GET", "/invoices/501"),
  client.request("GET", "/me/invoice-statistics"),
  client.request("GET", "/me/balances"),
  client.request("GET", "/me/credits"),
]);
for (const [index, response] of reads.entries()) {
  assert.equal(response.status, 200, "documented PPH sandbox read " + index + " must return HTTP 200");
  assert.notEqual(response.data, null, "documented PPH sandbox read " + index + " must return data");
}
assert.equal(requireRecord(reads[1].data, "sample project").id, 201);
assert.equal(requireRecord(reads[3].data, "sample WorkStream").id, 301);
assert.equal(requireRecord(reads[4].data, "sample proposal").id, 401);
assert.equal(requireRecord(reads[5].data, "sample invoice").id, 501);

// This is a simulated sandbox write against PPH's documented sample project.
// It does not submit a real proposal or spend a live proposal credit.
const proposal = await client.request("POST", "/projects/201/proposals", {
  idempotencyKey: "jarvis-pph-sandbox-proposal-" + crypto.randomUUID(),
  body: {
    description: "Sandbox-only proposal contract-shape verification.",
    amount: 450,
    deposit: 250,
    unit: "fixed",
    items: [{ description: "Sandbox verification", cost: 450 }],
  },
});
assert.equal(proposal.status, 201);
const proposalId = requireId(requireRecord(proposal.data, "created sandbox proposal").id, "proposal");
const proposalRead = await client.request("GET", "/proposals/" + proposalId);
assert.equal(requireRecord(proposalRead.data, "read-back proposal").id, proposalId);

// This is a simulated sandbox invoice write for fictional completed work.
const commissionEstimate = await client.request("POST", "/commission-estimates", {
  idempotencyKey: "jarvis-pph-sandbox-commission-" + crypto.randomUUID(),
  body: { project_id: 201, amount: 450, with_vat: true },
});
assert.equal(commissionEstimate.status, 200);
assert.notEqual(commissionEstimate.data, null);

const today = new Date().toISOString().slice(0, 10);
const invoice = await client.request("POST", "/workstreams/301/invoices", {
  idempotencyKey: "jarvis-pph-sandbox-invoice-" + crypto.randomUUID(),
  body: {
    message: "Sandbox-only invoice contract-shape verification.",
    items: [{
      description: "Sandbox invoice verification",
      unit: "fixed",
      net_amount: 450,
      from_date: today,
      to_date: today,
    }],
  },
});
assert.equal(invoice.status, 201);
const invoiceId = requireId(requireRecord(invoice.data, "created sandbox invoice").id, "invoice");
const invoiceRead = await client.request("GET", "/invoices/" + invoiceId);
assert.equal(requireRecord(invoiceRead.data, "read-back invoice").id, invoiceId);

// The upload and message are staged only inside the sandbox. No real buyer is
// contacted; the API documentation explicitly says simulated messages do not send.
const upload = await client.uploadMessageFile(
  "jarvis-sandbox-verification.csv",
  "field,value\r\nmode,sandbox-only",
  "jarvis-pph-sandbox-upload-" + crypto.randomUUID(),
);
assert.ok(upload.uploadId.length >= 8);
const message = await client.request("POST", "/workstreams/301/messages", {
  idempotencyKey: "jarvis-pph-sandbox-message-" + crypto.randomUUID(),
  body: {
    text: "Sandbox-only file attachment contract-shape verification.",
    upload_ids: [upload.uploadId],
  },
});
assert.equal(message.status, 201);
const createdMessage = requireRecord(message.data, "created sandbox message");
const messageId = requireId(createdMessage.id, "message");
assert.equal(
  createdMessage.workstream_id,
  301,
  "created sandbox message must identify the requested WorkStream",
);
if (createdMessage.text !== undefined) {
  assert.ok(
    typeof createdMessage.text === "string" && createdMessage.text.length > 0,
    "created sandbox message text, when returned, must be a non-empty string",
  );
}
const messageRead = await client.request("GET", "/workstreams/301/messages", {
  query: { limit: 100 },
});
const messageCollection = Array.isArray(messageRead.data)
  ? messageRead.data
  : requireRecord(messageRead.data, "read-back WorkStream message collection").items;
assert.ok(Array.isArray(messageCollection), "WorkStream message read must return a message collection");
// PPH sandbox writes are simulated and deliberately do not persist. The read is
// therefore a collection-shape smoke check, not a read-after-write assertion.
for (const [index, item] of messageCollection.entries()) {
  const record = requireRecord(item, "sample WorkStream message " + index);
  requireId(record.id, "sample WorkStream message ID");
  if (record.workstream_id !== undefined) {
    assert.equal(record.workstream_id, 301);
  }
}
assert.ok(messageId > 0, "simulated message creation must return its resource ID");

process.stdout.write("PeoplePerHour official sandbox API contract smoke passed (reads, proposal, invoice, upload, WorkStream message, read-back). No live account or external payment/message was used.\n");
