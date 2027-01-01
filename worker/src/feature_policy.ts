/** Explicit opt-in gate for the official-page reader; default is disabled. */
export function isOfficialPageReaderEnabled(value: string | undefined): boolean {
  return value === "true";
}
