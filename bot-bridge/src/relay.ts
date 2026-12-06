import { CAPABILITIES, ENVELOPE_KINDS, LIMITS } from "./constants.js";
import {
  buildDirectory,
  expectedChannel,
  memberCanWrite,
  type MemberView,
} from "./directory.js";
import { BridgeError } from "./errors.js";
import { assertRawKey, verifySigned } from "./crypto.js";
import { checkAndCommitReplay, checkFreshness, emptyReplay, replayKey, type ReplayState } from "./replay.js";
import type {
  Capability,
  Channel,
  Envelope,
  EnvelopeKind,
  ProjectSnapshot,
  SignedGrant,
  SignedMembership,
  SignedPublicPost,
  SignedRevocation,
  SignedWrappedKey,
} from "./types.js";
import type { ServiceGrant, ServiceGrantRevocation } from "./serviceMember.js";
import { isRecord } from "./util.js";

export interface Relay {
  publishMembership(membership: SignedMembership): Promise<void>;
  publishGrant(grant: SignedGrant): Promise<void>;
  publishRevocation(revocation: SignedRevocation): Promise<void>;
  publishWrappedKey(wrapped: SignedWrappedKey): Promise<void>;
  publishEnvelope(envelope: Envelope): Promise<void>;
  publishPublic(post: SignedPublicPost): Promise<void>;
  publishServiceGrant(grant: ServiceGrant): Promise<void>;
  revokeServiceGrant(revocation: ServiceGrantRevocation): Promise<void>;
  snapshot(projectId: string): Promise<ProjectSnapshot>;
  listPublic(): Promise<SignedPublicPost[]>;
  /** Fired when ciphertext for the project changes. The listener is not given plaintext. */
  subscribe(projectId: string, listener: () => void): () => void;
}

interface Pin {
  issuerSignPub: string;
  issuerOwnerId: string;
}

interface Store {
  pins: Record<string, Pin>;
  memberships: SignedMembership[];
  grants: SignedGrant[];
  revocations: SignedRevocation[];
  wrappedKeys: SignedWrappedKey[];
  envelopes: Envelope[];
  publicPosts: SignedPublicPost[];
  serviceGrants: ServiceGrant[];
  replay: ReplayState;
}

/**
 * Stores signed membership records and ciphertext envelopes.
 * It never receives a project key and does not try to decrypt.
 */
export class MemoryRelay implements Relay {
  private readonly store: Store = {
    pins: {},
    memberships: [],
    grants: [],
    revocations: [],
    wrappedKeys: [],
    envelopes: [],
    publicPosts: [],
    serviceGrants: [],
    replay: emptyReplay(),
  };

  constructor(
    private readonly now: () => number = Date.now,
    private readonly clockSkewMs = LIMITS.clockSkewMs,
  ) {}

  async publishMembership(membership: SignedMembership): Promise<void> {
    const claims = requireMembership(membership);
    const pin = this.store.pins[claims.projectId];
    if (!pin) {
      if (claims.subjectOwnerId !== claims.issuerOwnerId) {
        throw new BridgeError("bad_membership", "the first member of a project must be the issuing owner");
      }
      if (!verifySigned(claims.issuerSignPub, claims)) {
        throw new BridgeError("bad_signature", "membership signature did not verify");
      }
      this.store.pins[claims.projectId] = {
        issuerSignPub: claims.issuerSignPub,
        issuerOwnerId: claims.issuerOwnerId,
      };
    } else if (!verifySigned(pin.issuerSignPub, claims) || claims.issuerSignPub !== pin.issuerSignPub) {
      throw new BridgeError("bad_signature", "membership is not signed by the project owner");
    }
    if (this.store.memberships.some((item) => item.membershipId === claims.membershipId)) {
      throw new BridgeError("duplicate", "membership already exists");
    }
    if (
      this.store.memberships.some(
        (item) => item.projectId === claims.projectId && item.subjectBotId === claims.subjectBotId,
      )
    ) {
      throw new BridgeError("duplicate", "that bot is already a member of the project");
    }
    this.store.memberships.push(structuredClone(claims));
  }

  async publishGrant(grant: SignedGrant): Promise<void> {
    const claims = requireGrant(grant);
    const pin = this.requirePin(claims.projectId, claims.issuerSignPub);
    if (!verifySigned(pin.issuerSignPub, claims)) {
      throw new BridgeError("bad_signature", "grant signature did not verify");
    }
    const member = this.member(claims.projectId, claims.membershipId);
    if (member.revoked) throw new BridgeError("revoked", "membership is revoked");
    if (member.grantEpoch >= claims.grantEpoch) {
      throw new BridgeError("stale_grant", "grant epoch is not newer than the current grant");
    }
    this.store.grants.push(structuredClone(claims));
  }

  async publishRevocation(revocation: SignedRevocation): Promise<void> {
    const claims = requireRevocation(revocation);
    const pin = this.requirePin(claims.projectId, claims.issuerSignPub);
    if (!verifySigned(pin.issuerSignPub, claims)) {
      throw new BridgeError("bad_signature", "revocation signature did not verify");
    }
    const member = this.member(claims.projectId, claims.membershipId);
    if (member.revoked) throw new BridgeError("duplicate", "membership is already revoked");
    if (member.subjectOwnerId === pin.issuerOwnerId) {
      throw new BridgeError("forbidden", "the project owner membership cannot be revoked");
    }
    this.store.revocations.push(structuredClone(claims));
  }

  async publishWrappedKey(wrapped: SignedWrappedKey): Promise<void> {
    const claims = requireWrap(wrapped);
    const pin = this.requirePin(claims.projectId, claims.issuerSignPub);
    if (!verifySigned(pin.issuerSignPub, claims)) {
      throw new BridgeError("bad_signature", "wrapped key signature did not verify");
    }
    const member = this.members(claims.projectId).find((item) => item.subjectBotId === claims.recipientBotId);
    if (!member || member.revoked) throw new BridgeError("not_found", "recipient is not an active member");
    if (claims.channel === "docs" && !member.capabilities.includes("read_docs") && member.subjectOwnerId !== pin.issuerOwnerId) {
      throw new BridgeError("forbidden", "recipient cannot hold the docs key");
    }
    const duplicate = this.store.wrappedKeys.some(
      (item) =>
        item.projectId === claims.projectId &&
        item.recipientBotId === claims.recipientBotId &&
        item.channel === claims.channel &&
        item.keyEpoch === claims.keyEpoch,
    );
    if (duplicate) throw new BridgeError("duplicate", "wrapped key already published");
    this.store.wrappedKeys.push(structuredClone(claims));
  }

  async publishEnvelope(envelope: Envelope): Promise<void> {
    const claims = requireEnvelope(envelope);
    const pin = this.store.pins[claims.projectId];
    if (!pin) throw new BridgeError("not_found", "unknown project");
    const member = this.members(claims.projectId).find((item) => item.subjectBotId === claims.senderBotId);
    if (!member) throw new BridgeError("unknown_sender", "sender is not a project member");
    if (member.revoked) throw new BridgeError("revoked", "sender membership is revoked");
    if (member.subjectSignPub !== claims.senderSignPub) {
      throw new BridgeError("bad_signature", "sender key does not match the membership");
    }
    if (!verifySigned(claims.senderSignPub, claims)) {
      throw new BridgeError("bad_signature", "envelope signature did not verify");
    }
    if (!checkFreshness(claims.timestamp, this.now(), this.clockSkewMs)) {
      throw new BridgeError("stale_timestamp", "envelope timestamp is outside the freshness window");
    }
    if (claims.channel !== expectedChannel(claims.kind)) {
      throw new BridgeError("bad_channel", "envelope channel does not match its kind");
    }
    if (!memberCanWrite(member, claims.kind)) {
      throw new BridgeError("forbidden", `sender cannot publish ${claims.kind}`);
    }
    const replay = checkAndCommitReplay(this.store.replay, replayKey(claims.projectId, claims.senderBotId), claims.seq);
    if (!replay.ok) throw new BridgeError(replay.reason === "replay" ? "replay" : "bad_seq", "envelope sequence was rejected");
    if (this.store.envelopes.some((item) => item.id === claims.id)) {
      throw new BridgeError("duplicate", "envelope id already stored");
    }
    this.store.envelopes.push(structuredClone(claims));
    this.emit(claims.projectId);
  }

  async publishPublic(post: SignedPublicPost): Promise<void> {
    const claims = requirePublic(post);
    if (!verifySigned(claims.ownerSignPub, claims)) {
      throw new BridgeError("bad_signature", "public post signature did not verify");
    }
    if (!checkFreshness(claims.timestamp, this.now(), this.clockSkewMs)) {
      throw new BridgeError("stale_timestamp", "public post timestamp is outside the freshness window");
    }
    if (this.store.publicPosts.some((item) => item.id === claims.id)) {
      throw new BridgeError("duplicate", "public post id already stored");
    }
    this.store.publicPosts.push(structuredClone(claims));
  }

  async publishServiceGrant(grant: ServiceGrant): Promise<void> {
    const claims = requireServiceGrant(grant);
    const pin = this.requirePin(claims.projectId, claims.issuerSignPub);
    if (!verifySigned(pin.issuerSignPub, claims) || claims.issuerOwnerId !== pin.issuerOwnerId) {
      throw new BridgeError("bad_signature", "service grant is not signed by the project owner");
    }
    if (this.store.serviceGrants.some((item) => item.projectId === claims.projectId && item.serviceId === claims.serviceId)) {
      throw new BridgeError("duplicate", "service member already registered");
    }
    this.store.serviceGrants.push(structuredClone(claims));
    this.emit(claims.projectId);
  }

  async revokeServiceGrant(revocation: ServiceGrantRevocation): Promise<void> {
    if (!isRecord(revocation) || revocation.v !== 1 || revocation.kind !== "service_revoke") {
      throw new BridgeError("bad_request", "service revocation is malformed");
    }
    const claims = revocation;
    requireId(claims.projectId, "projectId");
    requireId(claims.serviceId, "serviceId");
    assertRawKey(claims.issuerSignPub, "issuerSignPub");
    requireTimestamp(claims.revokedAt);
    const pin = this.requirePin(claims.projectId, claims.issuerSignPub);
    if (!verifySigned(pin.issuerSignPub, claims)) {
      throw new BridgeError("bad_signature", "service revocation signature did not verify");
    }
    const index = this.store.serviceGrants.findIndex((item) => item.projectId === claims.projectId && item.serviceId === claims.serviceId);
    if (index < 0) throw new BridgeError("not_found", "service member was not found");
    this.store.serviceGrants.splice(index, 1);
    this.emit(claims.projectId);
  }

  async snapshot(projectId: string): Promise<ProjectSnapshot> {
    return {
      projectId,
      memberships: this.store.memberships.filter((item) => item.projectId === projectId).map((item) => structuredClone(item)),
      grants: this.store.grants.filter((item) => item.projectId === projectId).map((item) => structuredClone(item)),
      revocations: this.store.revocations.filter((item) => item.projectId === projectId).map((item) => structuredClone(item)),
      wrappedKeys: this.store.wrappedKeys.filter((item) => item.projectId === projectId).map((item) => structuredClone(item)),
      envelopes: this.store.envelopes.filter((item) => item.projectId === projectId).map((item) => structuredClone(item)),
      serviceGrants: this.store.serviceGrants.filter((item) => item.projectId === projectId).map((item) => structuredClone(item)),
    };
  }

  async listPublic(): Promise<SignedPublicPost[]> {
    return this.store.publicPosts.map((item) => structuredClone(item));
  }

  /** Live store for tests that simulate a relay which accepted a bad record. */
  unsafeView(): Store {
    return this.store;
  }

  debugDump(): string {
    return JSON.stringify(this.store);
  }

  private readonly listeners = new Set<(projectId: string) => void>();

  subscribe(projectId: string, listener: () => void): () => void {
    const wrapped = (id: string) => {
      if (id === projectId) listener();
    };
    this.listeners.add(wrapped);
    return () => {
      this.listeners.delete(wrapped);
    };
  }

  private emit(projectId: string): void {
    for (const listener of this.listeners) listener(projectId);
  }

  private requirePin(projectId: string, issuerSignPub: string): Pin {
    const pin = this.store.pins[projectId];
    if (!pin || pin.issuerSignPub !== issuerSignPub) {
      throw new BridgeError("bad_signature", "project owner key does not match the pinned key");
    }
    return pin;
  }

  private member(projectId: string, membershipId: string): MemberView {
    const member = this.members(projectId).find((item) => item.membershipId === membershipId);
    if (!member) throw new BridgeError("not_found", "membership was not found");
    return member;
  }

  private members(projectId: string): MemberView[] {
    const pin = this.store.pins[projectId];
    if (!pin) return [];
    return buildDirectory({
      memberships: this.store.memberships.filter((item) => item.projectId === projectId),
      grants: this.store.grants.filter((item) => item.projectId === projectId),
      revocations: this.store.revocations.filter((item) => item.projectId === projectId),
      pinnedIssuerSignPub: pin.issuerSignPub,
    }).members;
  }
}

function requireMembership(value: SignedMembership): SignedMembership {
  if (!isRecord(value) || value.v !== 1) throw new BridgeError("bad_request", "membership is malformed");
  const membership = value as unknown as SignedMembership;
  requireId(membership.membershipId, "membershipId");
  requireId(membership.projectId, "projectId");
  requireName(membership.projectName);
  requireId(membership.issuerOwnerId, "issuerOwnerId");
  requireId(membership.subjectOwnerId, "subjectOwnerId");
  requireId(membership.subjectBotId, "subjectBotId");
  assertRawKey(membership.issuerSignPub, "issuerSignPub");
  assertRawKey(membership.subjectSignPub, "subjectSignPub");
  assertRawKey(membership.subjectEncPub, "subjectEncPub");
  membership.capabilities = normalizeCaps(membership.capabilities);
  requireTimestamp(membership.issuedAt);
  if (typeof membership.signature !== "string") throw new BridgeError("bad_request", "membership is unsigned");
  return membership;
}

function requireGrant(value: SignedGrant): SignedGrant {
  if (!isRecord(value) || value.v !== 1) throw new BridgeError("bad_request", "grant is malformed");
  const grant = value as unknown as SignedGrant;
  requireId(grant.projectId, "projectId");
  requireId(grant.membershipId, "membershipId");
  requireId(grant.issuerOwnerId, "issuerOwnerId");
  assertRawKey(grant.issuerSignPub, "issuerSignPub");
  grant.capabilities = normalizeCaps(grant.capabilities);
  if (!Number.isInteger(grant.grantEpoch) || grant.grantEpoch < 1) {
    throw new BridgeError("bad_request", "grant epoch must be a positive integer");
  }
  requireTimestamp(grant.issuedAt);
  if (typeof grant.signature !== "string") throw new BridgeError("bad_request", "grant is unsigned");
  return grant;
}

function requireRevocation(value: SignedRevocation): SignedRevocation {
  if (!isRecord(value) || value.v !== 1) throw new BridgeError("bad_request", "revocation is malformed");
  const revocation = value as unknown as SignedRevocation;
  requireId(revocation.projectId, "projectId");
  requireId(revocation.membershipId, "membershipId");
  requireId(revocation.issuerOwnerId, "issuerOwnerId");
  assertRawKey(revocation.issuerSignPub, "issuerSignPub");
  requireTimestamp(revocation.revokedAt);
  if (!Number.isInteger(revocation.generalEpoch) || !Number.isInteger(revocation.docsEpoch)) {
    throw new BridgeError("bad_request", "revocation epochs are malformed");
  }
  if (typeof revocation.signature !== "string") throw new BridgeError("bad_request", "revocation is unsigned");
  return revocation;
}

function requireWrap(value: SignedWrappedKey): SignedWrappedKey {
  if (!isRecord(value) || value.v !== 1) throw new BridgeError("bad_request", "wrapped key is malformed");
  const wrapped = value as unknown as SignedWrappedKey;
  requireId(wrapped.projectId, "projectId");
  requireId(wrapped.recipientBotId, "recipientBotId");
  requireId(wrapped.issuerOwnerId, "issuerOwnerId");
  assertRawKey(wrapped.issuerSignPub, "issuerSignPub");
  if (wrapped.channel !== "general" && wrapped.channel !== "docs") {
    throw new BridgeError("bad_channel", "wrapped key channel is invalid");
  }
  if (!Number.isInteger(wrapped.keyEpoch) || wrapped.keyEpoch < 1) {
    throw new BridgeError("bad_request", "key epoch is invalid");
  }
  if (typeof wrapped.wrapped !== "string" || wrapped.wrapped.length < 20 || wrapped.wrapped.length > 10_000) {
    throw new BridgeError("bad_request", "wrapped key blob is invalid");
  }
  requireTimestamp(wrapped.issuedAt);
  if (typeof wrapped.signature !== "string") throw new BridgeError("bad_request", "wrapped key is unsigned");
  return wrapped;
}

function requireEnvelope(value: Envelope): Envelope {
  if (!isRecord(value) || value.v !== 1) throw new BridgeError("bad_request", "envelope is malformed");
  const envelope = value as unknown as Envelope;
  requireId(envelope.id, "id");
  requireId(envelope.projectId, "projectId");
  requireId(envelope.senderBotId, "senderBotId");
  assertRawKey(envelope.senderSignPub, "senderSignPub");
  if (envelope.channel !== "general" && envelope.channel !== "docs") {
    throw new BridgeError("bad_channel", "envelope channel is invalid");
  }
  if (!Number.isInteger(envelope.keyEpoch) || envelope.keyEpoch < 1) {
    throw new BridgeError("bad_request", "key epoch is invalid");
  }
  if (!Number.isInteger(envelope.seq) || envelope.seq < 1) throw new BridgeError("bad_seq", "sequence is invalid");
  requireTimestamp(envelope.timestamp);
  if (typeof envelope.nonce !== "string" || typeof envelope.ciphertext !== "string" || typeof envelope.signature !== "string") {
    throw new BridgeError("bad_request", "envelope ciphertext is malformed");
  }
  if (!isKind(envelope.kind)) throw new BridgeError("bad_request", "envelope kind is invalid");
  return envelope;
}

function requireServiceGrant(value: ServiceGrant): ServiceGrant {
  if (!isRecord(value) || value.v !== 1 || value.kind !== "service_grant") {
    throw new BridgeError("bad_request", "service grant is malformed");
  }
  const grant = value as unknown as ServiceGrant;
  requireId(grant.projectId, "projectId");
  requireId(grant.serviceId, "serviceId");
  requireId(grant.org, "org");
  requireId(grant.issuerOwnerId, "issuerOwnerId");
  assertRawKey(grant.issuerSignPub, "issuerSignPub");
  assertRawKey(grant.signPub, "signPub");
  assertRawKey(grant.encPub, "encPub");
  if (typeof grant.endpoint !== "string" || !grant.endpoint.startsWith("http")) {
    throw new BridgeError("bad_request", "service endpoint is invalid");
  }
  if (!Array.isArray(grant.allowedTools) || grant.allowedTools.length === 0 || grant.allowedTools.some((tool) => typeof tool !== "string")) {
    throw new BridgeError("bad_request", "service tools are invalid");
  }
  if (grant.receiveLabel !== "PROJECT" && grant.receiveLabel !== "PUBLIC") {
    throw new BridgeError("bad_label", "service receive label must be PROJECT or PUBLIC");
  }
  requireTimestamp(grant.issuedAt);
  if (typeof grant.signature !== "string") throw new BridgeError("bad_request", "service grant is unsigned");
  return grant;
}

function requirePublic(value: SignedPublicPost): SignedPublicPost {
  if (!isRecord(value) || value.v !== 1) throw new BridgeError("bad_request", "public post is malformed");
  const post = value as unknown as SignedPublicPost;
  requireId(post.id, "id");
  requireId(post.ownerId, "ownerId");
  requireId(post.botId, "botId");
  assertRawKey(post.ownerSignPub, "ownerSignPub");
  requireTimestamp(post.timestamp);
  if (post.label !== "PUBLIC") throw new BridgeError("bad_label", "public posts must be labeled PUBLIC");
  if (typeof post.body !== "string" || post.body.length === 0 || post.body.length > LIMITS.body) {
    throw new BridgeError("bad_request", "public post body is invalid");
  }
  if (typeof post.signature !== "string") throw new BridgeError("bad_request", "public post is unsigned");
  return post;
}

function normalizeCaps(value: unknown): Capability[] {
  if (!Array.isArray(value)) throw new BridgeError("bad_capability", "capabilities must be a list");
  const out = new Set<Capability>();
  for (const item of value) {
    if (typeof item !== "string" || !(CAPABILITIES as readonly string[]).includes(item)) {
      throw new BridgeError("bad_capability", "unknown capability");
    }
    out.add(item as Capability);
  }
  return [...out].sort() as Capability[];
}

function requireId(value: unknown, field: string): asserts value is string {
  if (typeof value !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/.test(value)) {
    throw new BridgeError("bad_request", `${field} is invalid`);
  }
}

function requireName(value: unknown): asserts value is string {
  if (typeof value !== "string" || value.trim().length === 0 || value.length > LIMITS.name || /[\r\n]/.test(value)) {
    throw new BridgeError("bad_request", "project name is invalid");
  }
}

function requireTimestamp(value: unknown): asserts value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(value)) {
    throw new BridgeError("bad_request", "timestamp must be an ISO-8601 UTC string with milliseconds");
  }
}

function isKind(value: unknown): value is EnvelopeKind {
  return typeof value === "string" && (ENVELOPE_KINDS as readonly string[]).includes(value);
}

export type { Channel };
