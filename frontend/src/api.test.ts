import { describe, expect, it } from "vitest";
import { toApiError } from "./api";

describe("API error normalization", () => {
  it("keeps application codes and fields", () => {
    const error = toApiError(400, { error: { code: "receipt_rate_missing", message: "m", fields: { product_id: "no_rate" } } });
    expect([error.code, error.status, error.uncertain]).toEqual(["receipt_rate_missing", 400, false]);
    expect(error.fields).toEqual({ product_id: "no_rate" });
  });
  it("maps framework auth and CSRF errors to sign-in", () => {
    expect(toApiError(401, null).code).toBe("authentication_required");
    expect(toApiError(403, "<html>CSRF</html>").code).toBe("authentication_required");
  });
  it("treats server errors as uncertain", () => {
    expect(toApiError(502, null).uncertain).toBe(true);
  });
  it("does not trust unknown codes", () => {
    expect(toApiError(409, { error: { code: "made_up", message: "x" } }).code).toBe("unknown");
  });
});
