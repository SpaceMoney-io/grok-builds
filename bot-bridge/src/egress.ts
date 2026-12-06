import { LIMITS } from "./constants.js";
import { redactPii, type PiiType } from "./dlp.js";
import { labelPermits, parseLabel, rank, stricter } from "./labels.js";
import type { Destination, Level } from "./types.js";

export type HoldReason = "label" | "deny_topic" | "cross_project";

export interface VaultFact {
  id: string;
  label: Level;
  text: string;
}

export interface ForeignFact {
  id: string;
  text: string;
  projectId: string;
}

export interface EgressDecision {
  action: "allow" | "queue";
  declaredLabel: Level;
  effectiveLabel: Level;
  reasons: HoldReason[];
  matchedTopics: string[];
  matchedFactIds: string[];
  matchedMemoryIds: string[];
  redactedBody: string;
  redactionTypes: PiiType[];
}

/**
 * Decide whether a body may leave the owner's gateway.
 * Redaction always runs. Label crossings, deny topics, and other-project
 * memory matches are held for a person instead of being sent.
 */
export function evaluateEgress(input: {
  body: string;
  label: unknown;
  destination: Destination;
  denyTopics: readonly string[];
  vaultFacts: readonly VaultFact[];
  foreignProjectFacts: readonly ForeignFact[];
}): EgressDecision {
  const declaredLabel = parseLabel(input.label);
  const matchedTopics =
    input.destination.kind === "project" || input.destination.kind === "public"
      ? input.denyTopics.filter(
          (topic) => topic.length >= 3 && input.body.toLowerCase().includes(topic.toLowerCase()),
        )
      : [];
  const matchedFacts = input.vaultFacts.filter(
    (fact) =>
      fact.text.trim().length >= LIMITS.minFactLength &&
      input.body.toLowerCase().includes(fact.text.trim().toLowerCase()),
  );
  let effectiveLabel = declaredLabel;
  const matchedFactIds: string[] = [];
  for (const fact of matchedFacts) {
    if (rank(fact.label) < rank(effectiveLabel)) {
      effectiveLabel = stricter(effectiveLabel, fact.label);
      matchedFactIds.push(fact.id);
    }
  }
  const crossProject =
    input.destination.kind === "project" || input.destination.kind === "public" ? input.foreignProjectFacts : [];
  const matchedMemory = crossProject.filter(
    (fact) =>
      fact.text.trim().length >= LIMITS.minFactLength &&
      input.body.toLowerCase().includes(fact.text.trim().toLowerCase()),
  );
  const { text, redactions } = redactPii(input.body);
  const reasons: HoldReason[] = [];
  if (!labelPermits(effectiveLabel, input.destination)) reasons.push("label");
  if (matchedTopics.length > 0) reasons.push("deny_topic");
  if (matchedMemory.length > 0) reasons.push("cross_project");
  return {
    action: reasons.length > 0 ? "queue" : "allow",
    declaredLabel,
    effectiveLabel,
    reasons,
    matchedTopics,
    matchedFactIds,
    matchedMemoryIds: matchedMemory.map((fact) => fact.id),
    redactedBody: text,
    redactionTypes: redactions.map((item) => item.type),
  };
}
