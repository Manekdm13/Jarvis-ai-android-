import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { registerCoreTools } from "../src/core_tools.ts";
import { BrainToolRouter } from "../src/tool_router.ts";

function createRouter(webSearch) {
  const registry = new ToolRegistry();
  registerCoreTools(registry, webSearch);
  return new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
}

test("core calculator tool executes through Brain routing without elevated permissions", async () => {
  const router = createRouter();
  const result = await router.route(
    { tool: "math.calculate", input: { expression: "(12 + 8) * 2.5" } },
    { grantedScopes: [], requestId: "calc-1" },
  );
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.deepEqual(result.result.data, { expression: "(12 + 8) * 2.5", result: 50 });
  assert.equal(result.result.provenance.requestId, "calc-1");
});

test("calculator rejects division by zero and malformed expressions", async () => {
  const router = createRouter();
  for (const expression of ["1 / 0", "2 +", "1; process.exit()", "Infinity", "2 ** 4"]) {
    const result = await router.route(
      { tool: "math.calculate", input: { expression } },
      { grantedScopes: [] },
    );
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
});

test("calculator rejects oversized and non-string input", async () => {
  const router = createRouter();
  const long = await router.route(
    { tool: "math.calculate", input: { expression: "1+".repeat(101) } },
    { grantedScopes: [] },
  );
  const wrongType = await router.route(
    { tool: "math.calculate", input: { expression: 5 } },
    { grantedScopes: [] },
  );
  assert.equal(long.routed, true);
  assert.equal(long.result.ok, false);
  assert.equal(wrongType.routed, true);
  assert.equal(wrongType.result.ok, false);
});


import { extractExplicitMathExpression } from "../src/core_tools.ts";

test("only explicit calculator commands are intercepted from ordinary chat", () => {
  assert.equal(extractExplicitMathExpression("calculate (2 + 3) * 4"), "(2 + 3) * 4");
  assert.equal(extractExplicitMathExpression("  COMPUTE 12 / 3? "), "12 / 3");
  assert.equal(extractExplicitMathExpression("What is the weather today?"), null);
  assert.equal(extractExplicitMathExpression("Please explain arithmetic"), null);
  assert.equal(extractExplicitMathExpression("calculate " + "1+".repeat(120)), null);
});


test("read-only web search is registered only when a trusted browser adapter is supplied", async () => {
  const withoutBrowser = new ToolRegistry();
  registerCoreTools(withoutBrowser);
  assert.deepEqual(withoutBrowser.list().map((tool) => tool.name), ["math.calculate", "freelance.evaluate", "freelance.proposal.draft", "capabilities.assess", "scholarships.evaluate"]);

  const withBrowser = new ToolRegistry();
  registerCoreTools(withBrowser, async (query) => ({ query, results: [] }));
  assert.deepEqual(withBrowser.list().map((tool) => tool.name), ["math.calculate", "web.search", "freelance.discover", "scholarships.discover", "research.compare", "research.run", "freelance.evaluate", "freelance.proposal.draft", "capabilities.assess", "scholarships.evaluate"]);
});

test("Brain routes web search through the trusted adapter and returns source-bearing results", async () => {
  let observedQuery = "";
  let observedSignal;
  const router = createRouter(async (query, signal) => {
    observedQuery = query;
    observedSignal = signal;
    return {
      query,
      results: [
        { title: "Food safety guidance", url: "https://example.org/food-safety", snippet: "Official guidance." },
        { title: "Invalid insecure result", url: "http://example.org/insecure", snippet: "Must be filtered." },
        { title: "Invalid credential URL", url: "https://user:pass@example.org/private", snippet: "Must be filtered." },
      ],
    };
  });
  const result = await router.route(
    { tool: "web.search", input: { query: "latest food safety guidance" } },
    { grantedScopes: [], requestId: "search-1" },
  );
  assert.equal(result.routed, true);
  assert.equal(result.tool, "web.search");
  assert.equal(result.result.ok, true);
  assert.equal(observedQuery, "latest food safety guidance");
  assert.equal(observedSignal instanceof AbortSignal, true);
  assert.deepEqual(result.result.data.results, [
    { title: "Food safety guidance", url: "https://example.org/food-safety", snippet: "Official guidance." },
  ]);
  assert.equal(result.result.provenance.requestId, "search-1");
});

test("web search rejects malformed, oversized, and undeclared input fields before browsing", async () => {
  let calls = 0;
  const router = createRouter(async (query) => {
    calls += 1;
    return { query, results: [] };
  });
  for (const input of [
    {},
    { query: "x" },
    { query: "valid search", admin: true },
    { query: "q".repeat(301) },
    { query: 42 },
  ]) {
    const result = await router.route(
      { tool: "web.search", input },
      { grantedScopes: [] },
    );
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
  assert.equal(calls, 0);
});


test("Research Lab specialist runs through Brain mission routing and preserves verified source evidence", async () => {
  let observedQuery = "";
  const registry = new ToolRegistry();
  registerCoreTools(registry, async (query, signal) => {
    observedQuery = query;
    assert.equal(signal instanceof AbortSignal, true);
    return {
      query,
      results: [
        { title: "Food safety authority", url: "https://foodsafety.example.org/guidance", snippet: "Published guidance for food operators." },
        { title: "Insecure result", url: "http://unsafe.example.org/page", snippet: "Must not be returned." },
        { title: "Credential URL", url: "https://user:pass@private.example.org/page", snippet: "Must not be returned." },
      ],
    };
  });
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.routeMission({
    steps: [{ tool: "research.run", input: { query: "food safety authority guidance" } }],
  }, { grantedScopes: [], requestId: "research-lab-1" });

  assert.equal(result.routed, true);
  assert.equal(result.completed, true);
  assert.equal(observedQuery, "food safety authority guidance");
  assert.equal(result.results[0].tool, "research.run");
  assert.equal(result.results[0].result.ok, true);
  assert.deepEqual(result.results[0].result.data, {
    query: "food safety authority guidance",
    findings: [{
      title: "Food safety authority",
      url: "https://foodsafety.example.org/guidance",
      snippet: "Published guidance for food operators.",
    }],
    sourceCount: 1,
  });
  assert.equal(result.results[0].result.provenance.tool, "research.run");
  assert.equal(result.results[0].result.provenance.requestId, "research-lab-1:step-0");
});

test("Research Lab is not registered when the trusted browser adapter is absent", () => {
  const registry = new ToolRegistry();
  registerCoreTools(registry);
  assert.equal(registry.list().some((tool) => tool.name === "research.run"), false);
});


test("Research Lab comparison searches each dimension separately and preserves source groups", async () => {
  const calls = [];
  const router = createRouter(async (query) => {
    calls.push(query);
    return { query, results: [
      { title: query + " source", url: "https://" + (query.includes("A") ? "a" : "b") + ".example.org/report", snippet: "Evidence for " + query },
      { title: "Insecure", url: "http://unsafe.example.org", snippet: "Filtered" },
    ] };
  });
  const result = await router.route(
    { tool: "research.compare", input: { dimensions: ["Option A food safety", "Option B food safety"] } },
    { grantedScopes: [], requestId: "research-compare-1" },
  );
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.deepEqual(calls, ["Option A food safety", "Option B food safety"]);
  assert.deepEqual(result.result.data.comparisons.map((group) => group.dimension), calls);
  assert.deepEqual(result.result.data.comparisons.map((group) => group.sourceCount), [1, 1]);
  assert.equal(result.result.provenance.requestId, "research-compare-1");
});

test("Research Lab comparison rejects invalid dimensions before browsing", async () => {
  let calls = 0;
  const router = createRouter(async (query) => { calls += 1; return { query, results: [] }; });
  for (const dimensions of [["same topic", "same topic"], ["only one"], ["a", "valid dimension"], ["x".repeat(181), "another dimension"]]) {
    const result = await router.route({ tool: "research.compare", input: { dimensions } }, { grantedScopes: [] });
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
  assert.equal(calls, 0);
});


test("Scholarship Manager screens supplied opportunities without inventing missing eligibility", async () => {
  const router = createRouter();
  const result = await router.route({
    tool: "scholarships.evaluate",
    input: {
      profile: {
        nationality: "Pakistan",
        degreeLevel: "Master's",
        field: "Food Science",
        asOfDate: "2027-01-15",
      },
      opportunities: [
        {
          title: "Fully funded food science award",
          officialUrl: "https://funding.example.org/award",
          deadline: "2027-03-01",
          eligibleNationalities: ["Pakistan", "Bangladesh"],
          degreeLevels: ["Master's"],
          fields: ["Food Science", "Agriculture"],
          fundingCoverage: "full",
        },
        {
          title: "Ineligible undergraduate award",
          officialUrl: "https://funding.example.org/undergraduate",
          deadline: "2027-04-01",
          eligibleNationalities: ["Pakistan"],
          degreeLevels: ["Bachelor's"],
          fields: ["Food Science"],
          fundingCoverage: "partial",
        },
        {
          title: "Incomplete opportunity facts",
          officialUrl: "https://funding.example.org/incomplete",
          fundingCoverage: "unknown",
        },
      ],
    },
  }, { grantedScopes: [], requestId: "scholarship-screen-1" });

  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  const [eligible, ineligible, unknown] = result.result.data.evaluations;
  assert.equal(eligible.status, "matches_supplied_criteria");
  assert.equal(eligible.fundingCoverage, "full");
  assert.deepEqual(eligible.unknownCriteria, []);
  assert.equal(ineligible.status, "ineligible_on_supplied_criteria");
  assert.ok(ineligible.reasons.some((reason) => reason.includes("degree level does not match")));
  assert.equal(unknown.status, "needs_verification");
  assert.deepEqual(unknown.unknownCriteria, ["nationality", "degree level", "field of study", "deadline"]);
  assert.equal(result.result.provenance.requestId, "scholarship-screen-1");
});

test("Scholarship Manager rejects insecure URLs, malformed dates, and unknown input fields", async () => {
  const router = createRouter();
  const base = {
    profile: { nationality: "Pakistan", degreeLevel: "Master's", field: "Food Science", asOfDate: "2027-01-15" },
    opportunities: [{ title: "Award", officialUrl: "https://funding.example.org/award" }],
  };
  const invalidInputs = [
    { ...base, opportunities: [{ ...base.opportunities[0], officialUrl: "http://funding.example.org/award" }] },
    { ...base, opportunities: [{ ...base.opportunities[0], deadline: "2027-02-30" }] },
    { ...base, extra: true },
    { ...base, profile: { ...base.profile, asOfDate: "not-a-date" } },
  ];
  for (const input of invalidInputs) {
    const result = await router.route({ tool: "scholarships.evaluate", input }, { grantedScopes: [] });
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
});


test("Scholarship Manager discovers public candidates but labels them unverified", async () => {
  let observedQuery = "";
  const router = createRouter(async (query) => {
    observedQuery = query;
    return {
      query,
      results: [
        { title: "University funding page", url: "https://university.example.edu/funding", snippet: "Graduate awards and application details." },
        { title: "Insecure fake result", url: "http://university.example.edu/funding", snippet: "Must be filtered." },
      ],
    };
  });
  const result = await router.route({
    tool: "scholarships.discover",
    input: { nationality: "Pakistan", degreeLevel: "Master's", field: "Food Science" },
  }, { grantedScopes: [], requestId: "scholarship-discover-1" });

  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.match(observedQuery, /Pakistan.*Master's.*Food Science.*official/i);
  assert.equal(result.result.data.verification, "candidate_unverified");
  assert.equal(result.result.data.results.length, 1);
  assert.equal(result.result.data.results[0].url, "https://university.example.edu/funding");
  assert.match(result.result.data.limitation, /Confirm the awarding body/i);
  assert.equal(result.result.provenance.requestId, "scholarship-discover-1");
});

test("Scholarship Manager discovery rejects incomplete or extra profile fields", async () => {
  let calls = 0;
  const router = createRouter(async (query) => {
    calls += 1;
    return { query, results: [] };
  });
  for (const input of [
    { nationality: "Pakistan", degreeLevel: "Master's" },
    { nationality: "Pakistan", degreeLevel: "Master's", field: "Food Science", extra: true },
    { nationality: " ", degreeLevel: "Master's", field: "Food Science" },
  ]) {
    const result = await router.route({ tool: "scholarships.discover", input }, { grantedScopes: [] });
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
  assert.equal(calls, 0);
});


test("capability assessment reports real registered tools and missing real-world integrations", async () => {
  const router = createRouter();
  const result = await router.route({
    tool: "capabilities.assess",
    input: { goal: "Install Upwork, create an account, find freelance clients, apply for a job, submit work and receive payment" },
  }, { grantedScopes: [], requestId: "capability-gap-1" });
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  const data = result.result.data;
  assert.equal(data.goal.startsWith("Install Upwork"), true);
  const availableNames = data.availableTools.map((tool) => tool.name);
  assert.ok(availableNames.includes("capabilities.assess"));
  assert.ok(availableNames.includes("freelance.evaluate"));
  assert.ok(availableNames.includes("freelance.proposal.draft"));
  const names = data.capabilityGaps.map((item) => item.capability);
  assert.deepEqual(names, [
    "Android app acquisition",
    "External account lifecycle",
    "Freelance marketplace workflow",
    "External deliverable submission",
    "Financial account and payout workflow",
  ]);
  assert.ok(data.capabilityGaps.every((item) => item.status === "not_implemented" && item.nextStep.length > 10));
  assert.match(data.boundary, /not execution or permission/i);
});

test("capability assessment lists existing research tools when relevant", async () => {
  const router = createRouter(async (query) => ({ query, results: [] }));
  const result = await router.route({
    tool: "capabilities.assess",
    input: { goal: "Research and compare available public marketplace platform API documentation" },
  }, { grantedScopes: [] });
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.ok(result.result.data.availableTools.some((item) => item.name === "research.run"));
  assert.deepEqual(result.result.data.capabilityGaps, []);
});

test("capability assessment rejects malformed goals", async () => {
  const router = createRouter();
  for (const input of [{ goal: "" }, { goal: "ok" }, { goal: "Install apps", extra: true }, null]) {
    const result = await router.route({ tool: "capabilities.assess", input }, { grantedScopes: [] });
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
});


test("Freelance Marketplace discovers only public Upwork and Freelancer leads and marks them unverified", async () => {
  let observedQuery = "";
  const router = createRouter(async (query) => {
    observedQuery = query;
    return { query, results: [
      { title: "Food labeling project", url: "https://www.upwork.com/freelance-jobs/apply/food-labeling", snippet: "Prepare product labels." },
      { title: "Data project", url: "https://www.freelancer.com/projects/data-entry/sample", snippet: "Public project listing." },
      { title: "Unrelated job board", url: "https://example.org/jobs/food", snippet: "Must be filtered." },
      { title: "Insecure listing", url: "http://www.upwork.com/jobs/unsafe", snippet: "Must be filtered." },
    ] };
  });
  const result = await router.route({ tool: "freelance.discover",
    input: { skills: ["Food Science", "Excel", "Quality Assurance"], workSummary: "Food labeling, quality checks and technical documentation" },
  }, { grantedScopes: [], requestId: "freelance-discover-1" });
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.match(observedQuery, /site:upwork.com.*site:freelancer.com/s);
  assert.equal(result.result.data.verification, "candidate_unverified");
  assert.deepEqual(result.result.data.results.map((item) => item.title), ["Food labeling project", "Data project"]);
  assert.match(result.result.data.limitation, /has not signed in, contacted anyone/i);
  assert.equal(result.result.provenance.requestId, "freelance-discover-1");
});

test("Freelance Marketplace rejects incomplete, oversized, duplicate and undeclared profile input before browsing", async () => {
  let calls = 0;
  const router = createRouter(async (query) => { calls += 1; return { query, results: [] }; });
  for (const input of [
    { skills: [], workSummary: "A sufficiently long work summary" },
    { skills: ["Food Science"], workSummary: "short" },
    { skills: ["Food Science", "food science"], workSummary: "A sufficiently long work summary" },
    { skills: ["Food Science"], workSummary: "A sufficiently long work summary", submit: true },
  ]) {
    const result = await router.route({ tool: "freelance.discover", input }, { grantedScopes: [] });
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
  assert.equal(calls, 0);
});

test("Freelance fit screening returns transparent text overlap and explicit listing requirements", async () => {
  const router = createRouter();
  const result = await router.route({ tool: "freelance.evaluate", input: {
    jobTitle: "Food labeling and QA assistant",
    jobDescription: "Must have experience with food labeling, HACCP and Excel. Required experience with supplier documentation.",
    profileSkills: ["Food labeling", "HACCP", "Excel", "Python"],
    profileSummary: "Food Science and Technology undergraduate with coursework in food safety and food analysis.",
    relevantExperience: "",
  } }, { grantedScopes: [], requestId: "freelance-fit-1" });
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.status, "screened_not_verified");
  assert.equal(result.result.data.textMatchScore, 75);
  assert.deepEqual(result.result.data.matchedSkills, ["Food labeling", "HACCP", "Excel"]);
  assert.deepEqual(result.result.data.unmatchedProfileSkills, ["Python"]);
  assert.ok(result.result.data.explicitRequirements.length >= 1);
  assert.match(result.result.data.reviewWarnings.join(" "), /not proof of competence/i);
  assert.equal(result.result.provenance.requestId, "freelance-fit-1");
});

test("Freelance fit screening does not count partial-word substring matches", async () => {
  const router = createRouter();
  const result = await router.route({ tool: "freelance.evaluate", input: {
    jobTitle: "Content assistant",
    jobDescription: "The role values excellent communication and careful attention to detail.",
    profileSkills: ["Excel", "communication"],
    profileSummary: "A profile summary with enough detail.",
    relevantExperience: "",
  } }, { grantedScopes: [], requestId: "freelance-fit-boundaries-1" });
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.deepEqual(result.result.data.matchedSkills, ["communication"]);
  assert.deepEqual(result.result.data.unmatchedProfileSkills, ["Excel"]);
});

test("Freelance fit screening rejects malformed and duplicate profile skills before execution", async () => {
  const router = createRouter();
  const input = { jobTitle: "A suitable job", jobDescription: "A description that is long enough for validation.", profileSkills: ["Excel", " excel "], profileSummary: "A profile summary with enough detail.", relevantExperience: "" };
  const result = await router.route({ tool: "freelance.evaluate", input }, { grantedScopes: [] });
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, false);
});

test("Freelance proposal drafting uses only supplied facts and requires review", async () => {
  const router = createRouter();
  const result = await router.route({ tool: "freelance.proposal.draft", input: {
    jobTitle: "Food label review and formatting",
    jobDescription: "Review ingredient declarations and format product labels to supplied requirements.",
    profileSummary: "Food Science and Technology undergraduate with coursework in food safety, HACCP and food analysis.",
    relevantExperience: "",
  } }, { grantedScopes: [], requestId: "proposal-draft-1" });
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.status, "draft_for_user_review");
  assert.match(result.result.data.proposal, /Food Science and Technology undergraduate/);
  assert.match(result.result.data.proposal, /Review ingredient declarations/);
  assert.match(result.result.data.proposal, /\[Add a real example/);
  assert.doesNotMatch(result.result.data.proposal, /10 years|certified expert|completed 100 projects/i);
  assert.match(result.result.data.safety, /Nothing has been sent/);
  assert.equal(result.result.provenance.requestId, "proposal-draft-1");
});

test("Freelance proposal drafting rejects missing listing or profile facts", async () => {
  const router = createRouter();
  const invalid = [
    { jobTitle: "A valid job", jobDescription: "This description is long enough to pass validation.", profileSummary: "A profile summary long enough.", relevantExperience: "", extra: true },
    { jobTitle: "x", jobDescription: "This description is long enough to pass validation.", profileSummary: "A profile summary long enough.", relevantExperience: "" },
    { jobTitle: "A valid job", jobDescription: "This description is long enough to pass validation.", profileSummary: " ", relevantExperience: "" },
  ];
  for (const input of invalid) {
    const result = await router.route({ tool: "freelance.proposal.draft", input }, { grantedScopes: [] });
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
});


test("capability assessment keeps the incomplete marketplace workflow visible when proposal drafting exists", async () => {
  const router = createRouter();
  const result = await router.route({
    tool: "capabilities.assess",
    input: { goal: "Draft a truthful proposal for a supplied freelance job" },
  }, { grantedScopes: [], requestId: "proposal-capability-1" });
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.ok(result.result.data.availableTools.some((item) => item.name === "freelance.proposal.draft"));
  assert.deepEqual(result.result.data.capabilityGaps.map((item) => item.capability), ["Freelance marketplace workflow"]);
});


test("every registered production core specialist declares a postcondition verifier", () => {
  for (const webSearch of [undefined, async (query) => ({ query, results: [] })]) {
    const registry = new ToolRegistry();
    registerCoreTools(registry, webSearch);
    const missing = registry.list()
      .filter((tool) => !tool.hasPostconditionVerifier)
      .map((tool) => tool.name);
    assert.deepEqual(missing, []);
  }
});
