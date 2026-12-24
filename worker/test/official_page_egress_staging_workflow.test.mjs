import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const workflow = readFileSync(new URL("../../.github/workflows/official-page-egress-staging.yml", import.meta.url), "utf8");
const workerTemplate = readFileSync(new URL("../official-page-egress-staging/wrangler.template.toml", import.meta.url), "utf8");
const egressServer = readFileSync(new URL("../official-page-egress/src/server.mjs", import.meta.url), "utf8");

test("live egress qualification is manual, explicitly confirmed, and isolated from production triggers", () => {
  assert.match(workflow, /^on:\n  workflow_dispatch:/m);
  assert.match(workflow, /confirm_ephemeral_staging:[\s\S]*?type: boolean[\s\S]*?default: false/);
  assert.match(workflow, /if: inputs\.confirm_ephemeral_staging/);
  assert.doesNotMatch(workflow, /^\s{2}(push|pull_request|schedule):/m);
  assert.doesNotMatch(workflow, /production[-_ ]?(worker|database|d1|traffic|secret)/i);
  assert.match(workerTemplate, /^workers_dev = false$/m);
  assert.match(workerTemplate, /^preview_urls = false$/m);
  assert.doesNotMatch(workerTemplate, /DEVICE_DB|MISSION_WORKFLOW|BROWSER|CHAT_LIMITER|\[\[d1_databases\]\]|custom_domain|^routes\s*=/im);
});

test("public staging route is exposed only after bearer secret, mTLS origin, and healthy Tunnel are ready", () => {
  const secret = workflow.indexOf("Set the staging bearer secret");
  const origin = workflow.indexOf("Start HTTPS+mTLS egress origin");
  const tunnel = workflow.indexOf("Start the temporary Cloudflare Tunnel connector");
  const tunnelHealthy = workflow.indexOf("Wait for Cloudflare Tunnel health");
  const publicRoute = workflow.indexOf("Enable the protected workers.dev route");
  const qualify = workflow.indexOf("Run live positive and negative egress qualification");
  assert.ok(secret >= 0 && origin > secret && tunnel > origin && tunnelHealthy > tunnel && publicRoute > tunnelHealthy && qualify > publicRoute);
  assert.match(workflow, /--token-file/);
  assert.match(workflow, /sha256sum --check/);
  assert.match(workflow, /CLOUDFLARE_API_TOKEN: \$\{\{ secrets\.JARVIS_STAGING_CLOUDFLARE_API_TOKEN \}\}/);
  assert.match(workflow, /CLOUDFLARE_ACCOUNT_ID: \$\{\{ secrets\.JARVIS_STAGING_CLOUDFLARE_ACCOUNT_ID \}\}/);
  assert.ok(workflow.includes("JARVIS_PRODUCTION_CLOUDFLARE_ACCOUNT_ID: ${{ vars.JARVIS_PRODUCTION_CLOUDFLARE_ACCOUNT_ID || '062179a4bcf7eb2f04f18a486eae2994' }}"));
  assert.doesNotMatch(workflow, /secrets\.CLOUDFLARE_API_TOKEN|secrets\.CLOUDFLARE_ACCOUNT_ID|vars\.CLOUDFLARE_ACCOUNT_ID/);
  const nodeService = workflow.slice(origin, tunnel);
  assert.doesNotMatch(nodeService, /CLOUDFLARE_API_TOKEN/);
  assert.doesNotMatch(workflow.slice(tunnel, tunnelHealthy), /CLOUDFLARE_API_TOKEN/);
});

test("every live run attempts process, firewall, and Cloudflare resource cleanup", () => {
  const cleanup = workflow.indexOf("Stop processes, remove firewall rules, and delete every ephemeral Cloudflare resource");
  assert.ok(cleanup > 0);
  assert.match(workflow.slice(cleanup), /if: always\(\) && steps\.cloudflare_preflight\.outcome == 'success'/);
  assert.match(workflow.slice(cleanup), /JARVIS_EGRESS6_OUT/);
  assert.match(workflow.slice(cleanup), /pgrep -u "\$egress_uid" -x node/);
  assert.match(workflow.slice(cleanup), /retaining fail-closed firewall DROP guards/);
  assert.match(workflow.slice(cleanup), /egress_cleanup_safe/);
  assert.match(workflow.slice(cleanup), /JARVIS_EGRESS_OUT/);
  assert.match(workflow.slice(cleanup), /cloudflare-staging\.mjs cleanup/);
  assert.match(workflow.slice(cleanup), /actions\/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7\.0\.2/);
});

test("durable replay state is stored inside the private service credentials directory", () => {
  const origin = workflow.slice(
    workflow.indexOf("Start HTTPS+mTLS egress origin"),
    workflow.indexOf("Start the temporary Cloudflare Tunnel connector"),
  );
  assert.match(origin, /credentials_dir="\/tmp\/jarvis-egress-credentials-\$GITHUB_RUN_ID"/);
  assert.match(origin, /nonce_file="\$credentials_dir\/nonces\.jsonl"/);
  assert.match(origin, /sudo install -o jarvis-egress -g jarvis-egress -m 0600 \/dev\/null "\$nonce_file"/);
  assert.doesNotMatch(origin, /nonce_file="\/tmp\/jarvis-egress-nonces-/);
  assert.doesNotMatch(workflow, /\/tmp\/jarvis-egress-nonces-\$GITHUB_RUN_ID\.jsonl/);
});

test("staging origin receives the exact OIDC Worker ID variable consumed by the server", () => {
  assert.match(workflow, /OFFICIAL_PAGE_EGRESS_OIDC_WORKER_ID="\$WORKER_ID"/);
  assert.doesNotMatch(workflow, /OFFICIAL_PAGE_EGRESS_WORKER_ID=/);
  assert.match(egressServer, /workerId:\s*process\.env\.OFFICIAL_PAGE_EGRESS_OIDC_WORKER_ID/);
});

test("staging Cloudflare resource inventory uses valid filters and bounded API page sizes", () => {
  const stagingScript = readFileSync(new URL("../official-page-egress-staging/scripts/cloudflare-staging.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(stagingScript, /is_deleted=false0|per_page=10000|order_by=created_on&order=desc&order_by=/);
  assert.match(stagingScript, /\/cfd_tunnel\?is_deleted=false/);
  assert.match(stagingScript, /perPage:\s*1000/);
  assert.match(stagingScript, /perPage:\s*100/);
  assert.match(stagingScript, /redirect:\s*"error"/);
});


test("Cloudflare staging preflight uses an account-owned token and a distinct production-account guard", () => {
  const cloudflareScript = readFileSync(new URL("../official-page-egress-staging/scripts/cloudflare-staging.mjs", import.meta.url), "utf8");
  assert.match(workflow, /JARVIS_STAGING_CLOUDFLARE_API_TOKEN/);
  assert.match(workflow, /JARVIS_STAGING_CLOUDFLARE_ACCOUNT_ID/);
  assert.match(workflow, /JARVIS_PRODUCTION_CLOUDFLARE_ACCOUNT_ID/);
  assert.match(cloudflareScript, /token\.tokenType !== "account"/);
  assert.match(cloudflareScript, /validateStagingAccountIsolation\(config\.accountId, config\.productionAccountId\)/);
  assert.match(cloudflareScript, /validateAccountOwnedTokenPolicyScope\(token\.policies, config\.accountId, allowedPermissionIds\)/);
  assert.match(cloudflareScript, /Account API Tokens Read/);
});

test("live qualification uses a separate Cloudflare staging account and dedicated Account API Token", () => {
  assert.match(workflow, /secrets\.JARVIS_STAGING_CLOUDFLARE_API_TOKEN/);
  assert.match(workflow, /secrets\.JARVIS_STAGING_CLOUDFLARE_ACCOUNT_ID/);
  assert.match(workflow, /vars\.JARVIS_PRODUCTION_CLOUDFLARE_ACCOUNT_ID/);
  assert.doesNotMatch(workflow, /secrets\.CLOUDFLARE_API_TOKEN|secrets\.CLOUDFLARE_ACCOUNT_ID|vars\.CLOUDFLARE_ACCOUNT_ID(?!\.JARVIS_PRODUCTION_CLOUDFLARE_ACCOUNT_ID)/);
  const productionWorkflow = readFileSync(new URL("../../.github/workflows/deploy-worker-planning.yml", import.meta.url), "utf8");
  const productionMatch = productionWorkflow.match(/CLOUDFLARE_ACCOUNT_ID:\s*([a-f0-9]{32})/i);
  assert.ok(productionMatch, "mainline planning workflow must declare the production account ID");
  assert.ok(workflow.includes("vars.JARVIS_PRODUCTION_CLOUDFLARE_ACCOUNT_ID || '" + productionMatch[1] + "'"),
    "staging isolation must fall back to the same production account ID used by mainline");
  const stagingScript = readFileSync(new URL("../official-page-egress-staging/scripts/cloudflare-staging.mjs", import.meta.url), "utf8");
  assert.match(stagingScript, /validateStagingAccountIsolation\(config\.accountId, config\.productionAccountId\)/);
  assert.match(stagingScript, /token\.tokenType !== "account"/);
  assert.match(stagingScript, /validateAccountOwnedTokenPolicyScope\(token\.policies, config\.accountId, allowedPermissionIds\)/);
});
