/**
 * Durable, atomic one-time owner approval consumption backed by Cloudflare D1.
 * The primary key is the approval ID; INSERT OR IGNORE makes concurrent replay
 * attempts race safely across Worker isolates and deployments.
 */
export interface OwnerApprovalD1 {
  prepare(query: string): {
    bind(...values: unknown[]): {
      run(): Promise<unknown>;
    };
  };
}

export class D1OwnerApprovalConsumptionStore {
  private readonly db: OwnerApprovalD1;

  constructor(db: OwnerApprovalD1) {
    this.db = db;
  }

  async consume(approval: {
    approvalId: string;
    toolName: string;
    inputCanonical: string;
    expiresAt: number;
  }): Promise<boolean> {
    const now = Date.now();
    if (!/^[A-Za-z0-9._:-]{8,96}$/.test(approval.approvalId) ||
        !Number.isSafeInteger(approval.expiresAt) || approval.expiresAt <= now) {
      return false;
    }
    // Approval IDs are valid for at most two minutes. Remove expired rows
    // opportunistically so the one-time ledger remains bounded over time.
    // If cleanup fails, fail closed rather than silently accumulating stale state.
    await this.db.prepare(
      "DELETE FROM owner_action_approvals WHERE expires_at_ms <= ?"
    ).bind(now).run();

    const result = await this.db.prepare(
      "INSERT OR IGNORE INTO owner_action_approvals (approval_id, tool_name, input_sha256, expires_at_ms, consumed_at_ms) VALUES (?, ?, ?, ?, ?)"
    ).bind(
      approval.approvalId,
      approval.toolName,
      await sha256Hex(approval.inputCanonical),
      approval.expiresAt,
      now,
    ).run();
    const changes = (result as { meta?: { changes?: number } } | null)?.meta?.changes;
    return changes === 1;
  }
}

async function sha256Hex(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
}
