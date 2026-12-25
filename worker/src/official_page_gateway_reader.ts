import {
  readOfficialPageWithPinnedEgress,
  type PinnedOfficialPageEgressBindings,
} from "./official_page_worker_egress.ts";

export type QualifiedOfficialPageReaderEnv = {
  OFFICIAL_PAGE_READER_EGRESS_QUALIFIED?: string;
  OFFICIAL_PAGE_EGRESS?: PinnedOfficialPageEgressBindings["egress"];
  OFFICIAL_PAGE_EGRESS_OIDC?: PinnedOfficialPageEgressBindings["oidc"];
};

/**
 * Production gateway entry point for official-page reads.
 *
 * The opt-in must be the exact string "true". Missing/invalid qualification
 * or either private binding fails closed before token acquisition or network
 * I/O. There is intentionally no global Fetch or browser fallback.
 */
export async function readQualifiedOfficialPage(
  env: QualifiedOfficialPageReaderEnv,
  sourceUrl: string,
  signal: AbortSignal,
): Promise<{ finalUrl: string; httpStatus: number; title: string; text: string }> {
  if (env.OFFICIAL_PAGE_READER_EGRESS_QUALIFIED !== "true") {
    throw new Error(
      "Official page reading remains disabled until the resolver-pinned VPC path has passed live security qualification.",
    );
  }
  if (!env.OFFICIAL_PAGE_EGRESS || !env.OFFICIAL_PAGE_EGRESS_OIDC) {
    throw new Error(
      "Resolver-pinned official-page egress is not configured; the request was not sent through a fallback transport.",
    );
  }

  return readOfficialPageWithPinnedEgress(sourceUrl, signal, {
    egress: env.OFFICIAL_PAGE_EGRESS,
    oidc: env.OFFICIAL_PAGE_EGRESS_OIDC,
  });
}
