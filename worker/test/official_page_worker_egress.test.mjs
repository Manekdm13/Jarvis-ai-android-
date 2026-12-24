import test from "node:test";
import assert from "node:assert/strict";
import { readOfficialPageWithWorkerEgress } from "../src/official_page_worker_egress.ts";

function resolver({ a = ["93.184.216.34"], aaaa = null } = {}) {
  return {
    resolve4: async () => a,
    resolve6: async () => {
      if (aaaa !== null) return aaaa;
      const error = new Error("no AAAA record");
      error.code = "ENODATA";
      throw error;
    },
  };
}

function textResponse(value, status = 200, headers = {}) {
  return new Response(value, {
    status,
    headers: { "content-type": "text/plain", ...headers },
  });
}

test("Worker egress validates A and AAAA and returns bounded public text through Cloudflare fetch", async () => {
  let aCalls = 0;
  let aaaaCalls = 0;
  let fetchCalls = 0;
  const result = await readOfficialPageWithWorkerEgress(
    "https://docs.example.com/terms#section",
    new AbortController().signal,
    {
      resolver: {
        resolve4: async () => { aCalls++; return ["93.184.216.34"]; },
        resolve6: async () => { aaaaCalls++; const error = new Error("no AAAA"); error.code = "ENODATA"; throw error; },
      },
      fetcher: async (input, init) => {
        fetchCalls++;
        assert.equal(String(input), "https://docs.example.com/terms");
        assert.equal(init.redirect, "manual");
        assert.equal(init.method, "GET");
        assert.equal(init.headers["Accept-Encoding"], "identity");
        return textResponse("  Terms\n  and conditions  ");
      },
    },
  );
  assert.deepEqual(result, {
    finalUrl: "https://docs.example.com/terms",
    httpStatus: 200,
    title: "",
    text: "Terms and conditions",
  });
  assert.equal(aCalls, 1);
  assert.equal(aaaaCalls, 1);
  assert.equal(fetchCalls, 1);
});

test("Worker DoH rejects truncated answer sets before fetching the source", async () => {
  let dnsCalls = 0;
  let fetchCalls = 0;
  const dnsFetcher = async (input) => {
    dnsCalls++;
    const type = new URL(String(input)).searchParams.get("type");
    return new Response(JSON.stringify({
      Status: 0,
      TC: true,
      Answer: type === "A" ? [{ type: 1, data: "93.184.216.34" }] : [],
    }), {
      status: 200,
      headers: { "content-type": "application/dns-json" },
    });
  };

  await assert.rejects(
    readOfficialPageWithWorkerEgress(
      "https://docs.example.com/terms",
      new AbortController().signal,
      {
        dnsFetcher,
        fetcher: async () => { fetchCalls++; return textResponse("must not run"); },
      },
    ),
    /truncated DNS answer set/i,
  );
  assert.equal(dnsCalls, 2);
  assert.equal(fetchCalls, 0);
});

test("Worker DoH rejects malformed address records instead of silently omitting them", async () => {
  let fetchCalls = 0;
  const dnsFetcher = async (input) => {
    const type = new URL(String(input)).searchParams.get("type");
    const payload = type === "A"
      ? { Status: 0, Answer: [{ type: 1, data: null }, { type: 1, data: "93.184.216.34" }] }
      : { Status: 0 };
    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { "content-type": "application/dns-json" },
    });
  };

  await assert.rejects(
    readOfficialPageWithWorkerEgress(
      "https://docs.example.com/terms",
      new AbortController().signal,
      {
        dnsFetcher,
        fetcher: async () => { fetchCalls++; return textResponse("must not run"); },
      },
    ),
    /malformed answer record/i,
  );
  assert.equal(fetchCalls, 0);
});

test("Worker egress rejects a mixed public/private DNS answer set before fetching", async () => {
  let fetchCalls = 0;
  await assert.rejects(
    readOfficialPageWithWorkerEgress(
      "https://docs.example.com/terms",
      new AbortController().signal,
      {
        resolver: resolver({ a: ["93.184.216.34"], aaaa: ["fd00::1"] }),
        fetcher: async () => { fetchCalls++; return textResponse("must not run"); },
      },
    ),
    /unsafe|non-public/i,
  );
  assert.equal(fetchCalls, 0);
});

test("same-host redirects are manually followed and DNS is revalidated for each hop", async () => {
  let dnsCalls = 0;
  let fetchCalls = 0;
  const result = await readOfficialPageWithWorkerEgress(
    "https://docs.example.com/start",
    new AbortController().signal,
    {
      resolver: {
        resolve4: async () => { dnsCalls++; return dnsCalls === 1 ? ["93.184.216.34"] : ["1.1.1.1"]; },
        resolve6: async () => { const error = new Error("no AAAA"); error.code = "ENODATA"; throw error; },
      },
      fetcher: async (input) => {
        fetchCalls++;
        if (fetchCalls === 1) {
          assert.equal(String(input), "https://docs.example.com/start");
          return new Response(null, { status: 302, headers: { location: "/final" } });
        }
        assert.equal(String(input), "https://docs.example.com/final");
        return textResponse("final page");
      },
    },
  );
  assert.equal(result.finalUrl, "https://docs.example.com/final");
  assert.equal(result.text, "final page");
  assert.equal(dnsCalls, 2);
  assert.equal(fetchCalls, 2);
});

test("cross-host, HTTP and non-default-port redirects fail before a second fetch", async () => {
  for (const location of [
    "https://evil.example.net/steal",
    "http://docs.example.com/insecure",
    "https://docs.example.com:8443/alternate",
  ]) {
    let calls = 0;
    await assert.rejects(
      readOfficialPageWithWorkerEgress(
        "https://docs.example.com/start",
        new AbortController().signal,
        {
          resolver: resolver(),
          fetcher: async () => {
            calls++;
            return new Response(null, { status: 302, headers: { location } });
          },
        },
      ),
      /same-host public HTTPS/i,
    );
    assert.equal(calls, 1);
  }
});

test("Worker egress rejects unsafe URL forms before DNS or fetch", async () => {
  let resolverCalls = 0;
  let fetchCalls = 0;
  for (const source of [
    "http://docs.example.com/",
    "https://127.0.0.1/",
    "https://[::1]/",
    "https://user:pass@docs.example.com/",
    "https://docs.example.com:8443/",
    "https://metadata.arpa/",
  ]) {
    await assert.rejects(
      readOfficialPageWithWorkerEgress(source, new AbortController().signal, {
        resolver: {
          resolve4: async () => { resolverCalls++; return ["93.184.216.34"]; },
          resolve6: async () => { const error = new Error("no AAAA"); error.code = "ENODATA"; throw error; },
        },
        fetcher: async () => { fetchCalls++; return textResponse("must not run"); },
      }),
    );
  }
  assert.equal(resolverCalls, 0);
  assert.equal(fetchCalls, 0);
});

test("Worker egress enforces the response byte limit while streaming", async () => {
  await assert.rejects(
    readOfficialPageWithWorkerEgress(
      "https://docs.example.com/large",
      new AbortController().signal,
      {
        resolver: resolver(),
        fetcher: async () => textResponse("x".repeat(1024 * 1024 + 1)),
      },
    ),
    /exceeds the byte limit/i,
  );
});

test("Worker egress rejects unsupported content types and non-success origin responses", async () => {
  await assert.rejects(
    readOfficialPageWithWorkerEgress(
      "https://docs.example.com/image",
      new AbortController().signal,
      {
        resolver: resolver(),
        fetcher: async () => new Response("png", { status: 200, headers: { "content-type": "image/png" } }),
      },
    ),
    /unsupported content type/i,
  );
  await assert.rejects(
    readOfficialPageWithWorkerEgress(
      "https://docs.example.com/failure",
      new AbortController().signal,
      {
        resolver: resolver(),
        fetcher: async () => textResponse("unavailable", 503),
      },
    ),
    /non-success status/i,
  );
});


test("Worker egress rejects globally reachable IANA special-purpose addresses during DNS preflight", async () => {
  for (const special of ["192.31.196.1", "192.52.193.1", "192.175.48.1", "2620:4f:8000::1"]) {
    let fetchCalls = 0;
    const resolver = {
      resolve4: async () => special.includes(":") ? ["93.184.216.34"] : [special],
      resolve6: async () => special.includes(":") ? [special] : [],
    };
    await assert.rejects(
      readOfficialPageWithWorkerEgress(
        "https://docs.example.com/terms",
        new AbortController().signal,
        { resolver, fetcher: async () => { fetchCalls++; return textResponse("must not run"); } },
      ),
      /unsafe|non-public/i,
      special,
    );
    assert.equal(fetchCalls, 0, special);
  }
});


test("Worker egress applies a total request timeout to DNS and page fetching", async () => {
  const outcome = await Promise.race([
    readOfficialPageWithWorkerEgress(
      "https://docs.example.com/slow",
      new AbortController().signal,
      {
        timeoutMs: 20,
        resolver: resolver(),
        fetcher: async (_input, init) => new Promise((_resolve, reject) => {
          init.signal.addEventListener("abort", () => reject(init.signal.reason), { once: true });
        }),
      },
    ).then(() => "resolved", () => "rejected"),
    new Promise((resolve) => setTimeout(() => resolve("still-pending"), 80)),
  ]);
  assert.equal(outcome, "rejected", "the source fetch must be cancelled by the total request deadline");
});
