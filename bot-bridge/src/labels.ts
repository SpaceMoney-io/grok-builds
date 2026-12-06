import { LEVELS } from "./constants.js";
import { BridgeError } from "./errors.js";
import type { Destination, Level } from "./types.js";

const RANK: Record<Level, number> = {
  SECRET: 0,
  PRIVATE: 1,
  PROJECT: 2,
  PUBLIC: 3,
};

export function isLevel(value: string): value is Level {
  return (LEVELS as readonly string[]).includes(value);
}

/** Missing labels are SECRET. An unknown label is an error, not a silent downgrade. */
export function parseLabel(value: unknown): Level {
  if (value === undefined || value === null) return "SECRET";
  if (typeof value === "string" && isLevel(value)) return value;
  throw new BridgeError(
    "bad_label",
    "sharing level must be SECRET, PRIVATE, PROJECT, or PUBLIC",
  );
}

export function rank(level: Level): number {
  return RANK[level];
}

/** Lower rank is more sensitive. */
export function stricter(a: Level, b: Level): Level {
  return RANK[a] <= RANK[b] ? a : b;
}

export function maxLabelFor(destination: Destination): Level {
  switch (destination.kind) {
    case "self":
      return "SECRET";
    case "own_fleet":
      return "PRIVATE";
    case "project":
      return "PROJECT";
    case "public":
      return "PUBLIC";
  }
}

/** Content may leave only when it is no more sensitive than the destination allows. */
export function labelPermits(label: Level, destination: Destination): boolean {
  return RANK[label] >= RANK[maxLabelFor(destination)];
}
