export type OfficialPageRequest = {
  url(): string;
  continue(): Promise<unknown>;
  abort(errorCode?: string): Promise<unknown>;
};

export type OfficialPagePage = {
  setRequestInterception(enabled: boolean): Promise<void>;
  on(event: "request", listener: (request: OfficialPageRequest) => void): void;
};

/**
 * Arbitrary official-page browsing stays disabled until a resolver-aware egress
 * proxy can pin public DNS answers and reject private/reserved address ranges.
 * Browser Run hostname guardrails alone do not establish that guarantee.
 */
export const OFFICIAL_PAGE_READER_EGRESS_QUALIFIED = false;

type AllowedHostnames = string | readonly string[];

/** Allow only HTTPS requests to an explicitly enumerated hostname on default TLS port. */
export function isAllowedOfficialPageRequestUrl(value: string, allowedHostnames: AllowedHostnames): boolean {
  try {
    const url = new URL(value);
    const allowed = typeof allowedHostnames === "string" ? [allowedHostnames] : [...allowedHostnames];
    return url.protocol === "https:" &&
      allowed.some((hostname) => url.hostname.toLowerCase() === hostname.toLowerCase()) &&
      !url.username && !url.password &&
      (url.port === "" || url.port === "443");
  } catch {
    return false;
  }
}

/** Install request filtering before the first navigation; failures never widen access. */
export async function installOfficialPageRequestPolicy(
  page: OfficialPagePage,
  allowedHostnames: AllowedHostnames,
): Promise<void> {
  await page.setRequestInterception(true);
  page.on("request", (request) => {
    const action = isAllowedOfficialPageRequestUrl(request.url(), allowedHostnames)
      ? request.continue()
      : request.abort("blockedbyclient");
    void action.catch(() => {
      // A failed interception action must not trigger a permissive retry.
    });
  });
}

/** Browser Run hostname allowlist; this is not an IP-resolution security boundary. */
export function officialPageBrowserGuardrails(allowedHostnames: AllowedHostnames): { allowedDomains: string[] } {
  const allowed = typeof allowedHostnames === "string" ? [allowedHostnames] : [...allowedHostnames];
  return { allowedDomains: allowed.map((hostname) => hostname.toLowerCase()) };
}
