import { readOfficialPageWithWorkerEgress } from "../../src/official_page_worker_egress.ts";

export default {
  async fetch(request: Request): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/ready") return Response.json({ status: "ready" });
    if (url.pathname !== "/smoke") {
      return new Response("not found", { status: 404 });
    }
    const target = url.searchParams.get("target") || "https://example.com/";
    try {
      const result = await readOfficialPageWithWorkerEgress(
        target,
        new AbortController().signal,
      );
      return Response.json(result, {
        headers: { "cache-control": "no-store" },
      });
    } catch (error) {
      return Response.json({
        error: error instanceof Error ? error.message : "egress runtime smoke failed",
      }, { status: 502, headers: { "cache-control": "no-store" } });
    }
  },
};
