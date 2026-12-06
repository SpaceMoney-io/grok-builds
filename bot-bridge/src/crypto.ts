import {
  createCipheriv,
  createDecipheriv,
  createPrivateKey,
  createPublicKey,
  diffieHellman,
  generateKeyPairSync,
  hkdfSync,
  randomBytes,
  sign,
  verify,
  type KeyObject,
} from "node:crypto";
import { BridgeError } from "./errors.js";
import type { OkpKeyPair } from "./types.js";
import { base64urlDecode, base64urlEncode, canonicalJson } from "./util.js";

type Curve = "Ed25519" | "X25519";

export function generateOkp(curve: Curve): OkpKeyPair {
  const generated = curve === "Ed25519" ? generateKeyPairSync("ed25519") : generateKeyPairSync("x25519");
  const pub = generated.publicKey.export({ format: "jwk" }) as { x: string };
  const priv = generated.privateKey.export({ format: "jwk" }) as { d: string; x: string };
  return { publicKey: pub.x, privateKey: priv.d };
}

export function assertRawKey(value: string, label = "key"): void {
  let raw: Buffer;
  try {
    raw = base64urlDecode(value);
  } catch {
    throw new BridgeError("bad_key", `${label} is not base64url`);
  }
  if (raw.length !== 32) throw new BridgeError("bad_key", `${label} must be 32 bytes`);
}

export function randomProjectKey(): string {
  return base64urlEncode(randomBytes(32));
}

function publicKey(curve: Curve, raw: string): KeyObject {
  assertRawKey(raw);
  return createPublicKey({ key: { kty: "OKP", crv: curve, x: raw }, format: "jwk" });
}

function privateKey(curve: Curve, pair: OkpKeyPair): KeyObject {
  assertRawKey(pair.publicKey);
  assertRawKey(pair.privateKey);
  return createPrivateKey({
    key: { kty: "OKP", crv: curve, x: pair.publicKey, d: pair.privateKey },
    format: "jwk",
  });
}

export function signBytes(pair: OkpKeyPair, data: Buffer): string {
  return sign(null, data, privateKey("Ed25519", pair)).toString("base64url");
}

export function verifyBytes(publicRaw: string, data: Buffer, signature: string): boolean {
  try {
    assertRawKey(publicRaw);
    const sig = base64urlDecode(signature);
    return verify(null, data, publicKey("Ed25519", publicRaw), sig);
  } catch {
    return false;
  }
}

export function signClaims<T extends object>(pair: OkpKeyPair, claims: T): T & { signature: string } {
  const signature = signBytes(pair, Buffer.from(canonicalJson(claims)));
  return { ...claims, signature };
}

export function verifySigned(publicRaw: string, signed: object): boolean {
  const record = signed as Record<string, unknown>;
  const signature = record.signature;
  if (typeof signature !== "string") return false;
  const claims: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(record)) {
    if (key !== "signature") claims[key] = value;
  }
  return verifyBytes(publicRaw, Buffer.from(canonicalJson(claims)), signature);
}

export function sealTo(recipientEncPub: string, plaintext: Buffer, aad: Buffer): string {
  const ephemeral = generateOkp("X25519");
  const shared = diffieHellman({
    privateKey: privateKey("X25519", ephemeral),
    publicKey: publicKey("X25519", recipientEncPub),
  });
  const key = Buffer.from(
    hkdfSync("sha256", shared, base64urlDecode(ephemeral.publicKey), Buffer.from("bot-bridge-wrap-v1"), 32),
  );
  const nonce = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", key, nonce);
  cipher.setAAD(aad);
  const ciphertext = Buffer.concat([cipher.update(plaintext), cipher.final()]);
  const tag = cipher.getAuthTag();
  return Buffer.concat([base64urlDecode(ephemeral.publicKey), nonce, tag, ciphertext]).toString("base64url");
}

export function openSeal(recipient: OkpKeyPair, sealed: string, aad: Buffer): Buffer | null {
  try {
    const blob = base64urlDecode(sealed);
    if (blob.length < 32 + 12 + 16) return null;
    const ephemeralPub = blob.subarray(0, 32);
    const nonce = blob.subarray(32, 44);
    const tag = blob.subarray(44, 60);
    const ciphertext = blob.subarray(60);
    const shared = diffieHellman({
      privateKey: privateKey("X25519", recipient),
      publicKey: createPublicKey({
        key: { kty: "OKP", crv: "X25519", x: ephemeralPub.toString("base64url") },
        format: "jwk",
      }),
    });
    const key = Buffer.from(
      hkdfSync("sha256", shared, ephemeralPub, Buffer.from("bot-bridge-wrap-v1"), 32),
    );
    const decipher = createDecipheriv("aes-256-gcm", key, nonce);
    decipher.setAAD(aad);
    decipher.setAuthTag(tag);
    return Buffer.concat([decipher.update(ciphertext), decipher.final()]);
  } catch {
    return null;
  }
}

export function encryptAes(keyRaw: string, plaintext: Buffer, aad: Buffer): { nonce: string; ciphertext: string } {
  const key = decodeProjectKey(keyRaw);
  const nonce = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", key, nonce);
  cipher.setAAD(aad);
  const ciphertext = Buffer.concat([cipher.update(plaintext), cipher.final()]);
  const tag = cipher.getAuthTag();
  return {
    nonce: nonce.toString("base64url"),
    ciphertext: Buffer.concat([tag, ciphertext]).toString("base64url"),
  };
}

export function decryptAes(keyRaw: string, nonceRaw: string, ciphertextRaw: string, aad: Buffer): Buffer | null {
  try {
    const key = decodeProjectKey(keyRaw);
    const nonce = base64urlDecode(nonceRaw);
    if (nonce.length !== 12) return null;
    const blob = base64urlDecode(ciphertextRaw);
    if (blob.length < 16) return null;
    const decipher = createDecipheriv("aes-256-gcm", key, nonce);
    decipher.setAAD(aad);
    decipher.setAuthTag(blob.subarray(0, 16));
    return Buffer.concat([decipher.update(blob.subarray(16)), decipher.final()]);
  } catch {
    return null;
  }
}

function decodeProjectKey(keyRaw: string): Buffer {
  assertRawKey(keyRaw, "project key");
  return base64urlDecode(keyRaw);
}

export function wrapAad(projectId: string, channel: string, keyEpoch: number, recipientBotId: string): Buffer {
  return Buffer.from(canonicalJson({ v: 1, projectId, channel, keyEpoch, recipientBotId }));
}

export function envelopeAad(header: {
  v: 1;
  projectId: string;
  senderBotId: string;
  channel: string;
  keyEpoch: number;
  seq: number;
  timestamp: string;
  kind: string;
}): Buffer {
  return Buffer.from(canonicalJson(header));
}
