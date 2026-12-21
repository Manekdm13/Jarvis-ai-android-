import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { registerIncomeWritingArtifactTool } from "../src/income_writing_artifact_tool.ts";

const validContent = [
  "A carefully developed opening paragraph introduces the subject and explains the central question in clear language.",
  "The next paragraph develops the main argument with specific detail, context and a logical transition to the evidence.",
  "A third paragraph considers a different perspective and explains why the distinction matters to the reader.",
  "The final paragraph draws the discussion together and gives the reader a clear conclusion grounded in the preceding points. It also explains the practical implications, acknowledges remaining uncertainty and closes with a concise takeaway for the intended audience.",
].join("\n\n");

test("writing artifact creates a protected TXT deliverable after structural checks", async () => {
  let created;
  const registry = new ToolRegistry();
  registerIncomeWritingArtifactTool(registry, async (filename, content) => {
    created = { filename, content };
    return {
      id: "123e4567-e89b-42d3-a456-426614174000",
      filename: "a-clear-essay.txt",
      downloadUrl: "https://jarvis.example/v1/artifacts/123e4567-e89b-42d3-a456-426614174000?token=" + "a".repeat(43),
      createdAt: "2026-12-21T00:00:00.000Z",
      expiresAt: "2026-12-28T00:00:00.000Z",
    };
  });
  const result = await registry.execute("income.writing.artifact.create", {
    title: "A Clear Essay",
    kind: "essay",
    content: validContent,
    provided_reference_urls: ["https://example.org/source"],
  }, { grantedScopes: [] });
  assert.equal(result.ok, true);
  assert.equal(result.data.status, "structural_quality_passed");
  assert.equal(result.data.quality.factualVerification, "not_performed");
  assert.equal(result.data.sourceProvenance.status, "provided_references_only");
  assert.deepEqual(result.data.sourceProvenance.consultedSources, []);
  assert.deepEqual(result.data.providedReferenceUrls, ["https://example.org/source"]);
  assert.equal(result.data.sourceProvenance.status, "provided_references_only");
  assert.deepEqual(result.data.sourceProvenance.consultedSources, []);
  assert.deepEqual(result.data.providedReferenceUrls, ["https://example.org/source"]);
  assert.equal(created.filename, "A Clear Essay.txt");
  assert.equal(created.content.endsWith("\n"), true);
  assert.match(created.content, /Sources\n\[1\] https:\/\/example\.org\/source/);
});

test("writing artifact rejects duplicate paragraphs and unresolved placeholders", async () => {
  const registry = new ToolRegistry();
  registerIncomeWritingArtifactTool(registry, async () => { throw new Error("must not create"); });
  const duplicated = Array(4).fill(validContent.split("\n\n")[0]).join("\n\n");
  const repeated = await registry.execute("income.writing.artifact.create", {
    title: "Repeated", kind: "article", content: duplicated,
  }, { grantedScopes: [] });
  assert.equal(repeated.ok, false);
  assert.match(repeated.error, /repeated paragraphs/i);

  const placeholder = await registry.execute("income.writing.artifact.create", {
    title: "Draft", kind: "essay", content: validContent + "\n\nTODO: verify the claim.",
  }, { grantedScopes: [] });
  assert.equal(placeholder.ok, false);
  assert.match(placeholder.error, /structural quality checks/i);
});

test("writing artifact rejects unsafe source URLs and oversized content before persistence", async () => {
  let writes = 0;
  const registry = new ToolRegistry();
  registerIncomeWritingArtifactTool(registry, async () => { writes++; throw new Error("unexpected"); });
  const badUrl = await registry.execute("income.writing.artifact.create", {
    title: "Unsafe source", kind: "research_brief", content: validContent,
    provided_reference_urls: ["https://user:password@example.org/"],
  }, { grantedScopes: [] });
  assert.equal(badUrl.ok, false);
  assert.match(badUrl.error, /schema validation/i);
  const tooLarge = await registry.execute("income.writing.artifact.create", {
    title: "Large", kind: "report", content: validContent + " x".repeat(30_000),
  }, { grantedScopes: [] });
  assert.equal(tooLarge.ok, false);
  assert.equal(writes, 0);
});
