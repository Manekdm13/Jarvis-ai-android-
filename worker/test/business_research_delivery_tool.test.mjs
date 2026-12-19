import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { BrainToolRouter } from "../src/tool_router.ts";
import { registerBusinessResearchDeliveryTool } from "../src/business_research_delivery_tool.ts";

const pageText = "Acme Foods is a food packaging supplier serving\nmanufacturers in Faisalabad, Pakistan. CEO: Amina Khan. Head of Sales: Bilal Ahmed. Contact our sales team at sales@acmefoods.example or call +92 41 12345678 for business enquiries and product information. mailto:info@acmefoods.example tel:+92 41 12345678 contact@bad..example";

test("business research returns source-linked candidates and a validated CSV", async () => {
  const registry = new ToolRegistry();
  let searchCalls = 0;
  registerBusinessResearchDeliveryTool(
    registry,
    async (query) => {
      searchCalls++;
      return ({
      query,
      results: [
        { title: "Acme Foods", url: "https://acmefoods.example/contact", snippet: "Food packaging supplier" },
        { title: "Acme Foods duplicate", url: "https://www.acmefoods.example/about", snippet: "Duplicate domain" },
        { title: "Beta Packaging", url: "https://betapackaging.example/contact", snippet: "Packaging company" },
      ],
    });
    },
    async (url) => ({
      finalUrl: url,
      httpStatus: 200,
      title: url.includes("acmefoods") ? '=HYPERLINK("https://evil.example","Acme Foods")' : "Contact Us Page",
      text: pageText,
    }),
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "food packaging",
      targetMarket: "Faisalabad manufacturers",
      country: "Pakistan",
      maxLeads: 5,
    } },
    { grantedScopes: [], requestId: "business-research-test" },
  );

  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  const data = result.result.data;
  assert.equal(data.status, "research_candidates_unverified");
  assert.equal(data.leads.length, 2);
  assert.equal(data.leads[1].company, "Beta Packaging");
  assert.equal(data.leads[1].sourceTitle, "Contact Us Page");
  assert.equal(data.quality.pagesRead, 2);
  assert.ok(!data.leads[0].evidenceExcerpt.includes("\n"));
  assert.equal(data.quality.discovered, 2);
  assert.equal(data.quality.pagesAttempted, 2);
  assert.equal(data.quality.unreadable, 0);
  assert.equal(data.quality.rejectedRedirects, 0);
  assert.equal(data.quality.withPublicBusinessEmail, 2);
  assert.equal(searchCalls, 4);
  assert.equal(data.quality.duplicateWebsitesRemoved, 2);
  assert.ok(data.leads[0].publicBusinessEmails.includes("sales@acmefoods.example"));
  assert.ok(data.leads[0].publicBusinessEmails.includes("info@acmefoods.example"));
  assert.ok(!data.leads[0].publicBusinessEmails.includes("contact@bad..example"));
  assert.ok(data.leads[0].publicBusinessPhones.some((phone) => phone.includes("+92 41 12345678")));
  assert.ok(data.csv.includes('"\'=HYPERLINK'));
  assert.deepEqual(data.leads[0].publicDecisionMakers, [
    { name: "Amina Khan", role: "CEO" },
    { name: "Bilal Ahmed", role: "Head of Sales" },
  ]);
  assert.equal(data.leads[0].relevanceScore, 100);
  assert.ok(data.leads[0].matchedTerms.includes("faisalabad"));
  assert.ok(data.csv.includes('"Company","Website","Public business email"'));
  assert.ok(data.csv.includes("https://acmefoods.example/contact"));
  assert.ok(data.limitations.some((item) => /human must review/i.test(item)));
});

test("business research rejects redirects to unrelated hosts and marks unreadable pages", async () => {
  const registry = new ToolRegistry();
  registerBusinessResearchDeliveryTool(
    registry,
    async (query) => ({
      query,
      results: [
        { title: "Redirected Listing", url: "https://original.example/company", snippet: "" },
        { title: "Unreadable Company", url: "https://unreadable.example/contact", snippet: "" },
      ],
    }),
    async (url) => url.includes("original")
      ? { finalUrl: "https://unrelated.example/landing", httpStatus: 200, title: "Redirect", text: pageText }
      : { finalUrl: url, httpStatus: 503, title: "Unavailable", text: "" },
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "software",
      targetMarket: "small businesses",
      country: "Pakistan",
      maxLeads: 2,
    } },
    { grantedScopes: [], requestId: "business-research-boundaries" },
  );

  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.leads.length, 0);
  assert.deepEqual(result.result.data.failedCandidates.map((lead) => lead.status), [
    "rejected_redirect",
    "unreadable",
  ]);
  assert.equal(result.result.data.quality.pagesRead, 0);
  assert.equal(result.result.data.quality.discovered, 0);
  assert.equal(result.result.data.quality.pagesAttempted, 2);
  assert.equal(result.result.data.quality.unreadable, 1);
  assert.equal(result.result.data.quality.rejectedRedirects, 1);
  assert.ok(result.result.data.leads.every((lead) => lead.publicBusinessEmails.length === 0));
  assert.ok(!result.result.data.csv.includes("Redirected Listing"));
  assert.ok(!result.result.data.csv.includes("Unreadable Company"));
});


test("business research continues past unreadable sites to fill the requested readable lead count", async () => {
  const registry = new ToolRegistry();
  registerBusinessResearchDeliveryTool(
    registry,
    async (query) => ({
      query,
      results: [
        { title: "Bad One", url: "https://bad-one.example/contact", snippet: "Food packaging" },
        { title: "Bad Two", url: "https://bad-two.example/contact", snippet: "Food packaging" },
        { title: "Good One", url: "https://good-one.example/contact", snippet: "Food packaging" },
        { title: "Good Two", url: "https://good-two.example/contact", snippet: "Food packaging" },
      ],
    }),
    async (url) => url.includes("bad-")
      ? { finalUrl: url, httpStatus: 503, title: "Unavailable", text: "" }
      : { finalUrl: url, httpStatus: 200, title: url.includes("good-one") ? "Good One" : "Good Two", text: pageText },
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "food packaging",
      targetMarket: "Faisalabad manufacturers",
      country: "Pakistan",
      maxLeads: 2,
    } },
    { grantedScopes: [], requestId: "business-research-retry-unreadable" },
  );

  assert.equal(result.result.ok, true);
  assert.deepEqual(result.result.data.leads.map((lead) => lead.company), ["Good One", "Good Two"]);
  assert.equal(result.result.data.failedCandidates.length, 2);
  assert.equal(result.result.data.quality.discovered, 2);
  assert.equal(result.result.data.quality.pagesAttempted, 4);
  assert.equal(result.result.data.quality.pagesRead, 2);
  assert.equal(result.result.data.quality.unreadable, 2);
  assert.ok(result.result.data.csv.includes("Good One"));
  assert.ok(!result.result.data.csv.includes("Bad One"));
});



test("business research rejects redirects from a company subdomain to its parent domain", async () => {
  const registry = new ToolRegistry();
  registerBusinessResearchDeliveryTool(
    registry,
    async (query) => ({
      query,
      results: [{ title: "Subdomain Listing", url: "https://sales.example.com/contact", snippet: "Company contact" }],
    }),
    async () => ({
      finalUrl: "https://example.com/",
      httpStatus: 200,
      title: "Parent domain",
      text: pageText,
    }),
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "software",
      targetMarket: "small businesses",
      country: "Pakistan",
      maxLeads: 1,
    } },
    { grantedScopes: [], requestId: "business-research-parent-redirect" },
  );
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.leads.length, 0);
  assert.equal(result.result.data.failedCandidates[0].status, "rejected_redirect");
});

test("business research rejects nonstandard HTTPS ports before browser navigation", async () => {
  const registry = new ToolRegistry();
  let pageReads = 0;
  registerBusinessResearchDeliveryTool(
    registry,
    async (query) => ({
      query,
      results: [{ title: "Suspicious Port", url: "https://public.example:8443/contact", snippet: "Business contact" }],
    }),
    async (url) => {
      pageReads++;
      return { finalUrl: url, httpStatus: 200, title: "Should not read", text: pageText };
    },
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "software",
      targetMarket: "small businesses",
      country: "Pakistan",
      maxLeads: 1,
    } },
    { grantedScopes: [], requestId: "business-research-port-boundary" },
  );
  assert.equal(result.result.ok, true);
  assert.equal(pageReads, 0);
  assert.equal(result.result.data.leads.length, 0);
  assert.equal(result.result.data.quality.pagesAttempted, 0);
});


test("business research fails clearly when source-page rate limits are reached", async () => {
  const registry = new ToolRegistry();
  registerBusinessResearchDeliveryTool(
    registry,
    async (query) => ({
      query,
      results: [{ title: "Acme Foods", url: "https://acmefoods.example/contact", snippet: "Food packaging" }],
    }),
    async () => { throw new Error("Public source page-read rate limit reached for this network."); },
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "food packaging",
      targetMarket: "Faisalabad",
      country: "Pakistan",
      maxLeads: 1,
    } },
    { grantedScopes: [], requestId: "business-research-rate-limit" },
  );
  assert.equal(result.result.ok, false);
  assert.match(result.result.error, /rate limit/i);
});


test("business research strips tracking URLs and rejects credential-bearing search links", async () => {
  const registry = new ToolRegistry();
  const readUrls = [];
  registerBusinessResearchDeliveryTool(
    registry,
    async (query) => ({
      query,
      results: [
        { title: "Credential URL", url: "https://private.example/contact?access_token=secret", snippet: "Business contact" },
        { title: "Localhost URL", url: "https://localhost/contact", snippet: "Business contact" },
        { title: "IP URL", url: "https://127.0.0.1/contact", snippet: "Business contact" },
        { title: "Acme Foods", url: "https://acmefoods.example/contact?utm_source=search#contact", snippet: "Food packaging supplier" },
      ],
    }),
    async (url) => {
      readUrls.push(url);
      return { finalUrl: url, httpStatus: 200, title: "Acme Foods", text: pageText };
    },
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "food packaging",
      targetMarket: "Faisalabad manufacturers",
      country: "Pakistan",
      maxLeads: 1,
    } },
    { grantedScopes: [], requestId: "business-research-url-hygiene" },
  );
  assert.equal(result.result.ok, true);
  assert.equal(readUrls.length, 1);
  assert.equal(readUrls[0], "https://acmefoods.example/contact");
  assert.equal(result.result.data.leads[0].sourceUrl, "https://acmefoods.example/contact");
});



test("business research accepts a correctly scoped short-lived CSV bearer artifact", async () => {
  const registry = new ToolRegistry();
  const artifactId = "123e4567-e89b-42d3-a456-426614174000";
  registerBusinessResearchDeliveryTool(
    registry,
    async (query) => ({
      query,
      results: [{ title: "Acme Foods", url: "https://acmefoods.example/contact", snippet: "Food packaging" }],
    }),
    async (url) => ({ finalUrl: url, httpStatus: 200, title: "Acme Foods", text: pageText }),
    async () => ({
      id: artifactId,
      filename: "food-packaging.csv",
      downloadUrl: "https://jarvis.example/v1/artifacts/" + artifactId + "?token=" + "a".repeat(43),
      createdAt: "2026-12-19T00:00:00.000Z",
      expiresAt: "2026-12-26T00:00:00.000Z",
    }),
    "https://jarvis.example",
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "food packaging",
      targetMarket: "Faisalabad manufacturers",
      country: "Pakistan",
      maxLeads: 1,
    } },
    { grantedScopes: [], requestId: "business-research-artifact-url-valid" },
  );
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.artifact.id, artifactId);
});

test("business research rejects artifact links that do not target the exact bearer download route", async () => {
  const registry = new ToolRegistry();
  registerBusinessResearchDeliveryTool(
    registry,
    async (query) => ({
      query,
      results: [{ title: "Acme Foods", url: "https://acmefoods.example/contact", snippet: "Food packaging" }],
    }),
    async (url) => ({ finalUrl: url, httpStatus: 200, title: "Acme Foods", text: pageText }),
    async () => ({
      id: "123e4567-e89b-42d3-a456-426614174000",
      filename: "acme-foods.csv",
      downloadUrl: "https://acmefoods.example/not-the-artifact?token=" + "a".repeat(43),
      createdAt: "2026-12-19T00:00:00.000Z",
      expiresAt: "2026-12-26T00:00:00.000Z",
    }),
    "https://jarvis.example",
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "food packaging",
      targetMarket: "Faisalabad manufacturers",
      country: "Pakistan",
      maxLeads: 1,
    } },
    { grantedScopes: [], requestId: "business-research-artifact-url-guard" },
  );
  assert.equal(result.result.ok, false);
  assert.match(result.result.error, /verification/i);
});

test("business research input rejects unsafe or excessive requests", async () => {
  const registry = new ToolRegistry();
  registerBusinessResearchDeliveryTool(registry, async (query) => ({ query, results: [] }),
    async (url) => ({ finalUrl: url, httpStatus: 200, title: "x", text: pageText }));
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "x",
      targetMarket: "x",
      country: "Pakistan",
      maxLeads: 50,
    } },
    { grantedScopes: [], requestId: "business-research-invalid" },
  );
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, false);
});


test("business research keeps CSV output when durable artifact storage is unavailable", async () => {
  const registry = new ToolRegistry();
  registerBusinessResearchDeliveryTool(
    registry,
    async (query) => ({
      query,
      results: [{ title: "Acme Foods", url: "https://acmefoods.example/contact", snippet: "Food packaging supplier" }],
    }),
    async (url) => ({ finalUrl: url, httpStatus: 200, title: "Acme Foods", text: pageText }),
    async () => { throw new Error("income_artifacts table is not yet migrated"); },
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "food packaging",
      targetMarket: "Faisalabad",
      country: "Pakistan",
      maxLeads: 1,
    } },
    { grantedScopes: [], requestId: "business-research-artifact-fallback" },
  );
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.artifact, null);
  assert.match(result.result.data.csv, /Acme Foods/);
  assert.ok(result.result.data.limitations.some((item) => /write check failed/.test(item)));
});


test("business research rejects artifact bearer links hosted outside the configured Worker origin", async () => {
  const registry = new ToolRegistry();
  const artifactId = "123e4567-e89b-42d3-a456-426614174000";
  registerBusinessResearchDeliveryTool(
    registry,
    async (query) => ({ query, results: [{ title: "Acme Foods", url: "https://acmefoods.example/contact", snippet: "Food packaging" }] }),
    async (url) => ({ finalUrl: url, httpStatus: 200, title: "Acme Foods", text: pageText }),
    async () => ({
      id: artifactId,
      filename: "acme-foods.csv",
      downloadUrl: "https://attacker.example/v1/artifacts/" + artifactId + "?token=" + "a".repeat(43),
      createdAt: "2026-12-19T00:00:00.000Z",
      expiresAt: "2026-12-26T00:00:00.000Z",
    }),
    "https://jarvis.example",
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "business.research.deliver", input: {
      industry: "food packaging", targetMarket: "Faisalabad manufacturers", country: "Pakistan", maxLeads: 1,
    } },
    { grantedScopes: [], requestId: "business-research-artifact-origin-guard" },
  );
  assert.equal(result.result.ok, false);
  assert.match(result.result.error, /verification/i);
});
