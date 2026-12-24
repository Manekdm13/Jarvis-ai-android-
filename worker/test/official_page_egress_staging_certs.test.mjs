import test, { after } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtemp, readFile, rm, stat } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { generateEphemeralCertificates } from "../official-page-egress-staging/scripts/generate-ephemeral-certs.mjs";

const directory = await mkdtemp(join(tmpdir(), "jarvis-staging-cert-test-"));
after(async () => { await rm(directory, { recursive: true, force: true }); });

function openssl(args) {
  return execFileSync("openssl", args, { encoding: "utf8" });
}

test("ephemeral origin and client certificates have correct EKUs, SANs, trust chains, and private-file modes", async () => {
  const result = generateEphemeralCertificates(directory);
  assert.match(result.clientFingerprint, /^[a-f0-9]{64}$/);
  const originVerify = openssl(["verify", "-purpose", "sslserver", "-CAfile", resolve(directory, "origin-ca.crt"), resolve(directory, "origin.crt")]);
  const clientVerify = openssl(["verify", "-purpose", "sslclient", "-CAfile", resolve(directory, "client-ca.crt"), resolve(directory, "client.crt")]);
  assert.ok(originVerify.includes("origin.crt: OK"));
  assert.ok(clientVerify.includes("client.crt: OK"));
  assert.match(openssl(["x509", "-in", resolve(directory, "origin.crt"), "-noout", "-ext", "subjectAltName"]), /DNS:localhost/);
  assert.match(openssl(["x509", "-in", resolve(directory, "client.crt"), "-noout", "-ext", "extendedKeyUsage"]), /TLS Web Client Authentication/);
  assert.equal((await readFile(resolve(directory, "client-cert.sha256"), "utf8")).trim(), result.clientFingerprint);
  for (const file of ["origin.key", "client.key", "origin-ca.crt", "client-ca.crt", "origin.crt", "client.crt", "client-cert.sha256"]) {
    assert.equal((await stat(resolve(directory, file))).mode & 0o777, 0o600);
  }
  assert.equal((await stat(directory)).mode & 0o777, 0o700);
  await assert.rejects(readFile(resolve(directory, "origin-ca.key")));
  await assert.rejects(readFile(resolve(directory, "client-ca.key")));
});
