import { timingSafeEqual } from "node:crypto";

/**
 * Node's WebCrypto does not expose Cloudflare's SubtleCrypto.timingSafeEqual.
 * Install the equivalent Node primitive for Worker tests only. Production code
 * remains bound to the Cloudflare Workers Web Crypto API.
 */
export function installCloudflareWebCryptoTestAdapter() {
  if (typeof globalThis.crypto?.subtle?.timingSafeEqual === "function") return;
  Object.defineProperty(globalThis.crypto.subtle, "timingSafeEqual", {
    configurable: true,
    value: (left, right) => timingSafeEqual(left, right),
  });
}
