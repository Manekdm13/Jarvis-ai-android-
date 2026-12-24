import { chmodSync, existsSync, mkdirSync, readdirSync, unlinkSync, writeFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { createHash } from "node:crypto";
function runOpenSsl(args) { execFileSync("openssl", args, { stdio: "ignore" }); }
function createCa(directory, name) {
  const key = resolve(directory, name + "-ca.key");
  const cert = resolve(directory, name + "-ca.crt");
  runOpenSsl(["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days", "1",
    "-subj", "/CN=Jarvis Ephemeral " + name + " CA",
    "-addext", "basicConstraints=critical,CA:TRUE",
    "-addext", "keyUsage=critical,keyCertSign,cRLSign"]);
  return { key, cert };
}
function createLeaf(directory, name, commonName, ca, usage, san) {
  const key = resolve(directory, name + ".key");
  const csr = resolve(directory, name + ".csr");
  const cert = resolve(directory, name + ".crt");
  const extensionFile = resolve(directory, name + ".ext");
  runOpenSsl(["req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", csr, "-subj", "/CN=" + commonName]);
  writeFileSync(extensionFile, [
    "basicConstraints=critical,CA:FALSE",
    "keyUsage=critical,digitalSignature,keyEncipherment",
    "extendedKeyUsage=" + usage,
    "subjectAltName=" + san,
    "",
  ].join("\n"), { mode: 0o600 });
  runOpenSsl(["x509", "-req", "-in", csr, "-CA", ca.cert, "-CAkey", ca.key, "-CAcreateserial",
    "-out", cert, "-days", "1", "-sha256", "-extfile", extensionFile]);
  return { key, cert, csr, extensionFile };
}
export function generateEphemeralCertificates(directory) {
  const output = resolve(directory);
  if (existsSync(output) && readdirSync(output).length > 0) throw new Error("Certificate output directory must be empty");
  mkdirSync(output, { recursive: true, mode: 0o700 });
  chmodSync(output, 0o700);
  const originCa = createCa(output, "origin");
  const clientCa = createCa(output, "client");
  const origin = createLeaf(output, "origin", "localhost", originCa, "serverAuth", "DNS:localhost");
  const client = createLeaf(output, "client", "jarvis-vpc-staging-client", clientCa, "clientAuth", "DNS:jarvis-vpc-staging-client");
  const fingerprint = createHash("sha256").update(execFileSync("openssl", ["x509", "-in", client.cert, "-outform", "DER"])).digest("hex");
  writeFileSync(resolve(output, "client-cert.sha256"), fingerprint + "\n", { mode: 0o600 });
  for (const file of [originCa.key, clientCa.key, origin.csr, client.csr, origin.extensionFile, client.extensionFile]) {
    unlinkSync(file);
  }
  for (const file of [originCa.cert, clientCa.cert, origin.key, origin.cert, client.key, client.cert, resolve(output, "client-cert.sha256")]) {
    chmodSync(file, 0o600);
  }
  return { directory: output, clientFingerprint: fingerprint };
}
function argument(name) {
  const index = process.argv.indexOf(name);
  return index < 0 ? undefined : process.argv[index + 1];
}
if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const output = argument("--output-dir");
  if (!output) throw new Error("Usage: generate-ephemeral-certs.mjs --output-dir <path>");
  const result = generateEphemeralCertificates(output);
  console.log("Ephemeral origin and client certificates generated; fingerprint " + result.clientFingerprint);
}
