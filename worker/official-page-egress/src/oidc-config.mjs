export function validateCloudflareOidcIssuer(issuer) {
  if (typeof issuer !== "string" ||
      !/^https:\/\/oidc\.cloudflare\.com\/accounts\/[a-f0-9]{32}$/.test(issuer)) {
    throw new Error("OIDC issuer must be the exact Cloudflare account issuer");
  }
  return issuer;
}

export function validateWorkerOidcConfig({ issuer, audience, workerId } = {}) {
  const normalizedIssuer = validateCloudflareOidcIssuer(issuer);
  if (typeof audience !== "string" || audience.length < 1 || audience.length > 256 ||
      /\s/.test(audience)) {
    throw new Error("OIDC audience is invalid");
  }
  if (typeof workerId !== "string" || !/^[A-Za-z0-9._-]{1,128}$/.test(workerId)) {
    throw new Error("OIDC Worker ID is invalid");
  }
  return Object.freeze({ issuer: normalizedIssuer, audience, workerId });
}
