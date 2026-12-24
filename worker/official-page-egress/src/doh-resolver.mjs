import https from "node:https";
import { randomInt } from "node:crypto";

const DOH_URL = new URL("https://cloudflare-dns.com/dns-query");
const BOOTSTRAP_IPS = Object.freeze(["1.1.1.1", "1.0.0.1"]);
const DEFAULT_TIMEOUT_MS = 5_000;
const MAX_RESPONSE_BYTES = 64 * 1024;
const MAX_RECORDS = 512;
const MAX_CNAME_DEPTH = 8;
const RETRYABLE_NETWORK_CODES = new Set(["ECONNREFUSED", "ECONNRESET", "EHOSTUNREACH", "ENETUNREACH", "ETIMEDOUT"]);

function encodeName(value) {
  const labels = value.toLowerCase().split(".");
  const parts = [];
  for (const label of labels) {
    const bytes = Buffer.from(label, "ascii");
    if (!bytes.length || bytes.length > 63 || !/^[a-z0-9-]+$/.test(label) ||
        label.startsWith("-") || label.endsWith("-")) {
      throw new Error("DoH hostname contains an invalid DNS label");
    }
    parts.push(Buffer.from([bytes.length]), bytes);
  }
  parts.push(Buffer.from([0]));
  return Buffer.concat(parts);
}

function makeQuery(hostname, type) {
  const id = randomInt(0x10000);
  const header = Buffer.alloc(12);
  header.writeUInt16BE(id, 0);
  header.writeUInt16BE(0x0100, 2); // Standard query, recursion desired.
  header.writeUInt16BE(1, 4);
  const question = Buffer.alloc(4);
  question.writeUInt16BE(type, 0);
  question.writeUInt16BE(1, 2); // IN.
  return { id, bytes: Buffer.concat([header, encodeName(hostname), question]) };
}

function readName(packet, start) {
  let offset = start;
  let nextOffset = null;
  let jumps = 0;
  let expandedLength = 0;
  const labels = [];
  const visited = new Set();
  while (true) {
    if (offset >= packet.length) throw new Error("Malformed DNS name");
    const length = packet[offset];
    if ((length & 0xc0) === 0xc0) {
      if (offset + 1 >= packet.length) throw new Error("Truncated DNS compression pointer");
      const pointer = ((length & 0x3f) << 8) | packet[offset + 1];
      if (pointer < 12 || pointer >= offset || pointer >= packet.length || visited.has(pointer) || ++jumps > 16) {
        throw new Error("Invalid DNS compression pointer");
      }
      visited.add(pointer);
      if (nextOffset === null) nextOffset = offset + 2;
      offset = pointer;
      continue;
    }
    if ((length & 0xc0) !== 0 || length > 63) throw new Error("Invalid DNS label length");
    offset++;
    if (length === 0) {
      return { name: labels.join("."), nextOffset: nextOffset ?? offset };
    }
    if (offset + length > packet.length) throw new Error("Truncated DNS label");
    const label = packet.subarray(offset, offset + length).toString("ascii").toLowerCase();
    if (!/^[a-z0-9-]+$/.test(label) || label.startsWith("-") || label.endsWith("-")) {
      throw new Error("Invalid DNS label data");
    }
    expandedLength += length + 1;
    if (expandedLength > 254 || labels.length >= 127) throw new Error("DNS name exceeds the wire-format limit");
    labels.push(label);
    offset += length;
  }
}

function parseResponse(packet, query, hostname, type) {
  if (!Buffer.isBuffer(packet) || packet.length < 17 || packet.length > MAX_RESPONSE_BYTES) {
    throw new Error("Malformed DoH DNS response");
  }
  const id = packet.readUInt16BE(0);
  const flags = packet.readUInt16BE(2);
  const qdCount = packet.readUInt16BE(4);
  const anCount = packet.readUInt16BE(6);
  const nsCount = packet.readUInt16BE(8);
  const arCount = packet.readUInt16BE(10);
  if (id !== query.id || !(flags & 0x8000) || (flags & 0x7800) !== 0 ||
      (flags & 0x0200) !== 0 || (flags & 0x000f) !== 0 || qdCount !== 1 ||
      anCount + nsCount + arCount > MAX_RECORDS) {
    throw new Error("DoH DNS response flags, ID, or counts are invalid");
  }
  let offset = 12;
  const questionName = readName(packet, offset);
  offset = questionName.nextOffset;
  if (offset + 4 > packet.length) throw new Error("Truncated DNS question");
  const questionType = packet.readUInt16BE(offset);
  const questionClass = packet.readUInt16BE(offset + 2);
  offset += 4;
  if (questionName.name !== hostname || questionType !== type || questionClass !== 1) {
    throw new Error("DoH DNS question does not match the request");
  }

  const records = [];
  const totalRecords = anCount + nsCount + arCount;
  for (let i = 0; i < totalRecords; i++) {
    const owner = readName(packet, offset);
    offset = owner.nextOffset;
    if (offset + 10 > packet.length) throw new Error("Truncated DNS resource record");
    const recordType = packet.readUInt16BE(offset);
    const recordClass = packet.readUInt16BE(offset + 2);
    const rdLength = packet.readUInt16BE(offset + 8);
    offset += 10;
    const end = offset + rdLength;
    if (end > packet.length) throw new Error("Truncated DNS resource data");
    if (recordClass === 1 && (recordType === 1 || recordType === 28)) {
      const requiredLength = recordType === 1 ? 4 : 16;
      if (rdLength !== requiredLength) throw new Error("Malformed DNS address record length");
      const address = recordType === 1
        ? [...packet.subarray(offset, end)].join(".")
        : formatIpv6(packet.subarray(offset, end));
      if (i < anCount) records.push({ owner: owner.name, type: recordType, address });
    } else if (recordClass === 1 && recordType === 5) {
      const target = readName(packet, offset);
      if (!target.name || target.nextOffset !== end) throw new Error("Malformed DNS CNAME record");
      if (i < anCount) records.push({ owner: owner.name, type: 5, target: target.name });
    }
    offset = end;
  }
  if (offset !== packet.length) throw new Error("Unexpected trailing bytes in DNS response");

  const addresses = [];
  let current = hostname;
  const visited = new Set();
  for (let depth = 0; depth <= MAX_CNAME_DEPTH; depth++) {
    if (visited.has(current)) throw new Error("DNS CNAME loop detected");
    visited.add(current);
    const matching = records.filter((record) => record.owner === current);
    for (const record of matching) {
      if (record.type === type) addresses.push(record.address);
    }
    const aliases = [...new Set(matching.filter((record) => record.type === 5).map((record) => record.target))];
    if (aliases.length === 0) break;
    if (aliases.length !== 1 || depth === MAX_CNAME_DEPTH) throw new Error("Ambiguous or excessive DNS CNAME chain");
    current = aliases[0];
  }
  return addresses;
}

function formatIpv6(bytes) {
  const groups = [];
  for (let i = 0; i < 16; i += 2) groups.push(bytes.readUInt16BE(i).toString(16));
  let bestStart = -1;
  let bestLength = 1;
  for (let i = 0; i < groups.length;) {
    if (groups[i] !== "0") { i++; continue; }
    let end = i;
    while (end < groups.length && groups[end] === "0") end++;
    if (end - i > bestLength) { bestStart = i; bestLength = end - i; }
    i = end;
  }
  if (bestStart < 0) return groups.join(":");
  const left = groups.slice(0, bestStart).join(":");
  const right = groups.slice(bestStart + bestLength).join(":");
  return left + "::" + right;
}

function requestOnce({ hostname, type, query, bootstrapIp, requestImpl, timeoutMs, signal }) {
  return new Promise((resolve, reject) => {
    let request;
    let settled = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      signal?.removeEventListener("abort", onAbort);
      if (error) reject(error);
      else resolve(value);
    };
    const onAbort = () => {
      const error = new Error("DoH request cancelled");
      request?.destroy(error);
      finish(error);
    };
    const timer = setTimeout(() => {
      const error = new Error("DoH request timed out");
      request?.destroy(error);
      finish(error);
    }, timeoutMs);
    if (signal?.aborted) return onAbort();

    const lookup = (requestedHostname, options, callback) => {
      if (requestedHostname !== DOH_URL.hostname) {
        callback(new Error("DoH bootstrap hostname mismatch"));
        return;
      }
      if (options?.all) callback(null, [{ address: bootstrapIp, family: 4 }]);
      else callback(null, bootstrapIp, 4);
    };
    signal?.addEventListener("abort", onAbort, { once: true });
    try {
      request = requestImpl(DOH_URL, {
        method: "POST",
        agent: false,
        lookup,
        servername: DOH_URL.hostname,
        rejectUnauthorized: true,
        minVersion: "TLSv1.2",
        maxHeaderSize: 8 * 1024,
        headers: {
          "Accept": "application/dns-message",
          "Content-Type": "application/dns-message",
          "Content-Length": String(query.bytes.length),
          "Accept-Encoding": "identity",
          "Connection": "close",
        },
      }, (response) => {
        const chunks = [];
        let size = 0;
        const mediaType = String(response.headers?.["content-type"] || "").split(";", 1)[0].trim().toLowerCase();
        if (response.statusCode !== 200 || mediaType !== "application/dns-message" ||
            String(response.headers?.["content-encoding"] || "identity").toLowerCase() !== "identity") {
          response.destroy();
          finish(new Error("DoH HTTP response status or media type is invalid"));
          return;
        }
        response.on("data", (chunk) => {
          if (settled) return;
          const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
          size += bytes.length;
          if (size > MAX_RESPONSE_BYTES) {
            const error = new Error("DoH response exceeds the byte limit");
            response.destroy(error);
            request?.destroy(error);
            finish(error);
            return;
          }
          chunks.push(bytes);
        });
        response.on("end", () => {
          try { finish(null, parseResponse(Buffer.concat(chunks, size), query, hostname, type)); }
          catch (error) { finish(error); }
        });
        response.on("error", (error) => finish(error));
      });
      request.on("error", (error) => {
        if (RETRYABLE_NETWORK_CODES.has(error?.code)) error.retryable = true;
        finish(error);
      });
      request.end(query.bytes);
    } catch (error) {
      finish(error);
    }
  });
}

export function createDohResolver({ requestImpl = https.request, timeoutMs = DEFAULT_TIMEOUT_MS } = {}) {
  if (typeof requestImpl !== "function" || !Number.isSafeInteger(timeoutMs) ||
      timeoutMs < 100 || timeoutMs > DEFAULT_TIMEOUT_MS) {
    throw new Error("DoH resolver configuration is invalid");
  }
  const controller = new AbortController();
  const resolve = async (hostname, type) => {
    if (typeof hostname !== "string" || hostname.length < 1 || hostname.length > 253 ||
        hostname !== hostname.toLowerCase() || hostname.endsWith(".")) {
      throw new Error("Invalid canonical hostname for DoH");
    }
    const query = makeQuery(hostname, type);
    let lastError;
    for (const bootstrapIp of BOOTSTRAP_IPS) {
      try {
        return await requestOnce({
          hostname, type, query, bootstrapIp, requestImpl, timeoutMs, signal: controller.signal,
        });
      } catch (error) {
        lastError = error;
        if (controller.signal.aborted || !error?.retryable) throw error;
      }
    }
    throw new Error("Pinned DoH resolver failed closed", { cause: lastError });
  };
  return Object.freeze({
    resolve4: (hostname) => resolve(hostname, 1),
    resolve6: (hostname) => resolve(hostname, 28),
    cancel: () => controller.abort(),
  });
}
