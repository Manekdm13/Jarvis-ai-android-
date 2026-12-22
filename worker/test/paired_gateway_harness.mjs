/** Test-only signer for exercising the real paired-device gateway auth path. */
export async function createPairedGatewayHarness(worker) {
  const keys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const publicJwk = await crypto.subtle.exportKey("jwk", keys.publicKey);
  const nonces = new Set();
  const consumedOwnerApprovals = new Set();
  let hostDeviceRow = null;
  const db = {
    prepare(sql) {
      let values = [];
      return {
        bind(...args) { values = args; return this; },
        async first() {
          if (sql.includes("SELECT device_id, revoked_at FROM devices")) return { device_id: values[0], revoked_at: null };
          if (sql.includes("SELECT public_key_jwk FROM device_app_keys")) return { public_key_jwk: JSON.stringify(publicJwk) };
          if (sql.includes("SELECT d.device_id, d.last_seen_at, k.paired_at FROM devices d")) return hostDeviceRow;
          return null;
        },
        async run() {
          if (sql.includes("INSERT INTO device_dispatch_nonces")) {
            const key = values[0] + ":" + values[1];
            if (nonces.has(key)) throw new Error("duplicate nonce");
            nonces.add(key);
          }
          if (sql.includes("INSERT OR IGNORE INTO owner_action_approvals")) {
            const approvalId = values[0];
            if (consumedOwnerApprovals.has(approvalId)) return { meta: { changes: 0 } };
            consumedOwnerApprovals.add(approvalId);
            return { meta: { changes: 1 } };
          }
          return { success: true, meta: { changes: 1 } };
        },
      };
    },
    async batch(statements) { const results = []; for (const statement of statements) results.push(await statement.run()); return results; },
  };
  const realFetch = worker.fetch.bind(worker);
  return {
    setHostDeviceRow(row) { hostDeviceRow = row; },
    env(extra = {}) { return { DEVICE_DB: db, CHAT_LIMITER: { limit: async () => ({ success: true }) }, ...extra }; },
    async fetch(request, bindings = {}) {
      const url = new URL(request.url);
      if (["/v1/chat", "/v1/web-agent", "/v1/tts", "/v1/food/calculate", "/v1/missions/host/status", "/v1/owner/actions/execute"].includes(url.pathname)) {
        const body = request.method === "GET" ? "" : await request.clone().text();
        const timestamp = String(Date.now());
        const nonce = Buffer.from(crypto.getRandomValues(new Uint8Array(24))).toString("base64url");
        const bodyHash = Buffer.from(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body))).toString("hex");
        const canonical = [timestamp, nonce, request.method.toUpperCase(), url.pathname + url.search, bodyHash].join(".");
        const signature = Buffer.from(await crypto.subtle.sign(
          { name: "ECDSA", hash: "SHA-256" }, keys.privateKey, new TextEncoder().encode(canonical)
        )).toString("base64url");
        const headers = new Headers(request.headers);
        headers.set("X-Jarvis-Device-Id", "android-ci-device");
        headers.set("X-Jarvis-Timestamp", timestamp);
        headers.set("X-Jarvis-Nonce", nonce);
        headers.set("X-Jarvis-Signature", signature);
        request = new Request(request, { headers });
      }
      return realFetch(request, { ...this.env(), ...bindings, DEVICE_DB: bindings.DEVICE_DB || db });
    },
  };
}
