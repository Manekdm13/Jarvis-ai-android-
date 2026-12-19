import { WorkflowEntrypoint, type WorkflowEvent, type WorkflowStep } from "cloudflare:workers";
import { loadCanonicalMission, transitionCanonicalMission, type D1DatabaseLike, type MissionState } from "./mission_lifecycle.ts";

export const HOST_APPROVAL_EVENT_TYPE = "host-qualified-owner-approval";

interface MissionWorkflowEnv { DEVICE_DB: D1DatabaseLike; }
interface MissionWorkflowParams { missionId: string; ownerDeviceId: string; }

/**
 * Durable coordinator skeleton. It deliberately stops at the approval/host boundary:
 * no event from Android or an unqualified runner can authorize source execution.
 */
export class MissionWorkflow extends WorkflowEntrypoint<MissionWorkflowEnv, MissionWorkflowParams> {
  async run(event: WorkflowEvent<MissionWorkflowParams>, step: WorkflowStep): Promise<Record<string, unknown>> {
    const missionId = event.payload?.missionId;
    const ownerDeviceId = event.payload?.ownerDeviceId;
    if (typeof missionId !== "string" || !missionId || typeof ownerDeviceId !== "string" || !ownerDeviceId) throw new Error("Workflow mission or owner identity is missing.");
    const loaded = JSON.parse(await step.do("mission.load-canonical-ledger.v1", {
      retries: { limit: 2, delay: "2 seconds", backoff: "exponential" }, timeout: "10 seconds"
    }, async () => {
      const mission = await loadCanonicalMission(this.env.DEVICE_DB, missionId, ownerDeviceId);
      if (!mission) throw new Error("Canonical mission does not exist.");
      return JSON.stringify({ state: String(mission.state), revision: Number(mission.revision) });
    })) as { state: MissionState; revision: number };
    if (loaded.state === "created") {
      await step.do("mission.enter-planning.v1", async () => {
        await transitionCanonicalMission(this.env.DEVICE_DB, missionId, ownerDeviceId, "created", loaded.revision, "planning", "workflow.planning.started", { coordinator: "cloudflare-workflows" });
        return { state: "planning" };
      });
    }
    const current = JSON.parse(await step.do("mission.read-planning-checkpoint.v1", async () => {
      const mission = await loadCanonicalMission(this.env.DEVICE_DB, missionId, ownerDeviceId);
      if (!mission) throw new Error("Canonical mission disappeared.");
      return JSON.stringify({ state: String(mission.state), revision: Number(mission.revision) });
    })) as { state: MissionState; revision: number };
    const approvalCheckpoint = current.state === "planning"
      ? await step.do("mission.wait-for-owner-approval.v1", async () => {
          await transitionCanonicalMission(this.env.DEVICE_DB, missionId, ownerDeviceId, "planning", current.revision, "awaiting_approval", "workflow.approval.required", {
            reason: "Planning is persisted; hardware-backed owner approval and independent host qualification are mandatory before dispatch.",
            execution_enabled: false
          });
          return { state: "awaiting_approval" };
        })
      : { state: current.state };
    if (approvalCheckpoint.state === "host_qualification") {
      return { missionId, state: approvalCheckpoint.state, blocked: true, reason: "Dedicated-host dispatch adapter is not yet connected to this workflow." };
    }
    if (approvalCheckpoint.state !== "awaiting_approval") {
      return { missionId, state: approvalCheckpoint.state, blocked: true, reason: "Mission is not at an approval checkpoint; no dispatch was attempted." };
    }
    // Durable wait follows the canonical approval checkpoint; no host event sender exists yet.
    await step.waitForEvent("mission.wait-for-host-qualified-approval.v1", {
      type: HOST_APPROVAL_EVENT_TYPE,
      timeout: "30 days"
    });
    const afterEvent = JSON.parse(await step.do("mission.recheck-host-qualification.v1", async () => {
      const mission = await loadCanonicalMission(this.env.DEVICE_DB, missionId, ownerDeviceId);
      if (!mission) throw new Error("Canonical mission disappeared after approval event.");
      return JSON.stringify({ state: String(mission.state), revision: Number(mission.revision) });
    })) as { state: MissionState; revision: number };
    if (afterEvent.state !== "host_qualification") {
      return { missionId, state: afterEvent.state, blocked: true, reason: "Approval event alone is not host qualification; independent host verifier must advance the D1 ledger." };
    }
    return { missionId, state: afterEvent.state, blocked: true, reason: "Dedicated-host dispatch adapter is not yet connected to this workflow." };
  }
}
