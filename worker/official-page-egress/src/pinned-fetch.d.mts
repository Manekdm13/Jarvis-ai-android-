export type ValidatedDnsAnswer = { address: string; family: 4 | 6 };

export type PinnedDnsResolver = {
  resolve4(hostname: string): Promise<string[]>;
  resolve6(hostname: string): Promise<string[]>;
  cancel?: () => void;
};

export type PinnedHttpsRequestImpl = (
  url: URL,
  options: Record<string, unknown>,
  callback: (response: any) => void,
) => any;

export type PinnedHttpsResult = {
  finalUrl: string;
  statusCode: number;
  contentType: string;
  body: Uint8Array;
};

export type PinnedHttpsOptions = {
  resolver?: PinnedDnsResolver;
  resolverFactory?: () => PinnedDnsResolver;
  requestImpl?: PinnedHttpsRequestImpl;
  signal?: AbortSignal;
  maxBytes?: number;
  timeoutMs?: number;
  maxRedirects?: number;
};

export declare function createPinnedLookup(
  expectedHostname: string,
  answer: ValidatedDnsAnswer,
): (hostname: string, options: { all?: boolean }, callback: (...args: any[]) => void) => void;

export declare function fetchPinnedHttps(
  value: string,
  options?: PinnedHttpsOptions,
): Promise<PinnedHttpsResult>;
