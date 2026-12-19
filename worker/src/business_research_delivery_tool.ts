import { ToolRegistry } from "./tool_registry.ts";
import type { CsvArtifact } from "./income_artifact_store.ts";

type SearchHandler = (query: string, signal: AbortSignal) => Promise<{
  query: string;
  results: Array<{ title: string; url: string; snippet: string }>;
}>;
type PageReader = (url: string, signal: AbortSignal) => Promise<{
  finalUrl: string;
  httpStatus: number | null;
  title: string;
  text: string;
}>;

type BusinessResearchInput = {
  industry: string;
  targetMarket: string;
  country: string;
  maxLeads: number;
};
type PublicDecisionMaker = { name: string; role: string };
type BusinessLead = {
  company: string;
  publicDecisionMakers: PublicDecisionMaker[];
  website: string;
  sourceUrl: string;
  sourceTitle: string;
  evidenceExcerpt: string;
  publicBusinessEmails: string[];
  publicBusinessPhones: string[];
  status: "source_read_candidate" | "unreadable" | "rejected_redirect";
  relevanceScore: number;
  matchedTerms: string[];
};
type ArtifactCreator = (filename: string, content: string) => Promise<CsvArtifact>;

type BusinessResearchOutput = {
  checkedAt: string;
  target: { industry: string; targetMarket: string; country: string; maxLeads: number };
  status: "research_candidates_unverified";
  leads: BusinessLead[];
  failedCandidates: BusinessLead[];
  csv: string;
  artifact: CsvArtifact | null;
  quality: {
    discovered: number;
    pagesAttempted: number;
    pagesRead: number;
    unreadable: number;
    rejectedRedirects: number;
    withPublicBusinessEmail: number;
    withPublicBusinessPhone: number;
    duplicateWebsitesRemoved: number;
  };
  limitations: string[];
};

const BLOCKED_HOSTS = new Set([
  "google.com", "bing.com", "yahoo.com", "facebook.com", "instagram.com",
  "linkedin.com", "youtube.com", "wikipedia.org", "reddit.com",
]);

function validInput(value: unknown): value is BusinessResearchInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const v = value as Record<string, unknown>;
  return Object.keys(v).length === 4 &&
    typeof v.industry === "string" && v.industry.trim().length >= 2 && v.industry.length <= 100 &&
    typeof v.targetMarket === "string" && v.targetMarket.trim().length >= 2 && v.targetMarket.length <= 120 &&
    typeof v.country === "string" && v.country.trim().length >= 2 && v.country.length <= 80 &&
    Number.isInteger(v.maxLeads) && (v.maxLeads as number) >= 1 && (v.maxLeads as number) <= 8;
}

function safePublicUrl(value: string): string | null {
  try {
    const url = new URL(value);
    const hostname = url.hostname.toLowerCase().replace(/^www\./, "");
    const isIpLiteral = /^\d{1,3}(?:\.\d{1,3}){3}$/.test(hostname) || hostname.includes(":");
    if (url.protocol !== "https:" || url.username || url.password || (url.port && url.port !== "443") ||
        !hostname.includes(".") || hostname === "localhost" || hostname.endsWith(".localhost") ||
        hostname.endsWith(".local") || hostname.endsWith(".internal") || hostname.endsWith(".test") ||
        isIpLiteral) return null;
    if ([...url.searchParams.keys()].some((key) =>
      /token|secret|password|auth|session|credential|signature|api[_-]?key|access[_-]?key|(^|_)key($|_)|(^|[_-])sig($|[_-])|(^|[_-])code($|[_-])/i.test(key))) return null;
    for (const key of [...url.searchParams.keys()]) {
      if (/^utm_/i.test(key) || /^(gclid|fbclid|mc_cid|mc_eid)$/i.test(key)) url.searchParams.delete(key);
    }
    url.hash = "";
    return url.href;
  } catch { return null; }
}

function hostOf(value: string): string | null {
  const safeUrl = safePublicUrl(value);
  if (!safeUrl) return null;
  return new URL(safeUrl).hostname.toLowerCase().replace(/^www\./, "");
}

function rootWebsite(value: string): string {
  const url = new URL(value);
  return url.origin;
}

function extractRoleEmails(text: string): string[] {
  const found = new Set<string>();
  const pattern = /\b(?:info|contact|sales|hello|support|business|office|enquiries|inquiries|marketing)@[a-z0-9.-]+\.[a-z]{2,}\b/gi;
  for (const match of text.matchAll(pattern)) {
    const email = match[0].toLowerCase();
    const domain = email.split("@")[1] || "";
    const validDomain = domain.length <= 253 && domain.split(".").length >= 2 &&
      domain.split(".").every((label) =>
        label.length >= 1 && label.length <= 63 &&
        /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(label));
    if (email.length <= 254 && validDomain) found.add(email);
    if (found.size >= 5) break;
  }
  return [...found];
}

function extractPhones(text: string): string[] {
  const found = new Set<string>();
  const patterns = [
    /\b(?:phone|telephone|tel|call|mobile|whatsapp)\s*(?:number)?\s*[:\-]?\s*(\+?\d[\d\s().-]{7,}\d)/gi,
    /\btel:\s*(\+?\d[\d\s().-]{7,}\d)/gi,
  ];
  for (const pattern of patterns) {
    for (const match of text.matchAll(pattern)) {
      const phone = match[1].replace(/\s+/g, " ").trim();
      const digits = phone.replace(/\D/g, "");
      if (digits.length >= 9 && digits.length <= 15) found.add(phone);
      if (found.size >= 3) return [...found];
    }
  }
  return [...found];
}

function extractPublicDecisionMakers(text: string): PublicDecisionMaker[] {
  const roles = [
    "Chief Executive Officer", "CEO", "Founder", "Co-Founder", "Managing Director",
    "Executive Director", "Director", "Owner", "Head of Sales", "Sales Director",
    "Procurement Manager", "Marketing Director",
  ];
  const rolePattern = roles.join("|");
  const patterns = [
    new RegExp("\\b(" + rolePattern + ")\\s*[:\\-–]\\s*([A-Z][A-Za-z'-]+(?:\\s+[A-Z][A-Za-z'-]+){1,3})\\b", "g"),
    new RegExp("\\b([A-Z][A-Za-z'-]+(?:\\s+[A-Z][A-Za-z'-]+){1,3})\\s*[,\\-–]\\s*(" + rolePattern + ")\\b", "g"),
  ];
  const found = new Map<string, PublicDecisionMaker>();
  for (const pattern of patterns) {
    for (const match of text.matchAll(pattern)) {
      const roleFirst = roles.some((role) => role.toLowerCase() === match[1].toLowerCase());
      const role = (roleFirst ? match[1] : match[2]).trim();
      const name = (roleFirst ? match[2] : match[1]).trim();
      if (name.length < 4 || name.length > 100) continue;
      found.set((role + "|" + name).toLowerCase(), { name, role });
      if (found.size >= 5) return [...found.values()];
    }
  }
  return [...found.values()];
}

function relevance(text: string, input: BusinessResearchInput): { score: number; matchedTerms: string[] } {
  const haystack = text.toLowerCase();
  const terms = [...new Set((input.industry + " " + input.targetMarket + " " + input.country)
    .toLowerCase().split(/[^a-z0-9]+/).filter((term) => term.length >= 3))];
  const matchedTerms = terms.filter((term) => haystack.includes(term)).slice(0, 12);
  return { score: terms.length ? Math.round((matchedTerms.length / terms.length) * 100) : 0, matchedTerms };
}

function csvCell(value: string): string {
  // Spreadsheet applications may evaluate cells beginning with formula markers.
  const first = value.trimStart()[0] || "";
  const safe = ["=", "+", "@", "-"].includes(first) ? "'" + value : value;
  return '"' + safe.replace(/"/g, '""') + '"';
}

function validArtifact(artifact: CsvArtifact, expectedOrigin?: string): boolean {
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(artifact.id) ||
      !/^[a-z0-9-]+\.csv$/.test(artifact.filename)) return false;
  try {
    if (!expectedOrigin) return false;
    const trustedOrigin = new URL(expectedOrigin);
    if (trustedOrigin.protocol !== "https:" || trustedOrigin.username || trustedOrigin.password ||
        trustedOrigin.pathname !== "/" || trustedOrigin.search || trustedOrigin.hash) return false;
    const url = new URL(artifact.downloadUrl);
    const token = url.searchParams.get("token") || "";
    const createdAt = Date.parse(artifact.createdAt);
    const expiresAt = Date.parse(artifact.expiresAt);
    return url.protocol === "https:" && url.origin === trustedOrigin.origin && !url.username && !url.password &&
      url.pathname === "/v1/artifacts/" + artifact.id &&
      [...url.searchParams.keys()].length === 1 &&
      /^[A-Za-z0-9_-]{40,48}$/.test(token) &&
      !url.hash && Number.isFinite(createdAt) && Number.isFinite(expiresAt) &&
      expiresAt > createdAt && expiresAt - createdAt <= 7 * 24 * 60 * 60 * 1000;
  } catch { return false; }
}

function makeCsv(leads: BusinessLead[]): string {
  const rows = [
    ["Company", "Website", "Public business email", "Public business phone", "Public decision-maker names", "Decision-maker roles", "Relevance score", "Matched search terms", "Evidence excerpt", "Source title", "Source URL", "Research status"],
    ...leads.filter((lead) => lead.status === "source_read_candidate").map((lead) => [
      lead.company, lead.website, lead.publicBusinessEmails.join("; "),
      lead.publicBusinessPhones.join("; "), lead.publicDecisionMakers.map((person) => person.name).join("; "),
      lead.publicDecisionMakers.map((person) => person.role).join("; "),
      String(lead.relevanceScore), lead.matchedTerms.join("; "),
      lead.evidenceExcerpt, lead.sourceTitle, lead.sourceUrl, lead.status,
    ]),
  ];
  return rows.map((row) => row.map(csvCell).join(",")).join("\r\n");
}

export function registerBusinessResearchDeliveryTool(
  registry: ToolRegistry,
  search: SearchHandler,
  readPage: PageReader,
  createArtifact?: ArtifactCreator,
  expectedArtifactOrigin?: string,
): void {
  registry.register<BusinessResearchInput, BusinessResearchOutput>({
    name: "business.research.deliver",
    version: "1.0.0",
    description: "Research a requested industry and target market using public search and read accessible HTTPS business pages. Produce a deduplicated, source-linked lead table and CSV with only role-based public business email patterns and public phone candidates found in page text. Every lead remains unverified until a human confirms the business, contact details, relevance and permission to contact. Read-only; no outreach, account access, scraping behind logins, contract acceptance or submission.",
    requiredScopes: [],
    timeoutMs: 120_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validInput,
    execute: async (input, context) => {
      const queryVariants = [
        [input.industry.trim(), input.targetMarket.trim(), input.country.trim(), "companies official website"].join(" "),
        [input.industry.trim(), input.country.trim(), "businesses contact us official"].join(" "),
        [input.industry.trim(), input.targetMarket.trim(), input.country.trim(), "suppliers manufacturers company"].join(" "),
        [input.industry.trim(), input.targetMarket.trim(), input.country.trim(), "leadership team founder CEO managing director director contact official"].join(" "),
      ];
      const searchResponses = await Promise.all(queryVariants.map((query) => search(query, context.signal)));
      const merged = new Map<string, { title: string; url: string; snippet: string }>();
      const duplicateSearchHosts = new Set<string>();
      for (const response of searchResponses) {
        if (!response || !Array.isArray(response.results)) {
          throw new Error("Research provider returned an invalid result set.");
        }
        for (const candidate of response.results) {
          if (typeof candidate.url !== "string" || candidate.url.length > 2048 ||
            typeof candidate.title !== "string" || candidate.title.trim().length === 0 || candidate.title.length > 240 ||
            typeof candidate.snippet !== "string" || candidate.snippet.length > 600) continue;
          const host = hostOf(candidate.url);
          if (!host) continue;
          const existing = merged.get(host);
          if (existing) duplicateSearchHosts.add(host);
          if (!existing || (candidate.snippet?.length || 0) > (existing.snippet?.length || 0)) {
            merged.set(host, candidate);
          }
        }
      }
      const candidates = [...merged.values()].slice(0, Math.min(60, input.maxLeads * 6));
      const seen = new Set<string>();
      const validCandidates: Array<{ candidate: { title: string; url: string; snippet: string }; host: string; website: string }> = [];
      let duplicateWebsitesRemoved = duplicateSearchHosts.size;
      for (const candidate of candidates) {
        if (typeof candidate.url !== "string" || typeof candidate.title !== "string") continue;
        const host = hostOf(candidate.url);
        if (!host || BLOCKED_HOSTS.has(host) ||
            [...BLOCKED_HOSTS].some((blocked) => host.endsWith("." + blocked))) continue;
        const sourceUrl = safePublicUrl(candidate.url);
        if (!sourceUrl) continue;
        let website: string;
        try { website = rootWebsite(sourceUrl); } catch { continue; }
        if (seen.has(host)) {
          duplicateWebsitesRemoved++;
          continue;
        }
        seen.add(host);
        validCandidates.push({ candidate: { ...candidate, url: sourceUrl }, host, website });
      }

      const attempted: BusinessLead[] = [];
      const maxAttempts = Math.min(validCandidates.length, input.maxLeads * 3, 20);
      // Read in pairs to improve coverage without creating a burst of browser sessions.
      for (let offset = 0; offset < maxAttempts;) {
        if (context.signal.aborted) throw new Error("Business research was cancelled.");
        const successfulSoFar = attempted.filter((lead) => lead.status === "source_read_candidate").length;
        if (successfulSoFar >= input.maxLeads) break;
        const batchSize = Math.min(2, input.maxLeads - successfulSoFar);
        const batch = validCandidates.slice(offset, Math.min(offset + batchSize, maxAttempts));
        if (batch.length === 0) break;
        offset += batch.length;
        const batchResults = await Promise.all(batch.map(async ({ candidate, host, website }): Promise<BusinessLead> => {
          try {
            const page = await readPage(candidate.url, context.signal);
            const finalUrl = safePublicUrl(page.finalUrl);
            const finalHost = finalUrl ? hostOf(finalUrl) : null;
            const sameSite = finalHost === host || (finalHost !== null && finalHost.endsWith("." + host));
            const readable = sameSite && page.httpStatus !== null &&
              page.httpStatus >= 200 && page.httpStatus < 300 && page.text.trim().length >= 80;
            if (!sameSite) {
              return {
                company: candidate.title.trim().slice(0, 180),
                website, sourceUrl: candidate.url, sourceTitle: candidate.title.trim().slice(0, 180),
                evidenceExcerpt: "", publicBusinessEmails: [], publicBusinessPhones: [], publicDecisionMakers: [],
                status: "rejected_redirect", relevanceScore: 0, matchedTerms: [],
              };
            }
            if (!readable) {
              return {
                company: candidate.title.trim().slice(0, 180),
                website, sourceUrl: candidate.url, sourceTitle: candidate.title.trim().slice(0, 180),
                evidenceExcerpt: "", publicBusinessEmails: [], publicBusinessPhones: [], publicDecisionMakers: [],
                status: "unreadable", relevanceScore: 0, matchedTerms: [],
              };
            }
            const text = page.text.replace(/\s+/g, " ").trim();
            const sourceTitle = page.title.trim().slice(0, 180) || candidate.title.trim().slice(0, 180);
            const genericTitle = /^(?:contact(?: us)?|about(?: us)?|home(?:page)?|welcome|team|leadership|our team|official website)(?:\b|$)/i.test(sourceTitle);
            const title = genericTitle ? candidate.title.trim().slice(0, 180) : sourceTitle;
            const relevanceResult = relevance(title + " " + candidate.snippet + " " + text, input);
            return {
              company: title,
              website,
              sourceUrl: finalUrl!,
              sourceTitle,
              evidenceExcerpt: text.slice(0, 1000),
              publicBusinessEmails: extractRoleEmails(text),
              publicBusinessPhones: extractPhones(text),
              publicDecisionMakers: extractPublicDecisionMakers(text),
              status: "source_read_candidate",
              relevanceScore: relevanceResult.score,
              matchedTerms: relevanceResult.matchedTerms,
            };
          } catch (error) {
            if (context.signal.aborted ||
                (error instanceof Error && /rate limit/i.test(error.message))) throw error;
            return {
              company: candidate.title.trim().slice(0, 180),
              website, sourceUrl: candidate.url, sourceTitle: candidate.title.trim().slice(0, 180),
              evidenceExcerpt: "", publicBusinessEmails: [], publicBusinessPhones: [], publicDecisionMakers: [],
              status: "unreadable", relevanceScore: 0, matchedTerms: [],
            };
          }
        }));
        attempted.push(...batchResults);
        if (attempted.filter((lead) => lead.status === "source_read_candidate").length >= input.maxLeads) break;
      }
      const outputLeads = attempted.filter((lead) => lead.status === "source_read_candidate").slice(0, input.maxLeads);
      const failedCandidates = attempted.filter((lead) => lead.status !== "source_read_candidate");
      const csv = makeCsv(outputLeads);
      const filename = [input.industry, input.targetMarket, input.country].join(" ");
      let artifact: CsvArtifact | null = null;
      if (createArtifact && outputLeads.length > 0) {
        try {
          artifact = await createArtifact(filename, csv);
        } catch {
          // Keep the research result usable if the optional durable artifact store is unavailable.
          artifact = null;
        }
      }
      return {
        checkedAt: new Date().toISOString(),
        target: {
          industry: input.industry.trim(),
          targetMarket: input.targetMarket.trim(),
          country: input.country.trim(),
          maxLeads: input.maxLeads,
        },
        status: "research_candidates_unverified",
        leads: outputLeads,
        failedCandidates,
        csv,
        artifact,
        quality: {
          discovered: outputLeads.filter((lead) => lead.status === "source_read_candidate").length,
          pagesAttempted: outputLeads.length + failedCandidates.length,
          pagesRead: outputLeads.length,
          unreadable: failedCandidates.filter((lead) => lead.status === "unreadable").length,
          rejectedRedirects: failedCandidates.filter((lead) => lead.status === "rejected_redirect").length,
          withPublicBusinessEmail: outputLeads.filter((lead) => lead.status === "source_read_candidate" && lead.publicBusinessEmails.length > 0).length,
          withPublicBusinessPhone: outputLeads.filter((lead) => lead.status === "source_read_candidate" && lead.publicBusinessPhones.length > 0).length,
          duplicateWebsitesRemoved,
        },
        limitations: [
          "Search rankings and page text do not prove that a business is active, relevant, independently verified or willing to be contacted.",
          "Contact details are public-page candidates only; confirm accuracy, business ownership and applicable privacy/anti-spam rules before outreach.",
          "Only role-based business email patterns are extracted; personal email addresses and inferred contact details are intentionally excluded.",
          "Decision-maker names are included only when the public source explicitly labels a name with a role; the tool does not infer identities.",
          "The tool does not send messages, submit forms, sign in, bypass access controls, accept contracts or claim that a paid deliverable has been accepted.",
          "A human must review the CSV, validate each lead and confirm the client's exact acceptance criteria before delivery.",
          ...(artifact ? [] : [outputLeads.length === 0
            ? "No readable leads were found, so no downloadable CSV artifact was created."
            : "A durable downloadable CSV artifact was not created because the artifact store is not configured or its write check failed; the CSV content is still included below."]),
        ],
      };
    },
    verify: (input, output) =>
      output.status === "research_candidates_unverified" &&
      Number.isFinite(Date.parse(output.checkedAt)) &&
      output.target.industry === input.industry.trim() &&
      output.target.targetMarket === input.targetMarket.trim() &&
      output.target.country === input.country.trim() &&
      output.target.maxLeads === input.maxLeads &&
      output.leads.length <= input.maxLeads &&
      output.leads.every((lead) => lead.status === "source_read_candidate") &&
      output.failedCandidates.length <= Math.min(input.maxLeads * 3, 20) &&
      output.failedCandidates.every((lead) => {
        const host = hostOf(lead.website);
        const sourceHost = hostOf(lead.sourceUrl);
        return !!host && !!sourceHost &&
          (sourceHost === host || sourceHost.endsWith("." + host)) &&
          lead.company.length > 0 && lead.company.length <= 180 &&
          lead.evidenceExcerpt === "" && lead.publicBusinessEmails.length === 0 &&
          lead.publicBusinessPhones.length === 0 && lead.publicDecisionMakers.length === 0 &&
          lead.relevanceScore === 0 && lead.matchedTerms.length === 0 &&
          (lead.status === "unreadable" || lead.status === "rejected_redirect");
      }) &&
      output.quality.discovered === output.leads.length &&
      output.quality.pagesAttempted === output.leads.length + output.failedCandidates.length &&
      output.quality.pagesRead === output.quality.discovered &&
      output.quality.unreadable === output.failedCandidates.filter((lead) => lead.status === "unreadable").length &&
      output.quality.rejectedRedirects === output.failedCandidates.filter((lead) => lead.status === "rejected_redirect").length &&
      output.quality.withPublicBusinessEmail === output.leads.filter((lead) => lead.status === "source_read_candidate" && lead.publicBusinessEmails.length > 0).length &&
      output.quality.withPublicBusinessPhone === output.leads.filter((lead) => lead.status === "source_read_candidate" && lead.publicBusinessPhones.length > 0).length &&
      output.csv === makeCsv(output.leads) &&
      (output.artifact === null || validArtifact(output.artifact, expectedArtifactOrigin)) &&
      output.leads.every((lead) => {
        const host = hostOf(lead.website);
        const sourceHost = hostOf(lead.sourceUrl);
        return !!host && !!sourceHost &&
          (sourceHost === host || sourceHost.endsWith("." + host)) &&
          lead.company.length > 0 && lead.company.length <= 180 &&
          lead.evidenceExcerpt.length <= 1000 &&
          Number.isInteger(lead.relevanceScore) && lead.relevanceScore >= 0 && lead.relevanceScore <= 100 &&
          lead.matchedTerms.length <= 12 && lead.matchedTerms.every((term) => term.length <= 40) &&
          lead.publicBusinessEmails.length <= 5 && lead.publicBusinessPhones.length <= 3 &&
          lead.publicDecisionMakers.length <= 5 && lead.publicDecisionMakers.every((person) =>
            person.name.trim().length >= 4 && person.name.length <= 100 &&
            person.role.trim().length >= 2 && person.role.length <= 80) &&
          ["source_read_candidate", "unreadable", "rejected_redirect"].includes(lead.status);
      }) &&
      output.limitations.length === (output.artifact ? 6 : 7),
  });
}
