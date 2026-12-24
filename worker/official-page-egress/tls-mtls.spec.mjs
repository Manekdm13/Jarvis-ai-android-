import test, { after } from "node:test";
import assert from "node:assert/strict";
import https from "node:https";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createEgressServer } from "./src/server.mjs";

const directory = await mkdtemp(join(tmpdir(), "jarvis-egress-mtls-"));
function openssl(args) {
  execFileSync("openssl", args, { stdio: "ignore" });
}
function createCa(name) {
  const key = join(directory, name + "-ca.key");
  const cert = join(directory, name + "-ca.crt");
  openssl([
    "req", "-x509", "-newkey", "rsa:2048", "-nodes",
    "-keyout", key, "-out", cert, "-days", "2",
    "-subj", "/CN=" + name + "-test-ca",
    "-addext", "basicConstraints=critical,CA:TRUE",
    "-addext", "keyUsage=critical,keyCertSign,cRLSign",
  ]);
  return { key, cert };
}
async function createLeaf(name, commonName, ca, usage, san) {
  const key = join(directory, name + ".key");
  const csr = join(directory, name + ".csr");
  const cert = join(directory, name + ".crt");
  const ext = join(directory, name + ".ext");
  openssl([
    "req", "-new", "-newkey", "rsa:2048", "-nodes",
    "-keyout", key, "-out", csr, "-subj", "/CN=" + commonName,
  ]);
  await writeFile(ext, [
    "basicConstraints=critical,CA:FALSE",
    "keyUsage=critical,digitalSignature,keyEncipherment",
    "extendedKeyUsage=" + usage,
    "subjectAltName=" + san,
    "",
  ].join("\n"));
  openssl([
    "x509", "-req", "-in", csr, "-CA", ca.cert, "-CAkey", ca.key,
    "-CAcreateserial", "-out", cert, "-days", "2", "-sha256", "-extfile", ext,
  ]);
  return { key, cert };
}

const originCa = createCa("origin");
const clientCa = createCa("client");
const rogueCa = createCa("rogue");
const serverIdentity = await createLeaf("origin-server", "localhost", originCa, "serverAuth", "DNS:localhost");
const clientIdentity = await createLeaf("vpc-client", "jarvis-vpc-staging-client", clientCa, "clientAuth", "DNS:jarvis-vpc-staging-client");
const alternateClient = await createLeaf("alternate-vpc-client", "alternate-vpc-client", clientCa, "clientAuth", "DNS:alternate-vpc-client");
const rogueClient = await createLeaf("rogue-vpc-client", "rogue-vpc-client", rogueCa, "clientAuth", "DNS:rogue-vpc-client");
const originCaPem = await readFile(originCa.cert);
const clientCaPem = await readFile(clientCa.cert);
const rogueCaPem = await readFile(rogueCa.cert);
const clientCertPem = await readFile(clientIdentity.cert);
const clientKeyPem = await readFile(clientIdentity.key);
const alternateClientCertPem = await readFile(alternateClient.cert);
const alternateClientKeyPem = await readFile(alternateClient.key);
const rogueClientCertPem = await readFile(rogueClient.cert);
const rogueClientKeyPem = await readFile(rogueClient.key);
const fingerprint = createHash("sha256")
  .update(execFileSync("openssl", ["x509", "-in", clientIdentity.cert, "-outform", "DER"]))
  .digest("hex");

after(async () => {
  await rm(directory, { recursive: true, force: true });
});

async function withTlsServer(tlsOptions, run) {
  const server = createEgressServer({
    tlsOptions,
    verifyWorkerToken: async () => ({ sub: "worker:staging-worker", execution: "deployed" }),
    fetchPage: async () => ({ finalUrl: "https://docs.example.com/", statusCode: 200, contentType: "text/plain", body: Buffer.from("ok") }),
  });
  await server.nonceStoreReady;
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  try {
    await run(server.address().port);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

function request(port, {
  ca = originCaPem,
  cert,
  key,
  servername = "localhost",
} = {}) {
  return new Promise((resolve, reject) => {
    const req = https.request({
      host: "127.0.0.1",
      port,
      path: "/healthz",
      method: "GET",
      servername,
      ca,
      cert,
      key,
      rejectUnauthorized: true,
      minVersion: "TLSv1.2",
    }, (response) => {
      const chunks = [];
      response.on("data", (chunk) => chunks.push(chunk));
      response.on("end", () => resolve({ status: response.statusCode, body: Buffer.concat(chunks).toString("utf8") }));
    });
    req.on("error", reject);
    req.end();
  });
}

test("production egress server refuses to start without HTTPS+mTLS credentials", () => {
  assert.throws(() => createEgressServer(), /TLS|HTTPS|mTLS/i);
});

test("VPC client with the trusted certificate and exact fingerprint reaches the service", async () => {
  await withTlsServer({
    key: await readFile(serverIdentity.key),
    cert: await readFile(serverIdentity.cert),
    ca: clientCaPem,
    clientCertSha256: fingerprint,
  }, async (port) => {
    const response = await request(port, { cert: clientCertPem, key: clientKeyPem });
    assert.equal(response.status, 200);
    assert.match(response.body, /"status":"ok"/);
  });
});

test("mTLS rejects a missing client certificate", async () => {
  await withTlsServer({
    key: await readFile(serverIdentity.key),
    cert: await readFile(serverIdentity.cert),
    ca: clientCaPem,
    clientCertSha256: fingerprint,
  }, async (port) => {
    await assert.rejects(request(port));
  });
});

test("mTLS rejects a client certificate issued by an untrusted CA", async () => {
  await withTlsServer({
    key: await readFile(serverIdentity.key),
    cert: await readFile(serverIdentity.cert),
    ca: clientCaPem,
    clientCertSha256: fingerprint,
  }, async (port) => {
    await assert.rejects(request(port, { cert: rogueClientCertPem, key: rogueClientKeyPem }));
  });
});

test("mTLS rejects a trusted client CA certificate with the wrong pinned identity", async () => {
  await withTlsServer({
    key: await readFile(serverIdentity.key),
    cert: await readFile(serverIdentity.cert),
    ca: clientCaPem,
    clientCertSha256: fingerprint,
  }, async (port) => {
    await assert.rejects(request(port, { cert: alternateClientCertPem, key: alternateClientKeyPem }));
  });
});

test("the VPC client rejects an origin certificate signed by the wrong CA", async () => {
  await withTlsServer({
    key: await readFile(serverIdentity.key),
    cert: await readFile(serverIdentity.cert),
    ca: clientCaPem,
    clientCertSha256: fingerprint,
  }, async (port) => {
    await assert.rejects(request(port, { ca: rogueCaPem, cert: clientCertPem, key: clientKeyPem }));
  });
});

test("the VPC client rejects an origin hostname mismatch", async () => {
  await withTlsServer({
    key: await readFile(serverIdentity.key),
    cert: await readFile(serverIdentity.cert),
    ca: clientCaPem,
    clientCertSha256: fingerprint,
  }, async (port) => {
    await assert.rejects(request(port, { servername: "not-localhost.example", cert: clientCertPem, key: clientKeyPem }));
  });
});
