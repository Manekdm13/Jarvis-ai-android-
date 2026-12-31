import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { BrainToolRouter } from "../src/tool_router.ts";
import {
  installTrustedOfficialPageRequestGuard,
  isAllowedOfficialSourceRequest,
  registerIncomeSourceVerificationTool,
} from "../src/income_source_verification_tool.ts";

function createRouter(search, readPage = async (url) => ({ finalUrl: url, httpStatus: 200, title: "Official eligibility and payouts", text: "Pakistan residents may register subject to identity checks. Supported payout methods and service fees are listed in this official help article. Applicants must follow the current platform terms." })) {
  const registry = new ToolRegistry();
  registerIncomeSourceVerificationTool(registry, search, readPage);
  return new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
}

const input = {
  country: "Pakistan",
  candidates: [
    { title: "Freelance project", url: "https://www.upwork.com/jobs/example" },
    { title: "Remote role", url: "https://www.linkedin.com/jobs/view/example" },
  ],
};

test("income source verification finds same-provider eligibility sources but never claims verification", async () => {
  const queries = [];
  const router = createRouter(async (query) => {
    queries.push(query);
    if (query.includes("upwork.com")) return { query, results: [
      { title: "Upwork eligibility", url: "https://support.upwork.com/hc/en-us/articles/eligibility", snippet: "Country and account requirements" },
      { title: "Upwork payment methods", url: "https://www.upwork.com/resources/payment-options", snippet: "Payout options" },
      { title: "Lookalike domain", url: "https://upwork.com.fake.example/eligibility", snippet: "Must be excluded" },
      { title: "Insecure page", url: "http://www.upwork.com/fees", snippet: "Must be excluded" },
    ] };
    return { query, results: [
      { title: "Third-party job blog", url: "https://jobs-advice.example/linkedin-payouts", snippet: "Not an official source" },
    ] };
  });
  const result = await router.route(
    { tool: "income.opportunities.verify.sources", input },
    { grantedScopes: [], requestId: "income-verify-1" },
  );
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.verification, "official_sources_unverified");
  assert.equal(result.result.data.candidates[0].status, "official_pages_read_unverified");
  assert.equal(result.result.data.candidates[0].sources[0].pageRead, "read");
  assert.match(result.result.data.candidates[0].sources[0].evidenceExcerpt, /Pakistan residents/);
  assert.deepEqual(result.result.data.candidates[0].sources[0].reviewSignals, {
    countryMentioned: true,
    eligibilityLanguageFound: true,
    payoutLanguageFound: true,
    feeLanguageFound: true,
    termsLanguageFound: true,
  });
  assert.equal(result.result.data.candidates[0].sources[0].httpStatus, 200);
  assert.deepEqual(result.result.data.candidates[0].sources.map((source) => source.url), [
    "https://support.upwork.com/hc/en-us/articles/eligibility",
    "https://www.upwork.com/resources/payment-options",
  ]);
  assert.equal(result.result.data.candidates[1].status, "no_official_source_found");
  assert.equal(result.result.data.candidates[1].sources.length, 0);
  assert.equal(queries.length, 2);
  assert.ok(queries.every((query) => /Pakistan/.test(query) && /eligibility payout payment methods fees/.test(query)));
  assert.equal(result.result.data.limitations.length, 6);
  assert.match(result.result.data.limitations.join(" "), /does not pin DNS/i);
});

test("income source verification accepts official PeoplePerHour help and payout pages", async () => {
  const router = createRouter(async (query) => ({
    query,
    results: [
      {
        title: "PeoplePerHour payment methods",
        url: "https://support.peopleperhour.com/hc/en-us/articles/payment-methods",
        snippet: "Official payout and withdrawal options",
      },
    ],
  }));
  const result = await router.route(
    {
      tool: "income.opportunities.verify.sources",
      input: {
        country: "Pakistan",
        candidates: [{ title: "PeoplePerHour marketplace", url: "https://www.peopleperhour.com/freelance-jobs" }],
      },
    },
    { grantedScopes: [], requestId: "income-verify-pph" },
  );
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.candidates[0].status, "official_pages_read_unverified");
  assert.equal(result.result.data.candidates[0].sources[0].url, "https://support.peopleperhour.com/hc/en-us/articles/payment-methods");
  assert.equal(result.result.data.verification, "official_sources_unverified");
});

test("income source verification rejects unsafe or malformed candidate input before searching", async () => {
  let calls = 0;
  const router = createRouter(async (query) => { calls += 1; return { query, results: [] }; });
  const invalid = [
    { ...input, country: " " },
    { ...input, candidates: [] },
    { ...input, candidates: [...input.candidates, ...input.candidates, ...input.candidates] },
    { ...input, candidates: [{ title: "Unsafe", url: "http://upwork.com" }] },
    { ...input, candidates: [{ title: "Credential URL", url: "https://user:pass@upwork.com" }] },
    { ...input, candidates: [{ title: "Lookalike provider", url: "https://upwork.com.fake.example/jobs" }] },
    { ...input, candidates: [{ title: "PeoplePerHour lookalike suffix", url: "https://peopleperhour.com.fake.example/jobs" }] },
    { ...input, candidates: [{ title: "PeoplePerHour lookalike prefix", url: "https://evilpeopleperhour.com/jobs" }] },
    { ...input, extra: true },
  ];
  for (const value of invalid) {
    const result = await router.route(
      { tool: "income.opportunities.verify.sources", input: value },
      { grantedScopes: [] },
    );
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
  assert.equal(calls, 0);
});

test("income source verification rejects cross-provider redirects and keeps excerpts unverified", async () => {
  const router = createRouter(
    async (query) => ({ query, results: [
      { title: "Official-looking page", url: "https://support.upwork.com/eligibility", snippet: "Eligibility" },
    ] }),
    async () => ({ finalUrl: "https://unrelated.example/redirect", httpStatus: 200, title: "Redirect", text: "This must not be trusted." }),
  );
  const result = await router.route(
    { tool: "income.opportunities.verify.sources", input: { ...input, candidates: [input.candidates[0]] } },
    { grantedScopes: [], requestId: "income-verify-redirect" },
  );
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.verification, "official_sources_unverified");
  assert.equal(result.result.data.candidates[0].status, "official_source_candidates_found");
  assert.equal(result.result.data.candidates[0].sources[0].pageRead, "rejected_redirect");
  assert.equal(result.result.data.candidates[0].sources[0].evidenceExcerpt, "");
});

test("income source verification isolates provider failures and preserves honest status", async () => {
  const router = createRouter(async (query) => {
    if (query.includes("upwork.com")) throw new Error("provider timeout");
    return { query, results: [] };
  });
  const result = await router.route(
    { tool: "income.opportunities.verify.sources", input },
    { grantedScopes: [] },
  );
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.candidates[0].status, "search_unavailable");
  assert.equal(result.result.data.candidates[1].status, "no_official_source_found");
  assert.equal(result.result.data.verification, "official_sources_unverified");
});


test("source review signals are conservative keyword hints, not country eligibility decisions", async () => {
  const router = createRouter(
    async (query) => ({ query, results: [
      { title: "Official general help", url: "https://support.upwork.com/hc/en-us/articles/general-help", snippet: "Account help" },
    ] }),
    async (url) => ({
      finalUrl: url,
      httpStatus: 200,
      title: "General help",
      text: "This page describes how to update a profile photo and notification preferences.",
    }),
  );
  const result = await router.route(
    { tool: "income.opportunities.verify.sources", input: { ...input, candidates: [input.candidates[0]] } },
    { grantedScopes: [], requestId: "income-review-signals-empty" },
  );
  assert.equal(result.result.ok, true);
  assert.deepEqual(result.result.data.candidates[0].sources[0].reviewSignals, {
    countryMentioned: false,
    eligibilityLanguageFound: false,
    payoutLanguageFound: false,
    feeLanguageFound: false,
    termsLanguageFound: false,
  });
  assert.equal(result.result.data.verification, "official_sources_unverified");
  assert.match(result.result.data.limitations.join(" "), /does not mean the country is supported/i);
});


test("official source request policy allows HTTPS requests within the same provider family", () => {
  const source = "https://support.peopleperhour.com/hc/en-us/articles/payment-methods";
  for (const request of [
    source,
    "https://support.peopleperhour.com/assets/help.css",
    "https://www.peopleperhour.com/freelance-jobs",
    "https://peopleperhour.com/legal/terms",
  ]) {
    assert.equal(isAllowedOfficialSourceRequest(source, request), true, request);
  }
});

test("official source request policy blocks cross-provider, insecure, local and unusual-port destinations", () => {
  const source = "https://support.peopleperhour.com/hc/en-us/articles/payment-methods";
  assert.equal(isAllowedOfficialSourceRequest("https://127.0.0.1/", "https://127.0.0.1/"), false);
  assert.equal(isAllowedOfficialSourceRequest("https://[::1]/", "https://[::1]/"), false);
  for (const request of [
    "https://attacker.example/steal",
    "https://peopleperhour.com.attacker.example/redirect",
    "http://support.peopleperhour.com/insecure",
    "https://user:pass@support.peopleperhour.com/credentialed",
    "https://localhost/admin",
    "https://internal.local/admin",
    "https://service.internal/admin",
    "https://host.test/admin",
    "https://127.0.0.1/admin",
    "https://169.254.169.254/latest/meta-data",
    "https://[::1]/admin",
    "https://support.peopleperhour.com:8443/admin",
    "https://static.peopleperhour.com/assets/help.js",
    "https://tenant.peopleperhour.com/private",
    "file:///etc/passwd",
    "data:text/html,unsafe",
  ]) {
    assert.equal(isAllowedOfficialSourceRequest(source, request), false, request);
  }
});

test("browser request guard aborts cross-provider redirects and third-party subresources before fetch", async () => {
  const handlers = new Map();
  let interceptionEnabled = false;
  const page = {
    async setRequestInterception(enabled) {
      interceptionEnabled = enabled;
    },
    on(event, handler) {
      handlers.set(event, handler);
    },
  };
  const source = "https://support.upwork.com/hc/en-us/articles/eligibility";
  await installTrustedOfficialPageRequestGuard(page, source);
  assert.equal(interceptionEnabled, true);
  assert.equal(typeof handlers.get("request"), "function");

  async function dispatch(url) {
    const outcome = { continued: false, aborted: false, abortReason: null };
    const request = {
      url: () => url,
      async continue() {
        outcome.continued = true;
      },
      async abort(reason) {
        outcome.aborted = true;
        outcome.abortReason = reason;
      },
    };
    await handlers.get("request")(request);
    return outcome;
  }

  assert.deepEqual(await dispatch("https://support.upwork.com/assets/help.css"), {
    continued: true, aborted: false, abortReason: null,
  });
  assert.deepEqual(await dispatch("https://www.upwork.com/terms"), {
    continued: true, aborted: false, abortReason: null,
  });
  assert.deepEqual(await dispatch("https://attacker.example/collect"), {
    continued: false, aborted: true, abortReason: "blockedbyclient",
  });
  assert.deepEqual(await dispatch("http://169.254.169.254/latest/meta-data"), {
    continued: false, aborted: true, abortReason: "blockedbyclient",
  });
});

test("browser request guard refuses an unsafe initial source URL before enabling navigation", async () => {
  let enabled = false;
  const page = {
    async setRequestInterception(value) {
      enabled = value;
    },
    on() {
      throw new Error("No request handler should be installed for an unsafe URL.");
    },
  };
  await assert.rejects(
    installTrustedOfficialPageRequestGuard(page, "http://127.0.0.1/admin"),
    /public HTTPS provider URL/,
  );
  assert.equal(enabled, false);
});
