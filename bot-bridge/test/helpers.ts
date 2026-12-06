import { openGateway, type Gateway } from "../src/gateway.js";
import { MemoryRelay } from "../src/relay.js";
import type { Capability } from "../src/types.js";
import type { TaskAcceptance } from "../src/tasks.js";

export async function lab(ownerIds: string[]): Promise<{ relay: MemoryRelay; owner: (id: string) => Gateway }> {
  const relay = new MemoryRelay();
  const gateways = new Map<string, Gateway>();
  for (const ownerId of ownerIds) {
    gateways.set(ownerId, await openGateway({ ownerId, botName: `${ownerId}-bot`, relay }));
  }
  return { relay, owner: (id) => gateways.get(id)! };
}

export async function shareProject(
  admin: Gateway,
  guest: Gateway,
  capabilities: Capability[],
  options?: { name?: string; taskAcceptance?: TaskAcceptance },
): Promise<{ projectId: string; membershipId: string }> {
  const project = await admin.createProject(options?.name ?? "garden", options?.taskAcceptance ?? "peer");
  const identity = guest.exportIdentity();
  const invite = await admin.invite({
    projectId: project.projectId,
    subjectOwnerId: identity.ownerId,
    subjectBotId: identity.botId,
    subjectSignPub: identity.botSignPub,
    subjectEncPub: identity.botEncPub,
    capabilities,
  });
  await guest.acceptInvite({ projectId: project.projectId, issuerSignPub: admin.exportIdentity().ownerSignPub });
  return { projectId: project.projectId, membershipId: invite.membershipId };
}
