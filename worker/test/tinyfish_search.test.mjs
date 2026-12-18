import test from "node:test";
import assert from "node:assert/strict";
import { searchTinyFish } from "../src/tinyfish_search.ts";

const controller = () => new AbortController();

test("TinyFish search sends the API key server-side and normalizes safe results", async () => {
  let requestedUrl;
  let requestedHeaders;
  const result = await searchTinyFish("secure agent sandbox", "test-secret", controller().signal, async (url, init) => {
    requestedUrl = new URL(String(url));
    requestedHeaders = new Headers(init.headers);
    return new Response(JSON.stringify({
      query: "secure agent sandbox",
      results: [
        { title: "Docs", url: "https://docs.example.test/guide", snippet: "  safe   docs " },
        { title: "Unsafe", url: "http://example.test/insecure", snippet: "discard" },
        { title: "Credentials", url: "https://user:pass@example.test/path", snippet: "discard" },
        { title: "Duplicate", url: "https://docs.example.test/guide", snippet: "discard" },
      ],
      total_results: 4,
      page: 0,
    }), { status: 200, headers: { "Content-Type": "application/json" } });
  });

  assert.equal(requestedUrl.searchParams.get("query"), "secure agent sandbox");
  assert.equal(requestedUrl.searchParams.has("location"), false);
  assert.equal(requestedHeaders.get("X-API-Key"), "test-secret");
  assert.equal(result.results.length, 1);
  assert.equal(result.results[0].title, "Docs");
  assert.equal(result.results[0].snippet, "safe docs");
});

test("TinyFish search rejects missing query or key before network access", async () => {
  let called = false;
  const fetcher = async () => { called = true; return new Response("{}"); };
  await assert.rejects(searchTinyFish(" ", "key", controller().signal, fetcher), /query/);
  await assert.rejects(searchTinyFish("valid query", " ", controller().signal, fetcher), /API key/);
  assert.equal(called, false);
});

test("TinyFish search rejects oversized and malformed responses", async () => {
  await assert.rejects(
    searchTinyFish("query", "key", controller().signal, async () =>
      new Response("x".repeat(65 * 1024))),
    /size limit/,
  );
  await assert.rejects(
    searchTinyFish("query", "key", controller().signal, async () =>
      new Response("not-json")),
    /invalid JSON/,
  );
});

test("TinyFish HTTP errors are surfaced for explicit fallback handling", async () => {
  await assert.rejects(
    searchTinyFish("query", "key", controller().signal, async () =>
      new Response("{}", { status: 503 })),
    /HTTP 503/,
  );
});
