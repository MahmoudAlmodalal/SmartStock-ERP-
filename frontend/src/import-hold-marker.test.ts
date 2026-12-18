import { createHash } from "node:crypto";
import { afterEach, describe, expect, it } from "vitest";
import { importDraftFingerprint, importHoldKey, readImportHold, storeImportHold } from "./import-hold-marker";

const digest = { async digest(_algorithm: AlgorithmIdentifier, input: BufferSource) {
  const bytes = input instanceof ArrayBuffer ? new Uint8Array(input) : new Uint8Array(input.buffer, input.byteOffset, input.byteLength);
  return Uint8Array.from(createHash("sha256").update(bytes).digest()).buffer;
} };
const draft = { seller_account: "Synthetic seller", marketplace: "DE", file_text: "header\r\nrow-1\r\n" };
const key = importHoldKey("company-one", "operator-one");
afterEach(() => sessionStorage.clear());

describe("same-tab seller file readback marker", () => {
  it("matches the original file and scope, not a different file, seller or marketplace", async () => {
    const base = await importDraftFingerprint(draft, digest);
    expect(await importDraftFingerprint({ ...draft, seller_account: " Synthetic seller ", marketplace: " de " }, digest)).toBe(base);
    for (const change of [{ seller_account: "Another seller" }, { marketplace: "FR" }, { file_text: draft.file_text.replaceAll("\r\n", "\n") }]) {
      expect(await importDraftFingerprint({ ...draft, ...change }, digest)).not.toBe(base);
    }
  });

  it("stores only a digest and gives a different operator or company no marker", async () => {
    const fingerprint = await importDraftFingerprint(draft, digest);
    storeImportHold(sessionStorage, key, fingerprint);
    expect(readImportHold(sessionStorage, key)).toMatch(/^[0-9a-f]{64}$/);
    expect(sessionStorage.getItem(key)).not.toContain(draft.file_text);
    expect(sessionStorage.getItem(key)).not.toContain(draft.seller_account);
    expect(readImportHold(sessionStorage, importHoldKey("company-two", "operator-one"))).toBeNull();
    expect(readImportHold(sessionStorage, importHoldKey("company-one", "operator-two"))).toBeNull();
  });

  it("does not silently accept corrupted state as an absent hold", () => {
    sessionStorage.setItem(key, "malformed");
    expect(() => readImportHold(sessionStorage, key)).toThrow();
    expect(() => storeImportHold(sessionStorage, key, draft.file_text)).toThrow();
  });
});
