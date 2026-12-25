import { readOfficialPageWithPinnedEgress, readOfficialPageWithWorkerEgress } from "../../src/official_page_worker_egress.ts";

export default {
  async fetch(request: Request): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/ready") return Response.json({ status: "ready" });
    if (url.pathname !== "/smoke" && url.pathname !== "/smoke-pinned") {
      return new Response("not found", { status: 404 });
    }

    const target = url.searchParams.get("target") || "https://example.com/";
    if (url.pathname === "/smoke-pinned") {
      const html = [
        "<html><head><title>Trusted pinned title</title>",
        "<script>SECRET_TITLE</script></head><body>",
        "<h1>Visible pinned heading</h1><p>Visible pinned paragraph</p>",
        "<script>SECRET_SCRIPT</script><style>SECRET_STYLE</style>",
        "<iframe>SECRET_FRAME</iframe><object>SECRET_OBJECT</object>",
        "</body></html>",
      ].join("");
      const bindings = {
        oidc: {
          async getToken() {
            return "eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrZXIifQ.signature";
          },
        },
        egress: {
          async fetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
            if (String(input) !== "https://localhost/v1/read" ||
                init?.method !== "POST" || init?.redirect !== "manual" ||
                init?.headers === undefined) {
              throw new Error("Unexpected pinned VPC request shape.");
            }
            const headers = init.headers as Record<string, string>;
            if (headers.authorization !== "Bearer eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrZXIifQ.signature" ||
                !/^[a-f0-9]{32}$/.test(headers["x-jarvis-request-nonce"] || "")) {
              throw new Error("Pinned VPC request omitted its OIDC bearer or nonce.");
            }
            const payload = JSON.parse(String(init.body)) as { url?: string };
            if (payload.url !== target) throw new Error("Pinned VPC request changed the source URL.");
            return new Response(html, {
              status: 200,
              headers: {
                "content-type": "text/html; charset=utf-8",
                "x-jarvis-final-url": target,
                "x-jarvis-http-status": "200",
              },
            });
          },
        },
      };
      try {
        const result = await readOfficialPageWithPinnedEgress(target, request.signal, bindings);
        return Response.json(result, { headers: { "cache-control": "no-store" } });
      } catch (error) {
        return Response.json({
          error: error instanceof Error ? error.message : "pinned egress runtime smoke failed",
        }, { status: 502, headers: { "cache-control": "no-store" } });
      }
    }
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
