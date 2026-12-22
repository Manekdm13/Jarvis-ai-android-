import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

export const TRUSTED_REVIEW_CONTEXT = "jarvis/trusted-static-review";

export function requireTrustedStaticReviewStatus(status) {
  if (!status || typeof status !== "object" || Array.isArray(status) || !Array.isArray(status.statuses)) {
    throw new Error("Trusted static review status response is malformed.");
  }
  const matches = status.statuses
    .filter((item) => item && typeof item === "object" && item.context === TRUSTED_REVIEW_CONTEXT);
  if (matches.some((item) => typeof item.updated_at !== "string" || !Number.isFinite(Date.parse(item.updated_at)))) {
    throw new Error("Trusted static review status timestamp is malformed.");
  }
  matches.sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at));
  const latest = matches[0];
  if (!latest || latest.state !== "success") {
    throw new Error("Trusted static review status is missing or not successful.");
  }
  return latest;
}

function runCli() {
  const statusPath = process.argv[2];
  if (!statusPath) throw new Error("Usage: node scripts/jarvis_verify_trusted_review_status.mjs <commit-status.json>");
  const status = JSON.parse(fs.readFileSync(statusPath, "utf8"));
  const latest = requireTrustedStaticReviewStatus(status);
  process.stdout.write("Trusted static review passed for exact source SHA (updated " + latest.updated_at + ").\\n");
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  try {
    runCli();
  } catch (error) {
    process.stderr.write(String(error?.message || error) + "\\n");
    process.exitCode = 1;
  }
}
