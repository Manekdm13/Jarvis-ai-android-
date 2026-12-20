import test from "node:test";
import assert from "node:assert/strict";
import { readBoundedResponseText } from "../src/index.ts";

test("provider response reader accepts valid UTF-8 within the byte limit", async () => {
  const expected = "Jarvis — response verified";
  const response = new Response(expected, { status: 200 });
  assert.equal(await readBoundedResponseText(response, 128, "Test provider"), expected);
});

test("provider response reader rejects bodies over the byte limit", async () => {
  const response = new Response(new ReadableStream({
    start(controller) {
      controller.enqueue(new Uint8Array(65));
      controller.close();
    },
  }));
  await assert.rejects(
    readBoundedResponseText(response, 64, "Test provider"),
    /exceeded its 64-byte limit/i,
  );
});

test("provider response reader rejects declared oversize before opening the body", async () => {
  let bodyOpened = false;
  const response = {
    headers: new Headers({ "Content-Length": "65" }),
    body: {
      getReader() {
        bodyOpened = true;
        throw new Error("body must not be opened");
      },
      async cancel() {},
    },
  };
  await assert.rejects(
    readBoundedResponseText(response, 64, "Test provider"),
    /exceeded its 64-byte limit/i,
  );
  assert.equal(bodyOpened, false);
});

test("provider response reader rejects invalid Content-Length and invalid UTF-8", async () => {
  const invalidLength = {
    headers: new Headers({ "Content-Length": "sixty-five" }),
    body: { async cancel() {}, getReader() { throw new Error("not opened"); } },
  };
  await assert.rejects(
    readBoundedResponseText(invalidLength, 64, "Test provider"),
    /invalid Content-Length/i,
  );
  const invalidUtf8 = new Response(new Uint8Array([0xc3, 0x28]));
  await assert.rejects(
    readBoundedResponseText(invalidUtf8, 64, "Test provider"),
    /not valid UTF-8/i,
  );
});
