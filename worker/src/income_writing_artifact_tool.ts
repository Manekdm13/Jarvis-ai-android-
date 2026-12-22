import type { JsonValue, ToolRegistry } from "./tool_registry.ts";
import { createTextArtifact, type D1ArtifactDatabase } from "./income_artifact_store.ts";

type WritingKind = "essay" | "story" | "article" | "report" | "research_brief" | "other";
type WritingInput = {
  title: string;
  kind: WritingKind;
  content: string;
  provided_reference_urls?: string[];
};
type ArtifactCreator = (filename: string, content: string) => Promise<{
  id: string; filename: string; downloadUrl: string; createdAt: string; expiresAt: string;
}>;

const MAX_BYTES = 48_000;
const PLACEHOLDER = /(?:\blorem ipsum\b|\binsert (?:text|source|citation)\b|\bTODO\b|\bTBD\b|\byour name here\b|\[\s*insert[^\]]*\])/i;

function validate(value: unknown): value is WritingInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const v = value as Record<string, unknown>;
  const allowed = ["title", "kind", "content", "provided_reference_urls"];
  if (Object.keys(v).some(key => !allowed.includes(key)) ||
      typeof v.title !== "string" || v.title.trim().length < 3 || v.title.trim().length > 120 ||
      !["essay", "story", "article", "report", "research_brief", "other"].includes(String(v.kind)) ||
      typeof v.content !== "string" || v.content.trim().length < 200 ||
      new TextEncoder().encode(v.content).byteLength > MAX_BYTES ||
      /\u0000/.test(v.content)) return false;
  if (v.provided_reference_urls !== undefined) {
    if (!Array.isArray(v.provided_reference_urls) || v.provided_reference_urls.length > 20 ||
        !v.provided_reference_urls.every(item => {
          if (typeof item !== "string" || item.length > 2048) return false;
          try {
            const url = new URL(item);
            return url.protocol === "https:" && !url.username && !url.password;
          } catch { return false; }
        })) return false;
  }
  return true;
}

function inspect(content: string): { wordCount: number; paragraphCount: number; repeatedParagraphs: number } {
  const words = content.trim().split(/\s+/).filter(Boolean);
  const paragraphs = content.split(/\n\s*\n/).map(value => value.trim()).filter(Boolean);
  const normalized = paragraphs.map(value => value.toLowerCase().replace(/\s+/g, " "));
  return {
    wordCount: words.length,
    paragraphCount: paragraphs.length,
    repeatedParagraphs: normalized.length - new Set(normalized).size,
  };
}

export function registerIncomeWritingArtifactTool(
  registry: ToolRegistry,
  createArtifact: ArtifactCreator,
): void {
  registry.register<WritingInput, JsonValue>({
    name: "income.writing.artifact.create",
    version: "1.0.0",
    description: "Package JARVIS-authored essay, story, article, report or research brief as a short-lived protected plain-text deliverable. Performs structural checks only; it does not claim factual verification.",
    requiredScopes: [],
    timeoutMs: 20_000,
    idempotent: false,
    maxAttempts: 1,
    validate,
    execute: async input => {
      const metrics = inspect(input.content);
      if (metrics.wordCount < 80 || metrics.wordCount > 8_000 ||
          metrics.paragraphCount < 2 || metrics.repeatedParagraphs > 0 ||
          PLACEHOLDER.test(input.content)) {
        throw new Error("Writing artifact failed structural quality checks: require 80–8,000 words, at least two paragraphs, no repeated paragraphs or unresolved placeholders.");
      }
      const normalizedTitle = input.title.trim().replace(/[\r\n\t]+/g, " ").replace(/\s+/g, " ");
      const sourceFooter = input.provided_reference_urls?.length
        ? "\n\nReferences supplied by requester (not independently consulted)\n" + input.provided_reference_urls.map((url, index) => "[" + (index + 1) + "] " + url).join("\n")
        : "";
      const documentContent = input.content.trim() + sourceFooter + "\n";
      if (new TextEncoder().encode(documentContent).byteLength > 50_000) {
        throw new Error("Writing deliverable plus its source list exceeds the 50 KB artifact limit.");
      }
      const artifact = await createArtifact(normalizedTitle + ".txt", documentContent);
      return {
        status: "structural_quality_passed",
        quality: {
          wordCount: metrics.wordCount,
          paragraphCount: metrics.paragraphCount,
          repeatedParagraphs: metrics.repeatedParagraphs,
          placeholderScan: "passed",
          factualVerification: "not_performed",
        },
        kind: input.kind,
        title: normalizedTitle,
        providedReferenceUrls: input.provided_reference_urls || [],
        sourceProvenance: { consultedSources: [], providedReferences: input.provided_reference_urls || [], status: "provided_references_only" },
        artifact,
        nextStep: "Review the content against the accepted brief. Provided references have not been independently consulted or verified; do not represent them as researched sources. Then prepare it for an owner-approved marketplace WorkStream delivery.",
      };
    },
    verify: (_input, output) => output !== null && typeof output === "object" && !Array.isArray(output) &&
      output.status === "structural_quality_passed" && output.quality !== undefined && output.artifact !== undefined,
  });
}

export function createD1TextArtifactCreator(db: D1ArtifactDatabase, origin: string): ArtifactCreator {
  return (filename, content) => createTextArtifact(db, origin, filename, content);
}
