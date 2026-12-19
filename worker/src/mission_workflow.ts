import { WorkflowEntrypoint, type WorkflowEvent, type WorkflowStep } from "cloudflare:workers";
import { loadCanonicalMission, transitionCanonicalMission, type D1DatabaseLike, type MissionState } from "./mission_lifecycle.ts";

interface MissionWorkflowEnv { DEVICE_DB: D1DatabaseLike; }
interface MissionWorkflowParams { missionId: string; }

/**
 * Durable coordinator skeleton. It deliberately stops at the approval/host boundary:
 * no event from Android or an unqualified runner can authorize source execution.
 */
export class MissionWorkflow extends WorkflowEntrypoint<MissionWorkflowEnv, MissionWorkflowParams> {
  async run(event: WorkflowEvent<MissionWorkflowParams>, step: WorkflowStep): Promise<Record<string, unknown>> {
    const missionId = event.payload?.missionId;
    if (typeof missionId !== "string" || !missionId) throw new Error("Workflow mission identity is missing.");
    const loaded = await step.do("mission.load-canonical-ledger.v1", {
      retries: { limit: 2, delay: "2 seconds", backoff: "exponential" }, timeout: "10 seconds"
    }, async () => {
      const mission = await loadCanonicalMission(this.env.DEVICE_DB, missionId);
      if (!mission) throw new Error("Canonical mission does not exist.");
      return { state: String(mission.state), revision: Number(mission.revision) };
    });
    if (loaded.state === "created") {
      await step.do("mission.enter-planning.v1", async () => {
        await transitionCanonicalMission(this.env.DEVICE_DB, missionId, "created", loaded.revision, "planning", "workflow.planning.started", { coordinator: "cloudflare-workflows" });
        return { state: "planning" };
      });
    }
    const current = await step.do("mission.read-planning-checkpoint.v1", async () => {
      const mission = await loadCanonicalMission(this.env.DEVICE_DB, missionId);
      if (!mission) throw new Error("Canonical mission disappeared.");
      return { state: String(mission.state) as MissionState, revision: Number(mission.revision), plan: mission.plan_json };
    });
    const approvalCheckpoint = current.state === "planning"
      ? await step.do("mission.wait-for-owner-approval.v1", async () => {
          await transitionCanonicalMission(this.env.DEVICE_DB, missionId, "planning", current.revision, "awaiting_approval", "workflow.approval.required", {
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
    // This durable wait is the only supported continuation point. The authenticated
    // host broker/approval verifier is not yet wired in this Worker, so no event
    // sender exists and no source execution can start.
    if (current.state === "host_qualification") {
      return { missionId, state: current.state, blocked: true, reason: "Dedicated-host dispatch adapter is not yet connected to this workflow." };
    }
    if (current.state !== "awaiting_approval") {
      return { missionId, state: current.state, blocked: true, reason: "Mission is not at an approval checkpoint; no dispatch was attempted." };
    }
    await step.waitForEvent("mission.wait-for-host-qualified-approval.v1", {
      type: "host-qualified-owner-approval",
      timeout: "30 days"
    });
    const afterEvent = await step.do("mission.recheck-host-qualification.v1", async () => {
      const mission = await loadCanonicalMission(this.env.DEVICE_DB, missionId);
      if (!mission) throw new Error("Canonical mission disappeared after approval event.");
      return { state: String(mission.state), revision: Number(mission.revision) };
    });
    if (afterEvent.state !== "host_qualification") {
      return { missionId, state: afterEvent.state, blocked: true, reason: "Approval event alone is not host qualification; independent host verifier must advance the D1 ledger." };
    }
    return { missionId, state: afterEvent.state, blocked: true, reason: "Dedicated-host dispatch adapter is not yet connected to this workflow." };
  }
}
