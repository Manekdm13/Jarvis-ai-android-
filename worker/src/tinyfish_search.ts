export type TinyFishSearchResult = { title: string; url: string; snippet: string };
export type TinyFishSearchResponse = { query: string; results: TinyFishSearchResult[] };

const MAX_RESPONSE_BYTES = 64 * 1024;
const MAX_RESULTS = 8;

/**
 * Optional TinyFish web-search adapter. It uses the documented free Search API,
 * never exposes the API key to callers, and rejects non-HTTPS result URLs.
 */
export async function searchTinyFish(
  query: string,
  apiKey: string,
  signal: AbortSignal,
  fetcher: typeof fetch = fetch,
): Promise<TinyFishSearchResponse> {
  const normalizedQuery = query.trim();
  const normalizedKey = apiKey.trim();
  if (!normalizedQuery || normalizedQuery.length > 2000) {
    throw new Error("TinyFish search query must contain 1–2000 characters.");
  }
  if (!normalizedKey || normalizedKey.length > 4096) {
    throw new Error("TinyFish API key is missing or invalid.");
  }

  const url = new URL("https://api.search.tinyfish.ai/");
  url.searchParams.set("query", normalizedQuery);
  url.searchParams.set("purpose", "JARVIS capability research and evidence gathering");
  url.searchParams.set("location", "PK");
  url.searchParams.set("language", "en");
  url.searchParams.set("page", "0");

  const response = await fetcher(url, {
    method: "GET",
    headers: { "X-API-Key": normalizedKey, Accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    throw new Error("TinyFish search failed with HTTP " + response.status + ".");
  }

  const declaredLength = Number(response.headers.get("content-length") || 0);
  if (declaredLength > MAX_RESPONSE_BYTES) {
    throw new Error("TinyFish search response exceeded the size limit.");
  }
  const raw = await response.text();
  if (new TextEncoder().encode(raw).byteLength > MAX_RESPONSE_BYTES) {
    throw new Error("TinyFish search response exceeded the size limit.");
  }

  let payload: unknown;
  try { payload = JSON.parse(raw); } catch {
    throw new Error("TinyFish search returned invalid JSON.");
  }
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
    throw new Error("TinyFish search response was malformed.");
  }
  const record = payload as Record<string, unknown>;
  if (!Array.isArray(record.results)) {
    throw new Error("TinyFish search response did not contain results.");
  }

  const results: TinyFishSearchResult[] = [];
  const seen = new Set<string>();
  for (const candidate of record.results.slice(0, MAX_RESULTS * 2)) {
    if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) continue;
    const item = candidate as Record<string, unknown>;
    if (typeof item.title !== "string" || typeof item.url !== "string") continue;
    try {
      const target = new URL(item.url);
      if (target.protocol !== "https:" || target.username || target.password ||
          seen.has(target.href)) continue;
      seen.add(target.href);
      results.push({
        title: item.title.trim().slice(0, 240),
        url: target.href.slice(0, 2048),
        snippet: typeof item.snippet === "string" ? item.snippet.replace(/\\s+/g, " ").trim().slice(0, 600) : "",
      });
      if (results.length >= MAX_RESULTS) break;
    } catch { /* Ignore malformed or unsafe result URLs. */ }
  }

  return { query: normalizedQuery, results };
}
