export type ImportDraftIdentity = { seller_account: string; marketplace: string; file_text: string };
type Digester = Pick<SubtleCrypto, "digest">;

const SHA256 = /^[a-f0-9]{64}$/;

// The key is scoped to one company/login and is intended for sessionStorage, not localStorage.
export const importHoldKey = (company: string, login: string) =>
  "smartstock:pending-seller-import:" + JSON.stringify([company, login]);

export async function importDraftFingerprint(draft: ImportDraftIdentity, cryptoDigest: Digester): Promise<string> {
  // Preserve the transmitted file bytes (including order, BOM and newlines); no record contents go to storage.
  const identity = JSON.stringify([draft.seller_account.trim(), draft.marketplace.trim().toUpperCase(), draft.file_text]);
  const digest = await cryptoDigest.digest("SHA-256", new TextEncoder().encode(identity));
  return Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, "0")).join("");
}

export function storeImportHold(storage: Storage, key: string, fingerprint: string): void {
  if (!SHA256.test(fingerprint)) throw new Error("Invalid seller import fingerprint.");
  storage.setItem(key, fingerprint);
}

export function readImportHold(storage: Storage, key: string): string | null {
  const value = storage.getItem(key);
  if (value !== null && !SHA256.test(value)) throw new Error("Invalid seller import fingerprint.");
  return value;
}
