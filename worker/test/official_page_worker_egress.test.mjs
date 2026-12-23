import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { Readable } from "node:stream";
import {
  createCloudflarePinnedRequestImpl,
  readOfficialPageWithWorkerEgress,
} from "../src/official_page_worker_egress.ts";

function requestFactory(response, captured = []) {
  return (url, options, callback) => {
    captured.push({ url: new URL(url), options });
    const request = new EventEmitter();
    request.end = () => {
      const stream = Readable.from([Buffer.from(response.body)]);
      stream.statusCode = response.statusCode ?? 200;
      stream.headers = response.headers ?? { "content-type": response.contentType ?? "text/plain" };
      callback(stream);
    };
    request.destroy = (error) => {
      if (error) request.emit("error", error);
    };
    return request;
  };
}

function publicResolver() {
  return {
    resolve4: async () => ["93.184.216.34"],
    resolve6: async () => {
      const error = new Error("no AAAA record");
      error.code = "ENODATA";
      throw error;
    },
  };
}

test("Worker egress extracts bounded text over a DNS-pinned HTTPS request", async () => {
  const captured = [];
  const result = await readOfficialPageWithWorkerEgress(
    "https://docs.example.com/terms",
    new AbortController().signal,
    {
      resolver: publicResolver(),
      requestImpl: requestFactory({ body: "  Terms\n  and conditions  " }, captured),
    },
  );
  assert.deepEqual(result, {
    finalUrl: "https://docs.example.com/terms",
    httpStatus: 200,
    title: "",
    text: "Terms and conditions",
  });
  assert.equal(captured.length, 1);
  assert.equal(captured[0].options.servername, "docs.example.com");
  assert.equal(captured[0].options.rejectUnauthorized, true);
  const pinned = await new Promise((resolve, reject) => {
    captured[0].options.lookup("docs.example.com", {}, (error, address, family) => {
      if (error) reject(error);
      else resolve({ address, family });
    });
  });
  assert.deepEqual(pinned, { address: "93.184.216.34", family: 4 });
});

test("Worker egress rejects a mixed public/private DNS answer set before opening a socket", async () => {
  let requests = 0;
  await assert.rejects(
    readOfficialPageWithWorkerEgress(
      "https://docs.example.com/terms",
      new AbortController().signal,
      {
        resolver: {
          resolve4: async () => ["93.184.216.34"],
          resolve6: async () => ["fd00::1"],
        },
        requestImpl: (...args) => {
          requests++;
          return requestFactory({ body: "must not run" })(...args);
        },
      },
    ),
    /unsafe|non-public/i,
  );
  assert.equal(requests, 0);
});

test("Cloudflare TLS adapter omits unsupported rejectUnauthorized while preserving SNI and pinned lookup", () => {
  let captured;
  const lookup = () => {};
  const adapter = createCloudflarePinnedRequestImpl((_url, options) => {
    captured = options;
    return { request: "accepted" };
  });
  const result = adapter(
    new URL("https://docs.example.com/"),
    {
      lookup,
      servername: "docs.example.com",
      rejectUnauthorized: true,
      maxHeaderSize: 16 * 1024,
      minVersion: "TLSv1.2",
      agent: false,
    },
    () => {},
  );
  assert.deepEqual(result, { request: "accepted" });
  assert.equal(captured.rejectUnauthorized, undefined);
  assert.equal(captured.maxHeaderSize, undefined);
  assert.equal(captured.lookup, lookup);
  assert.equal(captured.servername, "docs.example.com");
  assert.equal(captured.minVersion, "TLSv1.2");
  assert.equal(captured.agent, false);
});
