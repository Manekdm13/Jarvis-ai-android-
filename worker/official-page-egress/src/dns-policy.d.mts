export type WorkerDnsResolver = {
  resolve4(hostname: string): Promise<string[]>;
  resolve6(hostname: string): Promise<string[]>;
};

export type ValidatedDnsAnswer = {
  address: string;
  family: 4 | 6;
};

export declare function resolveValidatedAddresses(
  hostname: string,
  resolver: WorkerDnsResolver,
): Promise<ValidatedDnsAnswer[]>;
