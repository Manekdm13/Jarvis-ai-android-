import { readOfficialPageWithWorkerEgress } from "../../src/official_page_worker_egress.ts";

export default {
  async fetch(request: Request): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/ready") return Response.json({ status: "ready" });
    if (url.pathname !== "/smoke") {
      return new Response("not found", { status: 404 });
    }

    const target = url.searchParams.get("target") || "https://example.com/";
    const dnsFetcher = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const dnsUrl = new URL(String(input));
      if (dnsUrl.hostname !== "cloudflare-dns.com" ||
          dnsUrl.pathname !== "/dns-query" ||
          init?.redirect !== "manual" ||
          init?.headers === undefined) {
        throw new Error("Unexpected DNS-over-HTTPS request shape.");
      }
      const recordType = dnsUrl.searchParams.get("type");
      const answer = recordType === "A"
        ? [{ type: 1, data: "93.184.216.34" }]
        : recordType === "AAAA"
          ? []
          : null;
      if (answer === null) throw new Error("Unexpected DNS record type.");
      return new Response(JSON.stringify({ Status: 0, Answer: answer }), {
        status: 200,
        headers: { "content-type": "application/dns-json" },
      });
    };
    const pageFetcher = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      if (String(input) !== target || init?.redirect !== "manual" || init?.method !== "GET") {
        throw new Error("Unexpected guarded fetch request shape.");
      }
      return new Response(
        "<html><head><title>Controlled JARVIS page</title></head><body><p>Workerd fixture page</p><script>must not leak</script></body></html>",
        { status: 200, headers: { "content-type": "text/html; charset=utf-8" } },
      );
    };

    try {
      const result = await readOfficialPageWithWorkerEgress(
        target,
        request.signal,
        { dnsFetcher, fetcher: pageFetcher },
      );
      return Response.json(result, { headers: { "cache-control": "no-store" } });
    } catch (error) {
      return Response.json({
        error: error instanceof Error ? error.message : "egress runtime smoke failed",
      }, { status: 502, headers: { "cache-control": "no-store" } });
    }
  },
};
