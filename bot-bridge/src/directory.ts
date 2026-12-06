import { verifySigned } from "./crypto.js";
import type { Capability, EnvelopeKind, SignedGrant, SignedMembership, SignedRevocation } from "./types.js";

export interface MemberView {
  membershipId: string;
  projectId: string;
  projectName: string;
  issuerOwnerId: string;
  issuerSignPub: string;
  subjectOwnerId: string;
  subjectBotId: string;
  subjectSignPub: string;
  subjectEncPub: string;
  capabilities: Capability[];
  grantEpoch: number;
  revoked: boolean;
  revokedAt: string | null;
  generalEpoch: number | null;
  docsEpoch: number | null;
}

export function buildDirectory(input: {
  memberships: readonly SignedMembership[];
  grants: readonly SignedGrant[];
  revocations: readonly SignedRevocation[];
  pinnedIssuerSignPub: string;
}): { members: MemberView[]; rejected: number } {
  const members: MemberView[] = [];
  let rejected = 0;
  for (const membership of input.memberships) {
    if (!acceptSigned(membership, input.pinnedIssuerSignPub, membership.issuerSignPub)) {
      rejected += 1;
      continue;
    }
    if (membership.issuerSignPub !== input.pinnedIssuerSignPub) {
      rejected += 1;
      continue;
    }
    members.push({
      membershipId: membership.membershipId,
      projectId: membership.projectId,
      projectName: membership.projectName,
      issuerOwnerId: membership.issuerOwnerId,
      issuerSignPub: membership.issuerSignPub,
      subjectOwnerId: membership.subjectOwnerId,
      subjectBotId: membership.subjectBotId,
      subjectSignPub: membership.subjectSignPub,
      subjectEncPub: membership.subjectEncPub,
      capabilities: [...membership.capabilities],
      grantEpoch: 0,
      revoked: false,
      revokedAt: null,
      generalEpoch: null,
      docsEpoch: null,
    });
  }
  const byId = new Map(members.map((member) => [member.membershipId, member]));
  const grants = [...input.grants].sort((a, b) => a.grantEpoch - b.grantEpoch);
  for (const grant of grants) {
    const member = byId.get(grant.membershipId);
    if (!member || !acceptSigned(grant, input.pinnedIssuerSignPub, grant.issuerSignPub)) {
      rejected += 1;
      continue;
    }
    if (grant.grantEpoch > member.grantEpoch) {
      member.capabilities = [...grant.capabilities];
      member.grantEpoch = grant.grantEpoch;
    }
  }
  for (const revocation of input.revocations) {
    const member = byId.get(revocation.membershipId);
    if (!member || !acceptSigned(revocation, input.pinnedIssuerSignPub, revocation.issuerSignPub)) {
      rejected += 1;
      continue;
    }
    member.revoked = true;
    member.revokedAt = revocation.revokedAt;
    member.generalEpoch = revocation.generalEpoch;
    member.docsEpoch = revocation.docsEpoch;
    member.capabilities = [];
  }
  return { members, rejected };
}

function acceptSigned(signed: object, pinned: string, embedded: string): boolean {
  return embedded === pinned && verifySigned(pinned, signed);
}

export function isAdmin(member: MemberView): boolean {
  return !member.revoked && member.subjectOwnerId === member.issuerOwnerId;
}

export function canReadDocs(member: MemberView): boolean {
  return isAdmin(member) || (!member.revoked && member.capabilities.includes("read_docs"));
}

export function expectedChannel(kind: EnvelopeKind): "general" | "docs" {
  return kind === "doc" ? "docs" : "general";
}

export function memberCanWrite(member: MemberView, kind: EnvelopeKind): boolean {
  if (member.revoked) return false;
  if (kind === "doc") return isAdmin(member);
  if (kind === "message" || kind === "comment") return member.capabilities.includes("comment");
  if (kind === "task") return member.capabilities.includes("post_tasks");
  if (kind === "code") return member.capabilities.includes("propose_code");
  if (kind === "status") {
    return (
      isAdmin(member) ||
      member.capabilities.includes("post_tasks") ||
      member.capabilities.includes("manage_tasks")
    );
  }
  return false;
}
