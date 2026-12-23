export type OfficialPageRequest = {
  url(): string;
  continue(): Promise<unknown>;
  abort(errorCode?: string): Promise<unknown>;
};

export type OfficialPagePage = {
  setRequestInterception(enabled: boolean): Promise<void>;
  on(event: "request", listener: (request: OfficialPageRequest) => void): void;
};

/** Allow only HTTPS requests to the exact source hostname on the default TLS port. */
export function isAllowedOfficialPageRequestUrl(value: string, allowedHostname: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === "https:" &&
      url.hostname.toLowerCase() === allowedHostname.toLowerCase() &&
      !url.username && !url.password &&
      (url.port === "" || url.port === "443");
  } catch {
    return false;
  }
}

/** Install request filtering before the first navigation; failures never widen access. */
export async function installOfficialPageRequestPolicy(
  page: OfficialPagePage,
  allowedHostname: string,
): Promise<void> {
  await page.setRequestInterception(true);
  page.on("request", (request) => {
    const action = isAllowedOfficialPageRequestUrl(request.url(), allowedHostname)
      ? request.continue()
      : request.abort("blockedbyclient");
    void action.catch(() => {
      // A failed interception action must not trigger a permissive retry.
    });
  });
}

/** Cloudflare Browser Run enforces this hostname allowlist at the session boundary. */
export function officialPageBrowserGuardrails(allowedHostname: string): { allowedDomains: string[] } {
  return { allowedDomains: [allowedHostname.toLowerCase()] };
}
