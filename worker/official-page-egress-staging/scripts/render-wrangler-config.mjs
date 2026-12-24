import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
const PLACEHOLDER_SERVICE_ID = "00000000-0000-0000-0000-000000000000";
const SERVICE_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const DEFAULT_WORKER_NAME = "jarvis-official-page-egress-staging";
const WORKER_NAME_PATTERN = /^jarvis-official-page-egress-staging(?:-[0-9]{1,20}-[0-9]{1,3})?$/;
export function renderStagingWranglerConfig(template, serviceId, {
  exposeWorkersDev = false,
  workerName = DEFAULT_WORKER_NAME,
} = {}) {
  if (typeof template !== "string" || !SERVICE_ID_PATTERN.test(String(serviceId))) throw new Error("A valid VPC Service UUID is required");
  if (exposeWorkersDev !== true && exposeWorkersDev !== false) throw new Error("workers.dev exposure flag must be boolean");
  if (typeof workerName !== "string" || !WORKER_NAME_PATTERN.test(workerName)) throw new Error("Staging Worker name is not in the approved namespace");
  const count = (pattern) => [...template.matchAll(pattern)].length;
  if (template.split(PLACEHOLDER_SERVICE_ID).length - 1 !== 1 ||
      count(/^name = "jarvis-official-page-egress-staging"$/gm) !== 1 ||
      count(/^\[\[vpc_services\]\]$/gm) !== 1 ||
      count(/^binding = "PRIVATE_EGRESS"$/gm) !== 1 ||
      count(/^service_id = /gm) !== 1 ||
      count(/^\[\[oidc_tokens\]\]$/gm) !== 1 ||
      count(/^binding = "EGRESS_OIDC"$/gm) !== 1 ||
      count(/^audience = "jarvis-official-page-egress-staging"$/gm) !== 1 ||
      count(/^workers_dev = false$/gm) !== 1 ||
      count(/^preview_urls = false$/gm) !== 1 ||
      count(/^preview_urls = true$/gm) !== 0) {
    throw new Error("Staging Wrangler template does not match the reviewed binding contract");
  }
  if (exposeWorkersDev && serviceId.toLowerCase() === PLACEHOLDER_SERVICE_ID) throw new Error("Cannot expose workers.dev with the placeholder VPC Service ID");
  if (/DEVICE_DB|MISSION_WORKFLOW|BROWSER|CHAT_LIMITER|\[\[d1_databases\]\]|\[\[kv_namespaces\]\]|\[\[r2_buckets\]\]|\[\[services\]\]|\[\[workflows\]\]|\[\[queues\.producers\]\]|\[\[durable_objects\.bindings\]\]|\[ai\]|^\[vars\]|custom_domain|^routes\s*=/im.test(template)) {
    throw new Error("Staging Wrangler template contains a forbidden production binding or route");
  }
  let rendered = template.replace(PLACEHOLDER_SERVICE_ID, serviceId);
  rendered = rendered.replace(/^name = "jarvis-official-page-egress-staging"$/m, 'name = "' + workerName + '"');
  if (exposeWorkersDev) rendered = rendered.replace(/^workers_dev = false$/m, "workers_dev = true");
  return rendered;
}
function argument(name) {
  const index = process.argv.indexOf(name);
  return index < 0 ? undefined : process.argv[index + 1];
}
if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const serviceId = argument("--service-id");
  const output = argument("--output");
  const workerName = argument("--worker-name") || DEFAULT_WORKER_NAME;
  const exposeWorkersDev = process.argv.includes("--expose-workers-dev");
  if (!serviceId || !output) throw new Error("Usage: render-wrangler-config.mjs --service-id <uuid> --output <path> [--worker-name <name>] [--expose-workers-dev]");
  const template = readFileSync(new URL("../wrangler.template.toml", import.meta.url), "utf8");
  writeFileSync(resolve(output), renderStagingWranglerConfig(template, serviceId, { exposeWorkersDev, workerName }), { encoding: "utf8", mode: 0o600 });
}
