import { randomUUID } from "node:crypto";
import { chmod, mkdir, open, readFile, rename } from "node:fs/promises";
import { dirname } from "node:path";

const MAX_NONCES = 10_000;
// Cloudflare OIDC bearer tokens are valid for five minutes; retain replay nonces
// for the full token lifetime plus a one-minute safety margin.
const NONCE_RETENTION_MS = 360_000;
const NONCE_PATTERN = /^[a-f0-9]{32,128}$/;

async function atomicReplace(filePath, entries) {
  const temporaryPath = filePath + "." + randomUUID() + ".tmp";
  const temporary = await open(temporaryPath, "wx", 0o600);
  try {
    for (const [nonce, expiry] of entries) {
      await temporary.writeFile(JSON.stringify({ nonce, expiry }) + "\n");
    }
    await temporary.sync();
  } finally {
    await temporary.close();
  }
  await rename(temporaryPath, filePath);
  await chmod(filePath, 0o600);
  const directory = await open(dirname(filePath), "r");
  try { await directory.sync(); } finally { await directory.close(); }
}

export async function createNonceStore(filePath, clock = Date.now) {
  const entries = new Map();
  let handle = null;
  let faulted = false;
  let writes = 0;
  if (filePath) {
    await mkdir(dirname(filePath), { recursive: true, mode: 0o700 });
    await chmod(dirname(filePath), 0o700);
    try {
      const raw = await readFile(filePath, "utf8");
      for (const line of raw.split("\n")) {
        if (!line) continue;
        let entry;
        try { entry = JSON.parse(line); } catch { throw new Error("Nonce replay store contains malformed data"); }
        if (!entry || Object.keys(entry).sort().join(",") !== "expiry,nonce" ||
            typeof entry.nonce !== "string" || !NONCE_PATTERN.test(entry.nonce) ||
            !Number.isSafeInteger(entry.expiry)) {
          throw new Error("Nonce replay store contains an invalid entry");
        }
        if (entry.expiry > clock()) entries.set(entry.nonce, entry.expiry);
      }
    } catch (error) {
      if (error?.code !== "ENOENT") throw error;
    }
    await atomicReplace(filePath, entries);
    handle = await open(filePath, "a", 0o600);
  }

  let queue = Promise.resolve();
  let closePromise;
  const consume = (nonce, now = clock()) => {
    const operation = queue.then(async () => {
      if (faulted) return "storage_error";
      if (typeof nonce !== "string" || !NONCE_PATTERN.test(nonce)) return "invalid";
      for (const [key, expiry] of entries) if (expiry <= now) entries.delete(key);
      if (entries.has(nonce)) return "replay";
      if (entries.size >= MAX_NONCES) return "capacity";
      const expiry = now + NONCE_RETENTION_MS;
      entries.set(nonce, expiry);
      if (handle) {
        try {
          await handle.writeFile(JSON.stringify({ nonce, expiry }) + "\n");
          await handle.sync();
          writes++;
          if (writes % 256 === 0) {
            await handle.close();
            handle = null;
            await atomicReplace(filePath, entries);
            handle = await open(filePath, "a", 0o600);
          }
        } catch {
          entries.delete(nonce);
          faulted = true;
          try { await handle?.close(); } catch { /* Fail closed. */ }
          handle = null;
          return "storage_error";
        }
      }
      return "valid";
    });
    queue = operation.catch(() => {});
    return operation;
  };
  const close = () => {
    if (!closePromise) closePromise = (async () => { await queue; const current = handle; handle = null; await current?.close(); })();
    return closePromise;
  };
  return {
    consume,
    get healthy() { return !faulted; },
    close,
  };
}
