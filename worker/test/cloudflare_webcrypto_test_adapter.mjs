import { timingSafeEqual } from "node:crypto";

/**
 * Node's WebCrypto does not expose Cloudflare's SubtleCrypto.timingSafeEqual.
 * Adapt the global crypto object for this test process only. Returning a stable
 * SubtleCrypto proxy is important because Node may expose the subtle property
 * through a getter; patching one retrieved instance is not reliable.
 */
export function installCloudflareWebCryptoTestAdapter() {
  const originalCrypto = globalThis.crypto;
  if (typeof originalCrypto.subtle.timingSafeEqual === "function") return;

  const originalSubtle = originalCrypto.subtle;
  const adaptedSubtle = new Proxy(originalSubtle, {
    get(target, property) {
      if (property === "timingSafeEqual") return timingSafeEqual;
      const value = Reflect.get(target, property, target);
      return typeof value === "function" ? value.bind(target) : value;
    },
  });

  Object.defineProperty(globalThis, "crypto", {
    configurable: true,
    value: new Proxy(originalCrypto, {
      get(target, property) {
        if (property === "subtle") return adaptedSubtle;
        const value = Reflect.get(target, property, target);
        return typeof value === "function" ? value.bind(target) : value;
      },
    }),
  });

  if (typeof globalThis.crypto.subtle.timingSafeEqual !== "function") {
    throw new Error("Node test adapter failed to expose constant-time digest comparison.");
  }
}
