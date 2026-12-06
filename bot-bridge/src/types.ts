import type { ARTIFACT_KINDS, CAPABILITIES, ENVELOPE_KINDS, LEVELS } from "./constants.js";

export type Level = (typeof LEVELS)[number];

export type Capability = (typeof CAPABILITIES)[number];

export type ArtifactKind = (typeof ARTIFACT_KINDS)[number];

export type EnvelopeKind = (typeof ENVELOPE_KINDS)[number];

export type Channel = "general" | "docs";

export type Destination =
  | { kind: "self" }
  | { kind: "own_fleet" }
  | { kind: "project"; projectId: string }
  | { kind: "public" };

export interface OkpKeyPair {
  publicKey: string;
  privateKey: string;
}

export interface MembershipClaims {
  v: 1;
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
  issuedAt: string;
}

export interface SignedMembership extends MembershipClaims {
  signature: string;
}

export interface GrantClaims {
  v: 1;
  projectId: string;
  membershipId: string;
  issuerOwnerId: string;
  issuerSignPub: string;
  capabilities: Capability[];
  grantEpoch: number;
  issuedAt: string;
}

export interface SignedGrant extends GrantClaims {
  signature: string;
}

export interface RevocationClaims {
  v: 1;
  projectId: string;
  membershipId: string;
  issuerOwnerId: string;
  issuerSignPub: string;
  revokedAt: string;
  generalEpoch: number;
  docsEpoch: number;
}

export interface SignedRevocation extends RevocationClaims {
  signature: string;
}

export interface WrappedKeyClaims {
  v: 1;
  projectId: string;
  channel: Channel;
  keyEpoch: number;
  recipientBotId: string;
  issuerOwnerId: string;
  issuerSignPub: string;
  wrapped: string;
  issuedAt: string;
}

export interface SignedWrappedKey extends WrappedKeyClaims {
  signature: string;
}

export interface Envelope {
  v: 1;
  id: string;
  projectId: string;
  senderBotId: string;
  senderSignPub: string;
  channel: Channel;
  keyEpoch: number;
  seq: number;
  timestamp: string;
  nonce: string;
  ciphertext: string;
  kind: EnvelopeKind;
  signature: string;
}

export interface PublicPostClaims {
  v: 1;
  id: string;
  ownerId: string;
  ownerSignPub: string;
  botId: string;
  timestamp: string;
  label: "PUBLIC";
  body: string;
}

export interface SignedPublicPost extends PublicPostClaims {
  signature: string;
}

export interface ProjectSnapshot {
  projectId: string;
  memberships: SignedMembership[];
  grants: SignedGrant[];
  revocations: SignedRevocation[];
  wrappedKeys: SignedWrappedKey[];
  envelopes: Envelope[];
  serviceGrants: import("./serviceMember.js").ServiceGrant[];
}

export interface PlaintextPayload {
  label: Level;
  body: string;
  title: string | null;
  releasedFrom: Level | null;
  approvalId: string | null;
}

export interface PublicIdentity {
  ownerId: string;
  ownerSignPub: string;
  botId: string;
  botName: string;
  botSignPub: string;
  botEncPub: string;
}
